"""모양이 일정한 해설지 PDF 는 AI 없이 바로 읽기 (2026-12-03 원장님: 시험지를 올리면 정답이 채워지던 것이 느려지고 실패했다)."""
import ast
import asyncio
import os
import sys
import typing
import unittest

import fitz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import explain_local as el  # noqa: E402
import explain_pages as ep  # noqa: E402

_SRC = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()
FONT = "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"


def L(*texts):
    return [el.Line(t) for t in texts]


SHEET = L(
    "정답 및 해설",
    "1 ④ 2 ② 3 ⑤",
    "1.", "정답 ④",
    "[개념 혼동] 최척은 옥영과 헤어진 뒤에도 소식을 기다렸으므로 적절하지 않",
    "다. ① 옥영은 편지를 보냈다. ② 최척은 답장을 썼다.",
    "2.", "정답 ②",
    "[상황 적용] 전란으로 가족이 흩어진 상황을 보여 주",
    "는 장면이다. ① 재회는 뒤에 나온다.",
    "3. 정답 ⑤",
    "[공통점·차이점] 두 인물은 모두 고향을 그리워한다는 점에서 같",
    "지만, 옥영은 직접 길을 나선다. ① 최척도 그리워한다.",
)


class ParseTests(unittest.TestCase):
    def test_reads_answer_tag_summary_and_detail(self):
        got = el.parse([SHEET])
        self.assertEqual([got[k]["answer"] for k in ("1", "2", "3")], [4, 2, 5])
        self.assertEqual(got["1"]["tag"], "개념 혼동")
        self.assertEqual(got["3"]["tag"], "공통점·차이점")
        # 줄이 낱말 한가운데서 꺾여도 붙여서 돌려준다
        self.assertIn("적절하지 않다. ① 옥영은", got["1"]["detail"])
        self.assertIn("보여 주는 장면이다.", got["2"]["detail"])
        self.assertIn("같지만, 옥영은", got["3"]["detail"])
        self.assertEqual(got["1"]["summary"], "최척은 옥영과 헤어진 뒤에도 소식을 기다렸으므로 적절하지 않다.")
        self.assertNotIn("[", got["1"]["detail"][:3])

    def test_other_shapes_are_left_to_ai(self):
        self.assertEqual(el.parse([L("정답 및 해설", "1번은 ④가 답이다.", "2번은 ②가 답이다.")]), {})
        # 번호가 1부터 차례로 늘지 않으면 믿지 않는다
        self.assertEqual(el.parse([L("5. 정답 ①", "가", "9. 정답 ②", "나", "3. 정답 ③", "다")]), {})
        # 정답표와 해설의 정답이 여러 곳 다르면 믿지 않는다
        bad = L("정답 및 해설", "1 ① 2 ① 3 ①", "1. 정답 ④", "해설 가", "2. 정답 ②", "해설 나", "3. 정답 ⑤", "해설 다")
        self.assertEqual(el.parse([bad]), {})
        self.assertEqual(el.parse([]), {})

    def test_answer_table_fills_a_missing_answer(self):
        got = el.parse([L("정답 및 해설", "1 ④ 2 ② 3 ⑤", "1. 정답 ④", "해설 가", "2. 정답 ㄱ, ㄴ", "해설 나", "3. 정답 ⑤", "해설 다")])
        self.assertEqual(got["2"]["answer"], 2)


class GlueTests(unittest.TestCase):
    def glue(self, a, b, words=()):
        w = set(words)
        return el.glue(a, b, w, el._starts(w))

    def test_join_or_space(self):
        self.assertTrue(self.glue("않", "다."))                       # 않 / 다.
        self.assertTrue(self.glue("기다렸", "으므로"))                # 어미는 앞에 붙는다
        self.assertTrue(self.glue("고향", "에서"))
        self.assertTrue(self.glue("드러난다", "(㉯)."))               # 괄호는 앞말에 붙는다
        self.assertFalse(self.glue("이므로", "(가)의"))                # 지문 이름 (가) 는 띈다
        self.assertTrue(self.glue("텐데”", "라며"))                   # 따옴표 뒤 '라며'
        self.assertFalse(self.glue("옥영은", "길을"))                 # 조사로 끝난 낱말 뒤는 띈다
        self.assertFalse(self.glue("않다.", "①"))
        self.assertFalse(self.glue("달아날까", "싶어"))
        self.assertTrue(self.glue("이튿", "날", {"이튿날"}))          # 문서에 있는 낱말이면 붙인다
        self.assertTrue(self.glue("3", "번"))
        self.assertFalse(self.glue("3", "최척"))


