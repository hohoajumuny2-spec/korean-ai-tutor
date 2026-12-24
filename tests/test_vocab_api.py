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
        words = [c_ for c_ in t["cards"] if not c_.get("concept")]
        self.assertEqual(len(words), vd.DAILY_NEW)
        self.assertTrue(all(c_["id"].startswith("m2-") for c_ in words))
        # 개념어는 단어와 따로 하루 DAILY_CONCEPT개, 쉬운 것부터
        self.assertEqual([c_["id"] for c_ in t["cards"] if c_.get("concept")], ["k-001"])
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

    def test_star_word_into_my_book_and_take_it_out(self):
        c, db, _ = build()
        t = c.get("/api/kvocab/today", params={"student_name": "박서연"}).json()
        self.assertEqual(t["stars"], [])
        wid = t["cards"][0]["id"]
        r = c.post("/api/kvocab/star", json={"student_name": "박서연", "id": wid, "on": True}).json()
        self.assertEqual((r["on"], r["stars"], r["summary"]["stars"], r["summary"]["book"]), (True, [wid], 1, 1))
        self.assertEqual(db.collection(va.PROGRESS).rows["박서연"]["stars"], {wid: "2026-12-15"})
        m = c.get("/api/kvocab/misses", params={"student_name": "박서연"}).json()
        self.assertEqual(m["words"], [])
        self.assertEqual([(w["id"], w["star"]) for w in m["starred"]], [(wid, True)])
        self.assertEqual([q["id"] for q in m["star_questions"]], [wid])
        self.assertNotIn("answer", m["star_questions"][0])
        self.assertEqual(c.get("/api/kvocab/today", params={"student_name": "박서연"}).json()["stars"], [wid])
        r = c.post("/api/kvocab/star", json={"student_name": "박서연", "id": wid, "on": False}).json()
        self.assertEqual((r["on"], r["stars"]), (False, []))
        self.assertEqual(c.post("/api/kvocab/star", json={"student_name": "박서연", "id": "없는단어"}).status_code, 404)

    def test_unsure_correct_answer_goes_to_my_book_not_up_a_box(self):
        c, db, log = build()
        t = c.get("/api/kvocab/today", params={"student_name": "박서연"}).json()
        idx = vd.index_bank(va.bank())
        last = None
        for n, q in enumerate(t["questions"]):
            last = c.post("/api/kvocab/answer", json={
                "student_name": "박서연", "id": q["id"], "type": q["type"],
                "choice": vd.expected(idx[q["id"]], q["type"]), "unsure": n == 0}).json()
            if n == 0:
                self.assertTrue(last["correct"])
                self.assertEqual(last["stars"], [q["id"]])
        first = t["questions"][0]["id"]
        w = db.collection(va.PROGRESS).rows["박서연"]["words"][first]
        self.assertEqual((w["box"], w["due"], w.get("right", 0)), (1, "2026-12-16", 0))
        self.assertTrue(last["just_done"] and last["perfect"], "잘 모르겠어요로 맞혀도 오늘 점수는 그대로")
        self.assertEqual(log["xp"], [("박서연", vd.XP_DAY + vd.XP_PERFECT)])
        m = c.get("/api/kvocab/misses", params={"student_name": "박서연"}).json()
        self.assertEqual(([w_["id"] for w_ in m["starred"]], m["words"]), ([first], []))
        # 내 단어장 연습에서 또 '잘 모르겠어요'로 맞히면 그대로 남는다
        q = m["star_questions"][0]
        r = c.post("/api/kvocab/answer", json={"student_name": "박서연", "id": q["id"], "type": q["type"], "mode": "practice",
                                              "choice": vd.expected(idx[q["id"]], q["type"]), "unsure": True}).json()
        self.assertEqual((r["correct"], r["cleared"], r["stars"]), (True, False, [first]))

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
        self.assertTrue(all(x["id"].startswith("m3-") for x in t["cards"] if not x.get("concept")))

    def test_sentence_analysis_after_concepts_learned(self):
        c, db, _ = build()
        kid = {w["word"]: w["id"] for w in va.bank()[vd.CONCEPT]}
        prog = vd.new_progress("h1")
        for name in ("주어", "음절의 끝소리 규칙", "된소리되기"):     # 이 개념들은 배웠고, 다음 복습은 먼 날
            prog["words"][kid[name]] = {"box": 3, "due": "2027-03-01"}
        db.collection(va.PROGRESS).rows["박서연"] = prog
        c.post("/api/admin/kvocab/config", json={"daily_new": 5, "daily_analysis": 2})
        t = c.get("/api/kvocab/today", params={"student_name": "박서연"}).json()
        an = [q for q in t["questions"] if q["type"] == "an"]
        self.assertEqual([q["id"] for q in an], ["s-001", "s-004"])   # '나는'의 문장 성분, '먹었다'의 음운 변동
        self.assertFalse(any(x.get("analysis") for x in t["cards"]))  # 문장 분석은 카드 없이 바로 문제
        self.assertTrue(an[1]["multi"])
        r = c.post("/api/kvocab/answer", json={"student_name": "박서연", "id": "s-004", "type": "an",
                                              "choice": "된소리되기|음절의 끝소리 규칙"}).json()
        self.assertTrue(r["correct"])
        self.assertEqual(set(r["answers"]), {"음절의 끝소리 규칙", "된소리되기"})
        self.assertTrue(r["card"]["analysis"])
        r = c.post("/api/kvocab/answer", json={"student_name": "박서연", "id": "s-001", "type": "an",
                                              "choice": "목적어"}).json()
        self.assertFalse(r["correct"])
        self.assertEqual(r["answers"], ["주어"])
        cfg = c.get("/api/admin/kvocab/config").json()
        self.assertEqual(cfg["daily_analysis"], 2)
        self.assertIn("s", [l_["level"] for l_ in cfg["levels"]])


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
        self.assertEqual((start["stars"], r["stars"]), ([], []))
        self.assertEqual(len(st["students"][0]["wrong"]), 2)
        c.delete(f"/api/admin/kvocab/hw/{hw['id']}")
        self.assertEqual(db.collection(va.HW_RES).rows, {})


    def test_unsure_in_test_keeps_score_and_fills_my_book(self):
        c, db, _ = build()
        hw = c.post("/api/admin/kvocab/hw", json={"level": "m1", "start": 1, "end": 5,
                                                  "target_classes": ["고1A"], "pass_score": 80}).json()
        start = c.get(f"/api/kvocab/hw/{hw['id']}", params={"student_name": "박서연"}).json()
        idx = vd.index_bank(va.bank())
        qs = start["questions"]
        answers = [{"id": q["id"], "type": q["type"], "choice": vd.expected(idx[q["id"]], q["type"]),
                    "unsure": n < 2} for n, q in enumerate(qs)]
        r = c.post("/api/kvocab/hw/submit", json={"student_name": "박서연", "hw_id": hw["id"], "answers": answers}).json()
        self.assertEqual((r["score"], r["passed"]), (100, True))
        marked = {qs[0]["id"], qs[1]["id"]}
        self.assertEqual(set(r["stars"]), marked)
        self.assertEqual({x["id"] for x in r["results"] if x["unsure"]}, marked)
        prog = db.collection(va.PROGRESS).rows["박서연"]
        self.assertEqual(set(prog["stars"]), marked)
        self.assertEqual({prog["words"][i]["due"] for i in marked}, {"2026-12-16"})
        self.assertEqual(set(db.collection(va.HW_RES).rows[f"{hw['id']}__박서연"]["unsure"]), marked)
        # 체험(원장님 미리 보기)은 아무것도 남기지 않는다
        c.post("/api/kvocab/hw/submit", json={"student_name": "원장님(체험)", "hw_id": hw["id"], "answers": answers})
        self.assertNotIn("원장님(체험)", db.collection(va.PROGRESS).rows)


