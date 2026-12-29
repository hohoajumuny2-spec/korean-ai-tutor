"""학생 회원가입의 가입 코드 — 코드에 적힌 기본값은 없고, Render 환경 변수에 넣은 값만 통한다."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

GOOD = "가상코드-7391"


class _Doc:
    def __init__(self, store, key):
        self.store, self.key = store, key

    def get(self):
        d = mock.Mock()
        d.exists = self.key in self.store
        d.to_dict = lambda: dict(self.store.get(self.key, {}))
        return d

    def set(self, data, merge=False):
        self.store.setdefault(self.key, {}).update(data)


class _Db:
    def __init__(self):
        self.students = {}

    def collection(self, name):
        c = mock.Mock()
        c.document = lambda key: _Doc(self.students, key)
        return c


class SignupCodeTests(unittest.TestCase):
    def setUp(self):
        self.db = _Db()
        main._signup_fails.clear()
        self.patches = [mock.patch.object(main, "db", self.db), mock.patch.object(main, "send_telegram_message")]
        for p in self.patches:
            p.start()
        self.client = TestClient(main.app)

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def join(self, code, name="김가상"):
        return self.client.post("/api/student/register", json={"school": "가상고", "grade": "2학년", "name": name, "code": code}).json()

    def test_closed_when_no_code_is_set(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STUDENT_SIGNUP_CODE", None)
            for code in ("logyedu2024", "", "아무거나"):
                out = self.join(code)
                self.assertFalse(out["success"])
                self.assertEqual(out["detail"], main.SIGNUP_CLOSED_DETAIL)
        self.assertEqual(self.db.students, {})

    def test_old_public_code_and_short_codes_never_open_signup(self):
        for env in ("logyedu2024", "  logyedu2024 ", "12345", " "):
            with mock.patch.dict(os.environ, {"STUDENT_SIGNUP_CODE": env}):
                self.assertEqual(main.student_signup_code(), "")
                self.assertEqual(self.join(env.strip())["detail"], main.SIGNUP_CLOSED_DETAIL)
        self.assertEqual(self.db.students, {})

    def test_only_the_env_code_registers(self):
        with mock.patch.dict(os.environ, {"STUDENT_SIGNUP_CODE": GOOD}):
            bad = self.join("logyedu2024")
            self.assertFalse(bad["success"])
            self.assertIn("올바르지 않습니다", bad["detail"])
            self.assertEqual(self.db.students, {})
            ok = self.join(" " + GOOD + " ")                       # 앞뒤 빈칸은 봐준다
            self.assertEqual(ok, {"success": True, "already_existed": False})
            self.assertEqual(list(self.db.students.values()), [{"school": "가상고", "grade": "2학년"}])
            self.assertEqual(self.join(GOOD), {"success": True, "already_existed": True})

    def test_many_wrong_codes_lock_even_the_right_code_for_a_while(self):
        with mock.patch.dict(os.environ, {"STUDENT_SIGNUP_CODE": GOOD}):
            for i in range(main.SIGNUP_FAIL_LIMIT):
                self.assertIn("올바르지 않습니다", self.join(f"틀린코드{i}")["detail"])
            locked = self.join(GOOD, name="이가상")
            self.assertFalse(locked["success"])
            self.assertIn("여러 번 틀렸습니다", locked["detail"])
            self.assertEqual(self.db.students, {})
            # 시간이 지나면 풀린다
            with mock.patch.object(main.time, "time", return_value=main.time.time() + main.SIGNUP_FAIL_WINDOW + 1):
                self.assertTrue(self.join(GOOD, name="이가상")["success"])

    def test_no_default_code_left_in_source(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()
        self.assertNotIn('os.environ.get("STUDENT_SIGNUP_CODE", "logyedu', src)
        self.assertIn('os.environ.get("STUDENT_SIGNUP_CODE", "")', src)


if __name__ == "__main__":
    unittest.main()
