"""수업 진행 순서(lesson_flow) · 서버 주소(lesson_api): 시계 · 단계 넘기기 · 교실 여러 곳 · 학생 화면 · 할 일."""
import os
import sys
import unittest
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import admin_roles as ar  # noqa: E402
import lesson_api as la  # noqa: E402
import lesson_flow as lf  # noqa: E402
from tests.test_nudge_api import DB, Doc  # noqa: E402

Doc.delete = lambda self: self.coll.rows.pop(self.id, None)

STEPS = [{"kind": "스마트 어휘", "title": "어휘 퀴즈", "minutes": 5},
         {"kind": "문제 풀이", "title": "비문학 지문 1", "minutes": 10, "note": "3번까지", "tnote": "정답 ②④"},
         {"kind": "정리", "title": "정리", "minutes": 5}]


class FlowTests(unittest.TestCase):
    def sess(self, t=1000.0):
        return lf.new_session("s1", "고1 독해", "교실 1", ["김로지", "이하늘"], STEPS, "원장님", t, "2026-12-19")

    def test_clock_next_and_spent(self):
        s = self.sess()
        self.assertEqual(lf.step_elapsed(s, 1100), 100)
        self.assertEqual(lf.step_limit(s, 0), 300)
        lf.go(s, 1, 1130)
        self.assertEqual(s["spent"][0], 130)
        self.assertEqual(lf.step_elapsed(s, 1190), 60)
        v = lf.teacher_view(s, 1190)
        self.assertEqual((v["cur"], v["remaining"], v["total"]), (1, 540, 190))
        lf.go(s, 99, 1200)                       # 끝을 넘으면 마지막 단계
        self.assertEqual(s["cur"], 2)

    def test_pause_resume_and_add_minutes(self):
        s = self.sess()
        lf.pause(s, 1060)
        self.assertEqual(lf.step_elapsed(s, 1500), 60)        # 멈춘 동안은 안 흐른다
        lf.resume(s, 1500)
        self.assertEqual(lf.step_elapsed(s, 1510), 70)
        lf.add_minutes(s, 5)
        self.assertEqual(lf.step_limit(s, 0), 600)
        lf.add_minutes(s, -30)
        self.assertEqual(lf.step_limit(s, 0), 60)             # 1분 아래로는 안 줄어든다
        lf.pause(s, 1520)
        lf.go(s, 1, 1600)                                    # 멈춘 채 넘기면 새 단계도 멈춘 채 0초
        self.assertEqual(lf.step_elapsed(s, 1700), 0)
        self.assertEqual(s["spent"][0], 80)

    def test_done_only_current_step_and_records_time(self):
        s = self.sess()
        lf.go(s, 1, 1100)
        self.assertIsNone(lf.mark_done(s, "김로지", 0, 1200))    # 지난 단계는 못 누른다
        self.assertIsNone(lf.mark_done(s, "박모름", 1, 1200))    # 이 수업 학생이 아니면 안 된다
        self.assertEqual(lf.mark_done(s, "김로지", 1, 1560), 460)
        self.assertEqual(lf.mark_done(s, "김로지", 1, 1600), 460)  # 두 번 눌러도 처음 시간
        self.assertEqual(lf.mark_done(s, "김로지", 1, 1600, undo=True), 0)
        self.assertNotIn("1", s["done"]["김로지"])

    def test_student_view_hides_teacher_note_and_others(self):
        s = self.sess()
        lf.go(s, 1, 1100)
        lf.mark_done(s, "이하늘", 1, 1200)
        v = lf.student_view(s, "김로지", 1300)
        self.assertNotIn("tnote", str(v))
        self.assertNotIn("정답", str(v))
        self.assertEqual(v["mine"], {})
        self.assertEqual(v["steps"][1]["note"], "3번까지")
        self.assertEqual(v["remaining"], 400)

    def test_alerts_and_focus_check(self):
        s = self.sess()
        self.assertIsNone(lf.alert(s, "dance", "", "", 1010))           # 모르는 종류
        self.assertIsNone(lf.alert(s, "say", "", "  ", 1010))           # 빈 말
        self.assertIsNone(lf.alert(s, "emo", "", "dance", 1010))        # 없는 스티커
        self.assertEqual(lf.alert(self.sess(), "emo", "", "good", 1005)["text"], "good")   # 원장님 스티커
        a = lf.alert(s, "quiet", "김로지", "", 1010, by="원장님")
        self.assertEqual((a["n"], a["who"]), (1, "김로지"))
        self.assertEqual(lf.alert(s, "sleep", "박모름", "", 1011)["who"], "")   # 이 수업 학생이 아니면 모두에게
        lf.alert(s, "quiet", "김로지", "", 1012)
        self.assertEqual(lf.student_view(s, "김로지", 1015)["alert"]["kind"], "quiet")
        self.assertIsNone(lf.student_view(s, "이하늘", 1015)["alert"])        # 다른 학생 이름이면 안 보인다
        self.assertIsNone(lf.student_view(s, "김로지", 1012 + lf.ALERT_SHOW_SEC + 1)["alert"])   # 지난 경고는 안 보낸다
        self.assertEqual(len(lf.teacher_view(s, 1015)["alert_log"]), 3)
        lf.start_check(s, 2000)
        self.assertEqual(lf.student_view(s, "이하늘", 2005)["check"], {"n": 1, "left": 25, "done": False})
        self.assertEqual(lf.answer_check(s, "이하늘", 1, 2007), 7)
        self.assertIsNone(lf.answer_check(s, "박모름", 1, 2007))
        self.assertIsNone(lf.answer_check(s, "김로지", 1, 2040))            # 늦으면 안 된다
        self.assertIsNone(lf.answer_check(s, "김로지", 0, 2010))            # 다른 체크 번호
        self.assertEqual(lf.teacher_view(s, 2050)["check"]["here"], {"이하늘": 7})
        self.assertIsNone(lf.student_view(s, "김로지", 2050)["check"])     # 끝난 체크는 학생에게 안 뜬다
        self.assertFalse(lf.teacher_view(s, 2050)["screen_on"])
        s["screen_at"] = 2045
        self.assertTrue(lf.teacher_view(s, 2050)["screen_on"])

    def test_clean_and_rooms(self):
        st = lf.clean_steps([{"kind": "모름", "title": "", "minutes": 999}] * 20)
        self.assertEqual(len(st), lf.STEP_MAX)
        self.assertEqual((st[0]["kind"], st[0]["title"], st[0]["minutes"]), ("활동", "활동", lf.MAX_MINUTES))
        self.assertEqual(lf.clean_students([" 김로지", "김로지", "", "이하늘"]), ["김로지", "이하늘"])
        a = self.sess()
        b = lf.new_session("s2", "", "교실 2", ["김로지"], STEPS, "", 2000, "2026-12-19")
        self.assertIs(lf.room_busy([a, b], "교실 2"), b)
        self.assertIsNone(lf.room_busy([a, b], "교실 3"))
        self.assertIs(lf.pick_for_student([a, b], "김로지"), b)    # 늦게 켠 수업
        lf.end(b, 2100)
        self.assertIs(lf.pick_for_student([a, b], "김로지"), a)

    def test_visible_tasks(self):
        rows = [{"id": "a", "done_at": "2026-12-10T10:00:00"}, {"id": "b", "done_at": "2026-12-18T10:00:00"},
                {"id": "c", "done_at": "", "due": "2026-12-22"}, {"id": "d", "done_at": "", "due": "2026-12-20"}]
        self.assertEqual([r["id"] for r in lf.visible_tasks(rows, "2026-12-19")], ["d", "c", "b"])


