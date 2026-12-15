"""수업 질문 · 시험지 촬영 · 학부모 리포트(assist_api)와 조교 역할(admin_roles)."""
import os
import sys
import unittest
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import admin_roles as ar  # noqa: E402
import assist_api as aa  # noqa: E402
from tests import test_nudge_api as fake  # noqa: E402

NOW = [datetime(2026, 12, 19, 15, 0)]


class Query(fake.Query):
    def where(self, field, op, val):
        ops = {"==": lambda a: a == val, ">=": lambda a: a is not None and str(a) >= str(val),
               "<": lambda a: a is not None and str(a) < str(val)}
        prev = self.f
        return Query(self.coll, lambda r: (prev is None or prev(r)) and ops[op](r.get(field)))

    def limit(self, n):
        return self


class Coll(Query):
    def __init__(self):
        self.rows = {}
        self.n = 0
        Query.__init__(self, self)

    def document(self, id=None):
        if id is None:
            self.n += 1
            id = f"d{self.n}"
        return Doc(self, id)


class Doc(fake.Doc):
    def delete(self):
        self.coll.rows.pop(self.id, None)


class DB:
    def __init__(self):
        self.c = {}

    def collection(self, name):
        return self.c.setdefault(name, Coll())


TOKENS = {"t-owner": "원장님", "t-asst": "조교1", "t-admin": "실장"}
ROLES = {"원장님": "owner", "조교1": "assistant", "실장": "admin"}


def build():
    db = DB()
    db.collection("students").rows.update({
        "박서연": {"class_name": "올패스A"}, "김민준": {"class_name": "올패스A"},
        "이하늘": {"class_name": "올패스A"}, "정다온": {"class_name": "올패스B"},
    })
    db.collection("quizzes").rows["어휘 퀴즈"] = {
        "title": "어휘 퀴즈", "subject": "", "created_at": "2026-12-10",
        "questions": [{"answer": "3", "explanation": "3문단의 근거로 ③.", "tag": "어휘"},
                      {"answer": "2", "explanation": ""}]}
    db.collection("exams").rows["12월 모의고사"] = {
        "title": "12월 모의고사", "created_at": "2026-12-12", "ans_pdf_url": "/uploads/exams/ans.pdf",
        "exam_data": '{"questions":[{"ans":4},{"ans":1}]}', "explanations": {}}
    log = {"tg": [], "push": [], "deleted": []}
    reports = []

    def latest(title, typ):
        out = {}
        for r in reports:
            if r["task_name"] == title and r["type"] == typ:
                out[r["student_name"]] = r
        return out

    aa.H.clear()
    hooks, wd = {}, []
    app = FastAPI()

    def verify_admin(x_admin_token: str = fake_header()):
        if x_admin_token not in TOKENS:
            from fastapi import HTTPException
            raise HTTPException(status_code=401)
        return True

    def tv(subj, tc, n, info=None):
        return not tc or db.collection("students").rows.get(n, {}).get("class_name") in tc

    aa.register(app, {
        "db": lambda: db, "sanitize_doc_id": lambda v: v.replace("/", "_"), "now_kst": lambda: NOW[0],
        "verify_admin": verify_admin, "resolve_admin_token": lambda t: TOKENS.get(t),
        "admin_role_of": lambda n: ROLES.get(n, "admin"),
        "targeting_info_from": lambda d: {"classes": {"korean": d.get("class_name", "")},
                                          "all_classes": [d.get("class_name")] if d.get("class_name") else []},
        "task_visible_to_student": tv, "task_target_classes": lambda v: v.get("target_classes") or [],
        "explanations_for": lambda k, t: ({str(i + 1): q["explanation"] for i, q in
                                           enumerate(db.collection("quizzes").rows.get(t, {}).get("questions", []))
                                           if q.get("explanation")} if k == "quiz" else
                                          dict(db.collection("exams").rows.get(t, {}).get("explanations") or {})),
        "qmeta_for": lambda k, t: ({str(i + 1): {"tag": q.get("tag", "")} for i, q in
                                    enumerate(db.collection("quizzes").rows.get(t, {}).get("questions", []))}
                                   if k == "quiz" else {}),
        "class_roster": lambda c: sorted(n for n, v in db.collection("students").rows.items()
                                         if v.get("class_name") == c and not v.get("withdrawn")),
        "save_bytes": lambda data, fn, folder, ct: f"/uploads/{folder}/{fn}",
        "send_telegram_message": lambda t: log["tg"].append(t),
        "send_push_to_student": lambda *a: log["push"].append(a),
        "latest_reports": latest, "score_text": lambda r: f"{r['score']}/{r['total_score']}",
        "score_pct": lambda r: r["score"] / r["total_score"] * 100,
        "delete_upload": lambda u: log["deleted"].append(u),
        "qna_hooks": hooks, "withdraw_hooks": wd,
    })
    return TestClient(app), db, log, reports, hooks, wd


