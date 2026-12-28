"""학생 성적 리포트: 낸 숙제 · 안 낸 숙제 · 클리닉 결과 · 취약 영역 · 제언(기록에서 나온 것만)."""
from datetime import date, datetime

import fastapi
from fastapi.testclient import TestClient

import score_report as sr
from test_class_ask import DB

TODAY = date(2026, 12, 28)
KEY10 = ["1", "2", "3", "4", "5", "1", "2", "3", "4", "5"]
HWS = [
    {"title": "가상 워크북 1", "created_at": "2026-12-01 10:00:00", "deadline": "2026-12-05T22:00", "answers": KEY10, "question_count": 10, "group": "가상 묶음"},
    {"title": "가상 워크북 2", "created_at": "2026-12-08 10:00:00", "deadline": "2026-12-12T22:00", "answers": KEY10, "question_count": 10},
    {"title": "가상 워크북 3", "created_at": "2026-12-15 10:00:00", "deadline": "2026-12-19T22:00", "answers": KEY10, "question_count": 10},
    {"title": "가상 워크북 4", "created_at": "2026-12-20 10:00:00", "deadline": "2026-12-24T22:00", "answers": KEY10, "question_count": 10},
    {"title": "가상 워크북 5", "created_at": "2026-12-27 10:00:00", "deadline": "2026-12-31T22:00", "answers": KEY10, "question_count": 10},
    {"title": "가상 옛 과제", "created_at": "2026-09-01 10:00:00", "deadline": "2026-09-05T22:00", "answers": KEY10},
    {"title": "가상 다른 반 과제", "created_at": "2026-12-20 10:00:00", "deadline": "2026-12-22T22:00", "answers": KEY10, "target_classes": ["가상 B"]},
    {"title": "가상 숨긴 과제", "created_at": "2026-12-20 10:00:00", "deadline": "2026-12-22T22:00", "answers": KEY10, "hidden": True},
    {"title": "가상 클리닉 1", "kind": "clinic", "created_at": "2026-12-20 10:00:00", "answers": KEY10[:9], "question_count": 9, "two_pass": True,
     "time_limit": 30, "sections": [{"name": "독서", "first": 1, "count": 5, "start": 1}, {"name": "문학", "first": 6, "count": 4, "start": 1}]},
]


def rep(title, score, at, wrongs=(), **more):
    return {"student_name": "김가상", "type": "과제 제출", "task_name": title, "score": score, "submitted_at": at,
            "wrongs": list(wrongs), **more}


REPORTS = [
    rep("가상 워크북 1", "5/10", "2026-12-04 20:00:00", [1, 2, 3, 4, 5]),
    rep("가상 워크북 1", "9/10", "2026-12-05 20:00:00", [3]),                       # 다시 냄 → 나중 것만
    rep("가상 워크북 2", "8/10", "2026-12-13 09:00:00", [3, 4], late=True),         # 오답 고치기가 생기기 전에 낸 숙제
    rep("가상 워크북 3", "6/10", "2026-12-19 20:00:00", [1, 2, 3, 4],
        fix={"items": {"3": {"stage": "done", "result": "hint1"}, "4": {"stage": "reason"}}}),
    rep("가상 지워진 과제", "완료", "2026-11-01 20:00:00", [1, 2, 3]),             # 오래전 과제의 남은 오답은 세지 않는다
    rep("가상 클리닉 1", "7/9", "2026-12-26 16:10:00", [2, 6], homework_kind="clinic", first_score="5/9", first_wrongs=[2, 5, 8, 9],
        first_mine=["1", "5", "3", "4", "1", "1", "2", "1", ""], first_minutes=30,
        two_pass={"score": "7/9", "wrongs": [2, 6], "kinds": {"time": [5, 8, 9], "read": [2], "shaky": [6]}}),
    {"student_name": "김가상", "type": "클리닉", "task_name": "클리닉 · 가상 프로그램", "score": 80, "submitted_at": "2026-12-22 17:00:00",
     "clinic_summary": "1단계 80점 → 다시 풀어 100점"},
    {"student_name": "김가상", "type": "타임어택 퀴즈", "task_name": "가상 퀴즈", "score": 90, "submitted_at": "2026-12-22 17:00:00"},
]
WEAK = {"weak": [{"tag": "가상 추론", "solved": 10, "wrong": 5, "correct_rate": 50, "trend": "down", "trend_label": "요즘 더 틀림"},
                 {"tag": "가상 어휘", "solved": 8, "wrong": 2, "correct_rate": 75, "trend": "same", "trend_label": "비슷함"}],
        "strong": [{"tag": "가상 사실 확인", "solved": 6}], "reasons": {"둘 중 고민": 3, "찍음": 1}, "tasks": 5}


