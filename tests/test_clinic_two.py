"""클리닉 1차 · 2차 답 함께 입력: 가르기 · 할 문제 · 요약 · 정답만 넣은 문제지."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import clinic as cl  # noqa: E402
import clinic_two as ct  # noqa: E402
import clinic_weak as cw  # noqa: E402

QS = [{"no": str(i), "answer": a} for i, a in enumerate(["2", "2", "1", "3", "5"], 1)]


class GradeTests(unittest.TestCase):
    def setUp(self):
        #        1번   2번        3번        4번         5번
        # 1차    맞음  틀림       틀림       맞음        빈칸(틀림)
        # 2차    맞음  맞음(시간) 틀림(읽기) 틀림(흔들림) 맞음(시간)
        self.g = ct.grade(QS, {"1": "2", "2": "4", "3": "2", "4": "3", "5": ""},
                          {"1": "2", "2": "2", "3": "4", "4": "1", "5": "5"}, "2026-12-22 10:00:00")

    def test_scores_are_separate_and_first_is_the_timed_try(self):
        self.assertEqual((self.g["first"]["wrong"], self.g["first"]["score"]), (["2", "3", "5"], 40))
        self.assertEqual((self.g["pass2"]["wrong"], self.g["pass2"]["score"]), (["3", "4"], 60))
        self.assertEqual(self.g["first"]["total"], 5)

    def test_three_kinds(self):
        self.assertEqual(self.g["kinds"], {"time": ["2", "5"], "read": ["3"], "shaky": ["4"]})

    def test_work_is_what_is_still_wrong_untimed_and_time_reason_is_auto(self):
        self.assertEqual(self.g["work"], ["3", "4"])
        self.assertEqual(self.g["reasons"], {"2": ct.TIME_REASON, "5": ct.TIME_REASON})
        self.assertIn(ct.TIME_REASON, cl.REASONS)

    def test_blank_second_answer_is_wrong_not_copied(self):
        g = ct.grade(QS[:1], {"1": "2"}, {})
        self.assertEqual(g["kinds"]["shaky"], ["1"])

    def test_work_nos_falls_back_to_first_wrong_for_old_runs(self):
        self.assertEqual(ct.work_nos({"first": {"wrong": ["1", "2"]}}), ["1", "2"])
        self.assertEqual(ct.work_nos({"first": {"wrong": ["1", "2"]}, "work": []}), [])
        self.assertEqual(ct.work_nos({}), [])

    def test_view_never_carries_answers(self):
        st = {"first": self.g["first"], "pass2": self.g["pass2"], "kinds": self.g["kinds"]}
        v = ct.view(st)
        self.assertEqual((v["score"], v["kinds"]["time"]), (60, ["2", "5"]))
        self.assertNotIn("answers", v)
        self.assertIsNone(ct.view({"first": {"wrong": []}}))


class FlowTests(unittest.TestCase):
    def _run(self, g, **more):
        st = {"first": g["first"], "pass2": g["pass2"], "kinds": g["kinds"], "work": g["work"], "reasons": g["reasons"], **more}
        return {"two_pass": True, "student_name": "미리보기", "cur": "main", "step": "reason", "path": ["main"], "sets": {"main": st}}

    def test_run_view_asks_reasons_only_for_second_try_wrongs(self):
        g = ct.grade(QS, {"1": "2", "2": "4", "3": "2", "4": "3", "5": ""}, {"1": "2", "2": "2", "3": "4", "4": "1", "5": "5"})
        v = cl.run_view("r1", self._run(g), {"sets": {"main": {"questions": QS}}})
        self.assertTrue(v["two_pass"])
        self.assertEqual([x["no"] for x in v["wrong_items"]], ["3", "4"])
        self.assertEqual(v["first"]["wrong"], ["2", "3", "5"])
        self.assertEqual(v["pass2"]["kinds"]["shaky"], ["4"])
        self.assertNotIn("answer", str(v["pass2"]))

    def test_retry_twin_and_ask_follow_work_list(self):
        g = ct.grade(QS, {"1": "2", "2": "4", "3": "2", "4": "3", "5": "5"}, {"1": "2", "2": "2", "3": "4", "4": "1", "5": "5"})
        st = self._run(g, second={"fixed": ["3"], "still": ["4"]})["sets"]["main"]
        self.assertEqual(cl.after_retry(st, {"questions": QS}), "ask")
        self.assertEqual(cl.ask_nos(st), ["4"])          # 4번은 1차에 맞았지만 2차에 틀려 다시 푼 문제

    def test_summary_and_weakness_use_first_try(self):
        g = ct.grade(QS, {"1": "2", "2": "4", "3": "2", "4": "3", "5": ""}, {"1": "2", "2": "2", "3": "4", "4": "1", "5": "5"})
        run = self._run(g, second={"fixed": ["3"], "still": ["4"]})
        run["sets"]["main"]["reasons"]["3"] = "개념을 몰랐어요"
        s = cl.summarize(run)
        self.assertIn("1차 40점 → 2차 60점", s)
        self.assertIn("시간이 모자랐던 문제 2", s)
        self.assertIn("2차에서도 틀린 2문제 중 다시 풀어 1문제 해결", s)
        got = cw.from_run({**run, "program_id": "p"})
        self.assertEqual(got["wrongs"], [2, 3, 5])        # 약점 분석은 1차(처음 풀이)에서 틀린 문항
        self.assertNotIn("4", got["reasons"])

    def test_old_single_answer_run_is_unchanged(self):
        run = {"cur": "main", "step": "reason", "path": ["main"],
               "sets": {"main": {"first": {"wrong": ["2"], "score": 80, "correct": 4, "total": 5}, "second": {"fixed": ["2"], "still": []}}}}
        v = cl.run_view("r", run, {"sets": {"main": {"questions": QS}}})
        self.assertFalse(v["two_pass"])
        self.assertIsNone(v["pass2"])
        self.assertEqual([x["no"] for x in v["wrong_items"]], ["2"])
        self.assertEqual(cl.summarize(run), "1단계 문제 80점(틀린 1문제 중 다시 풀어 1문제 해결)")

    def test_level_is_decided_by_first_try(self):
        g = ct.grade(QS, {"1": "2", "2": "4", "3": "2", "4": "3", "5": ""}, {n: q["answer"] for n, q in zip("12345", QS)})
        run = self._run(g)
        nxt, why = cl.decide_next(run, {"pass_score": 70, "sets": {"main": {}, "low": {"questions": QS}, "high": {"questions": QS}}})
        self.assertEqual(nxt, "low")
        self.assertIn("1차 점수 40점", why)


class AnswersOnlyTests(unittest.TestCase):
    def test_plain_answer_lines(self):
        self.assertEqual(ct.answers_only("정답 ②②①③"), ["2", "2", "1", "3"])
        self.assertEqual(ct.answers_only("2 2 1 3"), ["2", "2", "1", "3"])
        self.assertEqual(ct.answers_only("[정답표]\n1번 ② 2번 ② 3번 ①\n4번 ③"), ["2", "2", "1", "3"])
        self.assertEqual(ct.answers_only("1. 2  2. 5, 3) 1"), ["2", "5", "1"])

    def test_real_question_text_is_not_mistaken(self):
        self.assertIsNone(ct.answers_only("1. 윗글의 내용과 일치하는 것은?\n① 가 ② 나 ③ 다 ④ 라 ⑤ 마\n[정답] ②"))
        self.assertIsNone(ct.answers_only(""))
        self.assertIsNone(ct.answers_only("1번 ② 3번 ①"))          # 번호가 건너뛰면 받지 않는다
        self.assertIsNone(ct.answers_only("정답 6 7"))

    def test_build_set_makes_answer_only_questions_without_ai(self):
        cl.H["safe_generate"] = lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI를 부르면 안 된다"))
        s = cl.build_set("정답 ②②①③", "focus")
        self.assertEqual([(q["no"], q["answer"]) for q in s["questions"]], [("1", "2"), ("2", "2"), ("3", "1"), ("4", "3")])
        self.assertEqual((s["total"], s["written"], s["no_answer"]), (4, [], []))
        self.assertTrue(all(q["hint"] for q in s["questions"]))
        prog = {"sets": {"main": s}}
        self.assertFalse(cw.need_tags(prog))                # 문제 글이 없으니 유형 붙이기(AI)도 하지 않는다
        self.assertEqual(cw.tag_items(prog), [])


if __name__ == "__main__":
    unittest.main()


# ── 서버 주소까지: 등원 → 1차 · 2차 답 → 이유 → 다시 풀기 → 마침 ─────────────
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from tests.test_nudge_api import DB, Coll, Doc  # noqa: E402


class _Coll(Coll):
    def add(self, data):
        i = f"auto{len(self.rows)}"
        self.rows[i] = dict(data)
        return None, Doc(self, i)

    def document(self, id=None):
        return Doc(self, id or f"new{len(self.rows)}")


class _DB(DB):
    def collection(self, name):
        return self.c.setdefault(name, _Coll())


def _client(two_pass=True, twins=False):
    db, sent = _DB(), {"reports": [], "tg": [], "xp": []}
    cl.H.clear()
    app = FastAPI()
    cl.register(app, {"db": lambda: db, "verify_admin": lambda tok=None: True, "is_preview": lambda n: False,
                      "student_targeting_info": lambda n: {"subjects": ["korean"], "classes": {"korean": "고3 올패스 A"}},
                      "save_report": sent["reports"].append, "send_telegram_message": sent["tg"].append,
                      "send_push_to_student": lambda *a: 1, "add_xp": lambda n, a: sent["xp"].append((n, a)),
                      "qna_coll": "qna_posts"})
    db.collection("settings").document(cl.CONFIG_DOC).set({"kiosk_code": "k1234"})
    db.collection("students").document("김로지").set({"school": "미사고", "grade": "고3"})
    db.collection(cl.PROGRAMS_COLL).document("p1").set({
        "title": "고3 문학 1주", "active": True, "two_pass": two_pass, "pass_score": 70, "class_names": ["고3 올패스 A"],
        "sets": {"main": {"pdf_url": "/uploads/a.pdf", **ct.answer_set(["2", "2", "1", "3", "5"])}}})
    return TestClient(app), db, sent


def _post(c, path, **body):
    r = c.post(path, json={"code": "k1234", "student_name": "김로지", **body})
    assert r.status_code == 200, r.text
    return r.json()


class KioskTwoPassTests(unittest.TestCase):
    A1 = {"1": "2", "2": "4", "3": "2", "4": "3", "5": ""}       # 1차: 2 · 3 · 5번 틀림
    A2 = {"1": "2", "2": "2", "3": "4", "4": "1", "5": "5"}      # 2차: 3 · 4번 틀림

    def test_whole_flow(self):
        c, db, sent = _client()
        st = _post(c, "/api/clinic/kiosk/state")
        self.assertTrue(st["program"]["two_pass"])
        run = _post(c, "/api/clinic/kiosk/start")["run"]
        self.assertTrue(run["two_pass"])
        self.assertEqual(run["step"], "solve")
        run = _post(c, "/api/clinic/kiosk/answer", answers=self.A1, answers2=self.A2)["run"]
        self.assertEqual(run["step"], "reason")
        self.assertEqual((run["first"]["score"], run["pass2"]["score"]), (40, 60))
        self.assertEqual(run["pass2"]["kinds"], {"time": ["2", "5"], "read": ["3"], "shaky": ["4"]})
        self.assertEqual([x["no"] for x in run["wrong_items"]], ["3", "4"])
        self.assertNotIn('"answer"', str(run).replace("'", '"'))          # 정답은 학생 화면에 보내지 않는다
        bad = _post(c, "/api/clinic/kiosk/reasons", reasons={"3": "개념을 몰랐어요"})
        self.assertFalse(bad["success"])                                  # 4번 이유도 골라야 한다
        run = _post(c, "/api/clinic/kiosk/reasons", reasons={"3": "개념을 몰랐어요", "4": "선지를 잘못 읽었어요"})["run"]
        self.assertEqual(run["step"], "hint")
        self.assertTrue(all(x["hint"] for x in run["wrong_items"]))
        run = _post(c, "/api/clinic/kiosk/answer", answers={"3": "1", "4": "2"})["run"]
        self.assertEqual(run["second"], {"fixed": ["3"], "still": ["4"]})
        self.assertEqual(run["step"], "ask")
        self.assertEqual([x["no"] for x in run["still_items"]], ["4"])
        run = _post(c, "/api/clinic/kiosk/ask")["run"]
        self.assertEqual(run["step"], "next")
        self.assertIn("1차 점수 40점", run["next_why"])
        done = _post(c, "/api/clinic/kiosk/next")
        self.assertTrue(done["finished"])
        saved = list(db.collection(cl.RUNS_COLL).rows.values())[0]
        main = saved["sets"]["main"]
        self.assertEqual(main["reasons"], {"2": ct.TIME_REASON, "5": ct.TIME_REASON, "3": "개념을 몰랐어요", "4": "선지를 잘못 읽었어요"})
        rep = sent["reports"][0]
        self.assertEqual((rep["score"], rep["wrongs"]), (40, [2, 3, 5]))  # 기록 · 약점 분석은 1차
        self.assertIn("1차 40점 → 2차 60점", rep["clinic_summary"])
        q = list(db.collection("qna_posts").rows.values())[0]["text"]
        self.assertIn("1차 답 3 · 2차 답 1 → 다시 고른 답 2", q)     # 4번: 1차 ③(맞음) · 2차 ①

    def test_all_fixed_in_second_try_skips_reasons(self):
        c, db, sent = _client()
        _post(c, "/api/clinic/kiosk/start")
        run = _post(c, "/api/clinic/kiosk/answer", answers=self.A1, answers2={"1": "2", "2": "2", "3": "1", "4": "3", "5": "5"})["run"]
        self.assertEqual(run["step"], "next")
        self.assertEqual((run["first"]["wrong"], run["pass2"]["wrong"], run["wrong_items"]), (["2", "3", "5"], [], []))

    def test_old_screen_without_second_answers_is_refused_not_misgraded(self):
        c, db, sent = _client()
        _post(c, "/api/clinic/kiosk/start")
        r = _post(c, "/api/clinic/kiosk/answer", answers=self.A1)
        self.assertFalse(r["success"])
        self.assertEqual(list(db.collection(cl.RUNS_COLL).rows.values())[0]["step"], "solve")

    def test_program_without_two_pass_grades_one_answer_as_before(self):
        c, db, sent = _client(two_pass=False)
        run = _post(c, "/api/clinic/kiosk/start")["run"]
        self.assertFalse(run["two_pass"])
        run = _post(c, "/api/clinic/kiosk/answer", answers=self.A1, answers2=self.A2)["run"]
        self.assertIsNone(run["pass2"])
        self.assertEqual([x["no"] for x in run["wrong_items"]], ["2", "3", "5"])

    def test_admin_can_switch_and_runs_show_both_scores(self):
        c, db, sent = _client(two_pass=False)
        r = c.post("/api/admin/clinic/programs/update", json={"id": "p1", "two_pass": True}, headers={"x-admin-token": "t"})
        self.assertTrue(r.json()["success"])
        self.assertTrue(db.collection(cl.PROGRAMS_COLL).rows["p1"]["two_pass"])
        self.assertTrue(c.get("/api/admin/clinic/programs", headers={"x-admin-token": "t"}).json()["rows"][0]["two_pass"])
        _post(c, "/api/clinic/kiosk/start")
        _post(c, "/api/clinic/kiosk/answer", answers=self.A1, answers2=self.A2)
        row = c.get("/api/admin/clinic/runs", headers={"x-admin-token": "t"}).json()["rows"][0]["sets"][0]
        self.assertEqual((row["score"], row["pass2"]["score"], row["pass2"]["kinds"]["shaky"]), (40, 60, ["4"]))

    def test_admin_form_takes_answers_only_text_and_switch(self):
        c, db, sent = _client(two_pass=False)
        cl.H["save_bytes"] = lambda raw, name, folder, ctype: f"/uploads/{folder}/{name}"
        cl.H["safe_generate"] = lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI를 부르면 안 된다"))
        r = c.post("/api/admin/clinic/programs", headers={"x-admin-token": "t"},
                   data={"title": "고2 문학 1주", "class_names": '["고2 올패스"]', "two_pass": "1", "main_text": "정답 ②②①③"},
                   files={"main_pdf": ("w1.pdf", b"%PDF-1.4 test", "application/pdf")}).json()
        self.assertTrue(r["success"], r)
        self.assertEqual(r["report"]["main"]["graded"], 4)
        p = db.collection(cl.PROGRAMS_COLL).rows[r["id"]]
        self.assertTrue(p["two_pass"])
        self.assertEqual([q["answer"] for q in p["sets"]["main"]["questions"]], ["2", "2", "1", "3"])
        # 고칠 때 two_pass 를 보내지 않으면(예전 화면) 그대로 둔다
        r2 = c.post("/api/admin/clinic/programs", headers={"x-admin-token": "t"},
                    data={"id": r["id"], "title": "고2 문학 1주", "class_names": '["고2 올패스"]'}).json()
        self.assertTrue(r2["success"], r2)
        self.assertTrue(db.collection(cl.PROGRAMS_COLL).rows[r["id"]]["two_pass"])

    def test_hint_sheet_lists_only_second_try_wrongs(self):
        c, db, sent = _client()
        _post(c, "/api/clinic/kiosk/start")
        _post(c, "/api/clinic/kiosk/answer", answers=self.A1, answers2=self.A2)
        _post(c, "/api/clinic/kiosk/reasons", reasons={"3": "개념을 몰랐어요", "4": "선지를 잘못 읽었어요"})
        rid, run = list(db.collection(cl.RUNS_COLL).rows.items())[0]
        heads = [l[0] for l in cl.hint_lines(run, db.collection(cl.PROGRAMS_COLL).rows["p1"], "main") if l[0].endswith(")") and "번" in l[0][:4]]
        self.assertEqual([h[:2] for h in heads], ["3번", "4번"])
        self.assertTrue(cl.build_hint_pdf(run, db.collection(cl.PROGRAMS_COLL).rows["p1"], "main").startswith(b"%PDF"))
