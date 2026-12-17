"""종이 OMR 답안지 읽기(omr_sheet.read_sheet) — 인쇄한 답안지를 그림으로 만들어 칠하고,
폰으로 찍은 것처럼 비틀어(비스듬히 · 휘게 · 옆으로) 읽혀 본다."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import cv2
    import fitz
    import numpy as np
    import omr_sheet as O
except ImportError:          # 사진 도구가 없는 곳에서는 건너뛴다
    O = None


def _sheet(kinds, code):
    pdf = O.render_sheets_pdf([{"code": code, "name": "시험", "info": "고1"}], kinds, "읽기 시험")
    with fitz.open(stream=pdf, filetype="pdf") as d:
        pix = d[0].get_pixmap(dpi=200, colorspace=fitz.csGRAY)
        img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width).copy()
    return img, 200 / 72.0


def _fill(img, s, q, k, tone=60):
    x, y = O.bubble_center(q, k)
    cv2.circle(img, (int(x * s), int(y * s)), int(O.BUBBLE_R * s * 0.9), tone, -1)


def _photo(img, corners, bend=0.0, rot=0, H=3600):
    """corners: 답안지 네 모서리가 사진의 어디에 오는지(0~1, 왼쪽 위부터 시계 방향)."""
    h, w = img.shape
    if bend:   # 종이가 가운데로 갈수록 휘어 밀린다
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        mapx = xx + bend * np.sin(yy / h * np.pi) * (xx / w - .5) * 2
        mapy = yy + bend * 0.6 * np.sin(xx / w * np.pi)
        img = cv2.remap(img, mapx, mapy, cv2.INTER_LINEAR, borderValue=255)
    W = int(H * 0.75)
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[x * W, y * H] for x, y in corners])
    out = cv2.warpPerspective(img, cv2.getPerspectiveTransform(src, dst), (W, H), borderValue=80).astype(np.float32)
    yy, xx = np.mgrid[0:H, 0:W]
    out *= 1 - 0.45 * (xx / W)            # 한쪽이 어두운 조명
    out = np.clip(cv2.GaussianBlur(out, (0, 0), 1.2), 0, 255).astype(np.uint8)
    if rot:
        out = np.ascontiguousarray(np.rot90(out, rot))
    ok, enc = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 75])
    return cv2.imdecode(enc, cv2.IMREAD_GRAYSCALE)


STRAIGHT = [(.12, .1), (.88, .1), (.88, .9), (.12, .9)]
TILTED = [(.25, .08), (.86, .14), (.95, .93), (.05, .88)]


@unittest.skipIf(O is None, "opencv · PyMuPDF 가 없습니다")
class OmrReadTests(unittest.TestCase):
    def _make(self, n=30):
        kinds = ["choice"] * n
        kinds[4] = "multi2"
        kinds[9] = "short"
        img, s = _sheet(kinds, 4321)
        truth = []
        for q in range(n):
            if kinds[q] == "short" or q == 7:          # 7번은 안 칠함
                truth.append("")
                continue
            ks = [2, 4] if kinds[q] == "multi2" else [q % 5 + 1]
            for k in ks:
                _fill(img, s, q, k)
            truth.append("+".join(map(str, ks)))
        return kinds, img, s, truth

    def test_straight_photo(self):
        kinds, img, _, truth = self._make()
        r = O.read_sheet(_photo(img, STRAIGHT), kinds)
        self.assertEqual(r["code"], 4321)
        self.assertEqual(r["answers"], truth)
        self.assertEqual(r["flags"], {})

    def test_tilted_sideways_and_upside_down(self):
        kinds, img, _, truth = self._make()
        for rot in (1, 2):
            r = O.read_sheet(_photo(img, TILTED, rot=rot), kinds)
            self.assertEqual(r["answers"], truth, f"rot={rot}")
            self.assertEqual(r["code"], 4321)

    def test_curled_paper(self):
        # 💡 2026-12-17: 휘어진 종이는 네 모서리로 펴도 가운데 동그라미가 밀린다 → 줄마다 다시 찾는다
        kinds, img, _, truth = self._make()
        r = O.read_sheet(_photo(img, STRAIGHT, bend=45), kinds)
        self.assertEqual(r["answers"], truth)
        self.assertEqual(r["code"], 4321)

    def test_erased_mark_is_flagged_not_counted(self):
        kinds, img, s, truth = self._make()
        _fill(img, s, 0, 5, tone=205)                  # 1번 ⑤ 에 지운 자국
        r = O.read_sheet(_photo(img, STRAIGHT), kinds)
        self.assertEqual(r["answers"][0], truth[0])
        self.assertEqual(r["flags"].get(1), "흐림")

    def test_cut_off_corner_is_refused(self):
        # 모서리 하나가 사진 밖으로 나가면 엉뚱하게 읽지 말고 다시 찍어 달라고 해야 한다
        kinds, img, _, _ = self._make()
        cut = [(.12, .1), (.88, .1), (.88, .9), (-.08, 1.08)]
        with self.assertRaises(O.OmrError):
            O.read_sheet(_photo(img, cut), kinds)

    def test_not_our_sheet(self):
        blank = np.full((2000, 1500), 230, np.uint8)
        with self.assertRaises(O.OmrError):
            O.read_sheet(blank, ["choice"] * 10)


if __name__ == "__main__":
    unittest.main()