def setup():
    sr.H.update({"normalize_homework_kind": lambda v: "clinic" if str(v or "") == "clinic" else "class"})


def passed(deadline):
    return str(deadline).replace("T", " ")[:10] < TODAY.isoformat()


def visible(hw):
    return not hw.get("target_classes") or "가상 A" in hw["target_classes"]


def run(reports=REPORTS, weak=WEAK):
    setup()
    return sr.build(reports, HWS, weak, TODAY, visible, passed, lambda hw: ())


def test_homework_rows_statuses_and_summary():
    r = run()
    by = {h["title"]: h for h in r["homework"]}
    assert [h["title"] for h in r["homework"]][:2] == ["가상 워크북 5", "가상 워크북 4"]          # 새 것부터
    assert by["가상 워크북 1"]["score"] == [9, 10] and by["가상 워크북 1"]["percent"] == 90      # 다시 낸 것 중 나중 기록
    assert by["가상 워크북 2"]["status"] == "late" and "fix" not in by["가상 워크북 2"] and "fix" not in by["가상 워크북 1"]
    assert by["가상 워크북 3"]["fix"] == {"wrong": 4, "done": 1, "pending": 3}
    assert by["가상 워크북 4"]["status"] == "missing" and by["가상 워크북 5"]["status"] == "pending"
    assert by["가상 지워진 과제"]["status"] == "submitted" and "percent" not in by["가상 지워진 과제"]   # 과제가 없어져도 낸 기록은 남는다
    assert not {"가상 옛 과제", "가상 다른 반 과제", "가상 숨긴 과제", "가상 클리닉 1"} & set(by)     # 안 낸 옛 · 다른 반 · 숨긴 과제는 세지 않는다
    s = r["summary"]["homework"]
    assert (s["given"], s["submitted"], s["late"], s["missing"], s["pending"]) == (6, 4, 1, 1, 1)
    assert s["rate"] == 80 and s["average"] == 77 and s["fix_pending"] == 3                       # 제출률: 마감 전은 빼고 4/5
    assert all("answers" not in h and "qmeta" not in h for h in r["homework"] + r["clinic"])      # 정답은 내보내지 않는다


def test_clinic_rows_two_pass_and_kiosk():
    r = run()
    hw, kiosk = r["clinic"]
    assert hw["source"] == "homework" and hw["first"] == [5, 9] and hw["score"] == [7, 9] and hw["percent"] == 78
    assert hw["speed"] == "slow" and hw["sections"] == [{"name": "독서", "correct": 4, "total": 5}, {"name": "문학", "correct": 3, "total": 4}]
    assert kiosk == {"source": "kiosk", "title": "클리닉 · 가상 프로그램", "status": "submitted", "at": "2026-12-22",
                     "percent": 80, "note": "1단계 80점 → 다시 풀어 100점"}
    assert r["summary"]["clinic"]["submitted"] == 2 and r["summary"]["clinic"]["average"] == 79


