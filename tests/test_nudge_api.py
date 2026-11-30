"""재촉 서버 연결(nudge_api): 가짜 DB로 공부 기록 · 리그 · tick · 원장님 보기를 확인한다."""
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import nudge_api as na  # noqa: E402


class Inc:
    def __init__(self, n):
        self.n = n


class Snap:
    def __init__(self, id, data):
        self.id, self._d = id, data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._d) if self._d is not None else None


class Doc:
    def __init__(self, coll, id):
        self.coll, self.id = coll, id

    def get(self):
        return Snap(self.id, self.coll.rows.get(self.id))

    def set(self, data, merge=False):
        cur = dict(self.coll.rows.get(self.id) or {}) if merge else {}
        for k, v in data.items():
            cur[k] = (cur.get(k) or 0) + v.n if isinstance(v, Inc) else v
        self.coll.rows[self.id] = cur


class Query:
    def __init__(self, coll, f=None):
        self.coll, self.f = coll, f

    def where(self, field, op, val):
        ops = {"==": lambda a: a == val, ">=": lambda a: a is not None and str(a) >= str(val)}
        return Query(self.coll, lambda r: ops[op](r.get(field)))

    def stream(self):
        return [Snap(k, v) for k, v in self.coll.rows.items() if self.f is None or self.f(v)]


class Coll(Query):
    def __init__(self):
        self.rows = {}
        super().__init__(self)

    def document(self, id):
        return Doc(self, id)

    def add(self, data):
        self.rows[f"auto{len(self.rows)}"] = dict(data)


class DB:
    def __init__(self):
        self.c = {}

    def collection(self, name):
        return self.c.setdefault(name, Coll())


NOW = [datetime(2026, 11, 24, 19, 10)]


def setup(att=None):
    db = DB()
    sent = {"push": [], "kakao": [], "xp": []}
    na.H.clear()
    na.H.update({
        "db": lambda: db, "sanitize_doc_id": lambda v: v.replace("/", "_"), "now_kst": lambda: NOW[0],
        "is_preview": lambda n: n == "원장님(체험)",
        "add_xp": lambda n, a: sent["xp"].append((n, a)),
        "increment": Inc,
        "targeting_info_from": lambda d: {"classes": {"korean": d.get("class_name", "")},
                                          "all_classes": [d.get("class_name")] if d.get("class_name") else []},
        "homework_visible_to_student": lambda hw, n, info=None: True,
        "send_push_to_student": lambda n, t, b, u, tag: sent["push"].append((n, t, b)) or 1,
        "kakao_message": lambda kind, to, items: sent["kakao"].extend({**i, "kind": kind} for i in items) or {"success": True},
    })
    na.fetch_attendance = lambda day: att
    return db, sent


class RecordTests(unittest.TestCase):
    def test_record_once_per_day_and_league_xp(self):
        db, sent = setup()
        na.record_activity("박서연")
        na.record_activity("박서연")
        self.assertEqual(db.collection("streaks").rows["박서연"]["current"], 1)
        na.add_league_xp("박서연", 30)
        na.add_league_xp("박서연", 20)
        na.add_league_xp("원장님(체험)", 20)
        rows = db.collection("league_xp").rows
        self.assertEqual(list(rows.values()), [{"week": "2026-W48", "student_name": "박서연", "xp": 50}])

    def test_safe_hook_swallows_errors(self):
        na._safe(lambda: 1 / 0)()


