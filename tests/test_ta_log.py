"""정규수업 조교 기록 — 요청서 6번 '완료 검수' 사례. 학생 · 반 · 조교 이름은 모두 지어낸 것이다."""
import itertools
from datetime import datetime

import fastapi
from fastapi.testclient import TestClient

import ta_log as tl
from test_class_ask import DB

DAY = "2027-01-02"
OWNER, TA1, TA2 = {"x-admin-token": "owner"}, {"x-admin-token": "ta1"}, {"x-admin-token": "ta2"}
NAMES = {"owner": "원장님", "ta1": "가상조교1", "ta2": "가상조교2"}
_rid = itertools.count(1)


def make(now="2027-01-02 10:00:00"):
    db, clock = DB(), {"now": now}
    db.store["admins"] = {n: {"name": n} for n in NAMES.values()}
    app = fastapi.FastAPI()
    tl.register(app, {"db": lambda: db, "now_kst": lambda: datetime.strptime(clock["now"], "%Y-%m-%d %H:%M:%S"),
                      "resolve_admin_token": lambda t: NAMES.get(t), "admin_role_of": lambda n: "owner" if n == "원장님" else "assistant",
                      "class_roster": lambda c: ["김가상", "이가상"] if c == "가상 A" else []})
    return TestClient(app), db, clock


def open_session(c, who=TA1, minutes=60, **kw):
    body = {"date": DAY, "class_name": "가상 A", "start_at": "10:00", "minutes": minutes, "book": "독서 자료", "round": "1", "page": "12",
            "roster": [{"name": "학생 A", "seat": "1-1"}, {"name": "학생 B"}, {"name": "학생 C"}], **kw}
    r = c.post("/api/admin/talog/sessions", headers=who, json=body).json()
    assert r["success"], r
    return r["id"]


def ev(c, sid, typ, pid, hm="", who=TA1, rid=None, **data):
    body = {"rid": rid or f"r{next(_rid):06d}", "type": typ, "pid": pid, "at": f"{DAY} {hm}" if hm else "", "data": data}
    r = c.post(f"/api/admin/talog/sessions/{sid}/events", headers=who, json=body)
    assert r.status_code == 200, r.text
    return r.json()


REF = lambda no="": {"book": "독서 자료", "round": "1", "page": "12", "no": str(no)}   # noqa: E731
stu = lambda v, pid: next(s for s in v["view"]["students"] if s["id"] == pid)          # noqa: E731
card = lambda s, no: next(k for k in s["cards"] if k["no"] == str(no))                 # noqa: E731
get = lambda c, sid, who=TA1: c.get(f"/api/admin/talog/sessions/{sid}", headers=who).json()   # noqa: E731


# ── 검수 ① 수업과 관찰 ──────────────────────────────────
def test_60_and_120_open_and_waiting_question_survives_after_time():
    c, db, clock = make()
    s60, s120 = open_session(c, minutes=60), open_session(c, minutes=120)
    assert s60 != s120                                   # 같은 반 · 같은 날 두 번도 따로 저장
    assert c.post("/api/admin/talog/sessions", headers=TA1, json={"date": DAY, "class_name": "가상 A", "start_at": "10:00", "minutes": 90,
                                                                  "roster": [{"name": "학생 A"}]}).status_code == 400
    ev(c, s60, "question", "p1", "10:17", text="")
    clock["now"] = "2027-01-02 13:30:00"                 # 예정 시간이 한참 지난 뒤
    v = get(c, s60)
    assert v["view"]["header"]["q_waiting"] == 1 and v["view"]["header"]["q_empty"] == 1
    assert {s["minutes"] for s in c.get("/api/admin/talog/sessions", headers=TA1).json()["sessions"]} == {60, 120}
    # 수업이 끝난 뒤에도 기록을 덧붙일 수 있다
    assert ev(c, s60, "problem", "p1", ref=REF(7), state="solving")["success"]


def test_question_time_and_text_kept_while_recording_others():
    c, db, clock = make()
    sid = open_session(c)
    q = ev(c, sid, "question", "p1", "10:17", text="")["id"]
    ev(c, sid, "problem", "p2", "10:27", ref=REF(5), state="solving")
    ev(c, sid, "state", "p2", "10:28", states=["수업 참여 중"])
    clock["now"] = "2027-01-02 10:40:00"
    v = c.patch(f"/api/admin/talog/events/{q}", headers=TA1, json={"data": {"text": "4번은 왜 틀려요?"}}).json()
    row = stu(v, "p1")["questions"][0]
    assert row["at"] == f"{DAY} 10:17:00" and row["text"] == "4번은 왜 틀려요?" and not row["empty"]   # 처음 받은 시각 유지
    assert stu(v, "p1")["q_empty"] == 0 and stu(v, "p1")["q_waiting"] == 1                                # 내용과 처리 상태는 따로
    e = next(x for x in v["events"] if x["id"] == q)
    assert e["entered_at"] == "2027-01-02 10:00:00" and e["edits"][0]["before"] == {"text": ""}


