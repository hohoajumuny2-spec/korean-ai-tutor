"""스마트 국어 어휘 서버(vocab_api): 가짜 DB로 오늘의 어휘 · 답 · 경험치 · 체험 · 숙제 · 원장님 보기."""
import os
import sys
import unittest
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import vocab_api as va  # noqa: E402
import vocab_daily as vd  # noqa: E402
from tests.test_nudge_api import DB, Doc  # noqa: E402

Doc.delete = lambda self: self.coll.rows.pop(self.id, None)

NOW = [datetime(2026, 12, 15, 18, 0)]


def build():
    db = DB()
    db.collection("students").rows.update({
        "박서연": {"school": "하남고", "grade": "1", "class_name": "고1A"},
        "김민준": {"school": "미사중", "grade": "2", "class_name": "중2B"},
        "이퇴원": {"grade": "고2", "withdrawn": True},
    })
    log = {"xp": [], "act": []}
    va.H.clear()
    va._cache.update(at=0.0, bank=None)
    va._preview.clear()
    app = FastAPI()
    va.register(app, {
        "db": lambda: db, "sanitize_doc_id": lambda v: v.replace("/", "_"), "now_kst": lambda: NOW[0],
        "is_preview": lambda n: n == "원장님(체험)", "verify_admin": lambda: True,
        "add_xp": lambda n, a: log["xp"].append((n, a)),
        "activity_hooks": [lambda n: log["act"].append(n)],
        "targeting_info_from": lambda d: {"classes": {"korean": d.get("class_name", "")},
                                          "all_classes": [d.get("class_name")] if d.get("class_name") else []},
        "task_visible_to_student": lambda subj, tc, n, info=None: not tc or (
            (info or {"all_classes": [db.collection("students").rows.get(n, {}).get("class_name")]})["all_classes"][0] in tc),
    })
    return TestClient(app), db, log


def finish_today(c, name):
    t = c.get("/api/kvocab/today", params={"student_name": name}).json()
    idx = vd.index_bank(va.bank())
    last = None
    for q in t["questions"]:
        last = c.post("/api/kvocab/answer", json={"student_name": name, "id": q["id"], "type": q["type"],
                                                 "choice": vd.expected(idx[q["id"]], q["type"])}).json()
    return t, last


class TodayTests(unittest.TestCase):
    def test_default_level_from_grade_and_stable_plan(self):
        c, db, _ = build()
        t = c.get("/api/kvocab/today", params={"student_name": "김민준"}).json()
        self.assertEqual(t["summary"]["level_name"], "중2")
        self.assertEqual(len(t["cards"]), vd.DAILY_NEW)
        self.assertTrue(all(c_["id"].startswith("m2-") for c_ in t["cards"]))
        again = c.get("/api/kvocab/today", params={"student_name": "김민준"}).json()
        self.assertEqual([q["id"] for q in again["questions"]], [q["id"] for q in t["questions"]])
        self.assertIn("김민준", db.collection(va.PROGRESS).rows)

    def test_finish_gives_xp_once_and_marks_activity(self):
        c, db, log = build()
        _, last = finish_today(c, "박서연")
        self.assertTrue(last["just_done"])
        self.assertEqual(log["xp"], [("박서연", vd.XP_DAY + vd.XP_PERFECT)])
        self.assertEqual(log["act"], ["박서연"])
        self.assertEqual(last["summary"]["streak"], 1)
        finish_today(c, "박서연")
        self.assertEqual(len(log["xp"]), 1)

    def test_wrong_answer_goes_to_wrong_list(self):
        c, _, _ = build()
        t = c.get("/api/kvocab/today", params={"student_name": "박서연"}).json()
        q = t["questions"][0]
        r = c.post("/api/kvocab/answer", json={"student_name": "박서연", "id": q["id"], "type": q["type"],
                                              "choice": "아무거나"}).json()
        self.assertFalse(r["correct"])
        m = c.get("/api/kvocab/misses", params={"student_name": "박서연"}).json()
        self.assertEqual([w["id"] for w in m["words"]], [q["id"]])
        self.assertEqual(len(m["questions"]), 1)

    def test_preview_saves_nothing(self):
        c, db, log = build()
        finish_today(c, "원장님(체험)")
        self.assertEqual(db.collection(va.PROGRESS).rows, {})
        self.assertEqual(log["xp"], [])

    def test_change_level_before_starting(self):
        c, _, _ = build()
        c.get("/api/kvocab/today", params={"student_name": "박서연"})
        r = c.post("/api/kvocab/level", json={"student_name": "박서연", "level": "m3"}).json()
        self.assertEqual(r["summary"]["level_name"], "중3")
        t = c.get("/api/kvocab/today", params={"student_name": "박서연"}).json()
        self.assertTrue(all(x["id"].startswith("m3-") for x in t["cards"]))


