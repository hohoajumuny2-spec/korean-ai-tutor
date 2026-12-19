"""채점 직후 피드백 — 상위 약 ○% · 맞혔어야 할 문제 (2026-12-19 원장님 요청)."""
import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import grade_feedback as gf  # noqa: E402

_SRC = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()


def rep(name, percent, wrongs, **kw):
    return {"student_name": name, "type": "과제 제출", "percent": percent, "wrongs": wrongs, **kw}


class PeerRowsTest(unittest.TestCase):
    def test_skips_me_preview_other_types_and_uses_first_attempt(self):
        rows = gf.peer_rows([
            rep("나", 100, []),
            rep("체험", 100, []),
            rep("가", 100, [], first_percent=60, first_wrongs=[1, 2]),   # 고쳐 낸 사람은 처음 점수로
            rep("나", 50, [3]),
            {"student_name": "다", "type": "시험", "percent": 90, "wrongs": []},
            rep("라", "", []),                                           # 점수 없는 기록은 뺀다
            rep("마", 80, ["4", "x"]),
        ], "나", lambda n: n == "체험")
        self.assertEqual([(r["percent"], sorted(r["wrongs"])) for r in rows], [(60.0, [1, 2]), (80.0, [4])])


class TopPercentTest(unittest.TestCase):
    def test_hidden_when_few_peers(self):
        self.assertIsNone(gf.top_percent(90, [10, 20, 30, 40]))

    def test_best_is_top_band_and_worst_is_100(self):
        peers = [10, 20, 30, 40, 50, 60, 70, 80, 90]
        self.assertEqual(gf.top_percent(100, peers), 10)      # 1/10 → 10%
        self.assertEqual(gf.top_percent(0, peers), 100)
        self.assertEqual(gf.top_percent(55, peers), 50)       # 위에 4명 → 5/10

    def test_ties_count_as_not_better(self):
        self.assertEqual(gf.top_percent(80, [80] * 9), 10)

    def test_rounds_up_to_five(self):
        self.assertEqual(gf.top_percent(100, [1] * 19 + [2] * 20), 5)   # 1/40=2.5% → 5%


class BuildTest(unittest.TestCase):
    def peers(self):
        # 10명. 1번은 다 맞힘, 2번은 8명 맞힘, 3번은 2명만 맞힘
        out = []
        for i in range(10):
            w = set()
            if i >= 8:
                w.add(2)
            if i >= 2:
                w.add(3)
            out.append({"percent": round((5 - len(w)) / 5 * 100), "wrongs": w})
        return out

    def test_should_lists_wrongs_others_got_right(self):
        fb = gf.build([1, 2, 3, 4, 5], [1, 2, 3], self.peers())
        self.assertEqual(fb["peers"], 10)
        self.assertEqual(fb["rates"], {"1": 100, "2": 80, "3": 20})
        self.assertEqual([s["n"] for s in fb["should"]], [1, 2])     # 3번(20%)은 어려운 문제라 뺀다
        self.assertEqual(fb["if_percent"], 80)
        self.assertIsNotNone(fb["top"])
        self.assertLess(fb["if_top"], fb["top"])

    def test_hidden_with_few_peers(self):
        fb = gf.build([1, 2, 3], [1], self.peers()[:3])
        self.assertIsNone(fb["top"])
        self.assertEqual(fb["should"], [])
        self.assertEqual(fb["peers"], 3)

    def test_all_correct(self):
        fb = gf.build([1, 2, 3, 4, 5], [], self.peers())
        self.assertEqual(fb["top"], 10)
        self.assertEqual(fb["should"], [])
        self.assertIsNone(fb["if_top"])

    def test_skipped_slots_ignored(self):
        fb = gf.build([1, 2], [1, 7], self.peers())
        self.assertEqual(list(fb["rates"]), ["1"])

    def test_max_three(self):
        peers = [{"percent": 100, "wrongs": set()} for _ in range(6)]
        fb = gf.build(list(range(1, 11)), [1, 2, 3, 4, 5], peers)
        self.assertEqual([s["n"] for s in fb["should"]], [1, 2, 3])