def test_same_question_twice_is_two_and_one_stays_waiting():
    c, db, _ = make()
    sid = open_session(c)
    a = ev(c, sid, "question", "p1", "10:17", text="7번 질문", ref=REF(7))["id"]
    b = ev(c, sid, "question", "p1", "10:25", text="7번 질문", ref=REF(7))["id"]
    assert a != b
    v = c.patch(f"/api/admin/talog/events/{a}", headers=TA1, json={"data": {"status": "explained", "answer": "2문단 비교"}}).json()
    s = stu(v, "p1")
    assert s["q_count"] == 2 and s["q_waiting"] == 1
    assert [q["status"] for q in s["questions"]] == ["explained", "waiting"]
    # 빠른 중복 탭 · 재전송(같은 저장 번호)은 한 건
    r1 = ev(c, sid, "question", "p2", "10:30", rid="samesame1", text="")
    r2 = ev(c, sid, "question", "p2", "10:30", rid="samesame1", text="")
    assert r2.get("duplicate") and stu(r2, "p2")["q_count"] == 1 and r1["id"] == r2["id"]
    # 받기만 한 질문은 답변(지도)으로 세지 않는다
    assert v["view"]["counts"]["guidance"] == 1 and v["view"]["counts"]["by_kind"] == {"질문 답변": 1}


def test_elapsed_only_when_start_and_done_both_seen():
    c, db, _ = make()
    sid = open_session(c)
    ev(c, sid, "problem", "p2", "10:27", ref=REF(5), state="solving")
    v = ev(c, sid, "problem", "p2", "10:33", ref=REF(5), state="done")          # 시작을 못 봤다
    assert stu(v, "p2")["problems"][0]["elapsed"] is None and stu(v, "p2")["problems"][0]["elapsed_label"] == "경과 시간 미확인"
    ev(c, sid, "problem", "p1", "10:12", ref=REF(7), state="start")
    ev(c, sid, "problem", "p1", "10:17", ref=REF(7), state="stuck")
    v = ev(c, sid, "problem", "p1", "10:21", ref=REF(7), state="done")
    assert stu(v, "p1")["problems"][0]["elapsed"] == 9
    v = ev(c, sid, "problem", "p3", ref=REF(7), state="solving")                # 풀이 중만 확인
    p = stu(v, "p3")["problems"][0]
    assert p["start_at"] == "" and p["done_at"] == "" and p["elapsed"] is None


def test_books_and_retries_do_not_mix_and_time_fix_resorts():
    c, db, _ = make()
    sid = open_session(c)
    ev(c, sid, "problem", "p1", "10:12", ref=REF(7), state="start")
    ev(c, sid, "problem", "p1", "10:21", ref=REF(7), state="done")
    ev(c, sid, "problem", "p1", "10:30", ref={**REF(7), "book": "문학 자료"}, state="start")       # 다른 교재의 7번
    late = ev(c, sid, "problem", "p1", "10:50", ref=REF(7), state="start", attempt=2)["id"]      # 같은 7번을 다시 풂
    v = ev(c, sid, "problem", "p1", "10:55", ref=REF(7), state="done", attempt=2)
    ps = stu(v, "p1")["problems"]
    assert [(p["label"], p["attempt"], p["elapsed"]) for p in ps] == [("독서 자료 1회 12쪽 7번", 1, 9), ("문학 자료 1회 12쪽 7번", 1, None),
                                                                      ("독서 자료 1회 12쪽 7번", 2, 5)]
    # 시각을 고치면 순서도 다시 정렬되고, 처음 입력한 시각은 남는다
    v = c.patch(f"/api/admin/talog/events/{late}", headers=TA1, json={"at": f"{DAY} 10:05"}).json()
    order = [e["id"] for e in v["events"] if e["type"] == "problem"]
    assert order[0] == late
    e = next(x for x in v["events"] if x["id"] == late)
    assert e["at"] == f"{DAY} 10:05:00" and e["entered_at"] == "2027-01-02 10:00:00" and e["edits"][0]["before"] == {"at": f"{DAY} 10:50:00"}
    # 시각을 모르면 '시각 미확인' — 임의로 채우지 않는다
    r = c.post(f"/api/admin/talog/sessions/{sid}/events", headers=TA1,
               json={"rid": "unknown001", "type": "problem", "pid": "p2", "at_unknown": True, "data": {"ref": REF(3), "state": "done"}}).json()
    assert stu(r, "p2")["problems"][0]["marks"][0]["at"] == ""