class TickTests(unittest.TestCase):
    def seed(self, db):
        st = db.collection("students")
        st.rows["박서연"] = {"class_name": "고2A"}
        st.rows["김지수"] = {"class_name": "고2A"}
        st.rows["이퇴원"] = {"class_name": "고2A", "withdrawn": True}
        db.collection("practice_stats").rows["박서연"] = {"student_name": "박서연"}
        db.collection("push_subs").rows["p1"] = {"student_name": "박서연", "endpoint": "x"}
        db.collection("streaks").rows["박서연"] = {"student_name": "박서연", "current": 4, "best": 4,
                                                 "last_active": "2026-11-23", "shields": 1, "days": ["2026-11-23"]}

    def test_dry_run_plans_but_sends_nothing(self):
        db, sent = setup()
        self.seed(db)
        r = na.run_tick(dry=True, cfg={"enabled": True, "kakao": True, "exclude": []})
        names = {p["name"]: [i["key"] for i in p["items"]] for p in r["planned"]}
        self.assertEqual(names, {"박서연": ["pr19"]})
        self.assertEqual(sent["push"], [])
        self.assertEqual(db.collection("nudge_log").rows, {})

    def test_send_logs_and_does_not_repeat(self):
        db, sent = setup()
        self.seed(db)
        cfg = {"enabled": True, "kakao": True, "exclude": []}
        na.run_tick(False, cfg)
        self.assertEqual(len(sent["push"]), 1)
        log = db.collection("nudge_log").rows["2026-11-24__박서연"]
        self.assertEqual((log["keys"], log["push"], log["kakao"]), (["pr19"], 1, 0))
        na.run_tick(False, cfg)
        self.assertEqual(len(sent["push"]), 1)                      # 같은 재촉은 한 번만
        NOW[0] = datetime(2026, 11, 24, 23, 5)
        try:
            na.run_tick(False, cfg)
        finally:
            NOW[0] = datetime(2026, 11, 24, 19, 10)
        self.assertEqual([i["name"] for i in sent["kakao"]], ["박서연"])   # 3단계는 카톡도

    def test_kiosk_attendance_counts_as_study_and_clinic_missed(self):
        att = [{"name": "김지수", "presentDates": ["2026-11-24"], "clinicDates": []},
               {"name": "박서연", "presentDates": [], "clinicDates": []}]
        db, sent = setup(att)
        self.seed(db)
        db.collection("clinics").rows["c1"] = {"student_name": "박서연", "kind": "weekly", "weekday": 1, "time": "18:00"}
        db.collection("homeworks").rows["독서 3회"] = {"deadline": "2026-11-24T18:00"}
        r = na.run_tick(False, {"enabled": True, "kakao": True, "exclude": ["김지수"]})
        self.assertEqual(r["marked_from_kiosk"], ["김지수"])
        self.assertEqual(db.collection("streaks").rows["김지수"]["current"], 1)
        keys = [i["key"] for p in r["planned"] for i in p["items"]]
        self.assertNotIn("cl30", keys)                                           # 클리닉은 자동 재촉 안 함
        self.assertIn("hwlate:독서 3회", keys)
        self.assertNotIn("김지수", [p["name"] for p in r["planned"]])      # 빼 둔 학생

        g = na.gather(NOW[0])
        rows = {x["name"]: x for x in na.overview_rows(g)}
        self.assertEqual(rows["박서연"]["overdue"], ["독서 3회"])
        self.assertIn("클리닉 미등원", rows["박서연"]["flags"])
        self.assertTrue(rows["김지수"]["done_today"])
        self.assertNotIn("이퇴원", rows)
        self.assertEqual(list(rows)[0], "박서연")                    # 빠진 학생이 맨 위

    def test_send_test_ignores_time_and_caps(self):
        db, sent = setup()
        self.seed(db)
        NOW[0] = datetime(2026, 11, 24, 23, 50)          # 쉬는 시간이어도
        try:
            r = na.send_test("박서연", "pr23", True, True)
        finally:
            NOW[0] = datetime(2026, 11, 24, 19, 10)
        self.assertTrue(r["success"])
        self.assertTrue(r["title"].startswith("[시험]"))
        self.assertNotIn("{", r["body"])
        self.assertEqual((len(sent["push"]), [i["name"] for i in sent["kakao"]]), (1, ["박서연"]))
        self.assertEqual(db.collection("nudge_log").rows, {})     # 기록 · 한도에는 안 넣는다
        self.assertFalse(na.send_test("박서연", "없는것", True, False)["success"])
        self.assertFalse(na.send_test("", "pr19", True, False)["success"])
        for k in na.nd.TEXTS:                                     # 모든 종류가 빈칸 없이 만들어진다
            self.assertNotIn("{", na.nd.sample_message(k, "김지수", NOW[0])["body"])

    def test_memo_only_when_written_and_not_expired(self):
        from datetime import date
        m = {"title": "T", "body": "B"}
        self.assertEqual(na.push_body(m, ""), "B")                                       # 없으면 그 줄도 없다
        self.assertEqual(na.push_body(m, "기말 대비 주간!"), "B\n💬 기말 대비 주간!")
        d = date(2026, 11, 24)
        self.assertEqual(na.active_memo({"memo": " 힘내 "}, d), "힘내")
        self.assertEqual(na.active_memo({"memo": "힘내", "memo_until": "2026-11-24"}, d), "힘내")
        self.assertEqual(na.active_memo({"memo": "힘내", "memo_until": "2026-11-23"}, d), "")   # 날짜 지나면 자동으로 빠짐
        self.assertEqual(na.active_memo({"memo": ""}, d), "")

    def test_tick_kakao_carries_memo(self):
        db, sent = setup()
        self.seed(db)
        NOW[0] = datetime(2026, 11, 24, 23, 5)
        try:
            na.run_tick(False, {"enabled": True, "kakao": True, "exclude": [], "memo": "이번 주는 기말 대비!"})
        finally:
            NOW[0] = datetime(2026, 11, 24, 19, 10)
        # 카톡은 이미 승인받은 알림장 틀로: 진도 칸에 말머리, 알림장 칸에 재촉 글 + 원장님 한마디
        k = sent["kakao"][0]
        self.assertEqual((k["name"], k["kind"], k["vars"]["진도"], k["vars"]["과제"]), ("박서연", "알림장", "오늘의 학습 기록 안내", "별도 안내 없음"))
        self.assertTrue(k["vars"]["알림장"].endswith("💬 원장님 한마디\n이번 주는 기말 대비!"))
        self.assertNotIn("지키지 않으면", k["vars"]["알림장"])                      # 불이익은 과제 · 클리닉에만
        self.assertTrue(sent["push"][0][2].endswith("💬 이번 주는 기말 대비!"))

    def test_each_purpose_goes_to_its_own_kakao_template(self):
        att = [{"name": "박서연", "presentDates": [], "clinicDates": []}]
        db, sent = setup(att)
        self.seed(db)
        db.collection("push_subs").rows.clear()                                  # 앱 알림 없음 → 2단계부터 카톡
        db.collection("clinics").rows["c1"] = {"student_name": "박서연", "kind": "weekly", "weekday": 1, "time": "20:00"}
        db.collection("homeworks").rows["독서 3회"] = {"deadline": "2026-11-24T18:00"}
        na.run_tick(False, {"enabled": True, "kakao": True, "exclude": [], "penalty": "수업 후 남아서 끝내고 귀가 · 2회 이상 학부모 상담"})
        self.assertEqual({k["kind"] for k in sent["kakao"]}, {"알림장"})            # 모두 알림장 틀
        self.assertFalse([k for k in sent["kakao"] if k["vars"]["진도"] == "클리닉 일정 안내"])   # 클리닉 카톡은 자동으로 안 감
        v = [k for k in sent["kakao"] if k["name"] == "박서연"][0]["vars"]
        self.assertEqual((v["진도"], v["과제"]), ("과제 미제출 안내", "독서 3회 (11월 24일 18시 마감)"))
        self.assertIn("[ 지키지 않으면 ]\n- 수업 후 남아서 끝내고 귀가\n- 2회 이상 학부모 상담", v["알림장"])
        self.assertEqual(na.nd.sample_message("hw1", "김지수", NOW[0])["kakao_kind"], "과제마감")
        for k in na.nd.TEXTS:                                                     # 모든 종류에 템플릿 · 빈칸이 있다
            m = na.nd.sample_message(k, "김지수", NOW[0])
            self.assertIn(m["kakao_kind"], ("과제마감", "미제출", "과제안내", "클리닉", "학습기록"))
            self.assertTrue(all(str(v) for v in m["kakao_vars"].values()))

    def test_late_notice_goes_once_even_across_days(self):
        db, sent = setup()
        self.seed(db)
        db.collection("push_subs").rows.clear()
        db.collection("homeworks").rows["독서"] = {"deadline": "2026-11-24T22:00"}
        cfg = {"enabled": True, "kakao": True, "exclude": []}
        NOW[0] = datetime(2026, 11, 24, 22, 30)
        try:
            na.run_tick(False, cfg)
            NOW[0] = datetime(2026, 11, 25, 9, 0)                                   # 다음 날 아침에도 마감 지남 창 안
            na.run_tick(False, cfg)
        finally:
            NOW[0] = datetime(2026, 11, 24, 19, 10)
        late = sorted(k["name"] for k in sent["kakao"] if k["vars"]["진도"] == "과제 미제출 안내")
        self.assertEqual(late, ["김지수", "박서연"])                                   # 학생마다 한 번만(다음 날 또 안 감)

    def test_clinic_notice_is_sent_by_click(self):
        db, sent = setup()
        self.seed(db)
        db.collection("clinics").rows["c1"] = {"student_name": "박서연", "kind": "weekly", "weekday": 2, "time": "18:30"}
        db.collection("clinics").rows["c2"] = {"student_name": "김지수", "kind": "once", "date": "2026-11-25", "time": "16:00"}
        db.collection("clinics").rows["c3"] = {"student_name": "이퇴원", "kind": "once", "date": "2026-11-25", "time": "17:00"}
        rows = na.clinic_rows("2026-11-25")                                   # 수요일
        self.assertEqual([(r["name"], r["time"], r["sent"]) for r in rows], [("김지수", "16:00", ""), ("박서연", "18:30", "")])
        r = na.send_clinic_notice([{"name": "박서연", "date": "2026-11-25", "time": "18:30"},
                                   {"name": "이하늘X", "date": "2026-11-25", "time": "18:00"},       # 명단에 없음
                                   {"name": "김지수", "date": "2026-11-27", "time": "17:10"}],       # 등록 일정과 달라도 보냄
                                  push=True)
        self.assertEqual([(k["name"], k["kind"], k["vars"]["진도"]) for k in sent["kakao"]],
                         [("박서연", "알림장", "클리닉 일정 안내"), ("김지수", "알림장", "클리닉 일정 안내")])
        self.assertIn("📅 11월 25일(수) 18시 30분", sent["kakao"][0]["vars"]["알림장"])
        self.assertIn("📅 11월 27일(금) 17시 10분", sent["kakao"][1]["vars"]["알림장"])
        self.assertIn("클리닉 등원", sent["kakao"][0]["vars"]["알림장"])
        self.assertEqual((r["sent"], r["skipped"], r["pushed"]), (["박서연", "김지수"], ["이하늘X"], ["박서연", "김지수"]))
        self.assertEqual(sent["push"][0][1], "🩺 클리닉 일정 안내")
        self.assertTrue([x for x in na.clinic_rows("2026-11-25") if x["name"] == "박서연"][0]["sent"])   # 보냄 표시
        self.assertFalse(na.send_clinic_notice([{"name": "박서연", "date": "2026-11-25", "time": "25:00"}])["success"])
        self.assertFalse(na.send_clinic_notice([])["success"])

    def test_students_grouped_by_class_for_clinic(self):
        db, _ = setup()
        self.seed(db)
        db.collection("students").rows["최반없"] = {}
        got = na.student_classes()
        self.assertEqual(got["students"], ["김지수", "박서연", "최반없"])
        self.assertEqual(got["classes"], [{"name": "고2A", "students": ["김지수", "박서연"]},
                                          {"name": "반 없음", "students": ["최반없"]}])     # 퇴원생 빠짐, 반 없음은 맨 뒤

    def test_tick_does_not_nudge_clinic_automatically(self):
        att = [{"name": "박서연", "presentDates": [], "clinicDates": []}]
        db, sent = setup(att)
        self.seed(db)
        db.collection("clinics").rows["c1"] = {"student_name": "박서연", "kind": "weekly", "weekday": 1, "time": "18:00"}
        r = na.run_tick(False, {"enabled": True, "kakao": True, "exclude": []})
        keys = [i["key"] for p in r["planned"] for i in p["items"]]
        self.assertFalse([k for k in keys if k.startswith("cl")])
        rows = {x["name"]: x for x in na.overview_rows(na.gather(NOW[0]))}
        self.assertIn("클리닉 미등원", rows["박서연"]["flags"])                    # 원장님 화면에는 그대로 보인다

    def test_leagues_by_class(self):
        db, _ = setup()
        lg = na.leagues([{"name": "가", "class_name": "A"}, {"name": "나", "class_name": "A"}, {"name": "다", "class_name": "B"}],
                        "2026-W48", [{"week": "2026-W48", "student_name": "나", "xp": 40},
                                     {"week": "2026-W47", "student_name": "가", "xp": 99}])
        self.assertEqual(lg["A"]["top"], [{"rank": 1, "name": "나", "xp": 40}])
        self.assertEqual(lg["B"]["top"], [])


