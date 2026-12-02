"""학생 질문 옆에 그 문제 · 지문 보여 주기 (2026-12-02)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import qna_problem as qp  # noqa: E402

BANK = """문법 1단원 과제

[1~2] 다음 글을 읽고 물음에 답하시오.
음운은 말의 뜻을 구별해 주는 소리의 가장 작은 단위이다.
비음화는 받침 'ㄱ, ㄷ, ㅂ'이 비음 앞에서 비음으로 바뀌는 현상이다.

1. 윗글의 내용과 일치하는 것은?
① 음운은 뜻을 구별하지 못한다.
② 비음화는 비음 앞에서 일어난다.

2. '국물'의 발음으로 알맞은 것은?
① [국물] ② [궁물]

[3] 다음 <보기>를 보고 물음에 답하시오.
<보기> 신라, 칼날

3. <보기>에 공통으로 일어나는 음운 변동은?
① 유음화 ② 비음화

[정답 및 해설]
1. 정답: ②
비음 앞에서 일어난다.

2. 정답: ②
'ㄱ'이 'ㅇ'으로 바뀐다.

[정답표]
1번 ②
2번 ②
3번 ①
"""


class BankTests(unittest.TestCase):
    def test_problem_comes_with_its_own_passage(self):
        got = qp.from_bank(BANK, [2, 3])
        self.assertTrue(got[2]["problem"].startswith("2. '국물'의 발음"))
        self.assertNotIn("[3]", got[2]["problem"])                      # 다음 묶음 머리는 문제에 붙지 않는다
        self.assertIn("비음화는 받침", got[2]["passage"])
        self.assertEqual(got[2]["intro"], "[1~2] 다음 글을 읽고 물음에 답하시오.")
        self.assertEqual(got[3]["passage"], "<보기> 신라, 칼날")
        self.assertEqual(got[2]["answer"], "②")
        self.assertEqual(got[2]["explanation"], "'ㄱ'이 'ㅇ'으로 바뀐다.")
        self.assertEqual(got[3]["answer"], "①")

    def test_without_group_heads_the_text_before_1_is_the_passage(self):
        got = qp.from_bank("다음 글을 읽고 답하시오.\n봄이 왔다.\n\n1. 계절은?\n① 봄 ② 여름\n", [1, 9])
        self.assertEqual(got[1]["passage"], "다음 글을 읽고 답하시오.\n봄이 왔다.")
        self.assertNotIn(9, got)


class PaperTests(unittest.TestCase):
    def test_paper_sets_number_on_from_one(self):
        sets = [{"data": {"passage": "지문 A", "questions": [{"kind": "mcq", "stem": "첫째?", "choices": ["가", "나"], "answer": 2}]}},
                {"data": {"intro": "※ 다음을 읽고 답하시오.", "passage": "지문 B",
                          "questions": [{"kind": "short", "stem": "둘째?", "answer": "비음화", "explanation": "설명"},
                                        {"kind": "ox", "stem": "셋째?", "answer": "O"}]}}]
        got = qp.from_paper(sets, ["2", "1"])
        self.assertEqual(got[1]["passage"], "지문 A")
        self.assertEqual(got[1]["problem"], "1. 첫째?\n① 가\n② 나")
        self.assertEqual(got[1]["answer"], "②")
        self.assertEqual(got[2]["intro"], "[2~3] 다음을 읽고 답하시오.")
        self.assertEqual(got[2]["passage"], "지문 B")
        self.assertEqual(got[2]["explanation"], "설명")


class LookupTests(unittest.TestCase):
    def test_admin_sees_answer_explanation_and_student_answer(self):
        hw = {"answers": ["2", "2", "1"], "explanations": {"2": "과제에 넣은 최신 해설"}, "bank_id": "b1"}
        r = qp.lookup(hw, [2], bank={"content": BANK}, mine=["2", "1", "-"], with_answers=True)
        it = r["items"][0]
        self.assertEqual((r["source"], it["answer"], it["mine"]), ("bank", "②", "①"))
        self.assertEqual(it["explanation"], "과제에 넣은 최신 해설")
        self.assertIn("비음화는 받침", it["passage"])

    def test_student_sees_only_problem_and_passage(self):
        r = qp.lookup({"answers": ["2", "2"]}, [1], bank={"content": BANK}, mine=["1"], with_answers=False)
        it = r["items"][0]
        self.assertIn("1. 윗글의 내용과", it["problem"])
        for k in ("answer", "explanation", "mine"):
            self.assertNotIn(k, it)

    def test_paper_is_preferred_and_file_shown_when_no_text(self):
        sets = [{"data": {"passage": "P", "questions": [{"kind": "ox", "stem": "Q?", "answer": "O"}]}}]
        r = qp.lookup({}, [1], paper={"sets": sets}, bank={"content": BANK})
        self.assertFalse(r["found"])                                         # 과제가 없으면 못 찾음
        r = qp.lookup({"x": 1}, [1], paper={"sets": sets}, bank={"content": BANK})
        self.assertEqual(r["source"], "paper")
        r = qp.lookup({"answer_file": "https://s/x/문법.PDF?alt=media"}, [4], bank={"content": "정답만"})
        self.assertEqual(r["file"], {"url": "https://s/x/문법.PDF?alt=media", "kind": "pdf"})
        r = qp.lookup({"answer_file": "https://s/a.jpg,https://s/b.jpg"}, [1])
        self.assertEqual(r["file"]["kind"], "image")
        r = qp.lookup({"answer_file": "/uploads/homeworks/x_문법.png"}, [1])
        self.assertEqual(r["file"], {"url": "/uploads/homeworks/x_문법.png", "kind": "image"})
        self.assertIsNone(qp.file_view("javascript:alert(1).pdf"))
        r = qp.lookup({"answer_file": "https://s/a.hwp"}, [1])
        self.assertIsNone(r["file"])
        self.assertIn("문제 글이 없습니다", r["detail"])


if __name__ == "__main__":
    unittest.main()


# ── 주소(/api/qna/{id}/problem): 원장님 · 학생이 받는 것 ──
import ast  # noqa: E402
import re  # noqa: E402

_SRC = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()
_WANT = {"qna_problem_view", "_qna_my_answers", "_qna_can_see"}


class _Doc:
    def __init__(self, data): self._d = data
    @property
    def exists(self): return self._d is not None
    def to_dict(self): return dict(self._d or {})
    def get(self): return self


class _Coll:
    def __init__(self, rows): self.rows, self.filters = rows, []
    def document(self, k): return _Doc(self.rows.get(k) if isinstance(self.rows, dict) else None)
    def where(self, f, op, v):
        c = _Coll([r for r in self.rows if r.get(f) == v]); return c
    def stream(self): return [_Doc(r) for r in self.rows]


class _DB:
    def __init__(self, colls): self.colls = colls
    def collection(self, name): return _Coll(self.colls.get(name, {}))


def _endpoint(db, admins=("tok",)):
    ns = {"re": re, "Optional": __import__("typing").Optional, "db": db, "qna_problem": qp,
          "QNA_COLL": "qna", "sanitize_doc_id": lambda s: s,
          "_resolve_admin_token": lambda t: "원장님" if t in admins else None,
          "homework_doc": lambda t: (db.collection("homeworks").document(t).to_dict()),
          "Header": lambda *a, **k: None, "app": type("A", (), {"get": staticmethod(lambda *a, **k: (lambda f: f))})}
    code = ""
    for n in ast.parse(_SRC).body:
        if isinstance(n, ast.FunctionDef) and n.name in _WANT:
            code += ast.get_source_segment(_SRC, n) + "\n"
    exec(code, ns)
    return ns["qna_problem_view"]


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.db = _DB({
            "qna": {"p1": {"author": "김하나", "private": True, "task_title": "문법 1단원", "qnums": ["2"]},
                    "p2": {"author": "김하나", "text": "그냥 질문"}},
            "homeworks": {"문법 1단원": {"answers": ["2", "2", "1"], "bank_id": "b1"}},
            "questions": {"b1": {"content": BANK}},
            "reports": [{"student_name": "김하나", "task_name": "문법 1단원", "type": "과제 제출",
                         "mine": ["2", "1", "1"], "submitted_at": "2026-12-01 10:00:00"}],
        })
        self.view = _endpoint(self.db)

    def test_admin_gets_problem_passage_answer_and_student_answer(self):
        r = self.view("p1", "", "tok")
        it = r["items"][0]
        self.assertTrue(r["success"] and r["found"])
        self.assertIn("'국물'의 발음", it["problem"])
        self.assertIn("비음화는 받침", it["passage"])
        self.assertEqual((it["answer"], it["mine"]), ("②", "①"))

    def test_author_gets_problem_only_and_others_are_refused(self):
        it = self.view("p1", "김하나", None)["items"][0]
        self.assertNotIn("answer", it)
        self.assertFalse(self.view("p1", "이두리", None)["success"])        # '선생님께만' 질문
        self.assertFalse(self.view("p1", "", "가짜")["success"])

    def test_question_without_task(self):
        r = self.view("p2", "", "tok")
        self.assertEqual((r["success"], r["found"]), (True, False))
        self.assertFalse(self.view("없음", "", "tok")["success"])