def test_no_question_confirm_differs_from_no_record_and_states_keep_history():
    c, db, _ = make()
    sid = open_session(c)
    v = get(c, sid)
    assert stu(v, "p1")["q_label"] == "접수 기록 없음" and stu(v, "p1")["state_label"] == "미확인"
    v = c.post(f"/api/admin/talog/sessions/{sid}/noq", headers=TA1, json={"pid": "p1", "on": True}).json()
    assert stu(v, "p1")["q_label"] == "질문 없음" and stu(v, "p2")["q_label"] == "접수 기록 없음"
    v = ev(c, sid, "question", "p1", "10:40", text="뒤늦은 질문")               # 질문이 생기면 확인이 풀린다
    assert stu(v, "p1")["q_label"] == "질문 1건" and stu(v, "p1")["no_q_at"] == ""
    assert c.post(f"/api/admin/talog/sessions/{sid}/noq", headers=TA1, json={"pid": "p1", "on": True}).status_code == 400
    ev(c, sid, "state", "p2", "10:15", states=["수업 참여 중"], attitudes=["지문에 근거 표시"])
    ev(c, sid, "state", "p2", "10:30", states=["졸음이 보임"], actions=["다시 확인 예정"])    # 한 그룹만 저장 — 다른 그룹을 채우지 않는다
    v = get(c, sid)
    s = stu(v, "p2")
    assert [x["states"] for x in s["states"]] == [["수업 참여 중"], ["졸음이 보임"]]            # 이전 상태도 남는다
    assert s["state_label"] == "졸음이 보임" and s["attitude_label"] == "지문에 근거 표시" and s["attitude_at"] == f"{DAY} 10:15:00"
    assert s["states"][1]["attitudes"] == [] and len(s["rechecks"]) == 1
    v = ev(c, sid, "state", "p2", "10:40", states=["수업 참여 중"])                            # 이후 관찰을 더하면 재확인이 풀린다
    assert stu(v, "p2")["rechecks"] == []


def test_refresh_keeps_everything_and_report_matches():
    c, db, _ = make()
    sid = c.post("/api/admin/talog/demo", headers=OWNER).json()["ids"][0]
    a, b = get(c, sid, OWNER), get(c, sid, OWNER)
    assert a["view"] == b["view"] and a["events"] == b["events"]                 # 새로고침해도 같다
    todo = a["view"]["owner_todo"]
    assert [(t["name"], t["at"][11:16], t["text"]) for t in todo] == [("학생 A", "10:42", "마지막 문장에서 글쓴이가 반대한다는 근거는 어디인가요?"),
                                                                    ("학생 B", "10:28", "여기서 ‘그것’은 뭘 가리켜요?")]
    rep = a["report"]
    assert "학생 B · 10:28 · 독서 자료 1회 12쪽 5번 · “여기서 ‘그것’은 뭘 가리켜요?” → 원장 답변 필요" in rep
    assert "독서 자료 1회 12쪽 7번 — 10:12 시작 확인, 10:17 막힘, 10:21 완료 확인 · 경과 9분" in rep
    assert "독서 자료 1회 12쪽 5번 — 10:27 풀이 중 · 경과 시간 미확인" in rep


