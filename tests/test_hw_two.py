"""과제(학생 앱) 1차 · 2차 답 함께 입력: 가르기 · 기록 · 채점 주소 · 다시 고쳐 내기."""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import hw_two  # noqa: E402
import main  # noqa: E402

KEY = ["2", "2", "1", "3", "5"]
A1 = ["2", "4", "2", "3", ""]       # 1차: 2 · 3 · 5번 틀림
A2 = ["2", "2", "4", "1", "5"]      # 2차: 3 · 4번 틀림


class PureTests(unittest.TestCase):
    def test_three_kinds(self):
        self.assertEqual(hw_two.kinds([2, 3, 5], [3, 4]), {"time": [2, 5], "read": [3], "shaky": [4]})
        self.assertEqual(hw_two.kinds([], []), {"time": [], "read": [], "shaky": []})

    def test_record_keeps_first_try_as_first_and_second_as_now(self):
        g1 = {"correct": 2, "total": 5, "percent": 40, "wrongs": [2, 3, 5], "unsure": [], "mine": A1}
        g2 = {"correct": 3, "total": 5, "percent": 60, "wrongs": [3, 4], "unsure": [], "mine": A2}
        r = hw_two.record(g1, g2)
        self.assertEqual((r["first_score"], r["first_percent"], r["first_wrongs"], r["first_mine"]), ("2/5", 40, [2, 3, 5], A1))
        self.assertEqual((r["score"], r["percent"], r["wrongs"], r["mine"]), ("3/5", 60, [3, 4], A2))
        self.assertEqual(r["two_pass"]["kinds"]["time"], [2, 5])
        v = hw_two.view(r)
        self.assertEqual((v["first"]["score"], v["second"]["score"]), ("2/5", "3/5"))
        self.assertNotIn("mine", str(v))
        self.assertEqual(hw_two.line(r), "1차 2/5 → 2차 3/5 · 시간이 모자랐던 문제 2 · 시간을 줘도 틀린 문제 1 · 고쳐서 틀린 문제 1")

    def test_view_is_empty_for_ordinary_records(self):
        self.assertEqual(hw_two.view({"score": "3/5", "first_score": "2/5"}), {})
        self.assertEqual(hw_two.view({}), {})
        self.assertEqual(hw_two.line({"score": "3/5"}), "")

    def test_has_any(self):
        self.assertFalse(hw_two.has_any([]))
        self.assertFalse(hw_two.has_any(["", " "]))
        self.assertTrue(hw_two.has_any(["", "3"]))


class _Doc:
    def __init__(self, store, key):
        self.store, self.key = store, key
    @property
    def exists(self): return self.key in self.store
    def to_dict(self): return dict(self.store.get(self.key) or {})
    def get(self): return self
    def update(self, d): self.store[self.key] = {**self.store.get(self.key, {}), **{k: v for k, v in d.items() if v is not main.firestore.DELETE_FIELD}}


class _DB:
    def __init__(self, hw):
        self.c = {"homeworks": {main.sanitize_doc_id("문학 1주"): hw}, "reports": {}}
    def collection(self, name):
        store = self.c.setdefault(name, {})
        return type("C", (), {"document": lambda _s, k: _Doc(store, k)})()


def _submit(db, name="김로지", **body):
    def find(n, title, kind):
        for i, r in db.c["reports"].items():
            if r.get("student_name") == n and r.get("task_name") == title:
                return i, dict(r)
        return None, {}

    def save(payload):
        if not main.is_preview(payload.get("student_name")):
            db.c["reports"]["r1"] = dict(payload)

    tg = []
    with mock.patch.object(main, "db", db), mock.patch.object(main, "find_report", find), \
         mock.patch.object(main, "save_report", save), mock.patch.object(main, "send_telegram_message", tg.append), \
         mock.patch.object(main, "_grade_feedback", lambda n, t, key, wrongs, prev: {"seen_wrongs": list(wrongs)}):
        out = asyncio.run(main.submit_homework_omr(main.HomeworkOmrReq(student_name=name, title="문학 1주", **body)))
    return out, tg


