"""신규 학생 첫 상담(홈페이지 관리자) — 성적 숫자만 받아 분석을 돌려주는 주소."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

NAESIN5 = [{"term": "1-1", "subject": "국어", "grade": 2}, {"term": "1-1", "subject": "수학", "grade": 3},
           {"term": "1-2", "subject": "국어", "grade": 3}, {"term": "1-2", "subject": "영어", "grade": 2}]
MOCK = [{"date": "2026-6", "subject": "국어", "grade": 4, "percentile": 62},
        {"date": "2026-9", "subject": "국어", "grade": 3, "percentile": 78},
        {"date": "2026-9", "subject": "수학", "grade": 3, "percentile": 81},
        {"date": "2026-9", "subject": "영어", "grade": 2}]


class QuickCounselTests(unittest.TestCase):
    def test_five_scale_naesin_is_compared_on_nine_scale(self):
        out = main.quick_counsel(NAESIN5, MOCK, "5", main.DEFAULT_ADMISSION_TABLE)
        self.assertEqual(out["naesin"]["avg"], 2.5)
        self.assertEqual(out["naesin"]["scale"], "5")
        self.assertGreater(out["naesin_as9"], 3.5)              # 5등급제 2.5 → 9등급제로는 4등급대
        self.assertEqual(out["mock"]["avg"], 3.0)               # 최근 회차(9월)의 상대평가 과목만
        self.assertEqual(out["mock"]["latest"], "2026-9")
        self.assertIn("정시", out["track"]["verdict"])           # 환산 없이 2.5 vs 3.0 이면 '수시'로 잘못 나온다
        self.assertIn("환산", out["track"]["reason"])
        self.assertEqual(out["tiers"]["converted"]["to"], "9")
        self.assertTrue(out["tiers"]["jeongsi"]["tier"])
        self.assertTrue(out["table_note"])

    def test_empty_input_holds_judgement(self):
        out = main.quick_counsel([], [], "9", main.DEFAULT_ADMISSION_TABLE)
        self.assertEqual(out["track"]["verdict"], "판단 보류")
        self.assertIsNone(out["tiers"]["susi"])

    def test_endpoint_needs_the_shared_secret_and_ignores_extra_fields(self):
        c = TestClient(main.app)
        body = {"naesin_scale": "9", "naesin": [{"term": "2-1", "subject": "국어", "grade": 2, "name": "누구", "x": {"a": 1}}],
                "mock": []}
        with mock.patch.dict(os.environ, {"NOTIFY_SECRET": "s3"}):
            self.assertEqual(c.post("/api/counsel/quick", json=body).status_code, 403)
            self.assertEqual(c.post("/api/counsel/quick", json=body, headers={"X-Notify-Secret": "x"}).status_code, 403)
            r = c.post("/api/counsel/quick", json=body, headers={"X-Notify-Secret": "s3"})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["naesin"]["avg"], 2.0)
        self.assertNotIn("누구", r.text)
        with mock.patch.dict(os.environ, {"NOTIFY_SECRET": ""}):
            self.assertEqual(c.post("/api/counsel/quick", json=body, headers={"X-Notify-Secret": ""}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