def fake_header():
    from fastapi import Header
    return Header(None)


A = {"x-admin-token": "t-asst"}
O = {"x-admin-token": "t-owner"}


def write(c, student, no="1", kind="내용", **kw):
    body = {"student": student, "topic": "quiz", "title": "어휘 퀴즈", "no": no, "kind": kind,
            "student_answer": "②", "student_reason": "2문단이 근거라서", "blocked_line": "'반어적 표현' 부분"}
    body.update(kw)
    return c.post("/api/admin/assist/questions", json=body, headers=A)


class RoleTests(unittest.TestCase):
    def test_assistant_menu_allowlist(self):
        ok = ar.assistant_allowed
        self.assertTrue(ok("GET", "/api/admin/overview"))
        self.assertTrue(ok("GET", "/api/admin/homework_grid"))
        self.assertTrue(ok("POST", "/api/admin/clinic/runs"))
        self.assertTrue(ok("GET", "/api/admin/explanations"))
        self.assertTrue(ok("POST", "/api/admin/assist/questions/x/action"))
        # 닫는 메뉴: 상담 · 입결 · 퇴원 · 계정 · AI 원칙 · 공지 · 카톡 · 해설 고치기 · 원장님 답변
        for m, p in [("GET", "/api/admin/counsel/박서연"), ("GET", "/api/admin/univ_table"),
                     ("POST", "/api/admin/student/withdraw"), ("POST", "/api/admin/admins"),
                     ("POST", "/api/admin/change_password"), ("POST", "/api/admin/ai_guidelines"),
                     ("POST", "/api/admin/board"), ("POST", "/api/admin/kakao/notice"),
                     ("POST", "/api/admin/explanations"), ("POST", "/api/admin/overview"),
                     ("POST", "/api/admin/assist/questions/x/answer"), ("POST", "/api/admin/assist/config"),
                     ("POST", "/api/admin/assist/devices"), ("POST", "/api/qna/abc/share"),
                     ("GET", "/api/admin/reportsx")]:
            self.assertFalse(ok(m, p), (m, p))

    def test_role_of_doc(self):
        self.assertEqual(ar.normalize_role({"is_owner": True}), "owner")
        self.assertEqual(ar.normalize_role({"role": "assistant"}), "assistant")
        self.assertEqual(ar.normalize_role({}), "admin")
        calls = []
        rc = ar.RoleCache(lambda n: calls.append(n) or {"role": "assistant"})
        self.assertEqual((rc.get("조교1"), rc.get("조교1")), ("assistant", "assistant"))
        self.assertEqual(calls, ["조교1"])