class HomeworkTests(unittest.TestCase):
    def test_assign_take_and_status(self):
        c, db, _ = build()
        hw = c.post("/api/admin/kvocab/hw", json={"level": "m1", "start": 1, "end": 10,
                                                  "target_classes": ["고1A"], "pass_score": 80}).json()
        self.assertEqual(hw["title"], "중1 1~10번 어휘")
        self.assertEqual(c.get("/api/kvocab/hw", params={"student_name": "김민준"}).json()["homeworks"], [])
        mine = c.get("/api/kvocab/hw", params={"student_name": "박서연"}).json()["homeworks"]
        self.assertEqual([h["count"] for h in mine], [10])
        start = c.get(f"/api/kvocab/hw/{hw['id']}", params={"student_name": "박서연"}).json()
        idx = vd.index_bank(va.bank())
        answers = [{"id": q["id"], "type": q["type"], "choice": vd.expected(idx[q["id"]], q["type"])}
                   for q in start["questions"][:8]]
        r = c.post("/api/kvocab/hw/submit", json={"student_name": "박서연", "hw_id": hw["id"], "answers": answers}).json()
        self.assertEqual((r["score"], r["passed"]), (80, True))
        st = c.get(f"/api/admin/kvocab/hw/{hw['id']}/status").json()
        self.assertEqual([(s["name"], s["best"]) for s in st["students"]], [("박서연", 80)])
        self.assertEqual(len(st["students"][0]["wrong"]), 2)
        c.delete(f"/api/admin/kvocab/hw/{hw['id']}")
        self.assertEqual(db.collection(va.HW_RES).rows, {})


class AdminTests(unittest.TestCase):
    def test_overview_and_config(self):
        c, _, _ = build()
        finish_today(c, "박서연")
        ov = c.get("/api/admin/kvocab/overview").json()
        names = {r["name"]: r for r in ov["students"]}
        self.assertNotIn("이퇴원", names)
        self.assertTrue(names["박서연"]["today_done"])
        self.assertFalse(names["김민준"]["started"])
        self.assertEqual(ov["done_today"], 1)
        r = c.post("/api/admin/kvocab/config", json={"daily_new": 50}).json()
        self.assertEqual(r["daily_new"], vd.DAILY_NEW_MAX)
        t = c.get("/api/kvocab/today", params={"student_name": "김민준"}).json()
        self.assertEqual(len(t["cards"]), vd.DAILY_NEW_MAX)

    def test_upload_custom_words(self):
        c, db, _ = build()
        va.H["read_sheet"] = lambda raw, fname, sheet, n: [
            ["레벨", "단어", "한자", "종류", "뜻", "예문"],
            ["중1", "새로운말", "", "고유어", "새로 넣은 말.", "오늘 {새로운말}을 배웠다."]]
        r = c.post("/api/admin/kvocab/upload", files={"file": ("a.xlsx", b"x")}).json()
        self.assertEqual(r["added"], 1)
        words = c.get("/api/admin/kvocab/words", params={"level": "m1"}).json()["words"]
        self.assertEqual(words[-1]["word"], "새로운말")
        self.assertTrue(words[-1]["custom"])
        r = c.post("/api/admin/kvocab/upload", files={"file": ("a.xlsx", b"x")}).json()
        self.assertEqual(r["added"], 0)
        c.delete(f"/api/admin/kvocab/custom/{words[-1]['id']}")
        self.assertEqual(db.collection(va.CUSTOM).rows, {})


if __name__ == "__main__":
    unittest.main()