if __name__ == "__main__":
    unittest.main()


class HomeworkNoticeTests(unittest.TestCase):
    """2026-11-27: 원장님이 과제를 골라 안 낸 학생에게 숙제 카톡을 눌러서 보낸다."""

    def seed(self, db):
        st = db.collection("students")
        st.rows["박서연"] = {"class_name": "고2A"}
        st.rows["김지수"] = {"class_name": "고2A"}
        st.rows["이퇴원"] = {"class_name": "고2A", "withdrawn": True}
        hw = db.collection("homeworks")
        hw.rows["독서 3회"] = {"deadline": "2026-11-26T22:00"}
        hw.rows["문법 1"] = {"deadline": "2026-11-23 18:00", "kind": "clinic"}
        hw.rows["마감 없음"] = {"created_at": "2026-11-20 10:00:00"}
        hw.rows["옛날 마감 없음"] = {"created_at": "2026-09-01 10:00:00"}
        hw.rows["문법 0"] = {"deadline": "2026-11-20 18:00"}
        hw.rows["숨김"] = {"deadline": "2026-11-25", "hidden": True}
        hw.rows["오래된 것"] = {"deadline": "2026-09-01"}
        db.collection("reports").rows["r1"] = {"type": "과제 제출", "task_name": "독서 3회", "student_name": "박서연"}

    def test_rows_list_recent_homeworks_with_who_submitted(self):
        db, _ = setup()
        self.seed(db)
        rows = na.homework_rows(NOW[0])
        # 마감 전 → 마감일 없음(30일 안에 낸 것) → 마감 지남(최근에 지난 순)
        self.assertEqual([(r["title"], r["status"]) for r in rows],
                         [("독서 3회", "open"), ("마감 없음", "none"), ("문법 1", "passed"), ("문법 0", "passed")])
        hw = rows[0]
        self.assertEqual((hw["passed"], hw["dleft"], hw["missing"], hw["total"]), (False, "D-2", 1, 2))
        self.assertEqual([(s["name"], s["submitted"]) for s in hw["students"]], [("김지수", False), ("박서연", True)])
        self.assertEqual((rows[1]["dleft"], rows[1]["due"]), ("", ""))
        self.assertTrue(rows[2]["passed"])
        self.assertEqual(rows[2]["kind"], "clinic")

    def test_send_before_deadline_uses_due_notice_and_logs(self):
        db, sent = setup()
        self.seed(db)
        db.collection("settings").rows["nudge_config"] = {"penalty": "숙제 미제출 시 남아서 끝내고 귀가"}
        r = na.send_homework_notice("독서 3회", ["김지수", "김지수", "이퇴원"], push=True)
        self.assertTrue(r["success"])
        self.assertEqual((r["sent"], r["skipped"], r["kind"], r["pushed"]), (["김지수"], ["이퇴원"], "과제마감", ["김지수"]))
        v = sent["kakao"][0]["vars"]
        self.assertEqual((sent["kakao"][0]["kind"], v["진도"], v["과제"]), ("알림장", "과제 마감 안내", "독서 3회 (11월 26일 22시 마감)"))
        self.assertIn("[ 지키지 않으면 ]\n- 숙제 미제출 시 남아서 끝내고 귀가", v["알림장"])
        self.assertEqual(sent["push"][0][1], "📚 과제 마감 D-2")
        self.assertEqual(na.homework_rows(NOW[0])[0]["students"][0]["sent"], "19:10")      # 보낸 표시

    def test_send_after_deadline_uses_missing_notice(self):
        db, sent = setup()
        self.seed(db)
        r = na.send_homework_notice("문법 1", ["박서연"])
        self.assertEqual((r["kind"], r["pushed"]), ("미제출", []))
        self.assertEqual(sent["kakao"][0]["vars"]["진도"], "과제 미제출 안내")
        self.assertEqual(sent["push"], [])

    def test_send_refuses_unknown_homework_or_no_students(self):
        db, sent = setup()
        self.seed(db)
        self.assertFalse(na.send_homework_notice("없는 과제", ["박서연"])["success"])
        self.assertFalse(na.send_homework_notice("독서 3회", [])["success"])
        self.assertEqual(sent["kakao"], [])

    def test_send_homework_without_deadline(self):
        db, sent = setup()
        self.seed(db)
        db.collection("settings").rows["nudge_config"] = {"penalty": "2회 이상 반복되면 학부모 상담"}
        r = na.send_homework_notice("마감 없음", ["김지수"])
        self.assertEqual((r["success"], r["kind"]), (True, "과제안내"))
        v = sent["kakao"][0]["vars"]
        self.assertEqual((v["진도"], v["과제"]), ("과제 제출 안내", "마감 없음"))
        self.assertIn("📚 과제 제출 안내", v["알림장"])
        self.assertIn("'마감 없음'", v["알림장"])
        self.assertIn("[ 지키지 않으면 ]", v["알림장"])

    def test_send_uses_only_the_sentence_the_owner_picked(self):
        """2026-11-30: 원장님이 고른 문구만 카톡에 들어간다."""
        db, sent = setup()
        self.seed(db)
        db.collection("settings").rows["nudge_config"] = {"texts": {"hwd": [2]}}
        try:
            r = na.send_homework_notice("독서 3회", ["김지수"])
            self.assertTrue(r["success"])
            self.assertIn("국최 선생님이 '독서 3회' 기다리는 중", sent["kakao"][0]["vars"]["알림장"])
            cfg = na.load_config()
            self.assertEqual(cfg["texts"]["hwd"], [2])
            self.assertEqual(cfg["texts"]["hwlate"], [0, 1])          # 안 고른 종류는 모두
        finally:
            na.nd.set_texts({}, {})

    def test_send_uses_owner_written_sentence(self):
        db, sent = setup()
        self.seed(db)
        n = len(na.nd.TEXTS["hwd"][2])
        db.collection("settings").rows["nudge_config"] = {"texts": {"hwd": [n]}, "custom_texts": {"hwd": ["[이름] [숙제] 오늘 꼭!", "[연속일수]"], "pr19": ["[숙제]"]}}
        try:
            r = na.send_homework_notice("독서 3회", ["김지수"])
            self.assertTrue(r["success"])
            self.assertIn("지수야 독서 3회 오늘 꼭!", sent["kakao"][0]["vars"]["알림장"])
            cfg = na.load_config()
            self.assertEqual(cfg["custom_texts"]["pr19"], [])          # 쓸 수 없는 칸이 든 문구는 버린다
        finally:
            na.nd.set_texts({}, {})