class QuestionTests(unittest.TestCase):
    def test_required_fields_for_content_question(self):
        build()
        self.assertIn("문제 번호", aa.check_question({"topic": "", "kind": "내용"})["error"])
        e = aa.check_question({"topic": "quiz", "kind": "내용", "qnum": "3", "student_answer": "②"})["error"]
        self.assertIn("이유", e)
        self.assertIn("이해되지 않는 문장", e)
        ok = aa.check_question({"topic": "quiz", "kind": "", "qnum": "3", "student_answer": "②",
                                "student_reason": "근거", "blocked_line": "이 문장"})
        self.assertEqual((ok["fields"]["flow"], ok["fields"]["kind"]), ("wait", "내용"))
        # 생활 질문은 세 칸이 없어도 된다. 예전 자유 질문은 흐름에 올리지 않는다.
        self.assertEqual(aa.check_question({"kind": "생활"})["fields"]["kind"], "생활")
        self.assertEqual(aa.check_question({"topic": "clinic"}), {})

    def test_assistant_flow_to_principal_and_report(self):
        c, db, log, reports, hooks, _ = build()
        self.assertEqual(write(c, "박서연", student_reason="").status_code, 400)
        q = write(c, "박서연").json()["question"]
        self.assertEqual((q["flow"], q["class_name"], q["item"]), ("wait", "올패스A", "퀴즈 어휘 퀴즈 1번"))
        sol = c.get(f"/api/admin/assist/questions/{q['id']}/solution", headers=A).json()["solution"]
        self.assertEqual((sol["answer"], sol["explanation"], sol["found"]), ("③", "3문단의 근거로 ③.", True))
        # 해설로 해결
        r = c.post(f"/api/admin/assist/questions/{q['id']}/action", json={"action": "solved"}, headers=A).json()
        self.assertEqual((r["question"]["flow"], r["question"]["result"]), ("done", aa.RESULT_SOLVED))
        self.assertEqual(r["question"]["shown_solution"]["answer"], "③")
        # 해설 봐도 모름: 막힌 문장이 있어야 넘어간다
        q2 = write(c, "김민준").json()["question"]
        r = c.post(f"/api/admin/assist/questions/{q2['id']}/action", json={"action": "unclear"}, headers=A).json()
        self.assertEqual(r["question"]["flow"], "principal")
        self.assertEqual(r["question"]["assistant_block"], "'반어적 표현' 부분")
        # 같은 문항 3명째 → 알림
        q3 = write(c, "이하늘").json()["question"]
        self.assertTrue(any("3명" in t for t in log["tg"]))
        board = c.get("/api/admin/assist/board", headers=A).json()
        self.assertEqual(board["dups"], [{"item": "퀴즈 어휘 퀴즈 1번", "count": 3}])
        self.assertEqual(board["counts"]["principal"], 1)
        # 조교는 답하지 못한다(서버에서 한 번 더 막음)
        self.assertEqual(c.post(f"/api/admin/assist/questions/{q2['id']}/answer", json={"text": "x"}, headers=A).status_code, 403)
        r = c.post(f"/api/admin/assist/questions/{q2['id']}/answer", json={"text": "반어는 겉과 속이 반대인 표현이에요."},
                   headers=O).json()
        self.assertEqual(r["result"], aa.RESULT_ANSWERED)
        self.assertEqual(log["push"][0][0], "김민준")
        self.assertEqual(db.collection("qna_posts").rows[q2["id"]]["answers"][0]["text"], "반어는 겉과 속이 반대인 표현이에요.")
        # 다음 수업에서 답변
        r = c.post(f"/api/admin/assist/questions/{q3['id']}/action", json={"action": "unclear"}, headers=A)
        c.post(f"/api/admin/assist/questions/{q3['id']}/answer", json={"later": True}, headers=O)
        self.assertEqual(db.collection("qna_posts").rows[q3["id"]]["result"], aa.RESULT_LATER)

        # 리포트: 상담 질문 · 다른 학생 정보는 빠지고, 반 평균만
        write(c, "김민준", kind="상담", topic="", no="", student_answer="", student_reason="", blocked_line="",
              memo="그만두고 싶대요")
        reports += [{"student_name": "김민준", "task_name": "어휘 퀴즈", "type": "타임어택 퀴즈", "score": 6,
                     "total_score": 10, "wrongs": [1, 2], "submitted_at": "2026-12-19 14:00:00"},
                    {"student_name": "박서연", "task_name": "어휘 퀴즈", "type": "타임어택 퀴즈", "score": 10,
                     "total_score": 10, "wrongs": [], "submitted_at": "2026-12-19 14:00:00"}]
        db.collection("reports").rows.update({f"r{i}": r for i, r in enumerate(reports)})
        rep = c.get("/api/admin/assist/report", params={"name": "김민준", "date": "2026-12-19"}, headers=O).json()["report"]
        self.assertEqual(rep["results"][0]["class_average"], 80.0)
        self.assertEqual(rep["results"][0]["passed"], False)
        self.assertEqual(rep["results"][0]["wrong"], [{"no": "1", "tag": "어휘"}, {"no": "2", "tag": ""}])
        self.assertEqual([(x["where"], x["result"]) for x in rep["questions"]], [("퀴즈 어휘 퀴즈 1번", aa.RESULT_ANSWERED)])
        self.assertIn("반어는", rep["questions"][0]["answer"])
        self.assertNotIn("박서연", str(rep))
        # 주소: 추측할 수 없고 30일 뒤 닫힌다
        url = c.post("/api/admin/assist/report_link", json={"name": "김민준", "date": "2026-12-19"}, headers=O).json()["url"]
        token = url.split("#t=")[1]
        self.assertGreaterEqual(len(token), 20)
        self.assertEqual(c.post("/api/admin/assist/report_link", json={"name": "김민준", "date": "2026-12-19"},
                                headers=O).json()["url"], url)
        self.assertEqual(c.get(f"/api/report/{token}").json()["report"]["name"], "김민준")
        self.assertEqual(c.get("/api/report/short").status_code, 404)
        NOW[0] = datetime(2027, 1, 20, 9, 0)
        try:
            self.assertEqual(c.get(f"/api/report/{token}").status_code, 410)
        finally:
            NOW[0] = datetime(2026, 12, 19, 15, 0)

    def test_needs_solution_list_and_also_explain(self):
        c, db, _, _, _, _ = build()
        q = write(c, "박서연", no="2").json()["question"]
        r = c.post(f"/api/admin/assist/questions/{q['id']}/action",
                   json={"action": "none", "blocked_line": "해설이 없어요"}, headers=A).json()
        self.assertEqual(r["question"]["flow"], "principal")
        items = c.get("/api/admin/assist/needs_solution", headers=O).json()["items"]
        self.assertEqual([(i["item"], i["students"]) for i in items], [("퀴즈 어휘 퀴즈 2번", ["박서연"])])
        r = c.post(f"/api/admin/assist/questions/{q['id']}/answer",
                   json={"text": "②는 문맥상 바꿔 쓸 수 있어요.", "also_explain": True}, headers=O).json()
        self.assertEqual(r["saved_to"], "어휘 퀴즈 2번")
        self.assertEqual(c.get("/api/admin/assist/needs_solution", headers=O).json()["items"], [])

    def test_exam_whole_file_and_student_task_list(self):
        c, db, _, _, _, _ = build()
        sol = aa.solution_for("exam", "12월 모의고사", "1")
        self.assertEqual((sol["answer"], sol["found"], sol["file"]), ("④", False, "/uploads/exams/ans.pdf"))
        tasks = c.get("/api/assist/tasks", params={"student_name": "박서연"}).json()["tasks"]
        self.assertEqual({(t["topic"], t["count"]) for t in tasks}, {("quiz", 2), ("exam", 2)})


