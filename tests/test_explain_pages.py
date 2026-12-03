"""문제 + 해설이 한 PDF 이면 해설 쪽부터만 AI 에게 읽히기 (2026-12-03)."""
import ast
import os
import sys
import unittest

import fitz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import explain_pages as ep  # noqa: E402

_SRC = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()
_ns = {"fitz": fitz}
for _n in ast.parse(_SRC).body:
    if (isinstance(_n, ast.FunctionDef) and _n.name == "split_pdf_for_ai") or \
            (isinstance(_n, ast.Assign) and any(getattr(t, "id", "") == "EXPLAIN_PDF_PAGES_PER_CALL" for t in _n.targets)):
        exec(ast.get_source_segment(_SRC, _n), _ns)
split_pdf_for_ai = _ns["split_pdf_for_ai"]

FONT = "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"


def make_pdf(pages):
    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        if text:
            kw = {"fontfile": FONT, "fontname": "kr"} if os.path.exists(FONT) else {"fontname": "korea"}
            page.insert_text((50, 80), text, fontsize=11, **kw)
    data = doc.tobytes()
    doc.close()
    return data


def page_marks(pdf_bytes):
    d = fitz.open(stream=pdf_bytes, filetype="pdf")
    out = [p.get_text().strip()[:6] for p in d]
    d.close()
    return out


PROBLEM = "1. 다음 글을 읽고 물음에 답하시오. 음운의 변동에 대한 설명으로 알맞은 것은?\n① 가 ② 나 ③ 다"


class StartPageTests(unittest.TestCase):
    def test_finds_answer_section_after_problem_pages(self):
        pages = [f"문제{i} " + PROBLEM for i in range(6)] + ["정답과 해설\n1. ③ 비음화…", "해설8 4. ② …", "해설9 7. ① …"]
        self.assertEqual(ep.start_page(pages), 6)
        self.assertEqual(ep.start_page(["빠른 정답 1 ③"] + pages[:2]), 0)     # 첫 쪽부터 해설이면 전부
        self.assertEqual(ep.start_page([PROBLEM, "정 답 및 해 설\n1. ②"]), 1)

    def test_scanned_or_unknown_reads_everything(self):
        self.assertEqual(ep.start_page(["", "", "", ""]), 0)                     # 스캔(글자 없음)
        self.assertEqual(ep.start_page([PROBLEM, PROBLEM, PROBLEM]), 0)          # 머리글 없음

    def test_split_starts_at_answer_pages(self):
        pages = [f"Q{i} " + PROBLEM for i in range(6)] + ["정답과 해설 A7", "A8 해설", "A9 해설"]
        raw = make_pdf(pages)
        texts = ep.pdf_page_texts(raw, fitz)
        first = ep.start_page(texts)
        self.assertEqual(first, 6)
        parts = split_pdf_for_ai(raw, 3, first)
        self.assertEqual(len(parts), 1)                                          # 9쪽 → 해설 3쪽만, 한 조각
        self.assertEqual(len(page_marks(parts[0])), 3)
        self.assertEqual(len(split_pdf_for_ai(raw, 3)), 3)                       # 예전: 9쪽 전부 3조각
        self.assertEqual([len(page_marks(x)) for x in split_pdf_for_ai(raw, 3, 99)], [3, 3, 3])  # 이상한 쪽 번호면 전부


if __name__ == "__main__":
    unittest.main()