class SubmitTests(unittest.TestCase):
    def _db(self, two=True):
        return _DB({"title": "문학 1주", "answers": KEY, "two_pass": two, "kind": "clinic"})

    def test_first_submit_takes_both_and_sorts_into_three(self):
        db = self._db()
        out, tg = _submit(db, answers=A1, answers2=A2)
        self.assertTrue(out["success"])
        self.assertEqual((out["correct"], out["total"], out["score"], out["wrongs"]), (3, 5, 60, [3, 4]))   # 지금 점수 = 2차
        self.assertEqual(out["two_pass"]["first"], {"score": "2/5", "percent": 40, "wrongs": [2, 3, 5]})
        self.assertEqual(out["two_pass"]["kinds"], {"time": [2, 5], "read": [3], "shaky": [4]})
        self.assertEqual(out["twin_wrongs"], [2, 3, 5])                  # 쌍둥이 문제는 1차에 틀린 문항
        self.assertEqual(out["feedback"]["seen_wrongs"], [2, 3, 5])      # 다른 학생과는 1차로 견준다
        self.assertTrue(out["feedback"]["first"])
        self.assertFalse(out["edited"])
        rep = db.c["reports"]["r1"]
        self.assertEqual((rep["first_score"], rep["score"], rep["mine"], rep["first_mine"]), ("2/5", "3/5", A2, A1))
        self.assertIn("1차 2/5 → 2차 3/5", tg[0])
        self.assertNotIn("answers", out)                                 # 정답은 보내지 않는다

    def test_old_screen_without_second_answers_is_refused_and_nothing_saved(self):
        db = self._db()
        out, _ = _submit(db, answers=A1)
        self.assertFalse(out["success"])
        self.assertIn("2차", out["detail"])
        self.assertEqual(db.c["reports"], {})

    def test_fixing_answers_later_works_like_before_and_keeps_the_two_tries(self):
        db = self._db()
        _submit(db, answers=A1, answers2=A2)
        out, tg = _submit(db, answers=["2", "2", "1", "1", "5"])         # 3번을 고쳐 다시 냄(2차 답 없음)
        self.assertTrue(out["success"])
        self.assertTrue(out["edited"])
        self.assertEqual((out["correct"], out["wrongs"]), (4, [4]))
        self.assertEqual(out["two_pass"]["second"]["score"], "3/5")      # 2차로 낸 때의 모습은 그대로
        self.assertEqual(out["two_pass"]["kinds"]["read"], [3])
        rep = db.c["reports"]["r1"]
        self.assertEqual((rep["first_score"], rep["score"], rep["edit_count"]), ("2/5", "4/5", 1))
        self.assertEqual(rep["two_pass"]["score"], "3/5")
        self.assertEqual(out["q_edits"], {"3": 1})

    def test_ordinary_homework_is_unchanged(self):
        db = self._db(two=False)
        out, tg = _submit(db, answers=A1, answers2=A2)                   # 2차 답이 와도 쓰지 않는다
        self.assertEqual((out["correct"], out["wrongs"], out["two_pass"]), (2, [2, 3, 5], {}))
        rep = db.c["reports"]["r1"]
        self.assertNotIn("first_score", rep)
        self.assertNotIn("two_pass", rep)
        self.assertIn("(2/5)", tg[0])

    def test_blank_second_answer_counts_as_wrong(self):
        db = self._db()
        out, _ = _submit(db, answers=["2", "2", "1", "3", "5"], answers2=["2", "", "1", "3", "5"])
        self.assertEqual(out["two_pass"]["kinds"], {"time": [], "read": [], "shaky": [2]})

    def test_turned_on_after_a_student_already_submitted_stays_single(self):
        db = self._db(two=False)
        _submit(db, answers=A1)
        db.c["homeworks"][main.sanitize_doc_id("문학 1주")]["two_pass"] = True
        out, _ = _submit(db, answers=["2", "2", "2", "3", ""])
        self.assertTrue(out["success"])
        self.assertEqual(out["two_pass"], {})


class StripTests(unittest.TestCase):
    def test_student_list_keeps_the_switch_but_not_answers(self):
        out = main.strip_homework_answers({"title": "a", "answers": KEY, "two_pass": True})
        self.assertTrue(out["two_pass"])
        self.assertNotIn("answers", out)


if __name__ == "__main__":
    unittest.main()