# ── 검수 ② 채점과 권한 ──────────────────────────────────
def test_demo_first_grading_and_wrong_item_flow():
    c, db, clock = make()
    sid = c.post("/api/admin/talog/demo", headers=OWNER).json()["ids"][0]
    v = get(c, sid, OWNER)
    a = stu(v, "p1")
    g = a["grade"]
    assert (g["total"], g["right"], g["wrong"], g["rate"], g["rate_label"]) == (10, 6, 4, 60, "60%")
    assert a["grade_groups"][0]["wrong_nos"] == ["3", "5", "8", "10"]
    assert (a["solved_nos"], a["unsolved_nos"]) == (["3", "5"], ["8", "10"])       # 2개 해결 · 2개 미해결
    assert len(a["solved_nos"]) + len(a["unsolved_nos"]) == g["wrong"]              # 최초 오답 수 = 해결 + 미해결
    assert card(a, 3)["summary"] == "조교 첨삭 → 이해 확인" and card(a, 5)["summary"] == "다시 풀기 지시 → 2차 정답"
    k8 = card(a, 8)
    assert [h["label"] for h in k8["history"]] == ["다시 풀기 지시", "2차 오답", "조교 첨삭"] and k8["status_label"] == "이해 확인 대기"
    k10 = card(a, 10)
    assert k10["status_label"] == "원장 답변 대기" and (k10["next_who"], k10["next_todo"]) == ("원장", "질문에 답변")
    assert a["guide"] == {"retry_right": 1, "retry_wrong": 1, "fix": 2, "owner": 1}
    assert a["q_count"] == 1                                                        # 조교가 넘긴 건은 학생 질문 횟수에 더하지 않는다
    assert "최초 채점 | 독서 자료 1회 12쪽 10문항 중 6개 정답, 4개 오답, 정답률 60%" in v["report"]
    assert "오답 지도 | 4개 중 2개 해결(3, 5번), 2개 미해결(8, 10번)" in v["report"]
    assert "지도 내역 | 재풀이 결과 2건(정답 1건, 오답 1건), 조교 첨삭 2건, 원장 인계 1건" in v["report"]

    # 10번을 원장님께 한 번 더 넘겨도 목록에는 한 번만
    v = ev(c, sid, "action", "p1", "10:45", who=OWNER, ref=REF(10), act="owner_q", text="같은 질문 다시")
    assert len([t for t in v["view"]["owner_todo"] if t["pid"] == "p1"]) == 1
    assert len([q for q in stu(v, "p1")["questions"] if q["origin"] == "handoff"]) == 1
    # 원장 답변 뒤에도 이해 확인 전까지 미해결
    qid = v["view"]["owner_todo"][0]["qid"]
    assert c.patch(f"/api/admin/talog/events/{qid}", headers=TA1, json={"owner_answer": "x"}).status_code in (403, 404)
    clock["now"] = "2027-01-02 10:50:00"
    v = c.patch(f"/api/admin/talog/events/{qid}", headers=OWNER, json={"owner_answer": "마지막 문장의 ‘그러나’ 뒤를 보세요."}).json()
    k10 = card(stu(v, "p1"), 10)
    assert k10["status_label"] == "이해 확인 대기" and not k10["solved"] and k10["history"][-1]["label"] == "원장 답변"
    assert [t["pid"] for t in v["view"]["owner_todo"]] == ["p2"]
    v = ev(c, sid, "action", "p1", "10:55", who=OWNER, ref=REF(10), act="understood", text="학생이 근거 문장을 짚음")
    a = stu(v, "p1")
    assert card(a, 10)["solved"] and a["grade"]["rate"] == 60 and a["grade"]["wrong"] == 4      # 최초 정답률은 그대로
    v = ev(c, sid, "action", "p1", "10:58", who=OWNER, ref=REF(10), act="need_more")             # [추가 지도 필요]로 다시 연다
    assert card(stu(v, "p1"), 10)["status_label"] == "추가 지도 필요"


def test_unsolved_and_waiting_counts_and_no_double_counting():
    c, db, _ = make()
    sid = open_session(c)
    marks = {**{str(n): "o" for n in (1, 2, 4, 6, 7)}, "3": "x", "5": "x", "8": "x", "9": "skip", "10": "wait"}
    v = ev(c, sid, "grade", "p1", "10:32", ref=REF(), marks=marks)
    g = stu(v, "p1")["grade"]
    assert (g["total"], g["right"], g["wrong"], g["skip"], g["wait"]) == (10, 5, 3, 1, 1)
    assert g["solved_n"] == 9 and g["graded"] == 8 and g["rate"] == 62.5 and g["rate_label"] == "62.5%"
    # 일부 범위를 다시 넣어도 문항 수 · 첫 결과가 바뀌지 않는다
    v = ev(c, sid, "grade", "p1", "10:40", ref=REF(), marks={"3": "o", "4": "x", "8": "x"})
    g2 = stu(v, "p1")["grade"]
    assert g2 == g
    # 재풀이를 해도 문항 수는 늘지 않는다
    ev(c, sid, "action", "p1", "10:41", ref=REF(3), act="retry_order")
    v = ev(c, sid, "action", "p1", "10:44", ref=REF(3), act="retry_right")
    assert stu(v, "p1")["grade"] == g and card(stu(v, "p1"), 3)["solved"]
    # 채점 대기 문항은 나중에 채점하면 그때 첫 결과가 된다 · 채점 시각과 풀이 완료 시각은 따로
    ev(c, sid, "problem", "p1", "10:20", ref=REF(10), state="done")
    v = ev(c, sid, "grade", "p1", "10:50", ref=REF(), marks={"10": "x"})
    s = stu(v, "p1")
    assert (s["grade"]["wait"], s["grade"]["wrong"], s["grade"]["total"]) == (0, 4, 10)
    assert card(s, 10)["graded_at"] == f"{DAY} 10:50:00" and s["problems"][0]["marks"][0]["at"] == f"{DAY} 10:20:00"
    # [채점 정정]만 첫 결과를 바꾸고, 바꾼 이력이 남는다
    v = ev(c, sid, "grade", "p1", "10:52", ref=REF(), marks={"4": "x"}, correction=True)
    assert stu(v, "p1")["grade"]["wrong"] == 5 and stu(v, "p1")["grade"]["total"] == 10
    items = tl.grade_items([{**e, "session_id": sid} for e in v["events"]])["p1"]
    assert items[tl.ref_key(REF(4))]["fixes"][0]["from"] == "o"
    # 채점된 문항이 없으면 '채점 전'
    v = ev(c, sid, "grade", "p2", "10:55", ref=REF(), marks={"1": "wait", "2": "skip"})
    assert stu(v, "p2")["grade"]["rate_label"] == "채점 전" and stu(v, "p2")["grade"]["total"] == 2
    # 쪽이 다르면 같은 번호도 다른 문항
    v = ev(c, sid, "grade", "p3", "10:56", ref={**REF(), "page": "13"}, marks={"1": "x"})
    v = ev(c, sid, "grade", "p3", "10:57", ref=REF(), marks={"1": "o"})
    assert stu(v, "p3")["grade"]["total"] == 2 and len(stu(v, "p3")["grade_groups"]) == 2