class PhotoTests(unittest.TestCase):
    def test_tablet_only_for_assistant_counts_and_withdraw(self):
        c, db, log, _, _, wd = build()
        img = {"file": ("a.jpg", b"\xff\xd8jpeg", "image/jpeg")}
        form = {"student": "박서연", "topic": "exam", "title": "12월 모의고사", "class_name": "올패스A"}
        self.assertEqual(c.post("/api/admin/assist/photos", data=form, files=img, headers=A).status_code, 403)
        self.assertEqual(c.post("/api/admin/assist/devices", json={}, headers=A).status_code, 403)
        key = c.post("/api/admin/assist/devices", json={"name": "1번 태블릿"}, headers=O).json()["key"]
        h = {**A, "x-device-key": key}
        r = c.post("/api/admin/assist/photos", data=form, files=img, headers=h).json()
        self.assertEqual((r["photo"]["page"], r["photo"]["taken_by"], r["photo"]["expires_at"]), (1, "조교1", "2027-03-19"))
        r = c.post("/api/admin/assist/photos", data=form, files=img, headers=h).json()
        self.assertEqual(r["count"], 2)
        ro = c.get("/api/admin/assist/photos/roster", params={"class_name": "올패스A", "topic": "exam",
                                                               "title": "12월 모의고사"}, headers=h).json()
        self.assertEqual(ro["missing"], 2)
        self.assertEqual({s["name"]: s["count"] for s in ro["students"]}, {"김민준": 0, "박서연": 2, "이하늘": 0})
        self.assertTrue(ro["device_ok"])
        # 리포트에 사진이 들어가고, 퇴원하면 바로 지운다
        rep = aa.report_payload("박서연", "2026-12-19")
        self.assertEqual(len(rep["photos"]), 2)
        wd[0]("박서연")
        self.assertEqual(db.collection(aa.PHOTOS).rows, {})
        self.assertEqual(len(log["deleted"]), 2)

    def test_expired_photos_are_purged(self):
        c, db, log, _, _, _ = build()
        db.collection(aa.PHOTOS).rows.update({
            "old": {"student": "박서연", "topic": "exam", "title": "x", "url": "/uploads/exam_photos/o.jpg",
                    "expires_at": "2026-12-01"},
            "new": {"student": "박서연", "topic": "exam", "title": "x", "url": "/uploads/exam_photos/n.jpg",
                    "expires_at": "2027-03-01"}})
        self.assertEqual(aa.purge_photos(), 1)
        self.assertEqual(list(db.collection(aa.PHOTOS).rows), ["new"])

    def test_report_var_only_when_configured(self):
        c, db, _, _, _, _ = build()
        self.assertEqual(aa.report_var_for("박서연"), {})
        r = c.post("/api/admin/assist/config", json={"report_var": "리포트", "retention_days": 60,
                                                      "pass_percent": 70, "report_base": "https://logyedu.co.kr/report.html"},
                   headers=O).json()
        self.assertEqual((r["report_var"], r["retention_days"]), ("리포트", 60))
        self.assertEqual(c.post("/api/admin/assist/config", json={"report_var": "x"}, headers=A).status_code, 403)
        v = aa.report_var_for("박서연")
        self.assertTrue(v["리포트"].startswith("https://logyedu.co.kr/report.html#t="))


if __name__ == "__main__":
    unittest.main()