class AutoTestTests(unittest.TestCase):
    """주간 자동 시험: 한 번 정해 두면 요일마다 시험이 나오고, 날마다 다음 단어로 넘어간다."""

    def test_weekly_plan_issues_tests_without_teacher(self):
        c, db, _ = build()
        p = c.post("/api/admin/kvocab/auto", json={"level": "h1", "start": 1, "per_day": 10,
                                                    "target_classes": ["고1A"], "start_date": "2026-12-14"}).json()
        self.assertEqual([w["kind"] for w in p["week"]], ["daily"] * 5 + ["review", ""])
        self.assertEqual(p["week"][1]["title"], "12/15(화) 어휘 시험 · 고1 11~20번")
        # 오늘(화)까지 나온 시험만 보인다: 월 · 화. 다른 반 학생은 안 보인다.
        mine = c.get("/api/kvocab/hw", params={"student_name": "박서연"}).json()["homeworks"]
        self.assertEqual([h["id"] for h in mine], [f"{p['id']}@2026-12-15", f"{p['id']}@2026-12-14"])
        self.assertTrue(mine[0]["today"])
        self.assertEqual(c.get("/api/kvocab/hw", params={"student_name": "김민준"}).json()["homeworks"], [])
        # 앞날 시험은 열 수 없다
        self.assertEqual(c.get(f"/api/kvocab/hw/{p['id']}@2026-12-16",
                               params={"student_name": "박서연"}).status_code, 404)
        tid = mine[0]["id"]
        start = c.get(f"/api/kvocab/hw/{tid}", params={"student_name": "박서연"}).json()
        self.assertEqual({q["id"] for q in start["questions"]}, {f"h1-{n:03d}" for n in range(11, 21)})
        idx = vd.index_bank(va.bank())
        ans = [{"id": q["id"], "type": q["type"], "choice": vd.expected(idx[q["id"]], q["type"])}
               for q in start["questions"]]
        r = c.post("/api/kvocab/hw/submit", json={"student_name": "박서연", "hw_id": tid, "answers": ans}).json()
        self.assertEqual(r["score"], 100)
        wk = c.get(f"/api/admin/kvocab/auto/{p['id']}/week").json()
        self.assertEqual(len(wk["tests"]), 2)
        self.assertEqual(wk["students"], [{"name": "박서연", "scores": [None, 100], "missing": 1}])
        # 멈추면 학생에게 안 보이고, 지우면 결과도 같이 지운다
        c.post(f"/api/admin/kvocab/auto/{p['id']}", json={"level": "h1", "target_classes": ["고1A"],
                                                          "start_date": "2026-12-14", "paused": True})
        self.assertEqual(c.get("/api/kvocab/hw", params={"student_name": "박서연"}).json()["homeworks"], [])
        c.delete(f"/api/admin/kvocab/auto/{p['id']}")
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
        self.assertEqual(len(t["cards"]), vd.DAILY_NEW_MAX + vd.DAILY_CONCEPT)
        r = c.post("/api/admin/kvocab/config", json={"daily_new": 5, "daily_concept": 0}).json()
        self.assertEqual((r["daily_new"], r["daily_concept"]), (5, 0))
        cfg = c.get("/api/admin/kvocab/config").json()
        self.assertEqual(cfg["daily_concept"], 0)
        self.assertIn("k", [l_["level"] for l_ in cfg["levels"]])
        r = c.post("/api/admin/kvocab/config", json={"daily_new": 5}).json()
        self.assertEqual(r["daily_concept"], 0)       # 개념어 수를 안 보내면 그대로 둔다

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