def test_same_second_actions_keep_the_order_they_were_entered():
    """같은 초에 누른(또는 같은 분으로 고친) 조치는 입력한 순서대로 — 순서가 뒤바뀌면 해결/미해결이 달라진다.
    저장 번호(rid)는 무작위라 글자순으로 세우면 안 된다."""
    c, db, clock = make()
    sid = open_session(c)
    ev(c, sid, "grade", "p1", "10:30", ref=REF(), marks={"3": "x", "8": "x"})
    for rid, act in (("zz000001", "retry_order"), ("aa000002", "retry_right")):        # 뒤에 누른 것의 번호가 글자순으로는 앞
        ev(c, sid, "action", "p1", "10:40", rid=rid, ref=REF(3), act=act)
    for rid, act in (("yy000003", "retry_order"), ("mm000004", "retry_wrong"), ("bb000005", "fix"), ("aa000006", "retry_order"), ("aa000000", "retry_wrong")):
        ev(c, sid, "action", "p1", "10:41", rid=rid, ref=REF(8), act=act, text="근거 문장 표시" if act == "fix" else "")
    s = stu(get(c, sid), "p1")
    assert card(s, 3)["solved"] and card(s, 3)["summary"] == "다시 풀기 지시 → 2차 정답"
    assert card(s, 8)["summary"] == "다시 풀기 지시 → 2차 오답 → 조교 첨삭 → 다시 풀기 지시 → 3차 오답"
    assert card(s, 8)["status"] == "rewrong" and s["solved_nos"] == ["3"] and s["unsolved_nos"] == ["8"]
    rows = [r["kinds"][0] for r in get(c, sid)["view"]["journal"] if r["src"] == "action" and r["ref"]["no"] == "8"]
    assert rows == ["재풀이 지도", "다시 틀림", "개별 첨삭", "재풀이 지도", "다시 틀림"]


def test_activity_journal_counts():
    c, db, _ = make()
    sid = c.post("/api/admin/talog/demo", headers=OWNER).json()["ids"][1]
    v = get(c, sid, OWNER)
    n = v["view"]["counts"]
    assert n["guidance"] == 5 and n["by_scope"] == {"all": 1, "group": 1, "one": 3} and n["students"] == 3
    assert n["by_kind"] == {"개념 설명": 3, "지문 다시 설명": 1, "문제 풀이 도움": 1, "개별 첨삭": 1} and n["kind_total"] == 6
    a, b, cc = (stu(v, p)["counts"] for p in ("p1", "p2", "p3"))
    assert a["by_scope"] == {"all": 1, "group": 0, "one": 2} and a["by_kind"] == {"개념 설명": 3}     # 개별 개념 설명 두 번이 모두 남는다
    assert b["by_scope"] == {"all": 1, "group": 1, "one": 1}
    assert cc["by_scope"] == {"all": 1, "group": 1, "one": 0} and "개별 첨삭" not in cc["by_kind"]   # B의 첨삭은 C에게 보이지 않는다
    rows = [r for r in v["view"]["journal"] if "p1" in r["pids"] and r["scope"] == "one"]
    assert [r["at"][11:16] for r in rows] == ["14:12", "14:20"]
    assert "지도 5회(전체 1회, 그룹 1회, 개별 3회) · 참여 학생 3명" in v["report"]
    # 수업 지원만 하면 학생 대상 없이 기록되고, 지도 횟수에는 들지 않는다
    v = ev(c, sid, "activity", "", "14:40", who=OWNER, scope="none", kinds=["자료 배부", "교실 순회"])
    assert v["view"]["counts"]["guidance"] == 5 and v["view"]["journal"][-1]["guidance"] is False
    r = c.post(f"/api/admin/talog/sessions/{sid}/events", headers=OWNER,
               json={"rid": "needtarget1", "type": "activity", "pid": "", "data": {"scope": "one", "pids": [], "kinds": ["개별 첨삭"]}})
    assert r.status_code == 400


