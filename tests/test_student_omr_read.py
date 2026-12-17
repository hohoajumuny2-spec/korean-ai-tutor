"""학생이 자기 종이 OMR 을 찍어 올리면 읽은 답만 돌려준다 (/api/homework/omr_read, 2026-12-17).
저장 · 채점은 하지 않고(정답이 새지 않게), 다른 학생 · 다른 과제 답안지는 거절한다."""
import ast
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tests.test_omr_sheet import O, _sheet, _fill, _photo, STRAIGHT  # noqa: E402

_SRC = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()


def _fn(name):
    for n in ast.parse(_SRC).body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            return ast.get_source_segment(_SRC, n)
    raise KeyError(name)


class _Doc:
    def __init__(self, d): self._d = d
    @property
    def exists(self): return self._d is not None
    def to_dict(self): return dict(self._d or {})
    def get(self): return self


class _DB:
    def __init__(self, sheets): self.sheets = sheets
    def collection(self, name):
        rows = self.sheets if name == "omr_sheets" else {}
        return type("C", (), {"document": lambda _s, k: _Doc(rows.get(k))})()


class _Upload:
    def __init__(self, data): self.filename, self._b = "a.jpg", data
    async def read(self, n=-1): return self._b


KEY = ["2", "4", "1", "3/5", "5", "3", "2", "1"]


@unittest.skipIf(O is None, "opencv · PyMuPDF 가 없습니다")
class StudentOmrReadTests(unittest.TestCase):
    def _run(self, img, hw=None, sheets=None, name="김학생", title="12월 클리닉"):
        import cv2
        hw = {"answers": list(KEY)} if hw is None else hw
        ns = {"asyncio": asyncio, "Form": lambda *a, **k: None, "File": lambda *a, **k: None,
              "UploadFile": object, "db": _DB(sheets or {}), "omr_sheet": O,
              "omr_task_meta": lambda kind, t: hw if t == "12월 클리닉" else {},
              "homework_visible_to_student": lambda h, n: n != "남학생",
              # 정답표 해석 · 문항 종류는 다른 시험(test_answer_list 등)에서 본다 — 여기서는 단순하게
              "parse_answer_list": lambda raw: list(raw) if isinstance(raw, list) else [],
              "slot_kind": lambda k: "multi2" if "/" in k else "choice",
              "app": type("A", (), {"post": staticmethod(lambda *a, **k: (lambda f: f))})}
        exec(_fn("student_omr_read"), ns)
        ok, enc = cv2.imencode(".jpg", img)
        return asyncio.run(ns["student_omr_read"](name, title, _Upload(enc.tobytes())))

    def _filled(self, code=0):
        kinds = ["choice"] * len(KEY); kinds[3] = "multi2"
        img, s = _sheet(kinds, code)
        for q, k in enumerate(KEY):
            for p in k.split("/"):
                _fill(img, s, q, int(p))
        return _photo(img, STRAIGHT)

    def test_reads_answers_without_score(self):
        r = self._run(self._filled())
        self.assertTrue(r["success"], r)
        self.assertEqual(r["answers"], ["2", "4", "1", "3+5", "5", "3", "2", "1"])
        self.assertNotIn("preview", r)
        self.assertNotIn("key", r)
        self.assertNotIn("correct", str(r))

    def test_other_students_sheet_refused(self):
        sheets = {"777": {"kind": "homework", "title": "12월 클리닉", "student_name": "다른학생"}}
        r = self._run(self._filled(777), sheets=sheets)
        self.assertFalse(r["success"]); self.assertIn("다른 학생", r["detail"])
        sheets["777"]["student_name"] = "김학생"
        self.assertTrue(self._run(self._filled(777), sheets=sheets)["success"])

    def test_other_task_sheet_refused(self):
        sheets = {"778": {"kind": "homework", "title": "다른 과제", "student_name": "김학생"}}
        r = self._run(self._filled(778), sheets=sheets)
        self.assertFalse(r["success"]); self.assertIn("다른 시험", r["detail"])

    def test_not_visible_or_no_key(self):
        self.assertFalse(self._run(self._filled(), name="남학생")["success"])
        self.assertFalse(self._run(self._filled(), title="없는 과제")["success"])
        self.assertFalse(self._run(self._filled(), hw={"answers": ""})["success"])
        self.assertFalse(self._run(self._filled(), hw={"answers": ["2"], "hidden": True})["success"])

    def test_not_a_sheet(self):
        import numpy as np
        r = self._run(np.full((900, 700), 200, np.uint8))
        self.assertFalse(r["success"])


if __name__ == "__main__":
    unittest.main()