def test_advice_comes_only_from_the_record():
    a = run()["advice"]
    assert a[0] == "'가상 워크북 4' 숙제를 아직 안 냈어요. 먼저 내 보세요."
    assert "오답 고치기가 5문항" in a[1]                                         # 워크북 3의 3문항 + 클리닉 과제 2문항
    assert "'가상 추론' 유형이 가장 약해요(정답률 50%)" in a[2] and "요즘 더 틀리고" in a[2]
    assert a[3] == "그다음으로 '가상 어휘' 유형도 틀린 문제를 다시 봐 두세요."
    assert a[4] == sr.REASON_ADVICE["둘 중 고민"]
    assert "제한 시간 안에 다 풀지 못한" in a[5] and len(a) <= sr.ADVICE_MAX
    assert not any("보장" in x for x in a)
    # 기록이 없으면 지어내지 않는다
    setup()
    empty = sr.build([], [], None, TODAY, visible, passed, lambda hw: ())
    assert empty["advice"] == ["아직 기록이 없어요. 숙제를 내면 여기에 점수와 약한 부분이 모여요."]
    assert empty["homework"] == [] and empty["summary"]["homework"]["rate"] is None and empty["weak"]["weak"] == []
    # 다 냈고 남은 것이 없으면
    clean = sr.build([rep("가상 워크북 1", "10/10", "2026-12-05 20:00:00")], HWS[:1], None, TODAY, visible, passed, lambda hw: ())
    assert clean["advice"] == ["밀린 숙제도, 남은 오답도 없어요. 지금처럼 이어 가세요."]


def test_trend_needs_six_scores():
    setup()
    hws = [{"title": f"가상 {i}", "created_at": f"2026-12-{i:02d} 10:00:00", "answers": KEY10} for i in range(1, 8)]
    up = [rep(f"가상 {i}", f"{s}/10", f"2026-12-{i:02d} 20:00:00") for i, s in zip(range(1, 7), [5, 5, 5, 9, 9, 9])]
    assert sr.build(up, hws[:6], None, TODAY, visible, passed, lambda hw: ())["summary"]["homework"]["trend"] == "up"
    assert sr.build(up[:5], hws[:5], None, TODAY, visible, passed, lambda hw: ())["summary"]["homework"]["trend"] == ""
    down = [rep(f"가상 {i}", f"{s}/10", f"2026-12-{i:02d} 20:00:00") for i, s in zip(range(1, 7), [9, 9, 9, 6, 6, 6])]
    out = sr.build(down, hws[:6], None, TODAY, visible, passed, lambda hw: ())
    assert out["summary"]["homework"]["trend"] == "down" and any("내려갔어요" in x for x in out["advice"])


def test_endpoint_checks_the_roster_and_survives_weakness_failure():
    store = {"reports": {str(i): r for i, r in enumerate(REPORTS)}, "homeworks": {h["title"]: {k: v for k, v in h.items() if k != "title"} for h in HWS}}
    seen = {}
    db = DB()
    db.store.update(store)

    def weak_of(name, rows=None):
        seen["rows"] = len(rows or [])
        if seen.get("boom"):
            raise RuntimeError("x")
        return {"weak": WEAK["weak"], "strong": [], "reasons": WEAK["reasons"], "tasks": 5}

    app = fastapi.FastAPI()
    sr.register(app, {"db": lambda: db, "now_kst": lambda: datetime(2026, 12, 28, 15, 0), "is_preview": lambda n: n == "원장님(체험)",
                      "deadline_passed": passed, "parse_answer_list": lambda a: list(a), "is_skip_slot": lambda a: a == "-",
                      "normalize_homework_kind": lambda v: "clinic" if str(v or "") == "clinic" else "class",
                      "student_targeting_info": lambda n: {"all_classes": ["가상 A"]} if n == "김가상" else None,
                      "homework_visible_to_student": lambda h, n, info=None: visible(h), "weakness_of": weak_of})
    c = TestClient(app)
    assert not c.get("/api/student/score_report").json()["success"]
    assert not c.get("/api/student/score_report", params={"student_name": "없는 학생"}).json()["success"]
    r = c.get("/api/student/score_report", params={"student_name": "김가상"}).json()
    assert r["success"] and seen["rows"] == len(REPORTS)                          # 약점 분석에 이미 읽은 기록을 넘긴다
    assert r["summary"]["homework"]["missing"] == 1 and r["weak"]["weak"][0]["tag"] == "가상 추론" and len(r["advice"]) == 6
    assert "answers" not in str(r)
    seen["boom"] = True                                                           # 약점 분석이 실패해도 숙제 · 클리닉은 나온다
    r = c.get("/api/student/score_report", params={"student_name": "김가상"}).json()
    assert r["success"] and r["weak"]["weak"] == [] and r["homework"]
    p = c.get("/api/student/score_report", params={"student_name": "원장님(체험)"}).json()
    assert p["success"] and p["homework"] == [] and len(p["advice"]) == 1