def test_two_fixes_same_minute_are_two_and_links_do_not_add():
    c, db, _ = make()
    sid = open_session(c)
    ev(c, sid, "grade", "p1", "10:32", ref=REF(), marks={"8": "x"})
    one = {"scope": "one", "pids": ["p1"], "kinds": ["개별 첨삭"], "details": {"개별 첨삭": "답안에서 빠진 판단 근거 추가"}}
    ev(c, sid, "activity", "", "10:41", **one)
    v = ev(c, sid, "activity", "", "10:41", **one)                                  # 같은 학생 · 같은 분 · 두 번 → 두 건
    assert v["view"]["counts"]["guidance"] == 2 and stu(v, "p1")["counts"]["by_kind"] == {"개별 첨삭": 2}
    v2 = ev(c, sid, "activity", "", "10:42", rid="resend0001", **one)
    v3 = ev(c, sid, "activity", "", "10:42", rid="resend0001", **one)               # 같은 요청 재전송 → 늘지 않는다
    assert v2["view"]["counts"]["guidance"] == 3 == v3["view"]["counts"]["guidance"]
    # 활동 일지에서 오답에 첨삭을 연결하면 그 오답 이력에도 같은 기록이 보이고, 건수는 한 건이다
    v = ev(c, sid, "activity", "", "10:45", **{**one, "link_item": REF(8)})
    k = card(stu(v, "p1"), 8)
    assert [h["label"] for h in k["history"]] == ["조교 첨삭"] and k["status_label"] == "이해 확인 대기"
    assert v["view"]["counts"]["guidance"] == 4 and stu(v, "p1")["guide"]["fix"] == 1
    # 오답 카드에서 한 첨삭은 일지에 저절로 뜨고, 거기에 활동을 덧붙여도 한 건이다
    v = ev(c, sid, "action", "p1", "10:47", ref=REF(8), act="fix", text="원인과 결과 표시")
    assert v["view"]["counts"]["guidance"] == 5
    v = c.patch(f"/api/admin/talog/events/{v['id']}", headers=TA1, json={"data": {"extra_kinds": ["문제 풀이 도움"]}}).json()
    n = v["view"]["counts"]
    assert n["guidance"] == 5 and n["by_kind"] == {"개별 첨삭": 5, "문제 풀이 도움": 1}
    # 전체 설명에 있었다고 개별 첨삭 횟수가 오르지 않는다 · 저장 당시 참여자만 남는다
    v = ev(c, sid, "activity", "", "10:50", scope="all", pids=["p1", "p2"], kinds=["개념 설명"])
    assert stu(v, "p2")["counts"]["by_kind"] == {"개념 설명": 1} and stu(v, "p3")["counts"]["guidance"] == 0
    # 취소한 기록은 셈에서 빠지지만 지워지지는 않는다
    v = c.patch(f"/api/admin/talog/events/{v['id']}", headers=TA1, json={"cancel": True}).json()
    assert stu(v, "p2")["counts"]["guidance"] == 0
    assert len([e for e in db.store["talog_events"].values() if e.get("canceled")]) == 1


