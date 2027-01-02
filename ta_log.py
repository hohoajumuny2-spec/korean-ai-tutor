"""정규수업 조교 기록 (2027-01-02, 원장님 개발 요청서).

원장님이 다른 수업을 하는 동안 조교가 여러 학생을 돌아보며 남기는 기록이다.
  · 질문 접수(학생 말 그대로) · 문항별 풀이 시각 · 학생 상태 · 풀이 태도
  · 첫 채점 → 오답마다 첨삭 · 재풀이 · 원장님 질문 · 이해 확인
  · 조교 활동 일지(전체 · 여러 명 · 개별) · 메모(조교 메모 / 원장 개인 메모)
  · 수업 마감 점검 · 원장 보고

원칙
  · 본 것만 적는다. 시작을 못 봤으면 걸린 시간을 셈하지 않고, 기록이 없으면 '미확인'이다.
  · 새 기록이 예전 기록을 덮어쓰지 않는다. 고치면 고친 이력이 남고, 처음 입력한 시각도 남는다.
  · 첫 채점 결과는 문항마다 한 번만 센다. 재풀이 · 첨삭은 그 문항 아래에 쌓인다.
  · 해결은 [다시 맞힘] · [이해 확인]으로만 된다. 첨삭 · 원장 인계 · 답변만으로는 해결이 아니다.
  · 조교는 맡은 수업만, 원장님은 모든 수업을 본다. 원장 개인 메모는 원장님 계정에만 나간다(서버에서 막는다).
  · 밖으로 보내는 것(카톡 · 문자)은 없다.

저장: talog_sessions(수업) · talog_events(기록 한 건) · talog_memos(메모)

2027-01-02 원장님 요청: 홈페이지(logyedu.com) 관리자 계정으로도 연다.
  · 홈페이지 서버가 두 서버만 아는 NOTIFY_SECRET 으로 '조교 기록 전용 출입증'(ts_…)을 받아 간다.
  · 이 출입증은 이 파일의 주소(/api/admin/talog/…)에서만 통한다 — 다른 관리자 메뉴는 못 연다(그쪽은 이 출입증을 모른다).
  · 12시간 뒤 끝난다. 서버에는 출입증 글자 대신 지문(sha256)만 둔다.
"""
import hashlib
import os
import re
import secrets
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel

H: dict = {}
S_COL, E_COL, M_COL = "talog_sessions", "talog_events", "talog_memos"
T_COL, META_COL = "talog_site_tokens", "talog_meta"        # 홈페이지 계정 출입증 · 홈페이지 직원 이름(담당 조교 고르기)
SITE_PREFIX, SITE_HOURS, OWNER_NAME = "ts_", 12, "원장님"

TYPES = ("question", "problem", "state", "grade", "action", "activity")
Q_STATUS = {"waiting": "답변 대기", "explained": "설명 완료", "owner": "원장 확인 필요"}
P_STATES = {"start": "시작 확인", "solving": "풀이 중", "done": "완료 확인", "stuck": "막힘"}
MARKS = {"o": "정답", "x": "오답", "skip": "미풀이", "wait": "채점 대기"}
ACTS = {"fix": "조교 첨삭", "retry_order": "다시 풀기 지시", "retry_right": "다시 맞힘", "retry_wrong": "다시 틀림",
        "owner_q": "원장님 질문", "understood": "이해 확인", "need_more": "추가 지도 필요"}
STUDENT_STATES = ["수업 참여 중", "졸음이 보임", "자리 비움", "피곤하다고 말함", "불편함을 호소함"]
ATTITUDES = ["지문에 근거 표시", "선지별로 비교", "풀이 과정 작성", "스스로 다시 시도", "풀이를 멈춤", "다른 활동 중", "답만 적음"]
STATE_ACTIONS = ["시작 안내", "근거 찾기 안내", "질문 유도", "다시 확인 예정", "원장에게 전달"]
TEACH_KINDS = ["개념 설명", "지문 다시 설명", "문제 풀이 도움", "개별 첨삭", "질문 답변", "재풀이 지도", "이해 확인", "기타"]
SUPPORT_KINDS = ["자료 배부", "교실 순회", "과제 확인"]
SCOPES = {"all": "전체", "group": "그룹", "one": "개별", "none": "수업 지원"}
# 오답 카드 상태 → (이름, 다음 담당, 다음 할 일)
CARD = {"none": ("조치 전", "조교", "오답 지도"), "retry": ("재풀이 대기", "조교", "재풀이 결과 확인"),
        "rewrong": ("재오답 후 지도 대기", "조교", "다시 틀린 문항 지도"), "check": ("이해 확인 대기", "조교", "학생이 설명할 수 있는지 확인"),
        "owner": ("원장 답변 대기", "원장", "질문에 답변"), "more": ("추가 지도 필요", "조교", "추가 지도"),
        "solved": ("해결", "", "")}
ACT_TO_KIND = {"fix": "개별 첨삭", "retry_order": "재풀이 지도", "understood": "이해 확인"}
MAX_TEXT = 1000
TS = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?$")
RID = re.compile(r"^[A-Za-z0-9_-]{6,40}$")


# ── 작은 도구 ─────────────────────────────────────────────
def _txt(v, n=MAX_TEXT) -> str:
    return str(v or "").strip()[:n]


