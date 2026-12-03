"""해설지 읽기: AI 가 한 조각에 답을 안 주면 끝없이 기다리던 것 (2026-12-03)."""
import ast
import asyncio
import os
import time
import unittest

_SRC = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()
_ns = {"asyncio": asyncio}
for _n in ast.parse(_SRC).body:
    if isinstance(_n, ast.AsyncFunctionDef) and _n.name == "gather_within":
        exec(ast.get_source_segment(_SRC, _n), _ns)
gather_within = _ns["gather_within"]


class GatherWithinTests(unittest.TestCase):
    def test_returns_finished_parts_and_marks_stuck_ones(self):
        async def ok(v, s):
            await asyncio.sleep(s)
            return v

        async def bad():
            raise ValueError("읽기 실패")

        async def run():
            t0 = time.time()
            got = await gather_within([ok({"1": "a"}, 0.01), ok({"2": "b"}, 5), bad()], 0.3)
            return got, time.time() - t0

        got, took = asyncio.run(run())
        self.assertLess(took, 1.0)                       # 멈춘 조각을 기다리지 않는다
        self.assertEqual(got[0], {"1": "a"})              # 순서 그대로
        self.assertIsInstance(got[1], asyncio.TimeoutError)
        self.assertIsInstance(got[2], ValueError)

    def test_empty(self):
        self.assertEqual(asyncio.run(gather_within([], 1)), [])


if __name__ == "__main__":
    unittest.main()


class AllowedFilesTests(unittest.TestCase):
    def test_new_hangul_and_iphone_photos_are_allowed(self):
        ns = {}
        for n in ast.parse(_SRC).body:
            if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "ALLOWED_EXTENSIONS" for t in n.targets):
                exec(ast.get_source_segment(_SRC, n), ns)
        for ext in (".hwpx", ".heic", ".webp", ".hwp", ".pdf", ".jpg"):
            self.assertIn(ext, ns["ALLOWED_EXTENSIONS"])
        self.assertNotIn(".exe", ns["ALLOWED_EXTENSIONS"])