def test_memo_visibility_and_owner_private_memo_never_leaks():
    c, db, _ = make()
    sid = open_session(c, who=OWNER, ta="가상조교1")
    other = open_session(c, who=OWNER, ta="가상조교2")
    memo = lambda who, kind, text, rid: c.post(f"/api/admin/talog/sessions/{sid}/memos", headers=who,   # noqa: E731
                                               json={"rid": rid, "scope": "student", "target": "p1", "kind": kind, "text": text})
    assert memo(TA1, "ta", "가상 조교 메모", "memo00001").status_code == 200
    assert memo(TA1, "ta", "두 번째 메모", "memo00002").status_code == 200              # 덮어쓰지 않고 덧붙는다
    assert memo(TA1, "owner", "조교가 쓰려는 원장 메모", "memo00003").status_code == 403
    assert memo(OWNER, "owner", "비공개-원장-메모-XYZ", "memo00004").status_code == 200
    mine = get(c, sid, TA1)
    assert [m["text"] for m in mine["view"]["memos"]["student:p1"]] == ["가상 조교 메모", "두 번째 메모"]   # 저장 뒤에도 다시 보인다
    assert "비공개-원장-메모-XYZ" not in str(mine)                                        # 내용 · 존재 · 개수 모두 안 나간다
    boss = get(c, sid, OWNER)
    assert [m["kind"] for m in boss["view"]["memos"]["student:p1"]] == ["ta", "ta", "owner"]
    assert "비공개-원장-메모-XYZ" not in boss["report"] and "가상 조교 메모" not in boss["report"]   # 보고서 복사 · 인쇄에도 없다
    assert boss["view"]["counts"]["guidance"] == 0                                        # 메모는 활동 횟수가 아니다
    # 조교는 원장 메모를 고치거나 지울 수도, 있는지 알 수도 없다
    oid = next(m["id"] for m in boss["view"]["memos"]["student:p1"] if m["kind"] == "owner")
    assert c.patch(f"/api/admin/talog/memos/{oid}", headers=TA1, json={"text": "x"}).status_code == 404
    assert c.delete(f"/api/admin/talog/memos/{oid}", headers=TA1).status_code == 404
    assert c.patch("/api/admin/talog/memos/nope", headers=TA1, json={"text": "x"}).status_code == 404
    # 조교는 본인 메모를 다시 열어 보완할 수 있다
    tid = mine["view"]["memos"]["student:p1"][0]["id"]
    v = c.patch(f"/api/admin/talog/memos/{tid}", headers=TA1, json={"text": "가상 조교 메모 (보완)"}).json()
    assert v["view"]["memos"]["student:p1"][0]["text"] == "가상 조교 메모 (보완)" and v["view"]["memos"]["student:p1"][0]["updated_at"]
    # 다른 조교에게는 이 수업도, 메모도 보이지 않는다(계정을 바꿔 확인)
    assert c.get(f"/api/admin/talog/sessions/{sid}", headers=TA2).status_code == 404
    assert c.patch(f"/api/admin/talog/memos/{tid}", headers=TA2, json={"text": "x"}).status_code == 404
    assert [s["id"] for s in c.get("/api/admin/talog/sessions", headers=TA2).json()["sessions"]] == [other]
    assert {s["id"] for s in c.get("/api/admin/talog/sessions", headers=OWNER).json()["sessions"]} == {sid, other}
    assert c.post(f"/api/admin/talog/sessions/{sid}/events", headers=TA2,
                  json={"rid": "intruder01", "type": "question", "pid": "p1", "data": {}}).status_code == 404
    # 원장님이 개인 메모를 지우면 원장님 화면에서도 사라진다
    v = c.delete(f"/api/admin/talog/memos/{oid}", headers=OWNER).json()
    assert [m["kind"] for m in v["view"]["memos"]["student:p1"]] == ["ta", "ta"]


def test_login_required_and_ta_cannot_assign_or_delete():
    c, db, _ = make()
    assert c.get("/api/admin/talog/sessions").status_code == 401
    assert c.get("/api/admin/talog/sessions", headers={"x-admin-token": "nope"}).status_code == 401
    sid = open_session(c, who=TA1, ta="가상조교2")                      # 조교는 남의 이름으로 수업을 열 수 없다
    assert get(c, sid, TA1)["session"]["ta"] == "가상조교1"
    assert c.post("/api/admin/talog/demo", headers=TA1).status_code == 403
    assert c.delete(f"/api/admin/talog/sessions/{sid}", headers=OWNER).status_code == 403       # 실제 수업은 지울 수 없다
    demo = c.post("/api/admin/talog/demo", headers=OWNER).json()["ids"]
    assert c.delete(f"/api/admin/talog/sessions/{demo[0]}", headers=OWNER).json()["success"]
    assert not any(e.get("session_id") == demo[0] for e in db.store["talog_events"].values())
    assert c.get("/api/admin/talog/tas", headers=TA1).json()["names"] == ["가상조교1"]
    assert c.get("/api/admin/talog/roster?class_name=가상 A", headers=TA1).json()["names"] == ["김가상", "이가상"]
    # 이름이 같은 학생도 고유 번호로 나뉜다
    two = open_session(c, roster=[{"name": "김가상"}, {"name": "김가상", "seat": "2-1"}])
    assert [p["id"] for p in get(c, two)["session"]["roster"]] == ["p1", "p2"]