class HomeworkBundleTests(unittest.TestCase):
    """2026-11-27: 숙제 여러 개를 골라 보내면 학생마다 안 낸 것만 모아 카톡 한 통."""

    def setUp(self):
        self.db, self.sent = setup()
        HomeworkNoticeTests.seed(None, self.db)

    def test_each_student_gets_one_message_with_only_missing_homework(self):
        r = na.send_homework_notice(["독서 3회", "문법 1", "마감 없음"], ["김지수", "박서연"])
        self.assertTrue(r["success"])
        self.assertEqual(len(self.sent["kakao"]), 2)                                   # 학생마다 한 통
        by = {k["name"]: k["vars"] for k in self.sent["kakao"]}
        self.assertEqual(by["김지수"]["과제"], "독서 3회 · 문법 1 · 마감 없음")
        self.assertIn("- 독서 3회 (11월 26일 22시 마감)\n- 문법 1 (마감 지남)\n- 마감 없음", by["김지수"]["알림장"])
        self.assertIn("아직 안 낸 숙제 3개", by["김지수"]["알림장"])
        self.assertEqual(by["박서연"]["과제"], "문법 1 · 마감 없음")                        # 낸 '독서 3회'는 빠짐
        self.assertEqual(by["박서연"]["진도"], "과제 제출 안내")
        self.assertEqual(r["sent_titles"]["박서연"], ["문법 1", "마감 없음"])
        logs = self.db.collection("hw_notice_log").rows
        self.assertEqual(len(logs), 5)                                                 # 학생 × 안 낸 숙제마다 보낸 표시

    def test_single_missing_falls_back_to_that_homework_wording(self):
        na.send_homework_notice(["독서 3회", "문법 1"], ["박서연"])
        self.assertEqual(self.sent["kakao"][0]["vars"]["진도"], "과제 미제출 안내")       # 문법 1 하나만 안 냄

    def test_student_who_submitted_everything_is_skipped(self):
        r = na.send_homework_notice(["독서 3회"], ["박서연"])
        self.assertFalse(r["success"])
        self.assertEqual(r["done"], ["박서연"])
        self.assertEqual(self.sent["kakao"], [])
