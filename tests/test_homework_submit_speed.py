"""과제 파일(사진) 제출: 여러 장을 한꺼번에 저장소에 올린다 (2026-12-02 원장님: 답을 올리면 너무 오래 걸린다)."""
import ast
import asyncio
import os
import time
import typing
import unittest
from datetime import datetime

_SRC = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()


class _Doc:
    def __init__(self, data, store=None):
        self._d, self.reference = data, self
        self.updates = store
    @property
    def exists(self): return self._d is not None
    def to_dict(self): return dict(self._d or {})
    def get(self): return self
    def update(self, d): self.updates.append(d)


class _Q:
    def __init__(self, rows): self.rows = rows
    def where(self, *a): return self
    def limit(self, n): return self
    def stream(self): return self.rows


class _DB:
    def __init__(self): self.saved = []
    def collection(self, name):
        if name == "reports":
            return _Q([])
        return type("C", (), {"document": lambda _s, k: _Doc({} if name == "homeworks" else None)})()


class _Upload:
    def __init__(self, name, data): self.filename, self._b, self.content_type = name, data, "image/jpeg"
    async def read(self): return self._b


def _handler(saved, saved_reports):
    def save_bytes(data, fname, folder, ctype):
        time.sleep(0.3)                          # 저장소에 한 장 올리는 데 걸리는 시간
        saved.append(fname)
        return "/uploads/homeworks/" + fname
    ns = {"asyncio": asyncio, "datetime": datetime, "List": typing.List, "Form": lambda *a, **k: None,
          "File": lambda *a, **k: None, "UploadFile": object, "db": _DB(), "sanitize_doc_id": lambda s: s,
          "save_bytes": save_bytes, "is_preview": lambda n: False, "homework_late_fields": lambda hw, old: {},
          "send_telegram_message": lambda t: None, "deadline_label": str,
          "save_report": lambda p: saved_reports.append(p), "level_up_info": lambda a, b: None,
          "add_xp": lambda n, a: None, "XP_REWARD_HOMEWORK": 10, "homework_expl_locked": lambda d: False,
          "app": type("A", (), {"post": staticmethod(lambda *a, **k: (lambda f: f))})}
    for n in ast.parse(_SRC).body:
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "submit_homework":
            exec(ast.get_source_segment(_SRC, n), ns)
    return ns["submit_homework"]


class SubmitSpeedTests(unittest.TestCase):
    def test_three_photos_upload_together_and_keep_order(self):
        saved, reports = [], []
        fn = _handler(saved, reports)
        files = [_Upload(f"p{i}.jpg", b"x") for i in range(1, 4)]
        t0 = time.time()
        res = asyncio.run(fn(school="미사고", grade="고1", student_name="김하나", title="문법 1단원", files=files))
        took = time.time() - t0
        self.assertTrue(res["success"])
        self.assertLess(took, 0.75, f"한 장씩 올리면 0.9초 넘게 걸린다 ({took:.2f}s)")
        self.assertEqual(reports[0]["file_url"], "/uploads/homeworks/p1.jpg,/uploads/homeworks/p2.jpg,/uploads/homeworks/p3.jpg")

    def test_no_file(self):
        fn = _handler([], [])
        res = asyncio.run(fn(school="", grade="", student_name="김하나", title="t", files=[_Upload("", b"")]))
        self.assertFalse(res["success"])


if __name__ == "__main__":
    unittest.main()