def _ts(v) -> str:
    """'2027-01-02 10:15' · '2027-01-02 10:15:30' → 초까지. 모양이 아니면 ''."""
    t = _txt(v, 19).replace("T", " ")
    if not TS.match(t):
        return ""
    t = t if len(t) == 19 else t + ":00"
    try:
        datetime.strptime(t, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return ""
    return t


def _hm(t: str) -> str:
    return t[11:16] if len(t or "") >= 16 else "시각 미확인"


def _minutes(a: str, b: str) -> Optional[int]:
    try:
        d = datetime.strptime(b, "%Y-%m-%d %H:%M:%S") - datetime.strptime(a, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return None
    return int(d.total_seconds() // 60) if d.total_seconds() >= 0 else None


def clean_ref(r) -> dict:
    """교재 · 회차 · 쪽 · 문항. 모두 선택이다."""
    r = r if isinstance(r, dict) else {}
    return {"book": _txt(r.get("book"), 60), "round": _txt(r.get("round"), 20), "page": _txt(r.get("page"), 20),
            "no": _txt(r.get("no"), 10)}


def ref_key(r: dict) -> str:
    r = r or {}
    return "|".join(str(r.get(k) or "") for k in ("book", "round", "page", "no"))


def ref_label(r: dict, with_no=True) -> str:
    r = r or {}
    parts = [r.get("book") or "", (r.get("round") + "회") if r.get("round") else "", (r.get("page") + "쪽") if r.get("page") else ""]
    if with_no and r.get("no"):
        parts.append(r["no"] + "번")
    return " ".join(p for p in parts if p)


def _pick(values, allowed, n=12) -> list:
    out = []
    for v in (values if isinstance(values, list) else []):
        v = _txt(v, 30)
        if v in allowed and v not in out:
            out.append(v)
    return out[:n]


def _when(e: dict) -> str:
    """줄 세울 때 쓰는 시각 — 본 시각이 없으면 입력한 시각."""
    return e.get("at") or e.get("entered_at") or ""


def _order(e: dict):
    """시간순. 같은 시각(같은 초 · 같은 분으로 고친 기록)은 입력한 순서(seq)대로 — 조치 순서가 뒤바뀌면 상태가 달라진다."""
    return (_when(e), e.get("entered_at") or "", e.get("seq") or 0, e.get("id") or "")


def _live(events) -> List[dict]:
    return sorted((e for e in events if not e.get("canceled")), key=_order)


# ── 기록 한 건 다듬기 (입력 → 저장할 모양) ─────────────────────
def clean_event(etype: str, d: dict, roster_ids: set) -> dict:
    d = d if isinstance(d, dict) else {}
    if etype == "question":
        st = d.get("status") if d.get("status") in Q_STATUS else "waiting"
        return {"text": _txt(d.get("text")), "ref": clean_ref(d.get("ref")), "status": st, "answer": _txt(d.get("answer")),
                "origin": "handoff" if d.get("origin") == "handoff" else "student", "extra_kinds": _pick(d.get("extra_kinds"), TEACH_KINDS)}
    if etype == "problem":
        if d.get("state") not in P_STATES:
            raise HTTPException(400, "시작 확인 · 풀이 중 · 완료 확인 · 막힘 중 하나를 골라 주세요.")
        ref = clean_ref(d.get("ref"))
        if not ref["no"]:
            raise HTTPException(400, "문제 번호를 넣어 주세요.")
        try:
            attempt = max(1, min(9, int(d.get("attempt") or 1)))
        except (TypeError, ValueError):
            attempt = 1
        return {"ref": ref, "state": d["state"], "attempt": attempt}
    if etype == "state":
        out = {"states": _pick(d.get("states"), STUDENT_STATES), "state_etc": _txt(d.get("state_etc"), 200),
               "attitudes": _pick(d.get("attitudes"), ATTITUDES), "attitude_etc": _txt(d.get("attitude_etc"), 200),
               "actions": _pick(d.get("actions"), STATE_ACTIONS), "note": _txt(d.get("note"))}
        if not (out["states"] or out["state_etc"] or out["attitudes"] or out["attitude_etc"] or out["actions"] or out["note"]):
            raise HTTPException(400, "상태나 태도를 하나 이상 골라 주세요.")
        return out
    if etype == "grade":
        ref = clean_ref(d.get("ref"))
        ref["no"] = ""
        marks = {}
        for no, m in (d.get("marks") if isinstance(d.get("marks"), dict) else {}).items():
            no = _txt(no, 10)
            if no and m in MARKS and len(marks) < 200:
                marks[no] = m
        if not marks:
            raise HTTPException(400, "채점한 문항이 없습니다.")
        return {"ref": ref, "marks": marks, "correction": bool(d.get("correction")), "note": _txt(d.get("note"), 200)}
    if etype == "action":
        if d.get("act") not in ACTS:
            raise HTTPException(400, "어떤 조치인지 골라 주세요.")
        ref = clean_ref(d.get("ref"))
        if not ref["no"]:
            raise HTTPException(400, "문항을 골라 주세요.")
        return {"ref": ref, "act": d["act"], "text": _txt(d.get("text")), "qid": _txt(d.get("qid"), 80),
                "extra_kinds": _pick(d.get("extra_kinds"), TEACH_KINDS)}
    if etype == "activity":
        kinds = _pick(d.get("kinds"), TEACH_KINDS + SUPPORT_KINDS)
        if not kinds:
            raise HTTPException(400, "활동을 하나 이상 골라 주세요.")
        scope = d.get("scope") if d.get("scope") in SCOPES else "one"
        pids = [p for p in dict.fromkeys(d.get("pids") if isinstance(d.get("pids"), list) else []) if p in roster_ids]
        teaching = any(k in TEACH_KINDS for k in kinds)
        if scope == "none" and teaching:
            raise HTTPException(400, "지도 활동은 대상 학생을 골라 주세요.")
        if scope != "none" and not pids:
            if teaching:
                raise HTTPException(400, "대상 학생을 골라 주세요.")
            scope = "none"
        if scope == "one" and len(pids) != 1:
            scope = "group"
        if scope == "none":
            pids = []
        details = d.get("details") if isinstance(d.get("details"), dict) else {}
        link = clean_ref(d.get("link_item")) if d.get("link_item") else {}
        return {"scope": scope, "pids": pids, "kinds": kinds, "details": {k: _txt(details.get(k), 300) for k in kinds if _txt(details.get(k))},
                "ref": clean_ref(d.get("ref")), "reaction": _txt(d.get("reaction"), 300), "next": _txt(d.get("next"), 300),
                "link_item": link if link.get("no") and scope == "one" else {}}
    raise HTTPException(400, "알 수 없는 기록입니다.")


# ── 셈 (저장된 기록 → 화면에 보여 줄 것) ───────────────────────
def grade_items(events: List[dict]) -> Dict[str, Dict[str, dict]]:
    """학생 → 문항 → 첫 채점. 같은 문항을 다시 열어도 첫 결과는 한 번만 센다. [채점 정정]만 바꾼다."""
    out: Dict[str, Dict[str, dict]] = {}
    grades = sorted((e for e in events if e.get("type") == "grade" and not e.get("canceled")),
                    key=lambda e: (e.get("entered_at") or "", e.get("seq") or 0, e.get("id") or ""))
    for e in grades:
        items = out.setdefault(e.get("pid") or "", {})
        for no, mark in (e.get("marks") or {}).items():
            ref = {**(e.get("ref") or {}), "no": no}
            key = ref_key(ref)
            cur = items.get(key)
            if cur is None:
                items[key] = {"ref": ref, "first": mark, "graded_at": e.get("at") or "", "by": e.get("author") or "", "fixes": []}
            elif e.get("correction"):
                if cur["first"] != mark:
                    cur["fixes"].append({"from": cur["first"], "to": mark, "at": e.get("at") or e.get("entered_at") or "", "by": e.get("author") or ""})
                    cur["first"] = mark
            elif cur["first"] in ("wait", "skip") and mark != cur["first"]:
                cur["first"], cur["graded_at"], cur["by"] = mark, e.get("at") or "", e.get("author") or ""
    return out


def grade_summary(items: Dict[str, dict]) -> dict:
    c = {m: 0 for m in MARKS}
    for it in items.values():
        c[it["first"]] += 1
    graded = c["o"] + c["x"]
    rate = round(c["o"] / graded * 100, 1) if graded else None
    return {"total": sum(c.values()), "right": c["o"], "wrong": c["x"], "skip": c["skip"], "wait": c["wait"],
            "solved_n": c["o"] + c["x"] + c["wait"], "graded": graded,
            "rate": (int(rate) if rate is not None and rate == int(rate) else rate),
            "rate_label": "채점 전" if rate is None else f"{int(rate) if rate == int(rate) else rate}%"}


def _no_sort(no: str):
    m = re.match(r"^\d+", no or "")
    return (int(m.group()) if m else 10 ** 6, no or "")


def wrong_cards(pid: str, items: Dict[str, dict], events: List[dict]) -> List[dict]:
    """틀린 문항마다 카드 한 장 — 첫 결과부터 마지막 조치까지, 지금 상태와 다음 할 일."""
    live = _live(events)
    cards = []
    for key, it in items.items():
        if it["first"] != "x":
            continue
        hist = []
        for e in live:
            if e.get("pid") != pid and pid not in (e.get("pids") or []):
                continue
            if e.get("type") == "action" and ref_key(e.get("ref")) == key:
                hist.append({"id": e["id"], "at": e.get("at") or "", "sort": _when(e), "by": e.get("author") or "", "act": e["act"],
                             "label": ACTS[e["act"]], "text": e.get("text") or "", "qid": e.get("qid") or ""})
            elif e.get("type") == "activity" and e.get("link_item") and ref_key(e["link_item"]) == key and (e.get("pids") or [None])[0] == pid:
                fix = "개별 첨삭" in (e.get("kinds") or [])
                hist.append({"id": e["id"], "at": e.get("at") or "", "sort": _when(e), "by": e.get("author") or "",
                             "act": "fix" if fix else "note", "label": "조교 첨삭" if fix else " · ".join(e.get("kinds") or []),
                             "text": " / ".join(v for v in (e.get("details") or {}).values() if v), "qid": ""})
            elif e.get("type") == "question" and e.get("item") and ref_key(e["item"]) == key and e.get("pid") == pid and e.get("owner_answer"):
                t = e.get("owner_answered_at") or ""
                hist.append({"id": e["id"] + ":a", "at": t, "sort": t, "by": "원장님", "act": "owner_answer", "label": "원장 답변",
                             "text": e.get("owner_answer") or "", "qid": e["id"]})
        hist.sort(key=lambda h: h["sort"])                 # 안정 정렬 — 같은 시각은 입력한 순서 그대로
        status, tries = "none", 1
        for h in hist:
            a = h["act"]
            if a == "fix":
                status = "check"
            elif a == "retry_order":
                status = "retry"
            elif a in ("retry_right", "retry_wrong"):
                tries += 1
                h["try"] = tries
                h["label"] = f"{tries}차 {'정답' if a == 'retry_right' else '오답'}"
                status = "solved" if a == "retry_right" else "rewrong"
            elif a == "owner_q":
                status = "owner"
            elif a == "owner_answer":
                status = "check"
            elif a == "understood":
                status = "solved"
            elif a == "need_more":
                status = "more"
        name, who, todo = CARD[status]
        cards.append({"key": key, "ref": it["ref"], "no": it["ref"]["no"], "label": ref_label(it["ref"]), "status": status, "status_label": name,
                      "solved": status == "solved", "next_who": who, "next_todo": todo, "graded_at": it.get("graded_at") or "",
                      "history": [{k: v for k, v in h.items() if k != "sort"} for h in hist],
                      "summary": " → ".join(h["label"] for h in hist) or "아직 조치 없음"})
    cards.sort(key=lambda c: (c["ref"].get("book") or "", c["ref"].get("round") or "", c["ref"].get("page") or "", _no_sort(c["no"])))
    return cards


def problem_log(pid: str, events: List[dict]) -> List[dict]:
    """문항 · 풀이 시도마다 본 시각. 시작과 완료를 모두 봤을 때만 '확인된 경과 시간'을 셈한다."""
    groups: Dict[str, dict] = {}
    for e in _live(events):
        if e.get("type") != "problem" or e.get("pid") != pid:
            continue
        k = ref_key(e.get("ref")) + "#" + str(e.get("attempt") or 1)
        g = groups.setdefault(k, {"ref": e.get("ref") or {}, "attempt": e.get("attempt") or 1, "label": ref_label(e.get("ref")), "marks": []})
        g["marks"].append({"id": e["id"], "at": e.get("at") or "", "state": e["state"], "label": P_STATES[e["state"]]})
    out = []
    for g in groups.values():
        start = next((m["at"] for m in g["marks"] if m["state"] == "start" and m["at"]), "")
        done = next((m["at"] for m in g["marks"] if m["state"] == "done" and m["at"] and (not start or m["at"] >= start)), "")
        g["start_at"], g["done_at"] = start, done
        g["elapsed"] = _minutes(start, done) if start and done else None
        g["elapsed_label"] = f"경과 {g['elapsed']}분" if g["elapsed"] is not None else "경과 시간 미확인"
        out.append(g)
    return out


def journal(session: dict, events: List[dict]) -> List[dict]:
    """조교 활동 일지 — 직접 적은 활동과, 이미 입력한 업무(답변 · 첨삭 · 재풀이 · 이해 확인 · 채점)를 한 줄씩.
    기록 한 건이 일지 한 줄이다. 같은 일을 두 번 세지 않는다."""
    rows = []
    for e in _live(events):
        t, base = e.get("type"), {"id": e["id"], "src": e.get("type"), "by": e.get("author") or "", "auto": True, "ref": e.get("ref") or {},
                                  "reaction": "", "next": "", "scope": "one", "pids": [e.get("pid")] if e.get("pid") else []}
        if t == "activity":
            kinds = e.get("kinds") or []
            rows.append({**base, "auto": False, "at": e.get("at") or "", "sort": _when(e), "scope": e.get("scope") or "one", "pids": e.get("pids") or [],
                         "kinds": kinds, "details": e.get("details") or {}, "reaction": e.get("reaction") or "", "next": e.get("next") or "",
                         "ref": e.get("link_item") or e.get("ref") or {}, "guidance": any(k in TEACH_KINDS for k in kinds)})
        elif t == "question":
            if e.get("origin") != "handoff":                  # 조교가 원장님께 넘긴 건은 '원장님 질문' 조치 한 줄로 이미 나온다
                rows.append({**base, "at": e.get("at") or "", "sort": _when(e), "kinds": ["질문 접수"], "guidance": False,
                             "details": {"질문 접수": e.get("text") or "(내용 미입력)"}})
            if e.get("status") == "explained":
                kinds = ["질문 답변"] + [k for k in (e.get("extra_kinds") or []) if k != "질문 답변"]
                rows.append({**base, "id": e["id"] + ":ans", "at": e.get("handled_at") or "", "sort": e.get("handled_at") or _when(e),
                             "by": e.get("handled_by") or e.get("author") or "", "kinds": kinds, "guidance": True,
                             "details": {"질문 답변": e.get("answer") or ""}})
        elif t == "action":
            kind = ACT_TO_KIND.get(e["act"])
            kinds = ([kind] if kind else [ACTS[e["act"]]]) + [k for k in (e.get("extra_kinds") or []) if k != kind]
            rows.append({**base, "at": e.get("at") or "", "sort": _when(e), "kinds": kinds, "guidance": bool(kind),
                         "details": {kinds[0]: e.get("text") or ""}})
        elif t == "grade":
            m = e.get("marks") or {}
            rows.append({**base, "at": e.get("at") or "", "sort": _when(e), "kinds": ["채점 정정" if e.get("correction") else "채점"], "guidance": False,
                         "details": {"채점": f"{len(m)}문항"}})
    rows.sort(key=lambda r: r["sort"])                     # 안정 정렬 — 같은 시각은 입력한 순서 그대로
    names = {p["id"]: p["name"] for p in session.get("roster") or []}
    for r in rows:
        r["names"] = [names.get(p, "?") for p in r["pids"]]
        r["scope_label"] = SCOPES.get(r["scope"], "")
        r["ref_label"] = ref_label(r.get("ref"))
        del r["sort"]
    return rows


def journal_counts(rows: List[dict], pid: str = "") -> dict:
    """지도 횟수 = 지도 기록 수(한 번에 두 가지를 해도 1회). 항목별 횟수는 따로 센다 — 더해서 총 횟수로 쓰지 않는다."""
    g = [r for r in rows if r.get("guidance") and (not pid or pid in r["pids"])]
    by_scope = {k: len([r for r in g if r["scope"] == k]) for k in ("all", "group", "one")}
    by_kind: Dict[str, int] = {}
    for r in g:
        for k in r["kinds"]:
            if k in TEACH_KINDS:
                by_kind[k] = by_kind.get(k, 0) + 1
    return {"guidance": len(g), "by_scope": by_scope, "by_kind": by_kind, "kind_total": sum(by_kind.values()),
            "students": len({p for r in g for p in r["pids"]})}


def build_view(session: dict, events: List[dict], memos: List[dict]) -> dict:
    """수업 한 건을 화면 · 보고용으로 셈한다. memos 는 보는 사람이 볼 수 있는 것만 받는다."""
    live = _live(events)
    items_all = grade_items(events)
    rows = journal(session, events)
    noq = session.get("no_q") or {}
    students, todo_owner = [], []
    check = {k: [] for k in ("wait", "no_action", "retry", "understand", "q_empty", "q_waiting", "q_owner", "state_none", "problem_none", "recheck")}
    for p in session.get("roster") or []:
        pid = p["id"]
        mine = [e for e in live if e.get("pid") == pid]
        qs = [e for e in mine if e["type"] == "question"]
        asked = [q for q in qs if q.get("origin") != "handoff"]
        q_rows = [{"id": q["id"], "at": q.get("at") or "", "text": q.get("text") or "", "empty": not (q.get("text") or "").strip(),
                   "status": q.get("status"), "status_label": Q_STATUS.get(q.get("status"), ""), "answer": q.get("answer") or "",
                   "handled_at": q.get("handled_at") or "", "origin": q.get("origin") or "student", "ref": q.get("ref") or {},
                   "ref_label": ref_label(q.get("ref")), "item": q.get("item") or {}, "owner_answer": q.get("owner_answer") or "",
                   "owner_answered_at": q.get("owner_answered_at") or "",
                   "owner_pending": q.get("status") == "owner" and not q.get("owner_answer")} for q in qs]
        states = [e for e in mine if e["type"] == "state"]
        last_state = next((e for e in reversed(states) if e.get("states") or e.get("state_etc")), None)
        last_att = next((e for e in reversed(states) if e.get("attitudes") or e.get("attitude_etc")), None)
        rechecks = []
        for i, e in enumerate(states):
            if "다시 확인 예정" in (e.get("actions") or []) and not e.get("recheck_done_at") and i == len(states) - 1:
                rechecks.append({"id": e["id"], "at": e.get("at") or ""})       # 뒤에 관찰을 더하면 풀린다
        probs = problem_log(pid, events)
        last_prob = next((e for e in reversed(mine) if e["type"] == "problem"), None)
        items = items_all.get(pid, {})
        cards = wrong_cards(pid, items, events)
        groups: Dict[str, dict] = {}
        for it in items.values():
            g = groups.setdefault(ref_key({**it["ref"], "no": ""}), {"label": ref_label(it["ref"], with_no=False), "items": {}})
            g["items"][ref_key(it["ref"])] = it
        g_rows = [{"label": g["label"], **grade_summary(g["items"]),
                   "wrong_nos": sorted((i["ref"]["no"] for i in g["items"].values() if i["first"] == "x"), key=_no_sort),
                   "wait_nos": sorted((i["ref"]["no"] for i in g["items"].values() if i["first"] == "wait"), key=_no_sort),
                   "skip_nos": sorted((i["ref"]["no"] for i in g["items"].values() if i["first"] == "skip"), key=_no_sort)} for g in groups.values()]
        acts = [e for e in mine if e["type"] == "action"]
        linked_fix = [e for e in live if e["type"] == "activity" and e.get("link_item") and (e.get("pids") or [None])[0] == pid and "개별 첨삭" in (e.get("kinds") or [])]
        guide = {"retry_right": len([a for a in acts if a["act"] == "retry_right"]), "retry_wrong": len([a for a in acts if a["act"] == "retry_wrong"]),
                 "fix": len([a for a in acts if a["act"] == "fix"]) + len(linked_fix),
                 "owner": len([c for c in cards if any(h["act"] == "owner_q" for h in c["history"])])}
        solved = [c for c in cards if c["solved"]]
        unsolved = [c for c in cards if not c["solved"]]
        last = max((_when(e) for e in mine), default="")
        st = {"id": pid, "name": p["name"], "seat": p.get("seat") or "", "nick": p.get("nick") or "",
              "last_at": last, "last_problem": ({"at": last_prob.get("at") or "", "label": ref_label(last_prob.get("ref")),
                                                 "state": P_STATES[last_prob["state"]]} if last_prob else None),
              "q_count": len(asked), "q_empty": len([q for q in q_rows if q["empty"]]), "q_waiting": len([q for q in q_rows if q["status"] == "waiting"]),
              "q_owner": len([q for q in q_rows if q["owner_pending"]]),
              "q_label": (f"질문 {len(asked)}건" if asked else ("질문 없음" if noq.get(pid) else "접수 기록 없음")), "no_q_at": noq.get(pid) or "",
              "questions": q_rows,
              "state_at": (last_state.get("at") or "") if last_state else "", "attitude_at": (last_att.get("at") or "") if last_att else "",
              "state_now": ((last_state.get("states") or []) + ([last_state["state_etc"]] if last_state.get("state_etc") else [])) if last_state else [],
              "attitude_now": ((last_att.get("attitudes") or []) + ([last_att["attitude_etc"]] if last_att.get("attitude_etc") else [])) if last_att else [],
              "state_label": "미확인" if not last_state else " · ".join((last_state.get("states") or []) + ([last_state["state_etc"]] if last_state.get("state_etc") else [])),
              "attitude_label": "미확인" if not last_att else " · ".join((last_att.get("attitudes") or []) + ([last_att["attitude_etc"]] if last_att.get("attitude_etc") else [])),
              "states": [{"id": e["id"], "at": e.get("at") or "", "states": e.get("states") or [], "state_etc": e.get("state_etc") or "",
                          "attitudes": e.get("attitudes") or [], "attitude_etc": e.get("attitude_etc") or "", "actions": e.get("actions") or [],
                          "note": e.get("note") or ""} for e in states],
              "rechecks": rechecks, "problems": probs,
              "grade": grade_summary(items), "grade_groups": g_rows, "cards": cards,
              "items": [{"group": ref_key({**it["ref"], "no": ""}), "no": it["ref"]["no"], "first": it["first"]} for it in items.values()],
              "solved_nos": [c["no"] for c in solved], "unsolved_nos": [c["no"] for c in unsolved],
              "guide": guide, "counts": journal_counts(rows, pid),
              "has_record": bool(mine) or any(pid in r["pids"] for r in rows)}
        students.append(st)
        for q in q_rows:
            if q["owner_pending"]:
                todo_owner.append({"pid": pid, "name": p["name"], "qid": q["id"], "at": q["at"], "ref_label": ref_label(q["item"] or q["ref"]), "text": q["text"]})
        tag = {"pid": pid, "name": p["name"]}
        if st["grade"]["wait"]:
            check["wait"].append({**tag, "note": f"{st['grade']['wait']}문항"})
        for key, status in (("no_action", ("none", "more", "rewrong")), ("retry", ("retry",)), ("understand", ("check",))):
            nos = [c["no"] for c in cards if c["status"] in status]
            if nos:
                check[key].append({**tag, "note": ", ".join(nos) + "번"})
        for key, n in (("q_empty", st["q_empty"]), ("q_waiting", st["q_waiting"]), ("q_owner", st["q_owner"])):
            if n:
                check[key].append({**tag, "note": f"{n}건"})
        if not last_state or not last_att:
            check["state_none"].append({**tag, "note": " · ".join(x for x in ("상태" if not last_state else "", "태도" if not last_att else "") if x) + " 미확인"})
        if not probs:
            check["problem_none"].append(tag)
        if rechecks:
            check["recheck"].append({**tag, "note": _hm(rechecks[0]["at"])})
    labels = {"wait": "채점 대기", "no_action": "조치 없는 오답", "retry": "재풀이 결과 미입력", "understand": "첨삭 후 이해 미확인",
              "q_empty": "질문 내용 미입력", "q_waiting": "답변 대기", "q_owner": "원장 확인 필요", "state_none": "상태 · 태도 미확인",
              "problem_none": "문제 기록 없음", "recheck": "재확인 예정"}
    by_target: Dict[str, list] = {}
    for m in memos:
        by_target.setdefault(f"{m.get('scope')}:{m.get('target') or ''}", []).append(m)
    return {"students": students, "journal": rows, "counts": journal_counts(rows),
            "header": {"q_empty": sum(s["q_empty"] for s in students), "q_waiting": sum(s["q_waiting"] for s in students),
                       "q_owner": sum(s["q_owner"] for s in students)},
            "owner_todo": todo_owner,
            "closing": [{"key": k, "label": labels[k], "students": v} for k, v in check.items()],
            "closing_open": sum(len(v) for v in check.values()),
            "memos": by_target}


def report_text(session: dict, view: dict) -> str:
    """원장 보고 — 인계할 일부터. 메모(조교 메모 · 원장 개인 메모)는 넣지 않는다. 기록에 없는 원인 · 성향은 쓰지 않는다."""
    L = [f"[정규수업 조교 기록] {session.get('date', '')} {session.get('class_name', '')} · {session.get('start_at', '')} 시작 · {session.get('minutes', '')}분 · 담당 {session.get('ta', '')}", ""]
    L.append("■ 인계할 일")
    todo = [f"· {t['name']} · {_hm(t['at'])} · {t['ref_label'] or '일반 질문'} · “{t['text'] or '(내용 미입력)'}” → 원장 답변 필요" for t in view["owner_todo"]]
    for s in view["students"]:
        for c in s["cards"]:
            if not c["solved"] and c["next_who"] == "조교":
                todo.append(f"· {s['name']} · {c['no']}번 · {c['status_label']} → 조교: {c['next_todo']}")
    L += todo or ["· 없음"]
    c = view["counts"]
    L += ["", "■ 조교 활동", f"· 지도 {c['guidance']}회(전체 {c['by_scope']['all']}회, 그룹 {c['by_scope']['group']}회, 개별 {c['by_scope']['one']}회) · 참여 학생 {c['students']}명"]
    if c["by_kind"]:
        L.append("· 항목별: " + " · ".join(f"{k} {n}회" for k, n in c["by_kind"].items()))
    for s in view["students"]:
        L += ["", f"■ {s['name']}" + (f" ({s['seat']})" if s["seat"] else "")]
        if not s["has_record"]:
            L.append("· 기록 없음")
            continue
        for g in s["grade_groups"]:
            L.append(f"· 최초 채점 | {g['label'] or '문항'} {g['total']}문항 중 {g['right']}개 정답, {g['wrong']}개 오답"
                     + (f", 미풀이 {g['skip']}개" if g["skip"] else "") + (f", 채점 대기 {g['wait']}개" if g["wait"] else "") + f", 정답률 {g['rate_label']}")
        if s["cards"]:
            L.append(f"· 오답 지도 | {len(s['cards'])}개 중 {len(s['solved_nos'])}개 해결" + (f"({', '.join(s['solved_nos'])}번)" if s["solved_nos"] else "")
                     + f", {len(s['unsolved_nos'])}개 미해결" + (f"({', '.join(s['unsolved_nos'])}번)" if s["unsolved_nos"] else ""))
            for card in s["cards"]:
                L.append(f"   - {card['no']}번: {card['summary']} → {card['status_label']}" + (f" (다음: {card['next_who']} — {card['next_todo']})" if card["next_who"] else ""))
            g = s["guide"]
            L.append(f"· 지도 내역 | 재풀이 결과 {g['retry_right'] + g['retry_wrong']}건(정답 {g['retry_right']}건, 오답 {g['retry_wrong']}건), 조교 첨삭 {g['fix']}건, 원장 인계 {g['owner']}건")
        L.append(f"· 질문 | {s['q_label']}")
        for q in s["questions"]:
            tail = f"원장 답변: {q['owner_answer']}" if q["owner_answer"] else (q["status_label"] + (f" — {q['answer']}" if q["answer"] else ""))
            L.append(f"   - {_hm(q['at'])} {q['ref_label'] or '일반'} “{q['text'] or '(내용 미입력)'}” → {tail}")
        for pr in s["problems"]:
            L.append(f"· 문제 | {pr['label']}" + (f" ({pr['attempt']}차)" if pr["attempt"] > 1 else "") + " — "
                     + ", ".join(f"{_hm(m['at'])} {m['label']}" for m in pr["marks"]) + f" · {pr['elapsed_label']}")
        for e in s["states"]:
            bits = e["states"] + ([e["state_etc"]] if e["state_etc"] else []) + e["attitudes"] + ([e["attitude_etc"]] if e["attitude_etc"] else [])
            L.append(f"· 상태·태도 | {_hm(e['at'])} " + " · ".join(bits) + (f" → 조치: {', '.join(e['actions'])}" if e["actions"] else "") + (f" ({e['note']})" if e["note"] else ""))
        if not s["states"]:
            L.append("· 상태·태도 | 미확인")
    return "\n".join(L)


# ── 시연 자료 (요청서 4번의 가상 수업 두 건) ─────────────────────
def demo_sessions(day: str, ta: str) -> List[dict]:
    t = lambda hm: f"{day} {hm}:00"                                            # noqa: E731
    ref = lambda no="": {"book": "독서 자료", "round": "1", "page": "12", "no": str(no)}   # noqa: E731
    roster = [{"id": "p1", "name": "학생 A", "seat": "1열 1번", "nick": ""}, {"id": "p2", "name": "학생 B", "seat": "1열 2번", "nick": ""},
              {"id": "p3", "name": "학생 C", "seat": "1열 3번", "nick": ""}]
    A, B = "p1", "p2"
    ev = lambda typ, pid, hm, **d: {"type": typ, "pid": pid, "at": t(hm), **d}      # noqa: E731
    s1 = [ev("problem", A, "10:12", ref=ref(7), state="start", attempt=1),
          ev("state", A, "10:15", states=["수업 참여 중"], attitudes=["지문에 근거 표시"], state_etc="", attitude_etc="", actions=[], note=""),
          ev("problem", A, "10:17", ref=ref(7), state="stuck", attempt=1),
          {**ev("question", A, "10:17", text="2번이랑 4번이 둘 다 맞는 것 같은데, 4번은 왜 틀려요?", ref=ref(7), status="explained",
                answer="두 선지의 범위를 2문단에서 비교하도록 안내", origin="student", extra_kinds=[]), "handled_at": t("10:19"), "handled_by": ta},
          ev("problem", A, "10:21", ref=ref(7), state="done", attempt=1),
          ev("problem", A, "10:24", ref=ref(8), state="solving", attempt=1),
          ev("state", A, "10:24", states=[], attitudes=["선지별로 비교"], state_etc="", attitude_etc="", actions=[], note=""),
          ev("problem", B, "10:27", ref=ref(5), state="solving", attempt=1),
          ev("question", B, "10:28", text="여기서 ‘그것’은 뭘 가리켜요?", ref=ref(5), status="owner", answer="", origin="student", extra_kinds=[]),
          ev("grade", A, "10:32", ref=ref(), marks={str(n): ("x" if n in (3, 5, 8, 10) else "o") for n in range(1, 11)}, correction=False, note=""),
          ev("action", A, "10:33", ref=ref(3), act="fix", text="선지의 ‘모든’과 본문의 ‘일부’를 비교함.", qid="", extra_kinds=[]),
          ev("action", A, "10:34", ref=ref(3), act="understood", text="학생이 적용 범위의 차이를 설명함.", qid="", extra_kinds=[]),
          ev("action", A, "10:35", ref=ref(5), act="retry_order", text="", qid="", extra_kinds=[]),
          ev("action", A, "10:37", ref=ref(5), act="retry_right", text="", qid="", extra_kinds=[]),
          ev("action", A, "10:38", ref=ref(8), act="retry_order", text="", qid="", extra_kinds=[]),
          ev("action", A, "10:40", ref=ref(8), act="retry_wrong", text="", qid="", extra_kinds=[]),
          ev("action", A, "10:41", ref=ref(8), act="fix", text="원인과 결과를 뒤바꾼 부분을 표시함.", qid="", extra_kinds=[]),
          ev("action", A, "10:42", ref=ref(10), act="owner_q", text="마지막 문장에서 글쓴이가 반대한다는 근거는 어디인가요?", qid="demo_q10", extra_kinds=[]),
          {**ev("question", A, "10:42", text="마지막 문장에서 글쓴이가 반대한다는 근거는 어디인가요?", ref=ref(10), status="owner", answer="",
                origin="handoff", extra_kinds=[]), "item": ref(10), "_id": "demo_q10"}]
    act = lambda hm, scope, pids, kinds, details: {"type": "activity", "pid": "", "at": f"{day} {hm}:00", "scope": scope, "pids": pids,   # noqa: E731
                                                   "kinds": kinds, "details": details, "ref": clean_ref({}), "reaction": "", "next": "", "link_item": {}}
    s2 = [act("14:05", "all", ["p1", "p2", "p3"], ["개념 설명"], {"개념 설명": "주장과 근거 구분"}),
          act("14:12", "one", ["p1"], ["개념 설명"], {"개념 설명": "근거와 예시 차이"}),
          act("14:20", "one", ["p1"], ["개념 설명"], {"개념 설명": "같은 개념을 다른 예문으로 다시 설명"}),
          act("14:28", "group", ["p2", "p3"], ["지문 다시 설명", "문제 풀이 도움"], {"지문 다시 설명": "2문단을 다시 읽기", "문제 풀이 도움": "8번 근거 찾기"}),
          act("14:37", "one", ["p2"], ["개별 첨삭"], {"개별 첨삭": "8번 풀이에 빠진 근거를 보완하도록 지도"})]
    base = {"date": day, "class_name": "시연반", "ta": ta, "roster": roster, "demo": True, "no_q": {}}
    return [({**base, "start_at": "10:00", "minutes": 60, "book": "독서 자료", "round": "1", "page": "12", "title": "시연 ① 수업 중 관찰 · 오답 지도"}, s1),
            ({**base, "start_at": "14:00", "minutes": 120, "book": "", "round": "", "page": "", "title": "시연 ② 조교 활동 일지"}, s2)]


# ── 주소 ─────────────────────────────────────────────────
class SessionReq(BaseModel):
    date: str = ""
    class_name: str = ""
    ta: str = ""
    start_at: str = ""
    minutes: int = 60
    book: str = ""
    round: str = ""
    page: str = ""
    roster: list = []


class SiteTokenReq(BaseModel):
    name: str = ""
    owner: bool = False
    people: list = []


class EventReq(BaseModel):
    rid: str = ""
    type: str = ""
    pid: str = ""
    at: str = ""
    at_unknown: bool = False
    data: dict = {}


class PatchReq(BaseModel):
    data: dict = {}
    at: Optional[str] = None
    at_unknown: bool = False
    cancel: Optional[bool] = None
    owner_answer: Optional[str] = None
    recheck_done: Optional[bool] = None


class MemoReq(BaseModel):
    rid: str = ""
    scope: str = "session"
    target: str = ""
    kind: str = "ta"
    text: str = ""


class NoQReq(BaseModel):
    pid: str = ""
    on: bool = True


def clean_roster(rows) -> List[dict]:
    """명단 — 이름이 같아도 줄마다 고유 번호(p1, p2 …)를 붙인다."""
    out = []
    for r in (rows if isinstance(rows, list) else [])[:80]:
        r = r if isinstance(r, dict) else {"name": r}
        name = _txt(r.get("name"), 30)
        if name:
            out.append({"id": f"p{len(out) + 1}", "name": name, "seat": _txt(r.get("seat"), 20), "nick": _txt(r.get("nick"), 20)})
    return out


def register(app, helpers: dict):
    H.update(helpers)
    db = lambda: H["db"]()                                              # noqa: E731
    now = lambda: H["now_kst"]().strftime("%Y-%m-%d %H:%M:%S")         # noqa: E731

    def site_user(token: str) -> Optional[dict]:
        """홈페이지 계정 출입증 → {name, owner}. 없거나 끝난 것은 None."""
        if db() is None:
            return None
        ref = db().collection(T_COL).document(hashlib.sha256(token.encode()).hexdigest())
        snap = ref.get()
        t = snap.to_dict() if snap.exists else None
        if not t or not t.get("name"):
            return None
        if (t.get("expires_at") or "") <= now():
            ref.delete()
            return None
        return {"name": t["name"], "owner": bool(t.get("owner"))}

    def people() -> List[str]:
        snap = need_db().collection(META_COL).document("people").get()
        return [n for n in ((snap.to_dict() or {}).get("names") or []) if isinstance(n, str)] if snap.exists else []

    def who(x_admin_token: Optional[str] = Header(None)) -> dict:
        if x_admin_token and x_admin_token.startswith(SITE_PREFIX):
            me = site_user(x_admin_token)
            if not me:
                raise HTTPException(401, "관리자 인증이 필요합니다.")
            return me
        name = H["resolve_admin_token"](x_admin_token) if x_admin_token else None
        if not name:
            raise HTTPException(401, "관리자 인증이 필요합니다.")
        return {"name": name, "owner": H["admin_role_of"](name) == "owner"}

    def need_db():
        if db() is None:
            raise HTTPException(503, "DB 연결 오류")
        return db()

    def load(sid: str, me: dict) -> dict:
        snap = need_db().collection(S_COL).document(_txt(sid, 80)).get()
        s = snap.to_dict() if snap.exists else None
        # 💡 없는 수업과 남의 수업을 같은 답으로 — 조교가 다른 수업이 있는지 알아낼 수 없게
        if not s or not (me["owner"] or s.get("ta") == me["name"]):
            raise HTTPException(404, "수업을 찾을 수 없습니다.")
        return {**s, "id": snap.id}

    def events_of(sid: str) -> List[dict]:
        return [{**(d.to_dict() or {}), "id": d.id} for d in need_db().collection(E_COL).where("session_id", "==", sid).stream()]

    def memos_for(sid: str, me: dict) -> List[dict]:
        """보는 사람이 볼 수 있는 메모만. 원장 개인 메모는 원장님에게만, 조교 메모는 쓴 조교와 원장님에게만."""
        out = []
        for d in need_db().collection(M_COL).where("session_id", "==", sid).stream():
            m = {**(d.to_dict() or {}), "id": d.id}
            if m.get("deleted"):
                continue
            if m.get("kind") == "owner":
                if me["owner"]:
                    out.append(m)
            elif me["owner"] or m.get("author") == me["name"]:
                out.append(m)
        out.sort(key=lambda m: (m.get("at") or "", m["id"]))
        return [{k: m.get(k, "") for k in ("id", "scope", "target", "kind", "text", "author", "at", "updated_at")} for m in out]

    def brief(s: dict, sid: str) -> dict:
        return {"id": sid, **{k: s.get(k, "") for k in ("date", "class_name", "ta", "start_at", "minutes", "book", "round", "page", "title")},
                "demo": bool(s.get("demo")), "students": len(s.get("roster") or [])}

    def full(sid: str, me: dict) -> dict:
        s = load(sid, me)
        ev = events_of(sid)
        view = build_view(s, ev, memos_for(sid, me))
        pub = {**brief(s, sid), "roster": s.get("roster") or [], "no_q": s.get("no_q") or {}}
        return {"success": True, "me": me, "session": pub, "view": view, "report": report_text(s, view), "now": now(),
                "events": [{k: v for k, v in e.items() if k != "session_id"} for e in _live(ev)]}

    @app.get("/api/admin/talog/me")
    def me_(me: dict = Depends(who)):
        return {"success": True, **me, "now": now(),
                "options": {"states": STUDENT_STATES, "attitudes": ATTITUDES, "state_actions": STATE_ACTIONS, "teach": TEACH_KINDS,
                            "support": SUPPORT_KINDS, "acts": ACTS, "q_status": Q_STATUS, "p_states": P_STATES, "marks": MARKS}}

    @app.get("/api/admin/talog/tas")
    def tas(me: dict = Depends(who)):
        """담당 조교로 고를 계정. 원장님만 목록을 본다(조교는 자기 수업만 연다)."""
        if not me["owner"]:
            return {"success": True, "names": [me["name"]]}
        names = sorted({d.id for d in need_db().collection("admins").stream()} | set(people()))
        return {"success": True, "names": names}

    @app.post("/api/admin/talog/site_token")
    def site_token(req: SiteTokenReq, x_notify_secret: Optional[str] = Header(None)):
        """홈페이지(logyedu.com) 서버가 로그인한 관리자 이름으로 조교 기록 전용 출입증을 받아 간다.
        홈페이지의 최고관리자는 원장님으로, 그 밖의 계정은 그 이름의 조교로 들어온다."""
        secret = os.environ.get("NOTIFY_SECRET", "").strip()
        if not secret or not x_notify_secret or not secrets.compare_digest(secret.encode(), x_notify_secret.strip().encode()):
            raise HTTPException(403, "forbidden")
        name = OWNER_NAME if req.owner else _txt(req.name, 40)
        if not name or (name == OWNER_NAME and not req.owner):       # 직원 계정이 원장님 이름을 쓸 수는 없다
            raise HTTPException(400, "이름이 없습니다.")
        stamp = H["now_kst"]()
        token = SITE_PREFIX + secrets.token_hex(24)
        need_db().collection(T_COL).document(hashlib.sha256(token.encode()).hexdigest()).set({
            "name": name, "owner": bool(req.owner), "created_at": stamp.strftime("%Y-%m-%d %H:%M:%S"),
            "expires_at": (stamp + timedelta(hours=SITE_HOURS)).strftime("%Y-%m-%d %H:%M:%S")})
        # 담당 조교로 고를 수 있게 홈페이지 직원 이름을 기억한다(원장님이 열 때는 직원 전체, 직원이 열 때는 본인)
        known = people()
        fresh = [_txt(n, 40) for n in (req.people if req.owner and isinstance(req.people, list) else [name])[:100]]
        merged = sorted({n for n in known + fresh if n and n != OWNER_NAME})
        if merged != known:
            need_db().collection(META_COL).document("people").set({"names": merged, "updated_at": stamp.strftime("%Y-%m-%d %H:%M:%S")})
        return {"success": True, "token": token, "name": name, "owner": bool(req.owner), "hours": SITE_HOURS}

    @app.get("/api/admin/talog/roster")
    def roster(class_name: str = "", me: dict = Depends(who)):
        return {"success": True, "names": H["class_roster"](_txt(class_name, 60))}

    @app.get("/api/admin/talog/sessions")
    def sessions(date: str = "", me: dict = Depends(who)):
        rows = []
        for d in need_db().collection(S_COL).stream():
            s = d.to_dict() or {}
            if (me["owner"] or s.get("ta") == me["name"]) and (not date or s.get("date") == date):
                rows.append(brief(s, d.id))
        rows.sort(key=lambda r: (r["date"], r["start_at"], r["id"]), reverse=True)
        return {"success": True, "sessions": rows[:200]}

    @app.post("/api/admin/talog/sessions")
    def open_session(req: SessionReq, me: dict = Depends(who)):
        day = _txt(req.date, 10)
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            raise HTTPException(400, "날짜를 골라 주세요.")
        if not re.match(r"^\d{2}:\d{2}$", _txt(req.start_at, 5)):
            raise HTTPException(400, "시작 시각을 넣어 주세요.")
        if req.minutes not in (60, 120):
            raise HTTPException(400, "수업 시간은 60분 또는 120분입니다.")
        ros = clean_roster(req.roster)
        if not ros:
            raise HTTPException(400, "학생 명단을 넣어 주세요.")
        if not _txt(req.class_name, 60):
            raise HTTPException(400, "반 이름을 넣어 주세요.")
        ta = _txt(req.ta, 40) if me["owner"] and _txt(req.ta, 40) else me["name"]
        sid = "s" + secrets.token_hex(8)                 # 같은 반이 같은 날 두 번 수업해도 따로 남는다
        need_db().collection(S_COL).document(sid).set({
            "date": day, "class_name": _txt(req.class_name, 60), "ta": ta, "start_at": _txt(req.start_at, 5), "minutes": req.minutes,
            "book": _txt(req.book, 60), "round": _txt(req.round, 20), "page": _txt(req.page, 20), "roster": ros, "no_q": {},
            "demo": False, "created_by": me["name"], "created_at": now()})
        return {"success": True, "id": sid}

    @app.get("/api/admin/talog/sessions/{sid}")
    def session_view(sid: str, me: dict = Depends(who)):
        return full(sid, me)

    @app.delete("/api/admin/talog/sessions/{sid}")
    def drop_session(sid: str, me: dict = Depends(who)):
        """시연 수업만 지운다(원장님). 실제 수업 기록은 지우는 주소가 없다."""
        s = load(sid, me)
        if not me["owner"] or not s.get("demo"):
            raise HTTPException(403, "시연 수업만 원장님이 지울 수 있습니다.")
        for col in (E_COL, M_COL):
            for d in need_db().collection(col).where("session_id", "==", sid).stream():
                d.reference.delete()
        need_db().collection(S_COL).document(sid).delete()
        return {"success": True}

    @app.post("/api/admin/talog/demo")
    def make_demo(me: dict = Depends(who)):
        """가상 학생 3명으로 요청서의 예시 수업 두 건을 만든다(시연 전용 표시가 붙는다)."""
        if not me["owner"]:
            raise HTTPException(403, "시연 수업은 원장님만 만들 수 있습니다.")
        day, ids = now()[:10], []
        for s, evs in demo_sessions(day, me["name"]):
            sid = "sdemo" + secrets.token_hex(6)
            need_db().collection(S_COL).document(sid).set({**s, "created_by": me["name"], "created_at": now()})
            for i, e in enumerate(evs):
                eid = f"{sid}_{e.pop('_id', None) or 'd%02d' % i}"
                if e.get("qid"):
                    e["qid"] = f"{sid}_{e['qid']}"
                need_db().collection(E_COL).document(eid).set({**e, "session_id": sid, "entered_at": e["at"], "seq": i, "author": me["name"], "updated_at": "",
                                                              "edits": [], "canceled": False})
            ids.append(sid)
        return {"success": True, "ids": ids}

    @app.post("/api/admin/talog/sessions/{sid}/events")
    def add_event(sid: str, req: EventReq, me: dict = Depends(who)):
        s = load(sid, me)
        if req.type not in TYPES:
            raise HTTPException(400, "알 수 없는 기록입니다.")
        if not RID.match(req.rid or ""):
            raise HTTPException(400, "저장 번호가 없습니다.")
        ids = {p["id"] for p in s.get("roster") or []}
        if req.type != "activity" and req.pid not in ids:
            raise HTTPException(400, "학생을 골라 주세요.")
        eid = f"{sid}_{req.rid}"
        ref = need_db().collection(E_COL).document(eid)
        if ref.get().exists:                              # 같은 저장 요청이 다시 와도(연속 탭 · 재전송) 한 건이다
            return {"success": True, "id": eid, "duplicate": True, **full(sid, me)}
        data = clean_event(req.type, req.data, ids)
        stamp = now()
        at = "" if req.at_unknown else (_ts(req.at) or stamp)
        doc = {"session_id": sid, "type": req.type, "pid": req.pid if req.type != "activity" else "", "at": at, "entered_at": stamp,
               "seq": time.time_ns(), "author": me["name"], "updated_at": "", "edits": [], "canceled": False, **data}
        if req.type == "question":
            if doc["status"] != "waiting":
                doc["handled_at"], doc["handled_by"] = at or stamp, me["name"]
            if (s.get("no_q") or {}).get(req.pid):        # 질문이 생기면 '질문 없음 확인'을 푼다
                # 💡 merge 저장은 묶음 안의 키를 지우지 못한다 — 지우는 대신 빈 값으로 덮는다
                need_db().collection(S_COL).document(sid).set({"no_q": {req.pid: ""}}, merge=True)
        if req.type == "action" and doc["act"] == "owner_q":
            # 원장님 질문 — 같은 문항에 답을 기다리는 질문이 있으면 그 건에 잇는다(목록에 한 번만 올라간다)
            key, evs = ref_key(doc["ref"]), events_of(sid)
            linked = next((e for e in evs if e.get("type") == "question" and e.get("pid") == req.pid and not e.get("canceled")
                           and ((doc["qid"] and e["id"] == doc["qid"]) or (e.get("item") and ref_key(e["item"]) == key and not e.get("owner_answer")))), None)
            if linked:
                doc["qid"] = linked["id"]
                upd = {"status": "owner", "item": doc["ref"], "updated_at": stamp}
                if doc["text"] and not linked.get("owner_ask"):
                    upd["owner_ask"] = doc["text"]
                need_db().collection(E_COL).document(linked["id"]).set(upd, merge=True)
            else:
                if not doc["text"]:
                    raise HTTPException(400, "원장님께 무엇을 물어봐야 하는지 적어 주세요.")
                doc["qid"] = eid + "_q"
                need_db().collection(E_COL).document(doc["qid"]).set({
                    "session_id": sid, "type": "question", "pid": req.pid, "at": at, "entered_at": stamp, "seq": doc["seq"] - 1, "author": me["name"], "updated_at": "",
                    "edits": [], "canceled": False, "text": doc["text"], "ref": doc["ref"], "item": doc["ref"], "status": "owner", "answer": "",
                    "origin": "handoff", "extra_kinds": []})   # 조교가 넘긴 건은 학생 질문 횟수에 더하지 않는다
        ref.set(doc)
        return {"success": True, "id": eid, **full(sid, me)}

    @app.patch("/api/admin/talog/events/{eid}")
    def edit_event(eid: str, req: PatchReq, me: dict = Depends(who)):
        ref = need_db().collection(E_COL).document(_txt(eid, 120))
        snap = ref.get()
        e = snap.to_dict() if snap.exists else None
        if not e:
            raise HTTPException(404, "기록을 찾을 수 없습니다.")
        s = load(e.get("session_id") or "", me)
        sid, stamp, upd = s["id"], now(), {}
        if req.owner_answer is not None:
            if not me["owner"] or e.get("type") != "question":
                raise HTTPException(403, "원장님만 답변할 수 있습니다.")
            upd.update({"owner_answer": _txt(req.owner_answer), "owner_answered_at": stamp if _txt(req.owner_answer) else ""})
        if req.data:
            merged = {**{k: v for k, v in e.items() if k not in ("session_id", "type", "pid", "at", "entered_at", "seq", "author", "updated_at", "edits", "canceled")},
                      **req.data}
            clean = clean_event(e["type"], merged, {p["id"] for p in s.get("roster") or []})
            if e["type"] == "question":
                clean["origin"] = e.get("origin") or "student"          # 누가 만든 질문인지는 바뀌지 않는다
                if clean["status"] != e.get("status") and clean["status"] != "waiting":
                    clean["handled_at"], clean["handled_by"] = stamp, me["name"]
            upd.update({k: v for k, v in clean.items() if e.get(k) != v})
        if req.at is not None or req.at_unknown:
            at = "" if req.at_unknown else _ts(req.at)
            if not req.at_unknown and not at:
                raise HTTPException(400, "시각을 다시 넣어 주세요.")
            if at != e.get("at"):
                upd["at"] = at                                            # 처음 입력한 시각(entered_at)은 그대로 남는다
        if req.cancel is not None and bool(req.cancel) != bool(e.get("canceled")):
            upd["canceled"] = bool(req.cancel)
        if req.recheck_done and e.get("type") == "state":
            upd["recheck_done_at"] = stamp
        if upd:
            before = {k: e.get(k) for k in upd}
            edits = list(e.get("edits") or []) + [{"at": stamp, "by": me["name"], "before": before}]
            # 💡 통째로 다시 쓴다 — merge 저장은 묶음(채점 표시 · 활동 내용) 안에서 빠진 키를 지우지 못한다
            ref.set({**e, **upd, "updated_at": stamp, "edits": edits[-30:]})
        return {"success": True, **full(sid, me)}

    @app.post("/api/admin/talog/sessions/{sid}/noq")
    def no_question(sid: str, req: NoQReq, me: dict = Depends(who)):
        s = load(sid, me)
        if req.pid not in {p["id"] for p in s.get("roster") or []}:
            raise HTTPException(400, "학생을 골라 주세요.")
        asked = any(e.get("type") == "question" and e.get("pid") == req.pid and e.get("origin") != "handoff" and not e.get("canceled")
                    for e in events_of(sid))
        if req.on and asked:
            raise HTTPException(400, "질문을 받은 학생입니다.")
        # 💡 merge 저장은 묶음 안의 키를 지우지 못한다 — 풀 때는 빈 값으로 덮는다
        need_db().collection(S_COL).document(sid).set({"no_q": {req.pid: now() if req.on else ""}}, merge=True)
        return full(sid, me)

    @app.post("/api/admin/talog/sessions/{sid}/memos")
    def add_memo(sid: str, req: MemoReq, me: dict = Depends(who)):
        load(sid, me)
        if not RID.match(req.rid or ""):
            raise HTTPException(400, "저장 번호가 없습니다.")
        if req.scope not in ("session", "student", "event", "item"):
            raise HTTPException(400, "메모를 붙일 곳을 골라 주세요.")
        kind = "owner" if req.kind == "owner" else "ta"
        if kind == "owner" and not me["owner"]:
            raise HTTPException(403, "원장 개인 메모는 원장님만 쓸 수 있습니다.")
        if not _txt(req.text):
            raise HTTPException(400, "메모 내용을 적어 주세요.")
        ref = need_db().collection(M_COL).document(f"{sid}_{req.rid}")
        if not ref.get().exists:                          # 메모는 덧붙는다 — 앞선 메모를 덮어쓰지 않는다
            ref.set({"session_id": sid, "scope": req.scope, "target": _txt(req.target, 160), "kind": kind, "text": _txt(req.text, 2000),
                     "author": me["name"], "at": now(), "updated_at": "", "deleted": False})
        return full(sid, me)

    @app.patch("/api/admin/talog/memos/{mid}")
    def edit_memo(mid: str, req: MemoReq, me: dict = Depends(who)):
        ref = need_db().collection(M_COL).document(_txt(mid, 120))
        snap = ref.get()
        m = snap.to_dict() if snap.exists else None
        # 💡 남의 메모 · 원장 개인 메모는 있는지조차 알려 주지 않는다(같은 404)
        if not m or m.get("deleted") or m.get("author") != me["name"] or (m.get("kind") == "owner" and not me["owner"]):
            raise HTTPException(404, "메모를 찾을 수 없습니다.")
        load(m.get("session_id") or "", me)
        if not _txt(req.text):
            raise HTTPException(400, "메모 내용을 적어 주세요.")
        ref.set({"text": _txt(req.text, 2000), "updated_at": now()}, merge=True)
        return full(m["session_id"], me)

    @app.delete("/api/admin/talog/memos/{mid}")
    def drop_memo(mid: str, me: dict = Depends(who)):
        """원장 개인 메모만 지울 수 있다(원장님 본인)."""
        ref = need_db().collection(M_COL).document(_txt(mid, 120))
        snap = ref.get()
        m = snap.to_dict() if snap.exists else None
        if not m or m.get("deleted") or not me["owner"] or m.get("kind") != "owner":
            raise HTTPException(404, "메모를 찾을 수 없습니다.")
        ref.set({"deleted": True, "text": "", "updated_at": now()}, merge=True)
        return full(m["session_id"], me)