def test_homepage_account_pass_opens_only_ta_log(monkeypatch):
    """홈페이지(logyedu.com) 관리자 계정 연결 — 전용 출입증은 비밀값이 맞을 때만, 조교 기록에서만, 12시간만 통한다."""
    c, db, clock = make()
    url, S = "/api/admin/talog/site_token", {"X-Notify-Secret": "s3cret"}
    assert c.post(url, headers=S, json={"name": "가상선생"}).status_code == 403            # 서버에 비밀값이 없으면 닫혀 있다
    monkeypatch.setenv("NOTIFY_SECRET", "s3cret")
    assert c.post(url, json={"name": "가상선생"}).status_code == 403
    assert c.post(url, headers={"X-Notify-Secret": "wrong"}, json={"name": "가상선생"}).status_code == 403
    assert c.post(url, headers=S, json={"name": ""}).status_code == 400
    assert c.post(url, headers=S, json={"name": "원장님"}).status_code == 400                 # 직원 계정이 원장님 이름을 쓸 수 없다
    t = c.post(url, headers=S, json={"name": "가상선생", "people": ["몰래넣기"]}).json()
    staff = {"x-admin-token": t["token"]}
    assert t["token"].startswith("ts_") and t["owner"] is False
    assert t["token"] not in str(db.store["talog_site_tokens"])                              # 서버에는 지문만 둔다
    me = c.get("/api/admin/talog/me", headers=staff).json()
    assert me["name"] == "가상선생" and me["owner"] is False
    # 원장님(홈페이지 최고관리자)으로 들어오면 원장님 · 직원 이름이 담당 조교 목록에 나온다
    o = c.post(url, headers=S, json={"name": "최고관리자", "owner": True, "people": ["가상선생", "가상실장", "원장님"]}).json()
    boss = {"x-admin-token": o["token"]}
    assert c.get("/api/admin/talog/me", headers=boss).json()["owner"] is True and o["name"] == "원장님"
    names = c.get("/api/admin/talog/tas", headers=boss).json()["names"]
    assert {"가상선생", "가상실장", "가상조교1"} <= set(names) and "몰래넣기" not in names
    # 원장님이 그 선생님을 담당으로 연 수업 → 선생님 출입증으로 보이고 기록된다. 다른 조교 수업은 없는 것처럼.
    sid = open_session(c, who=boss, ta="가상선생")
    other = open_session(c, who=TA1)
    assert [s["id"] for s in c.get("/api/admin/talog/sessions", headers=staff).json()["sessions"]] == [sid]
    assert c.get(f"/api/admin/talog/sessions/{other}", headers=staff).status_code == 404
    ev(c, sid, "question", "p1", "10:17", who=staff, text="이건 왜 틀려요?")
    c.post(f"/api/admin/talog/sessions/{sid}/memos", headers=boss, json={"rid": "ownmemo01", "scope": "session", "kind": "owner", "text": "원장만 보는 글"})
    v = get(c, sid, staff)
    assert stu(v, "p1")["q_count"] == 1 and "원장만 보는 글" not in str(v)
    assert "원장만 보는 글" in str(get(c, sid, boss))
    assert c.post("/api/admin/talog/demo", headers=staff).status_code == 403
    # 12시간이 지나면 끝난다
    clock["now"] = "2027-01-02 22:00:01"
    assert c.get("/api/admin/talog/me", headers=staff).status_code == 401
    assert c.get("/api/admin/talog/me", headers={"x-admin-token": "ts_" + "0" * 48}).status_code == 401


def test_homepage_pass_is_unknown_to_the_rest_of_the_admin_api():
    """전용 출입증은 다른 관리자 주소의 로그인 확인(_resolve_admin_token)을 통과하지 못한다."""
    import warnings
    warnings.simplefilter("ignore")
    import main
    assert main._resolve_admin_token("ts_" + "a" * 48) is None


def test_closing_check_lists_what_is_left():
    c, db, _ = make()
    sid = c.post("/api/admin/talog/demo", headers=OWNER).json()["ids"][0]
    v = get(c, sid, OWNER)
    closing = {k["key"]: [(s["name"], s.get("note", "")) for s in k["students"]] for k in v["view"]["closing"]}
    assert closing["understand"] == [("학생 A", "8번")] and closing["q_owner"] == [("학생 A", "1건"), ("학생 B", "1건")]
    assert closing["state_none"] == [("학생 B", "상태 · 태도 미확인"), ("학생 C", "상태 · 태도 미확인")]
    assert closing["problem_none"] == [("학생 C", "")] and closing["wait"] == [] and closing["no_action"] == []
    assert stu(v, "p3")["has_record"] is False and "■ 학생 C (1열 3번)\n· 기록 없음" in v["report"]