def make_pdf():
    """문제 2쪽 + 해설 1쪽 + 학원 이름만 찍힌 마지막 쪽. 쪽마다 아래에 학원 이름(꼬리글)이 있다."""
    kw = {"fontfile": FONT, "fontname": "kr"} if os.path.exists(FONT) else {"fontname": "korea"}
    doc = fitz.open()
    pages = [["1. 윗글의 내용과 일치하는 것은?", "① 최척은 옥영을 기다렸다."],
             ["2. 윗글에 대한 설명으로 알맞은 것은?", "3. 두 인물의 공통점은?"],
             [ln.text for ln in SHEET], []]
    for rows in pages:
        page = doc.new_page()
        for i, text in enumerate(rows):
            page.insert_text((50, 100 + i * 22), text, fontsize=11, **kw)
        page.insert_text((50, 815), "로지에듀 국어 학원", fontsize=9, **kw)             # 꼬리글
    doc[3].insert_text((200, 400), "로지에듀 국어 학원", fontsize=20, **kw)              # 마지막 쪽 한가운데
    data = doc.tobytes()
    doc.close()
    return data


class PdfTests(unittest.TestCase):
    def test_reads_a_real_pdf_and_drops_the_academy_name(self):
        raw = make_pdf()
        first = ep.start_page(ep.pdf_page_texts(raw, fitz))
        self.assertEqual(first, 2)
        got = el.read_pdf(raw, fitz, first)
        self.assertEqual([got[k]["answer"] for k in ("1", "2", "3")], [4, 2, 5])
        self.assertTrue(got["3"]["detail"].endswith("① 최척도 그리워한다."))            # 학원 이름이 끝에 붙지 않는다
        self.assertNotIn("로지에듀", "".join(r["detail"] for r in got.values()))

    def test_broken_or_plain_files_return_nothing(self):
        self.assertEqual(el.read_pdf(b"not a pdf", fitz), {})
        doc = fitz.open()
        doc.new_page()
        self.assertEqual(el.read_pdf(doc.tobytes(), fitz), {})


# ── 주소(/api/admin/extract_explanations): 바로 읽히면 AI 를 부르지 않는다 ──
class _Upload:
    def __init__(self, name, data, ctype="application/pdf"):
        self.filename, self._b, self.content_type = name, data, ctype
    async def read(self): return self._b


def _endpoint(calls):
    def safe_generate(*a, **k):
        calls.append(a)
        return type("R", (), {"text": '{"1": {"detail": "AI 가 읽음", "answer": 3}}'})()

    def merge(results):
        out = {}
        for r in results:
            out.update(r)
        return out
    ns = {"asyncio": asyncio, "List": typing.List, "fitz": fitz, "explain_pages": ep, "explain_local": el,
          "Form": lambda *a, **k: "", "File": lambda *a, **k: [], "UploadFile": object, "Depends": lambda f: f,
          "verify_admin": None, "safe_generate": safe_generate, "merge_explain_items": merge,
          "compress_image_for_ai": lambda raw, ctype: (raw, ctype), "friendly_ai_error": str,
          "study_extras": type("S", (), {"explain_prompt": staticmethod(lambda t: "p"),
                                         "parse_explain_reply": staticmethod(lambda t: {"1": {"detail": "AI 가 읽음", "answer": 3}})}),
          "app": type("A", (), {"post": staticmethod(lambda *a, **k: (lambda f: f))})}
    want_fn = {"extract_explanations", "gather_within", "split_pdf_for_ai"}
    want_var = {"EXPLAIN_PDF_PAGES_PER_CALL", "EXPLAIN_PART_SECONDS", "EXPLAIN_TOTAL_SECONDS"}
    for n in ast.parse(_SRC).body:
        if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef)) and n.name in want_fn:
            exec(ast.get_source_segment(_SRC, n), ns)
        elif isinstance(n, ast.Assign) and any(getattr(t, "id", "") in want_var for t in n.targets):
            exec(ast.get_source_segment(_SRC, n), ns)
    return ns["extract_explanations"]


class EndpointTests(unittest.TestCase):
    def test_tidy_pdf_is_read_without_ai(self):
        calls = []
        res = asyncio.run(_endpoint(calls)(files=[_Upload("시험지.pdf", make_pdf())], text="", known_tags=""))
        self.assertTrue(res["success"] and res["local"])
        self.assertEqual((res["count"], res["parts"]), (3, 0))
        self.assertEqual(res["items"]["2"]["answer"], 2)
        self.assertEqual(calls, [])                                       # AI 를 한 번도 부르지 않았다

    def test_other_pdf_still_goes_to_ai(self):
        doc = fitz.open()
        doc.new_page().insert_text((50, 100), "scan")
        calls = []
        res = asyncio.run(_endpoint(calls)(files=[_Upload("스캔.pdf", doc.tobytes())], text="", known_tags=""))
        self.assertTrue(res["success"])
        self.assertNotIn("local", res)
        self.assertEqual(len(calls), 1)
        self.assertEqual(res["items"]["1"]["detail"], "AI 가 읽음")


if __name__ == "__main__":
    unittest.main()