class HintPromptTest(unittest.TestCase):
    def test_no_answer_rule_and_question(self):
        p = gf.hint_prompt("3번\n밑줄 친 부분의 의미는?", "다정하게")
        self.assertIn("정답", p)
        self.assertIn("절대 말하지", p)
        self.assertIn("밑줄 친 부분", p)
        self.assertIn("다정하게", p)


class _Q:
    def __init__(self, rows): self.rows = rows
    def where(self, *a): return self
    def stream(self): return [type("D", (), {"to_dict": (lambda s, r=r: r)})() for r in self.rows]


def _hook(rows, boom=False):
    class DB:
        def collection(self, name):
            if boom:
                raise RuntimeError("db down")
            return _Q(rows)
    ns = {"db": DB(), "is_preview": lambda n: n == "체험", "is_skip_slot": lambda a: a == "-",
          "Optional": __import__("typing").Optional}
    for n in ast.parse(_SRC).body:
        if isinstance(n, ast.FunctionDef) and n.name == "_grade_feedback":
            exec(ast.get_source_segment(_SRC, n), ns)
    return ns["_grade_feedback"]


class HookTest(unittest.TestCase):
    rows = [rep(f"학생{i}", 100 if i < 5 else 60, [] if i < 5 else [1, 2]) for i in range(8)]

    def test_first_submit(self):
        fb = _hook(self.rows)("나", "과제", ["1", "2", "-", "3"], [1], None)
        self.assertEqual(fb["peers"], 8)
        self.assertEqual(fb["rates"], {"1": 62})
        self.assertEqual(fb["should"], [{"n": 1, "rate": 62}])
        self.assertFalse(fb["first"])

    def test_resubmit_uses_first_wrongs(self):
        fb = _hook(self.rows)("나", "과제", ["1", "2", "3"], [], {"first_wrongs": [2], "wrongs": [2]})
        self.assertEqual(list(fb["rates"]), ["2"])
        self.assertTrue(fb["first"])

    def test_failure_returns_empty(self):
        self.assertEqual(_hook([], boom=True)("나", "과제", ["1"], [1], None), {})


class WiringTest(unittest.TestCase):
    def test_submit_returns_feedback_and_hint_route(self):
        self.assertIn('"feedback": feedback', _SRC)
        self.assertIn('@app.post("/api/homework/hint")', _SRC)
        lesson = open(os.path.join(os.path.dirname(__file__), "..", "lesson_api.py"), encoding="utf-8").read()
        self.assertIn('"feedback": res.get("feedback")', lesson)


if __name__ == "__main__":
    unittest.main()


class LessonExplTest(unittest.TestCase):
    """🧑‍🏫 수업 AI 보조 쌤이 쓰는 '원장님이 넣어 둔 해설' (main._lesson_hw_expl)."""

    def load(self, hw, locked=False):
        import json
        def _num(v):
            try:
                return int(str(v).strip())
            except ValueError:
                return None
        ns = {"homework_doc": lambda t: hw, "homework_expl_locked": lambda h: locked, "db": None,
              "sanitize_doc_id": lambda s: s, "json": json, "_num": _num, "EXPLANATION_MAX_CHARS": 3000}
        for n in ast.parse(_SRC).body:
            if isinstance(n, ast.FunctionDef) and n.name in ("_lesson_hw_expl", "parse_explanation_map"):
                exec(ast.get_source_segment(_SRC, n), ns)
        return ns["_lesson_hw_expl"]

    def test_reads_explanations_without_answers(self):
        f = self.load({"answers": ["2", "4"], "explanations": '{"2": "2문단을 봐."}'})
        self.assertEqual(f("과제", [2, 1]), [{"n": 1, "problem": "", "explanation": ""},
                                            {"n": 2, "problem": "", "explanation": "2문단을 봐."}])

    def test_locked_or_missing(self):
        self.assertEqual(self.load({"explanations": {"1": "x"}}, locked=True)("과제", [1]), [])
        self.assertEqual(self.load({})("과제", [1]), [])
