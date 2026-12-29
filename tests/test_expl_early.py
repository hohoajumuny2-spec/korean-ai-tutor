"""미리 낸 학생에게 해설 열어 주기: 워크북만 · 낸 학생만 · 연 뒤에는 답을 못 고친다."""
import fastapi
from fastapi.testclient import TestClient

import expl_early as ee
from test_class_ask import DB

WB = {"title": "가상 워크북 DAY 5", "workbook": True, "deadline": "2099-01-01T23:59", "answers": ["1", "2"],
      "explanations": {"1": "가상 해설 1번", "2": "가상 해설 2번"}, "qmeta": {"1": {"tag": "가상 유형", "summary": "가상 요약"}}}
PLAIN = dict(WB, title="가상 보통 과제", workbook=False)


def test_rules():
    assert ee.can_open(WB, {}, True)                       # 마감 전 · 워크북 · 냄 · 아직 안 엶
    assert not ee.can_open(WB, None, True)                 # 아직 안 냄
    assert not ee.can_open(WB, {}, False)                  # 마감이 지나면 그냥 열려 있다
    assert not ee.can_open(PLAIN, {}, True)                # 워크북이 아닌 과제
    assert not ee.can_open(dict(WB, two_pass=True), {}, True)
    assert not ee.can_open({"workbook": True}, {}, True)   # 볼 해설이 없다
    assert not ee.can_open(WB, {ee.FIELD: "2026-12-29 10:00:00"}, True)
    assert ee.locked_for(WB, {}, True) and ee.locked_for(WB, None, True)
    assert not ee.locked_for(WB, {ee.FIELD: "x"}, True) and not ee.locked_for(WB, {}, False)
    assert ee.locked_for(PLAIN, {ee.FIELD: "x"}, True)     # 워크북이 아니면 표시가 있어도 잠근다
    assert ee.edit_blocked(WB, {ee.FIELD: "x"}, True)
    assert not ee.edit_blocked(WB, {ee.FIELD: "x"}, False) and not ee.edit_blocked(WB, {}, True)


def _app(db, locked=True):
    app = fastapi.FastAPI()
    hws = {h["title"]: h for h in (WB, PLAIN)}

    def find(name, title, kind):
        for rid, r in db.store.get("reports", {}).items():
            if r.get("student_name") == name and r.get("task_name") == title and r.get("type") == kind:
                return rid, r
        return None, {}
    ee.register(app, {"db": lambda: db, "is_preview": lambda n: n == "원장님(체험)", "find_report": find,
                      "homework_doc": lambda t: hws.get(t, {}), "homework_expl_locked": lambda hw: locked,
                      "parse_explanation_map": lambda m: dict(m or {}), "parse_meta_map": lambda m: dict(m or {})})
    return TestClient(app)


def test_open():
    db = DB()
    db.store["reports"] = {"r1": {"student_name": "김가상", "task_name": WB["title"], "type": "과제 제출", "score": "1/2"},
                           "r2": {"student_name": "김가상", "task_name": PLAIN["title"], "type": "과제 제출"}}
    c = _app(db)
    post = lambda name, title: c.post("/api/homework/open_expl", json={"student_name": name, "title": title}).json()
    assert post("이가상", WB["title"]) == {"success": False, "detail": ee.NEED_SUBMIT}          # 안 낸 학생
    assert post("김가상", PLAIN["title"]) == {"success": False, "detail": ee.NOT_HERE}         # 워크북이 아닌 과제
    assert post("김가상", "없는 과제")["success"] is False and post("", WB["title"])["success"] is False
    assert ee.FIELD not in db.store["reports"]["r1"] and ee.FIELD not in db.store["reports"]["r2"]
    out = post("김가상", WB["title"])
    assert out["success"] and out["explanations"] == WB["explanations"] and out["meta"]["1"]["summary"] == "가상 요약"
    at = db.store["reports"]["r1"][ee.FIELD]
    assert at and out["opened_at"] == at and db.store["reports"]["r1"]["score"] == "1/2"       # 점수는 그대로
    assert post("김가상", WB["title"])["opened_at"] == at                                     # 다시 눌러도 시각은 처음 그대로
    assert post("원장님(체험)", WB["title"])["success"]                                       # 체험은 저장 없이 본다
    # 마감이 지난 과제는 표시를 남기지 않고 그냥 준다
    db2 = DB(); db2.store["reports"] = {"r2": {"student_name": "김가상", "task_name": PLAIN["title"], "type": "과제 제출"}}
    assert _app(db2, locked=False).post("/api/homework/open_expl", json={"student_name": "김가상", "title": PLAIN["title"]}).json()["success"]
    assert ee.FIELD not in db2.store["reports"]["r2"]


def test_wired_into_main():
    src = open("main.py", encoding="utf-8").read()
    assert "expl_early.edit_blocked(data, prev, homework_expl_locked(data))" in src       # 연 뒤에는 답을 못 고친다
    assert "_expl_early.register(app" in src and 'h["expl_can_open"]' in src
    assert "expl_early.locked_for(hw_for_lock, rep, dl_locked)" in src