CLOCK = [10000.0]


def build():
    db = DB()
    db.collection("students").rows.update({
        "김로지": {"school": "미사고", "grade": "1", "class_name": "고1A"},
        "이하늘": {"school": "미사고", "grade": "1", "class_name": "고1A"},
        "박퇴원": {"grade": "고2", "withdrawn": True}})
    la.H.clear()
    la._live.clear()
    la._grading.clear()
    la._qphotos.clear()
    for d in (la._screens, la._screen_cam, la._cams, la._watch, la._cam_ctl, la._cam_name, la._cctv_seen,
              la._cctv_ptz, la._cctv_cache):
        d.clear()
    la._loaded["ok"] = False
    app = FastAPI()
    la.register(app, {"db": lambda: db, "sanitize_doc_id": lambda v: v.replace("/", "_"),
                      "now_kst": lambda: datetime(2026, 12, 19, 15, 0), "verify_admin": lambda: True,
                      "resolve_admin_token": lambda t: "원장님", "clock": lambda: CLOCK[0],
                      "targeting_info_from": lambda d: {"all_classes": [d.get("class_name")] if d.get("class_name") else [],
                                                        "withdrawn": d.get("withdrawn", False)}})
    return TestClient(app), db


class ApiTests(unittest.TestCase):
    def start(self, c, room="교실 1", students=("김로지", "이하늘")):
        return c.post("/api/admin/lesson/start", json={"title": "고1 독해", "room": room, "students": list(students),
                                                       "steps": STEPS}, headers={"x-admin-token": "t"})

    def test_two_rooms_at_once_and_one_lesson_per_room(self):
        c, db = build()
        CLOCK[0] = 10000.0
        r = self.start(c).json()
        self.assertEqual(r["lesson"]["teacher"], "원장님")
        self.assertEqual(self.start(c, students=["박서연"]).status_code, 409)   # 같은 교실은 하나만
        self.assertEqual(self.start(c, room="교실 2", students=["박서연"]).status_code, 200)
        live = c.get("/api/admin/lesson/live").json()["lessons"]
        self.assertEqual([x["room"] for x in live], ["교실 1", "교실 2"])
        roster = c.get("/api/admin/lesson/roster").json()
        self.assertEqual([s["name"] for s in roster["students"]], ["김로지", "이하늘"])

    def test_student_tablet_follows_teacher_and_timer(self):
        c, db = build()
        CLOCK[0] = 10000.0
        sid = self.start(c).json()["lesson"]["id"]
        v = c.get("/api/student/lesson", params={"student_name": "김로지"}).json()["lesson"]
        self.assertEqual((v["cur"], v["remaining"]), (0, 300))
        self.assertIsNone(c.get("/api/student/lesson", params={"student_name": "박서연"}).json()["lesson"])
        CLOCK[0] = 10200.0
        c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "next"})
        CLOCK[0] = 10500.0
        v = c.get("/api/student/lesson", params={"student_name": "김로지"}).json()["lesson"]
        self.assertEqual((v["cur"], v["elapsed"], v["remaining"]), (1, 300, 300))
        self.assertNotIn("정답 ②④", str(v))
        r = c.post("/api/student/lesson/done", json={"student_name": "김로지", "id": sid, "step": 1}).json()
        self.assertEqual(r["sec"], 300)
        self.assertEqual(db.collection(la.MARKS).rows[f"{sid}__김로지"]["steps"], {"1": 300})
        t = c.get(f"/api/admin/lesson/s/{sid}").json()["lesson"]
        self.assertEqual(t["done"]["김로지"], {"1": 300})
        self.assertEqual(t["steps"][1]["tnote"], "정답 ②④")            # 선생님 화면에는 보인다
        self.assertEqual(c.post("/api/student/lesson/done", json={"student_name": "김로지", "id": sid,
                                                                  "step": 0}).status_code, 409)
        c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "end"})
        self.assertIsNone(c.get("/api/student/lesson", params={"student_name": "김로지"}).json()["lesson"])
        self.assertEqual(db.collection(la.SESS).rows[sid]["status"], "ended")

    def test_classroom_screen_alerts_and_check(self):
        c, db = build()
        CLOCK[0] = 10000.0
        sid = self.start(c).json()["lesson"]["id"]
        self.assertFalse(c.get(f"/api/admin/lesson/s/{sid}").json()["lesson"]["screen_on"])
        self.assertTrue(c.get(f"/api/admin/lesson/s/{sid}", params={"screen": 1}).json()["lesson"]["screen_on"])
        CLOCK[0] = 10030.0
        self.assertFalse(c.get(f"/api/admin/lesson/s/{sid}").json()["lesson"]["screen_on"])    # 오래 안 물으면 꺼짐
        live = c.get("/api/admin/lesson/live", params={"screen_room": "교실 1"}).json()["lessons"]
        self.assertTrue(live[0]["screen_on"])
        c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "end"})
        self.assertTrue(self.start(c).json()["lesson"]["screen_on"])     # 교실 화면이 먼저 켜져 있으면 새 수업도 '켜짐'
        sid = c.get("/api/admin/lesson/live").json()["lessons"][0]["id"]
        CLOCK[0] = 10000.0
        r = c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "alert", "kind": "sleep", "who": "이하늘"},
                   headers={"x-admin-token": "t"})
        self.assertEqual(r.json()["lesson"]["alert"]["kind"], "sleep")
        self.assertEqual(db.collection(la.SESS).rows[sid]["alert"]["by"], "원장님")
        self.assertEqual(c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "alert", "kind": "x"}).status_code, 400)
        v = c.get("/api/student/lesson", params={"student_name": "이하늘"}).json()["lesson"]
        self.assertEqual(v["alert"]["kind"], "sleep")
        self.assertNotIn("by", v["alert"])
        c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "check"})
        CLOCK[0] = 10004.0
        self.assertEqual(c.post("/api/student/lesson/here", json={"student_name": "김로지", "id": sid, "n": 1}).json()["sec"], 4)
        CLOCK[0] = 10100.0
        self.assertEqual(c.post("/api/student/lesson/here", json={"student_name": "이하늘", "id": sid, "n": 1}).status_code, 409)
        self.assertEqual(c.get(f"/api/admin/lesson/s/{sid}").json()["lesson"]["check"]["here"], {"김로지": 4})

    def test_classroom_camera_view(self):
        c, db = build()
        CLOCK[0] = 10000.0
        jpg = b"\xff\xd8" + b"x" * 100
        r = c.get("/api/admin/lesson/live", params={"screen_room": "교실 1", "cam": 1}).json()
        self.assertFalse(r["watch"])                                       # 아무도 안 보면 올리지 않는다
        self.assertEqual([(x["room"], x["cam"], x["live"]) for x in r["screens"]], [("교실 1", True, False)])
        self.assertFalse(c.post("/api/admin/lesson/cam", params={"room": "교실 1"}, content=jpg).json()["watch"])
        self.assertEqual(c.get("/api/admin/lesson/cam", params={"room": "교실 1"}).status_code, 404)   # 보기 시작
        self.assertTrue(c.get("/api/admin/lesson/live", params={"screen_room": "교실 1", "cam": 1}).json()["watch"])
        self.assertTrue(c.post("/api/admin/lesson/cam", params={"room": "교실 1"}, content=jpg).json()["watch"])
        g = c.get("/api/admin/lesson/cam", params={"room": "교실 1"})
        self.assertEqual((g.status_code, g.content, g.headers["content-type"]), (200, jpg, "image/jpeg"))
        self.assertEqual(c.post("/api/admin/lesson/cam", params={"room": "교실 1"}, content=b"<html>").status_code, 400)
        self.assertEqual({k for k, v in db.c.items() if v.rows}, {"students"})   # 저장소에는 아무것도 쓰지 않는다
        CLOCK[0] = 10020.0                                                 # 보는 사람이 없고 사진도 오래됨
        self.assertFalse(c.get("/api/admin/lesson/live", params={"screen_room": "교실 1", "cam": 1}).json()["watch"])
        self.assertEqual(c.get("/api/admin/lesson/cam", params={"room": "교실 1"}).status_code, 404)
        r = c.get("/api/admin/lesson/live", params={"screen_room": "교실 1", "cam": 0}).json()
        self.assertFalse(r["watch"])                                       # 카메라를 끄면 보내지 않는다
        CLOCK[0] = 10040.0
        self.assertEqual(c.get("/api/admin/lesson/live").json()["screens"], [])   # 교실 화면을 닫았다

    def test_camera_switch_and_zoom(self):
        c, db = build()
        CLOCK[0] = 10000.0
        r = c.get("/api/admin/lesson/live", params={"screen_room": "교실 1", "cam": 1, "camname": "앞 카메라"}).json()
        self.assertEqual(r["cam_ctl"], {"sw": 0, "zoom": 1.0, "x": 0.5, "y": 0.5})
        self.assertEqual(r["screens"][0]["name"], "앞 카메라")
        k = c.post("/api/admin/lesson/cam/ctl", json={"room": "교실 1", "act": "switch"}).json()["cam_ctl"]
        self.assertEqual(k["sw"], 1)
        k = c.post("/api/admin/lesson/cam/ctl", json={"room": "교실 1", "act": "zoom", "zoom": 9, "x": 0.2, "y": -1}).json()["cam_ctl"]
        self.assertEqual((k["sw"], k["zoom"], k["x"], k["y"]), (1, 6.0, 0.2, 0.0))
        c.get("/api/admin/lesson/cam", params={"room": "교실 1"})
        p = c.post("/api/admin/lesson/cam", params={"room": "교실 1"}, content=b"\xff\xd8xx").json()
        self.assertEqual(p["cam_ctl"]["zoom"], 6.0)                         # 교실 화면이 사진을 올릴 때 받아 간다
        k = c.post("/api/admin/lesson/cam/ctl", json={"room": "교실 1", "act": "zoom", "zoom": 0.5}).json()["cam_ctl"]
        self.assertEqual((k["zoom"], k["x"], k["y"]), (1.0, 0.5, 0.5))
        c.post("/api/admin/lesson/cam/ctl", json={"room": "교실 1", "act": "zoom", "zoom": 2, "x": 0.7, "y": 0.3})
        k = c.post("/api/admin/lesson/cam/ctl", json={"room": "교실 1", "act": "reset"}).json()["cam_ctl"]
        self.assertEqual((k["sw"], k["zoom"], k["x"]), (1, 1.0, 0.5))
        self.assertEqual(c.post("/api/admin/lesson/cam/ctl", json={"room": "교실 1", "act": "x"}).status_code, 400)
        self.assertEqual({k for k, v in db.c.items() if v.rows}, {"students"})

    def test_cctv_relay(self):
        c, db = build()
        CLOCK[0] = 10000.0
        self.assertEqual(c.get("/api/cctv/ctl").status_code, 401)                         # 키 없이는 안 된다
        self.assertEqual(c.get("/api/cctv/ctl", headers={"x-cctv-key": "x" * 30}).status_code, 401)
        r = c.post("/api/admin/cctv", json={"name": "교실 1"}, headers={"x-admin-token": "t"}).json()
        self.assertEqual(r["name"], "교실 1 CCTV")
        key = r["key"]
        row = list(db.collection(la.CCTV).rows.items())
        self.assertEqual(len(row), 1)
        self.assertNotIn(key, str(row))                                                   # 키는 해시로만 남긴다
        H = {"x-cctv-key": key}
        g = c.get("/api/cctv/ctl", params={"ptz": 1}, headers=H).json()
        self.assertEqual((g["name"], g["watch"]), ("교실 1 CCTV", False))
        scr = c.get("/api/admin/lesson/live").json()["screens"]
        self.assertEqual([(x["room"], x["kind"], x["ptz"]) for x in scr], [("교실 1 CCTV", "cctv", True)])
        jpg = b"\xff\xd8" + b"c" * 50
        self.assertFalse(c.post("/api/cctv/cam", content=jpg, headers=H).json()["watch"])  # 안 보면 안 받는다
        c.get("/api/admin/lesson/cam", params={"room": "교실 1 CCTV"})                     # 보기 시작
        self.assertTrue(c.get("/api/cctv/ctl", headers=H).json()["watch"])
        self.assertTrue(c.post("/api/cctv/cam", content=jpg, headers=H).json()["watch"])
        self.assertEqual(c.get("/api/admin/lesson/cam", params={"room": "교실 1 CCTV"}).content, jpg)
        k = c.post("/api/admin/lesson/cam/ctl", json={"room": "교실 1 CCTV", "act": "move", "dx": 5, "dy": 0}).json()["cam_ctl"]
        self.assertEqual(k["mv"], {"n": 1, "dx": 1, "dy": 0})
        k = c.post("/api/admin/lesson/cam/ctl", json={"room": "교실 1 CCTV", "act": "zoom", "zoom": 6, "x": .5, "y": .5}).json()["cam_ctl"]
        self.assertEqual((k["zoom"], k["mv"]["n"]), (6.0, 1))
        self.assertEqual(c.post("/api/admin/lesson/cam/ctl", json={"room": "교실 1 CCTV", "act": "move"}).status_code, 400)
        self.assertTrue(c.post("/api/admin/lesson/cam/ctl", json={"room": "교실 1 CCTV", "act": "size", "big": True}).json()["cam_ctl"]["big"])
        self.assertEqual(c.get("/api/cctv/ctl", headers=H).json()["cam_ctl"]["zoom"], 6.0)
        self.assertEqual(c.get("/api/admin/cctv").json()["cctvs"][0]["online"], True)
        r2 = c.post("/api/admin/cctv", json={"name": "교실 1 CCTV"}, headers={"x-admin-token": "t"}).json()   # 다시 만들면 옛 키는 끝
        self.assertEqual(c.get("/api/cctv/ctl", headers=H).status_code, 401)
        self.assertEqual(c.get("/api/cctv/ctl", headers={"x-cctv-key": r2["key"]}).status_code, 200)
        c.delete("/api/admin/cctv", params={"name": "교실 1 CCTV"}, headers={"x-admin-token": "t"})
        self.assertEqual(c.get("/api/cctv/ctl", headers={"x-cctv-key": r2["key"]}).status_code, 401)
        la.H["is_owner"] = lambda n: False                                                 # 조교는 못 만든다
        self.assertEqual(c.post("/api/admin/cctv", json={"name": "x"}, headers={"x-admin-token": "t"}).status_code, 403)

    def test_timed_solve_and_grade(self):
        c, db = build()
        KEY = {"지문 A": ["2", "4", "1+3"]}
        graded = []

        def grade(title, name, answers):
            graded.append((title, name, list(answers)))
            key = KEY[title]
            wr = [i + 1 for i, k in enumerate(key) if (answers[i] if i < len(answers) else "") != k]
            return {"success": True, "correct": len(key) - len(wr), "total": len(key),
                    "score": round((len(key) - len(wr)) / len(key) * 100), "wrongs": wr, "unsure": []}
        la.H.update(hw_info=lambda t: {"title": t, "qk": ["choice", "choice", "multi2"], "paper": True} if t in KEY else None,
                    hw_list=lambda: [{"title": "지문 A", "n": 3}], grade_hw=grade)
        H = {"x-admin-token": "t"}
        self.assertEqual(c.get("/api/admin/lesson/homeworks", headers=H).json()["homeworks"][0]["title"], "지문 A")
        CLOCK[0] = 10000.0
        bad = [dict(STEPS[1], hw="없는 과제")]
        r = c.post("/api/admin/lesson/start", json={"room": "교실 1", "students": ["김로지", "이하늘"], "steps": bad}, headers=H)
        self.assertEqual(r.status_code, 400)                                   # 정답 없는 과제는 붙일 수 없다
        steps = [STEPS[0], dict(STEPS[1], hw="지문 A"), dict(STEPS[2], hw="지문 A")]
        sid = c.post("/api/admin/lesson/start", json={"room": "교실 1", "students": ["김로지", "이하늘"], "steps": steps},
                     headers=H).json()["lesson"]["id"]
        st = c.get("/api/student/lesson?student_name=김로지").json()["lesson"]["steps"]
        self.assertEqual((st[1]["hw"], st[1]["qk"], st[1]["paper"]), ("지문 A", ["choice", "choice", "multi2"], True))
        self.assertNotIn("hw", st[2])                                          # 문제 풀이 단계에만 붙는다
        ans = lambda n, a, step=1, auto=False: c.post("/api/student/lesson/answer", json={
            "student_name": n, "id": sid, "step": step, "answers": a, "auto": auto})
        self.assertEqual(ans("김로지", ["2"], step=0).status_code, 409)       # 과제 없는 단계
        self.assertEqual(ans("김로지", ["2"]).status_code, 409)               # 아직 그 단계가 아니다
        c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "next"}, headers=H)
        CLOCK[0] = 10300.0
        r = ans("김로지", ["2", "5", "1+3"]).json()
        self.assertEqual((r["result"]["c"], r["result"]["t"], r["result"]["wrongs"], r["result"]["sec"]), (2, 3, [2], 300))
        self.assertEqual(r["lesson"]["mine"]["1"], 300)                        # '다 풀었어요'도 같이
        self.assertNotIn("4", str(r["lesson"]["scores"]))                      # 정답은 돌려주지 않는다
        self.assertEqual(ans("김로지", ["2", "4", "1+3"]).status_code, 409)   # 한 번만
        self.assertEqual(ans("박모름", ["2"]).status_code, 409)
        # 선생님이 수업 중에 '이 과제 7분' 다시 시작 — 그 단계 제출이 지워지고 시계가 0부터
        r = c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "assign", "hw": "지문 A", "n": 7}, headers=H).json()["lesson"]
        self.assertEqual((r["limit"], r["elapsed"], r["scores"]["김로지"], r["assign_n"]), (420, 0, {}, 1))
        CLOCK[0] = 10730.0
        r = ans("이하늘", [], auto=True).json()["result"]                     # 시간이 다 돼 저절로 냄
        self.assertEqual((r["c"], r["late"], r["auto"]), (0, True, True))
        # 다음 단계로 넘어간 뒤에도 60초 안에는 앞 단계 답을 받는다
        c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "next"}, headers=H)
        CLOCK[0] = 10760.0
        self.assertEqual(ans("김로지", ["2", "4", "1+3"]).json()["result"]["p"], 100)
        CLOCK[0] = 10900.0
        self.assertEqual(c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "assign", "n": 3}, headers=H).json()["lesson"]["steps"][2]["kind"], "문제 풀이")
        t = c.get(f"/api/admin/lesson/s/{sid}", headers=H).json()["lesson"]
        self.assertEqual(sorted(t["scores"]), ["김로지", "이하늘"])
        self.assertEqual(t["steps"][2]["hw"], "")                              # 과제 없이 시간만
        self.assertEqual(len(graded), 3)
        self.assertEqual(db.collection("lesson_sessions").rows[sid]["scores"]["김로지"]["1"]["p"], 100)   # 수업 기록에 남는다
        self.assertEqual(c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "assign", "hw": "없는 과제", "n": 3},
                                headers=H).status_code, 400)

    def test_questions_ai_first_then_teacher(self):
        c, db = build()
        asked = []

        def ai(prompt, photo):
            asked.append((prompt, photo))
            if "터져라" in prompt:
                raise RuntimeError("AI 막힘")
            return "주어와 서술어를 먼저 찾아봐."
        la.H.update(ask_ai=ai, ai_guide=lambda: "개념부터 짚어 준다")
        H = {"x-admin-token": "t"}
        CLOCK[0] = 10000.0
        sid = self.start(c).json()["lesson"]["id"]
        ask = lambda n, text="", **kw: c.post("/api/student/lesson/ask", json={"student_name": n, "id": sid, "text": text, **kw})
        r = ask("김로지", "관형절이 뭐예요?").json()
        self.assertEqual((r["question"]["state"], r["question"]["reply"], r["question"]["hint"]), ("answered", "주어와 서술어를 먼저 찾아봐.", False))
        p = asked[0][0]
        self.assertIn("관형절이 뭐예요?", p)
        self.assertIn("개념부터 짚어 준다", p)
        self.assertNotIn("김로지", p)                                          # 학생 이름은 AI에 보내지 않는다
        self.assertEqual(r["lesson"]["questions"][0]["n"], 1)
        self.assertEqual(ask("김로지", "또").status_code, 409)               # 연달아 바로는 못 묻는다
        self.assertEqual(ask("박모름", "?").status_code, 409)
        self.assertEqual(ask("이하늘", "").status_code, 409)                 # 빈 질문
        # 문제 풀이 시간에는 힌트만(선생님 메모의 정답은 보내지 않는다)
        c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "next"}, headers=H)
        CLOCK[0] = 10060.0
        r = ask("이하늘", "3번 답 뭐예요?").json()["question"]
        self.assertTrue(r["hint"])
        self.assertIn("정답(몇 번인지 · 답 단어)을 절대 말하지 말고", asked[-1][0])
        self.assertNotIn("정답 ②④", asked[-1][0])
        self.assertIn("3번까지", asked[-1][0])                                 # 학생에게 보인 안내는 쓴다
        # 사진도 같이 — 선생님만 볼 수 있게 메모리에
        jpg = "data:image/jpeg;base64," + __import__("base64").b64encode(b"\xff\xd8jpgdata").decode()
        CLOCK[0] = 10080.0
        r = ask("김로지", "", photo=jpg).json()["question"]
        self.assertTrue(r["photo"])
        self.assertEqual(asked[-1][1], (b"\xff\xd8jpgdata", "image/jpeg"))
        self.assertEqual(c.get(f"/api/admin/lesson/s/{sid}/qphoto/{r['n']}", headers=H).content, b"\xff\xd8jpgdata")
        self.assertEqual(ask("이하늘", "x", photo="data:text/html;base64,AAAA").status_code, 400)
        # AI가 막히면 선생님을 부른다
        CLOCK[0] = 10100.0
        r = ask("이하늘", "터져라").json()["question"]
        self.assertEqual((r["state"], r["reply"]), ("wait", ""))
        # 학생이 AI 답으로 모르겠다 → 선생님 부르기, 선생님 화면 질문함
        CLOCK[0] = 10120.0
        r = c.post("/api/student/lesson/ask/teacher", json={"student_name": "김로지", "id": sid, "n": 1}).json()
        self.assertEqual(r["lesson"]["questions"][0]["state"], "wait")
        self.assertEqual(c.post("/api/student/lesson/ask/teacher", json={"student_name": "이하늘", "id": sid, "n": 1}).status_code, 404)
        t = c.get(f"/api/admin/lesson/s/{sid}", headers=H).json()["lesson"]["questions"]
        self.assertEqual([q["state"] for q in t], ["wait", "answered", "answered", "wait"])
        act = lambda **kw: c.post(f"/api/admin/lesson/s/{sid}/act", json=kw, headers=H)
        self.assertEqual(act(act="qcome", n=1).json()["lesson"]["questions"][0]["state"], "coming")
        self.assertEqual(act(act="qreply", n=4, text="").status_code, 400)
        q = act(act="qreply", n=4, text="지문 2문단을 다시 봐").json()["lesson"]["questions"][3]
        self.assertEqual((q["state"], q["t_reply"]), ("replied", "지문 2문단을 다시 봐"))
        self.assertEqual(act(act="qdone", n=1).json()["lesson"]["questions"][0]["state"], "done")
        # 바로 선생님께
        CLOCK[0] = 10200.0
        r = ask("김로지", "쌤 와 주세요", to_teacher=True).json()["question"]
        self.assertEqual(r["state"], "wait")
        self.assertEqual(len(asked), 4)                                       # 선생님께 바로 물은 것은 AI를 부르지 않는다
        s = c.get("/api/student/lesson?student_name=이하늘").json()["lesson"]
        self.assertEqual({q["name"] for q in s["questions"]}, {"이하늘"})      # 남의 질문은 안 보인다
        act(act="end")
        self.assertEqual(la._qphotos, {})                                      # 수업이 끝나면 사진을 버린다

    def test_ai_explains_with_preloaded_explanations(self):
        """원장님이 미리 넣어 둔 과제의 해설로 AI 보조 쌤이 설명한다 — 그 학생이 채점받은 뒤에만."""
        c, db = build()
        KEY = {"지문 A": ["2", "4", "1+3"]}
        EXPL = {"2": "2문단 '그러나' 뒤가 글쓴이 생각이라 ④가 맞아.", "3": "①과 ③ 둘 다 1문단에 근거가 있어."}

        def grade(title, name, answers):
            key = KEY[title]
            wr = [i + 1 for i, k in enumerate(key) if (answers[i] if i < len(answers) else "") != k]
            return {"success": True, "correct": len(key) - len(wr), "total": len(key), "score": 0,
                    "wrongs": wr, "unsure": [], "explanations": EXPL}
        looked, asked = [], []

        def hw_expl(title, nums):
            looked.append((title, list(nums)))
            return [{"n": n, "problem": f"{n}번 문제 글", "explanation": EXPL.get(str(n), "")} for n in nums]
        la.H.update(hw_info=lambda t: {"title": t, "qk": ["choice", "choice", "multi2"], "paper": True} if t in KEY else None,
                    hw_list=lambda: [], grade_hw=grade, hw_expl=hw_expl,
                    ask_ai=lambda p, ph: asked.append(p) or "설명해 줄게.", ai_guide=lambda: "")
        H = {"x-admin-token": "t"}
        CLOCK[0] = 10000.0
        steps = [STEPS[0], dict(STEPS[1], hw="지문 A"), STEPS[2]]
        sid = c.post("/api/admin/lesson/start", json={"room": "교실 1", "students": ["김로지", "이하늘"], "steps": steps},
                     headers=H).json()["lesson"]["id"]
        c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "next"}, headers=H)
        ask = lambda n, text: c.post("/api/student/lesson/ask", json={"student_name": n, "id": sid, "text": text}).json()["question"]
        CLOCK[0] = 10030.0
        self.assertTrue(ask("김로지", "2번 답 뭐예요?")["hint"])              # 아직 안 냈으면 힌트만, 해설은 안 본다
        self.assertEqual(looked, [])
        self.assertNotIn("원장님이 넣어 둔 해설", asked[-1])
        CLOCK[0] = 10100.0
        r = c.post("/api/student/lesson/answer", json={"student_name": "김로지", "id": sid, "step": 1,
                                                       "answers": ["2", "5", "1"]}).json()
        self.assertEqual(r["expl"], EXPL)                                      # 틀린 번호를 누르면 바로 볼 해설
        CLOCK[0] = 10120.0
        q = ask("김로지", "왜 틀렸는지 모르겠어요")                           # 번호 없이 → 틀린 문항들
        self.assertFalse(q["hint"])                                            # 다른 친구가 푸는 중이어도 나는 채점받았다
        self.assertEqual(looked[-1], ("지문 A", [2, 3]))
        self.assertIn("[원장님이 넣어 둔 해설]", asked[-1])
        self.assertIn("'그러나' 뒤가 글쓴이 생각", asked[-1])
        self.assertIn("2번 문제 글", asked[-1])
        self.assertNotIn("김로지", asked[-1])
        CLOCK[0] = 10140.0
        ask("김로지", "1번은 왜 그래요? 그리고 1번")                             # 번호를 말하면 그 문항(맞힌 것도)
        self.assertEqual(looked[-1], ("지문 A", [1]))
        CLOCK[0] = 10160.0
        self.assertTrue(ask("이하늘", "3번 해설 보여 줘")["hint"])              # 아직 안 낸 친구는 힌트만
        self.assertEqual(len(looked), 2)
        # 다음 단계(과제 없는 단계)로 가도 앞에서 채점받은 문제는 해설로 설명한다
        c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": "next"}, headers=H)
        CLOCK[0] = 10200.0
        ask("김로지", "3번 다시 설명해 줘")
        self.assertEqual(looked[-1], ("지문 A", [3]))
        # 해설을 못 읽어도 질문은 그대로 답한다
        la.H["hw_expl"] = lambda t, n: (_ for _ in ()).throw(RuntimeError("db"))
        CLOCK[0] = 10220.0
        self.assertEqual(ask("김로지", "2번이요")["state"], "answered")
        la.H.pop("hw_expl", None)

    def test_time_over_shows_then_auto_ends(self):
        """수업 시간이 끝난 수업은 '수업 시간 끝'으로 보이고, 30분 뒤에도 안 끝내면 저절로 끝난다."""
        c, db = build()
        H = {"x-admin-token": "t"}
        CLOCK[0] = 10000.0
        sid = self.start(c).json()["lesson"]["id"]
        live = lambda: c.get("/api/admin/lesson/live", headers=H).json()["lessons"]
        act = lambda a: c.post(f"/api/admin/lesson/s/{sid}/act", json={"act": a}, headers=H)
        CLOCK[0] = 10000.0 + 40 * 60
        self.assertFalse(live()[0]["over"])                           # 첫 단계 시간이 지나도 마지막 단계가 아니면 아님
        act("next"); act("next")                                      # 마지막 단계(정리 5분)
        CLOCK[0] += 4 * 60
        self.assertFalse(live()[0]["over"])
        CLOCK[0] += 60
        v = live()[0]
        self.assertTrue(v["over"])
        self.assertEqual(v["auto_end_in"], 30 * 60)
        act("pause")                                                  # 멈춰 두면 저절로 끝내지 않는다
        CLOCK[0] += 40 * 60
        self.assertEqual(len(live()), 1)
        act("resume")
        CLOCK[0] += 29 * 60
        self.assertEqual(len(live()), 1)
        self.assertIsNotNone(c.get("/api/student/lesson?student_name=김로지").json()["lesson"])
        CLOCK[0] += 60
        one = c.get(f"/api/admin/lesson/s/{sid}", headers=H).json()["lesson"]   # 선생님 화면만 열려 있어도 끝난다
        self.assertEqual(one["status"], "ended")
        self.assertEqual(live(), [])                                  # 30분이 지나 저절로 끝
        row = db.collection(la.SESS).rows[sid]
        self.assertEqual((row["status"], row["auto_ended"]), ("ended", True))
        self.assertIsNone(c.get("/api/student/lesson?student_name=김로지").json()["lesson"])
        self.assertEqual(self.start(c).status_code, 200)              # 같은 교실에서 새 수업을 켤 수 있다

    def test_restart_reloads_running_and_closes_old_days(self):
        c, db = build()
        CLOCK[0] = 10000.0
        sid = self.start(c).json()["lesson"]["id"]
        c.post("/api/student/lesson/done", json={"student_name": "이하늘", "id": sid, "step": 0})
        old = dict(db.collection(la.SESS).rows[sid], id="old", date="2026-12-18", room="교실 3")
        db.collection(la.SESS).rows["old"] = old
        la._live.clear()
        la._loaded["ok"] = False                                          # 서버가 다시 켜졌다
        live = c.get("/api/admin/lesson/live").json()["lessons"]
        self.assertEqual([x["id"] for x in live], [sid])
        self.assertEqual(live[0]["done"], {"이하늘": {"0": 0}})
        self.assertEqual(db.collection(la.SESS).rows["old"]["status"], "ended")

    def test_tasks_for_students(self):
        c, db = build()
        CLOCK[0] = 10000.0
        r = c.post("/api/admin/lesson/tasks", json={"students": ["김로지", "이하늘"], "text": "비문학 지문 2개 풀기",
                                                   "due": "2026-12-22"}).json()
        self.assertEqual(len(r["ids"]), 2)
        self.start(c)
        t = c.get("/api/student/today_tasks", params={"student_name": "김로지"}).json()
        self.assertEqual([x["text"] for x in t["tasks"]], ["비문학 지문 2개 풀기"])
        self.assertEqual(t["lesson"]["room"], "교실 1")
        self.assertEqual(t["lesson"]["step"], "어휘 퀴즈")
        self.assertIsNone(t["vocab"])
        tid = t["tasks"][0]["id"]
        self.assertEqual(c.post("/api/student/task/check", json={"student_name": "이하늘", "id": tid}).status_code, 404)
        c.post("/api/student/task/check", json={"student_name": "김로지", "id": tid})
        self.assertTrue(db.collection(la.TASKS).rows[tid]["done_at"])
        db.collection("kvocab_progress").rows["김로지"] = {"days": {"2026-12-19": {"done": True}}}
        self.assertEqual(c.get("/api/student/today_tasks", params={"student_name": "김로지"}).json()["vocab"], {"done": True})

    def test_assistant_can_run_lessons(self):
        self.assertTrue(ar.assistant_allowed("POST", "/api/admin/lesson/start"))
        self.assertTrue(ar.assistant_allowed("GET", "/api/admin/lesson/live"))


if __name__ == "__main__":
    unittest.main()
