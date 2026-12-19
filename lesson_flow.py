"""수업 진행 순서 · 학생별 오늘 할 일 — 계산만 (2026-12-19, 원장님 요청).

DB 없이 돌아가는 계산만 둔다(따로 시험할 수 있게). DB 읽기 · 쓰기는 lesson_api.py 가 한다.

① 수업 진행: 선생님이 교실 · 학생(1~2명, 그 이상도 됨) · 순서(단계마다 종류 · 제목 · 분)를 정해 수업을 켠다.
   선생님 화면과 학생 태블릿에 같은 순서가 뜨고, 지금 단계 · 남은 시간이 함께 움직인다.
   교실마다 수업을 따로 켤 수 있다(교실 1 · 2 · 3 동시에). 한 교실에는 한 번에 수업 하나.
② 시간: 서버 시각(초)으로 센다. 단계를 넘기면 그 단계에 실제로 쓴 시간이 남는다.
   일시 정지 · 시간 늘리기(+1분, +5분)가 된다. 문제 풀이 단계는 학생 화면에 남은 시간을 크게 보여 주고,
   학생이 '다 풀었어요'를 누르면 걸린 시간을 학생별로 남긴다.
③ 선생님만 보는 메모(tnote)는 학생 화면으로 보내지 않는다.
④ 학생별 할 일: 선생님이 학생에게 '다음 수업까지 할 일'을 남기면 학생 홈 '오늘 할 일'에 뜨고, 학생이 체크한다.
⑤ 교실 화면 · 주의 주기 (같은 날 추가): 교실 모니터(태블릿을 연결)에 큰 화면을 띄운다.
   선생님이 '조용히 · 졸지 마 · 집중 · 칭찬 · 직접 한 말'을 누르면 교실 화면 · 학생 태블릿에 크게 뜨고 말로도 한다.
   교실 화면이 카메라 · 마이크로 졸음 · 소음을 알아채면 같은 경고를 낸다(영상 · 소리는 태블릿 밖으로 나가지 않는다).
   '집중 체크'를 켜면 학생 태블릿에 30초 안에 누를 버튼이 뜨고, 누가 눌렀는지 선생님이 본다(조는 학생 찾기).
⑥ 시간 정해 문제 풀기 · 채점 (같은 날 추가): 문제 풀이 단계에 정답이 들어 있는 과제(hw)를 붙이면
   학생 태블릿에 답 고르는 칸이 뜨고, 제출하면 그 과제 채점(과제 제출 기록)으로 바로 채점한다.
   선생님은 수업 중에 '지금 이 과제를 N분 동안' 하고 시계를 새로 시작할 수 있다(assign).
   시간이 다 되면 학생 화면이 지금까지 고른 답으로 저절로 낸다. 점수는 선생님 화면에만(교실 화면에는 '제출'만).
"""
import re
import time
from typing import Dict, List, Optional

KINDS = ["활동", "문제 풀이", "스마트 어휘", "숙제 확인", "정리", "쉬는 시간"]
STEP_MAX = 15
TITLE_MAX = 40
NOTE_MAX = 300
MIN_MINUTES, MAX_MINUTES = 1, 180
STUDENT_MAX = 6
ROOM_MAX = 20
TASK_MAX = 120
HW_MAX = 100                 # 과제 제목 길이
SUBMIT_GRACE = 60            # 선생님이 다음 단계로 넘긴 뒤에도 이 초 안에는 앞 단계 답을 받는다(자동 제출)
DONE_KEEP_DAYS = 2           # 학생이 체크한 할 일은 이틀 동안 '한 일'로 보이고 그 뒤 목록에서 빠진다

DEFAULT_STEPS = [
    {"kind": "스마트 어휘", "title": "어휘 · 개념 퀴즈", "minutes": 5},
    {"kind": "숙제 확인", "title": "지난 숙제 · 틀린 문제 확인", "minutes": 10},
    {"kind": "활동", "title": "오늘 개념 설명", "minutes": 15},
    {"kind": "문제 풀이", "title": "문제 풀이", "minutes": 15},
    {"kind": "정리", "title": "정리 · 다음 숙제 안내", "minutes": 5},
]


def _int(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def clean_steps(steps) -> List[dict]:
    out = []
    for s in list(steps or [])[:STEP_MAX]:
        s = s if isinstance(s, dict) else {}
        title = str(s.get("title") or "").strip()[:TITLE_MAX]
        kind = s.get("kind") if s.get("kind") in KINDS else "활동"
        if not title:
            title = kind
        hw = str(s.get("hw") or "").strip()[:HW_MAX] if kind == "문제 풀이" else ""
        extra = {"qk": [str(k)[:10] for k in list(s.get("qk") or [])[:200]], "paper": bool(s.get("paper"))} \
            if hw and s.get("qk") else {}       # 과제 칸 모양(lesson_api 가 과제에서 읽어 넣은 것)
        out.append({"kind": kind, "title": title,
                    "minutes": max(MIN_MINUTES, min(MAX_MINUTES, _int(s.get("minutes"), 10))),
                    "note": str(s.get("note") or "").strip()[:NOTE_MAX],
                    "tnote": str(s.get("tnote") or "").strip()[:NOTE_MAX],
                    "hw": hw, **extra})
    return out


def clean_students(names) -> List[str]:
    out: List[str] = []
    for n in list(names or []):
        n = str(n or "").strip()
        if n and n not in out:
            out.append(n)
    return out[:STUDENT_MAX]


def clean_room(room) -> str:
    return str(room or "").strip()[:ROOM_MAX] or "교실 1"


def new_session(sid: str, title: str, room: str, students, steps, teacher: str, now: float, today: str) -> dict:
    steps = clean_steps(steps)
    return {"id": sid, "date": today, "title": str(title or "").strip()[:TITLE_MAX] or "오늘 수업",
            "room": clean_room(room), "students": clean_students(students), "steps": steps,
            "teacher": str(teacher or ""), "status": "running", "started": now, "ended": 0.0,
            "cur": 0, "step_started": now, "paused_at": 0.0, "paused_sec": 0.0,
            "extra": [0] * len(steps),          # 단계마다 늘린 분
            "spent": [0] * len(steps),          # 단계마다 실제로 쓴 초(넘길 때 더한다)
            "done": {}}                         # 학생 → {단계 번호(문자): 걸린 초}


def step_elapsed(s: dict, now: float) -> int:
    """지금 단계에서 흐른 초(일시 정지한 시간은 빼고)."""
    if s.get("status") != "running":
        return 0
    end = s["paused_at"] if s.get("paused_at") else now
    return max(0, int(end - float(s.get("step_started") or now) - float(s.get("paused_sec") or 0)))


def step_limit(s: dict, i: int) -> int:
    steps = s.get("steps") or []
    if not 0 <= i < len(steps):
        return 0
    extra = (s.get("extra") or [0] * len(steps))
    return 60 * (int(steps[i]["minutes"]) + int(extra[i] if i < len(extra) else 0))


def _close_step(s: dict, now: float):
    i = s["cur"]
    if 0 <= i < len(s["spent"]):
        s["spent"][i] = int(s["spent"][i]) + step_elapsed(s, now)
        s.setdefault("closed", {})[str(i)] = now


def go(s: dict, to: int, now: float) -> dict:
    """다른 단계로(다음 · 이전 · 고른 단계). 지금 단계에 쓴 시간을 남기고 새 단계 시계를 0부터."""
    if s.get("status") != "running":
        return s
    to = max(0, min(len(s["steps"]) - 1, _int(to, s["cur"])))
    if to == s["cur"]:
        return s
    _close_step(s, now)
    paused = bool(s.get("paused_at"))
    s.update(cur=to, step_started=now, paused_sec=0.0, paused_at=now if paused else 0.0)
    return s


def pause(s: dict, now: float) -> dict:
    if s.get("status") == "running" and not s.get("paused_at"):
        s["paused_at"] = now
    return s


def resume(s: dict, now: float) -> dict:
    if s.get("status") == "running" and s.get("paused_at"):
        s["paused_sec"] = float(s.get("paused_sec") or 0) + (now - float(s["paused_at"]))
        s["paused_at"] = 0.0
    return s


def add_minutes(s: dict, n: int) -> dict:
    """지금 단계 시간을 늘리거나(+) 줄인다(-). 단계 시간은 1분 아래로 내려가지 않는다."""
    if s.get("status") != "running":
        return s
    i, n = s["cur"], max(-30, min(30, _int(n)))
    base = int(s["steps"][i]["minutes"])
    s["extra"][i] = max(MIN_MINUTES - base, int(s["extra"][i]) + n)
    return s


def assign(s: dict, info: Optional[dict], minutes: int, now: float) -> dict:
    """선생님이 수업 중에 '지금 이 과제를 N분 동안 풀기'. 지금 단계를 문제 풀이로 바꾸고 시계를 0부터 다시 센다.
    info 는 과제 정보({title, qk, paper}) 또는 None(채점 없이 시간만). 이 단계의 제출 · '다 풀었어요'는 지운다."""
    if s.get("status") != "running":
        return s
    i = s["cur"]
    st = s["steps"][i]
    st["kind"] = "문제 풀이"
    if info:
        st.update(hw=str(info.get("title") or "")[:HW_MAX], qk=list(info.get("qk") or []), paper=bool(info.get("paper")),
                  title=str(info.get("title") or "")[:TITLE_MAX] or st["title"])
    else:
        st.update(hw="", qk=[], paper=False)
    st["minutes"] = max(MIN_MINUTES, min(MAX_MINUTES, _int(minutes, st["minutes"])))
    s["extra"][i] = 0
    s.update(step_started=now, paused_sec=0.0, paused_at=0.0)
    for d in (s.get("done") or {}).values():
        d.pop(str(i), None)
    for d in (s.get("scores") or {}).values():
        d.pop(str(i), None)
    s["assign_n"] = _int(s.get("assign_n")) + 1
    return s


def can_submit(s: dict, name: str, step: int, now: float) -> str:
    """학생이 이 단계 답을 낼 수 있나. 되면 '', 안 되면 까닭."""
    step = _int(step, -1)
    if s.get("status") != "running" or name not in (s.get("students") or []):
        return "진행 중인 수업이 아닙니다."
    if not 0 <= step < len(s["steps"]) or not s["steps"][step].get("hw"):
        return "채점할 문제가 없는 단계예요."
    if step != s["cur"]:
        closed = float((s.get("closed") or {}).get(str(step)) or 0)
        if step > s["cur"] or now - closed > SUBMIT_GRACE:
            return "선생님이 다음 단계로 넘어갔어요."
    if str(step) in ((s.get("scores") or {}).get(name) or {}):
        return "이미 냈어요."
    return ""


def save_score(s: dict, name: str, step: int, res: dict, now: float) -> Optional[dict]:
    """채점 결과를 남긴다(정답은 남기지 않는다). 걸린 초 · 시간 넘김도. 그 단계 '다 풀었어요'도 함께 누른다."""
    if can_submit(s, name, step, now):
        return None
    step = _int(step)
    sec = step_elapsed(s, now) if step == s["cur"] else int((s.get("spent") or [0] * (step + 1))[step])
    total = _int(res.get("total"))
    rec = {"c": _int(res.get("correct")), "t": total, "p": _int(res.get("score")),
           "wrongs": [_int(x) for x in (res.get("wrongs") or [])][:200],
           "unsure": [_int(x) for x in (res.get("unsure") or [])][:200],
           "sec": sec, "late": sec > step_limit(s, step) + 5, "auto": bool(res.get("auto"))}
    s.setdefault("scores", {}).setdefault(name, {})[str(step)] = rec
    s.setdefault("done", {}).setdefault(name, {}).setdefault(str(step), sec)
    return rec


def end(s: dict, now: float) -> dict:
    if s.get("status") == "running":
        if s.get("paused_at"):
            resume(s, now)
        _close_step(s, now)
        s.update(status="ended", ended=now)
    return s


def mark_done(s: dict, name: str, step: int, now: float, undo: bool = False) -> Optional[int]:
    """학생이 '다 했어요 / 다 풀었어요'. 지금 단계만 누를 수 있고, 걸린 초(이 단계가 시작된 뒤)를 남긴다."""
    if s.get("status") != "running" or name not in s.get("students", []) or _int(step, -1) != s["cur"]:
        return None
    mine = s.setdefault("done", {}).setdefault(name, {})
    key = str(s["cur"])
    if undo:
        mine.pop(key, None)
        return 0
    if key not in mine:
        mine[key] = step_elapsed(s, now)
    return mine[key]


AUTO_END_SEC = 30 * 60      # 마지막 단계 시간이 끝나고 이만큼 지나도 '수업 끝내기'를 안 누르면 저절로 끝낸다


def time_over(s: dict, now: float) -> bool:
    """마지막 단계까지 왔고 그 시간도 다 지났다 — '진행 중인 수업'에 '수업 시간 끝'으로 보인다."""
    steps = s.get("steps") or []
    return (s.get("status") == "running" and bool(steps) and s.get("cur", 0) >= len(steps) - 1
            and step_elapsed(s, now) >= step_limit(s, s.get("cur", 0)))


def auto_end_due(s: dict, now: float) -> bool:
    """수업 시간이 끝나고 AUTO_END_SEC 이 더 지났다(멈춤 중이면 끝내지 않는다)."""
    return (time_over(s, now) and not s.get("paused_at")
            and step_elapsed(s, now) - step_limit(s, s.get("cur", 0)) >= AUTO_END_SEC)


def _timing(s: dict, now: float) -> dict:
    i = s.get("cur", 0)
    el, lim = step_elapsed(s, now), step_limit(s, i)
    return {"cur": i, "elapsed": el, "limit": lim, "remaining": lim - el, "paused": bool(s.get("paused_at")),
            "over": time_over(s, now), "auto_end_in": max(0, lim + AUTO_END_SEC - el) if time_over(s, now) else 0,
            "total": int(sum(int(x) for x in s.get("spent") or []) + el), "server_now": now}


def student_view(s: dict, name: str, now: float) -> dict:
    """학생 태블릿에 보낼 것: 선생님 메모(tnote) · 다른 학생 기록은 빼고."""
    return {"id": s["id"], "title": s["title"], "room": s["room"], "status": s["status"],
            "steps": [{**{k: st[k] for k in ("kind", "title", "minutes", "note")},
                       **({"hw": st["hw"], "qk": list(st.get("qk") or []), "paper": bool(st.get("paper"))} if st.get("hw") else {})}
                      for st in s["steps"]],
            "limits": [step_limit(s, i) for i in range(len(s["steps"]))],
            "mine": (s.get("done") or {}).get(name, {}), "classmates": len(s.get("students", [])) - 1,
            "scores": (s.get("scores") or {}).get(name, {}), "assign_n": _int(s.get("assign_n")),
            "alert": _alert_for(s, now, name), "check": _check_for(s, now, name),
            "questions": [q for q in (s.get("questions") or []) if q.get("name") == name][-Q_SHOW:],
            **_timing(s, now)}


def teacher_view(s: dict, now: float) -> dict:
    return {**{k: s[k] for k in ("id", "title", "room", "students", "steps", "teacher", "status", "date",
                                   "started", "spent", "done")},
            "limits": [step_limit(s, i) for i in range(len(s["steps"]))],
            "alert": _alert_for(s, now, None), "check": _check_for(s, now, None),
            "alert_log": list(s.get("alert_log") or []),
            "scores": s.get("scores") or {}, "assign_n": _int(s.get("assign_n")),
            "questions": list(s.get("questions") or []),
            "screen_on": now - float(s.get("screen_at") or 0) <= SCREEN_ALIVE_SEC, **_timing(s, now)}


# ── ⑤ 교실 화면 · 주의 주기 ─────────────────────────
ALERT_KINDS = ("quiet", "sleep", "focus", "good", "say", "noise", "drowsy", "emo")   # noise · drowsy 는 교실 화면이 알아챈 것
# emo: 원장님 이모티콘(스티커)을 교실 화면 · 학생 태블릿에 띄운다. text 에 스티커 이름(아래 중 하나)
EMO_KEYS = ("sleep", "start", "hurry", "quiet", "where", "homework", "exam", "evidence", "wrong", "good", "moved", "believe",
            # 2026-12-19 두 번째 묶음
            "five", "pendown", "rest", "bye", "shh", "eyes", "mom", "phone", "watching", "hear", "wake", "caught",
            "ask", "readall", "stem", "nokey")
ALERT_TEXT_MAX = 60
ALERT_SHOW_SEC = 15          # 경고는 이 시간 동안만 화면에 보낸다(늦게 연 화면에 옛 경고가 뜨지 않게)
ALERT_LOG_MAX = 60
CHECK_SEC = 30               # 집중 체크: 이 안에 눌러야 한다
SCREEN_ALIVE_SEC = 12        # 교실 화면이 이 안에 물었으면 '켜져 있음'


def alert(s: dict, kind: str, who: str, text: str, now: float, by: str = "") -> Optional[dict]:
    """경고 하나를 낸다. who 는 그 수업 학생 이름이거나 ''(모두). 알 수 없는 종류 · 빈 말이면 None."""
    if kind not in ALERT_KINDS:
        return None
    who = who if who in (s.get("students") or []) else ""
    text = " ".join(str(text or "").split())[:ALERT_TEXT_MAX]
    if kind == "say" and not text:
        return None
    if kind == "emo" and text not in EMO_KEYS:
        return None
    n = _int((s.get("alert") or {}).get("n")) + 1
    s["alert"] = {"n": n, "kind": kind, "who": who, "text": text, "at": now, "by": str(by or "")[:20]}
    log = list(s.get("alert_log") or [])
    log.append({"kind": kind, "who": who, "at": now})
    s["alert_log"] = log[-ALERT_LOG_MAX:]
    return s["alert"]


def start_check(s: dict, now: float) -> dict:
    n = _int((s.get("check") or {}).get("n")) + 1
    s["check"] = {"n": n, "at": now, "sec": CHECK_SEC}
    s["here"] = {}
    return s["check"]


def answer_check(s: dict, name: str, n: int, now: float) -> Optional[int]:
    """학생이 집중 체크에 답한다. 이 수업 학생 · 지금 체크 · 시간 안(몇 초 여유)일 때만. 걸린 초."""
    c = s.get("check") or {}
    if name not in (s.get("students") or []) or not c or _int(c.get("n")) != _int(n):
        return None
    took = now - float(c.get("at") or 0)
    if took < 0 or took > _int(c.get("sec"), CHECK_SEC) + 5:
        return None
    here = s.setdefault("here", {})
    here.setdefault(name, int(round(took)))
    return here[name]


def _alert_for(s: dict, now: float, name: Optional[str]) -> Optional[dict]:
    a = s.get("alert") or {}
    if not a or now - float(a.get("at") or 0) > ALERT_SHOW_SEC:
        return None
    if name is not None and a.get("who") and a.get("who") != name:
        return None
    return {k: a.get(k) for k in ("n", "kind", "who", "text")}


def _check_for(s: dict, now: float, name: Optional[str]) -> Optional[dict]:
    c = s.get("check") or {}
    if not c:
        return None
    left = int(round(_int(c.get("sec"), CHECK_SEC) - (now - float(c.get("at") or 0))))
    here = s.get("here") or {}
    if name is None:
        return {"n": c.get("n"), "left": left, "here": dict(here)}
    if left <= 0:
        return None
    return {"n": c.get("n"), "left": left, "done": name in here}


# ── ⑦ 질문 받기 (보조 선생님, 2026-12-19) ───────────────
# 학생이 태블릿에서 질문하면 AI가 먼저 답하고(문제 푸는 중이면 정답 대신 힌트만), 선생님 화면 질문함에 쌓인다.
# 학생이 '쌤한테 물어볼래요'를 고르거나 AI 답으로 모르겠으면 선생님을 부른다(state wait) → 선생님이 '갈게' · 답 보내기 · 해결.
Q_TEXT_MAX = 300
Q_REPLY_MAX = 1500
Q_PER_STUDENT = 20           # 수업 하나에 한 학생이 할 수 있는 질문 수
Q_GAP_SEC = 10               # 한 학생이 연달아 물을 때 간격
Q_SHOW = 10                  # 학생 화면에 보일 내 질문 수
Q_STATES = ("thinking", "answered", "wait", "coming", "replied", "done")


def _q(s: dict, n: int) -> Optional[dict]:
    return next((q for q in (s.get("questions") or []) if _int(q.get("n")) == _int(n)), None)


def solving(s: dict, now: float) -> bool:
    """지금 문제 풀이 단계이고 시간이 남아 있다 — AI는 정답을 말하지 않고 힌트만 준다."""
    if s.get("status") != "running":
        return False
    st = (s.get("steps") or [{}])[s.get("cur", 0)]
    return st.get("kind") == "문제 풀이" and step_limit(s, s["cur"]) - step_elapsed(s, now) > 0


def add_question(s: dict, name: str, text: str, now: float, to_teacher: bool = False, photo: bool = False):
    """학생 질문 하나. (질문, '') 또는 (None, 안 되는 까닭)."""
    if s.get("status") != "running" or name not in (s.get("students") or []):
        return None, "진행 중인 수업이 아니에요."
    text = str(text or "").strip()[:Q_TEXT_MAX]
    if not text and not photo:
        return None, "궁금한 것을 적어 주세요."
    qs = s.setdefault("questions", [])
    mine = [q for q in qs if q.get("name") == name]
    if len(mine) >= Q_PER_STUDENT:
        return None, "이번 수업에서는 질문을 많이 했어요. 선생님께 손을 들어 주세요."
    if mine and now - float(mine[-1].get("at") or 0) < Q_GAP_SEC:
        return None, "조금만 있다가 다시 물어봐요."
    n = max([_int(q.get("n")) for q in qs] or [0]) + 1
    q = {"n": n, "name": name, "step": s.get("cur", 0), "text": text, "photo": bool(photo), "at": now,
         # 문제 푸는 중이라도 그 학생이 이미 채점받았으면 힌트만이 아니라 해설로 설명한다
         "to": "teacher" if to_teacher else "ai",
         "hint": solving(s, now) and str(s.get("cur", 0)) not in ((s.get("scores") or {}).get(name) or {}),
         "reply": "", "t_reply": "", "state": "wait" if to_teacher else "thinking"}
    qs.append(q)
    return q, ""


def set_ai_reply(s: dict, n: int, reply: str) -> Optional[dict]:
    """AI 답을 붙인다. 답이 비면(AI가 막힘) 선생님을 부른다."""
    q = _q(s, n)
    if q is None:
        return None
    q["reply"] = str(reply or "").strip()[:Q_REPLY_MAX]
    if q["state"] == "thinking":
        q["state"] = "answered" if q["reply"] else "wait"
    return q


def call_teacher(s: dict, name: str, n: int) -> Optional[dict]:
    """학생이 AI 답으로 모르겠다며 선생님을 부른다."""
    q = _q(s, n)
    if q is None or q.get("name") != name:
        return None
    if q["state"] in ("thinking", "answered", "done"):
        q["state"] = "wait"
    return q


def teacher_q(s: dict, act: str, n: int, text: str = "") -> Optional[dict]:
    """선생님: qcome(갈게) · qreply(답 보내기) · qdone(해결)."""
    q = _q(s, n)
    if q is None:
        return None
    if act == "qcome":
        q["state"] = "coming"
    elif act == "qreply":
        text = str(text or "").strip()[:Q_REPLY_MAX]
        if not text:
            return None
        q.update(t_reply=text, state="replied")
    elif act == "qdone":
        q["state"] = "done"
    else:
        return None
    return q


EXPL_MAX_Q = 5          # 한 질문에 AI에게 넘기는 해설 문항 수
EXPL_TEXT_MAX = 900     # 문항 하나의 문제 · 해설 글자 수


def expl_target(s: dict, q: dict) -> Optional[dict]:
    """🧑‍🏫 해설로 답할 수 있는가 — 원장님이 미리 넣어 둔 문제(과제)를 이 학생이 이미 채점받았을 때만.
    지금 단계부터 거꾸로 찾아 채점받은 문제 풀이 단계 하나. 질문에 '3번'처럼 번호가 있으면 그 문항,
    없으면 틀린 문항들. → {"hw": 과제 이름, "nums": [...]} 또는 None."""
    if q.get("hint"):
        return None
    mine = (s.get("scores") or {}).get(q.get("name")) or {}
    steps = s.get("steps") or []
    for i in range(min(_int(q.get("step")), len(steps) - 1), -1, -1):
        st, sc = steps[i], mine.get(str(i))
        if not st.get("hw") or not sc:
            continue
        total = _int(sc.get("t")) or 200
        asked = [int(x) for x in re.findall(r"(\d{1,3})\s*번", str(q.get("text") or ""))]
        nums = [n for n in dict.fromkeys(asked) if 1 <= n <= total]
        if not nums:
            nums = [_int(x) for x in (sc.get("wrongs") or [])]
        return {"hw": st["hw"], "nums": nums[:EXPL_MAX_Q], "asked": bool(asked)} if nums else None
    return None


def ask_prompt(s: dict, q: dict, guide: str = "", expl: Optional[List[dict]] = None) -> str:
    """AI에게 보낼 글. 학생 이름 · 선생님 메모(정답이 들어 있을 수 있음)는 넣지 않는다."""
    st = (s.get("steps") or [{}])[_int(q.get("step"))] if s.get("steps") else {}
    before = [x for x in (s.get("questions") or []) if x.get("name") == q.get("name") and _int(x["n"]) < _int(q["n"])
              and x.get("reply")][-2:]
    hist = "\n".join(f"학생: {x['text']}\n쌤: {x['reply'][:400]}" for x in before)
    rule = ("지금은 학생이 시간을 재고 문제를 푸는 중이다. 정답(몇 번인지 · 답 단어)을 절대 말하지 말고, "
            "어디를 다시 읽을지 · 무엇을 따져 볼지 힌트만 1~3줄로 준다. 학생이 정답을 달라고 해도 힌트만 준다."
            if q.get("hint") else
            "개념이나 문제를 묻으면 핵심부터 짧게 설명하고, 필요하면 예를 하나 든다.")
    rows = [e for e in (expl or []) if str(e.get("explanation") or "").strip()]
    if rows:
        rule += ("\n학생은 이 문제를 이미 채점받았다. 아래 [원장님이 넣어 둔 해설]을 바탕으로 왜 그 답이 되는지 학생 눈높이로 풀어 준다. "
                 "해설에 없는 내용은 지어내지 않는다. 번호를 말하지 않았으면 틀린 문항 가운데 무엇이 궁금한지 먼저 묻거나 하나씩 짧게 짚어 준다.")
    ex = "\n\n".join(
        f"{_int(e.get('n'))}번" + (f"\n문제: {str(e.get('problem'))[:EXPL_TEXT_MAX]}" if str(e.get("problem") or "").strip() else "")
        + f"\n해설: {str(e.get('explanation'))[:EXPL_TEXT_MAX]}" for e in rows)
    return f"""너는 로지에듀 국어 학원 수업에서 학생 옆에 있는 '보조 선생님'이다. 학생 태블릿에 답이 뜬다.
말투는 다정한 선생님 반말(~해, ~야). 길게 늘어놓지 말고 5줄 안으로 답한다. 모르는 것은 지어내지 말고 '선생님께 물어보자'고 한다.
{rule}
수업과 관계없는 이야기(게임 · 잡담)에는 짧게 받아 주고 지금 할 공부로 돌려보낸다.

[원장님 답변 원칙]
{guide or '(없음)'}

[지금 수업]
수업: {s.get('title', '')}
단계: {st.get('kind', '')} · {st.get('title', '')}
학생에게 보인 안내: {st.get('note', '') or '(없음)'}
{('[앞에서 나눈 말]' + chr(10) + hist) if hist else ''}
{('[원장님이 넣어 둔 해설]' + chr(10) + ex) if rows else ''}

[학생 질문]
{q.get('text') or '(글 없이 사진만 보냈다 — 사진 속 문제를 보고 무엇이 궁금한지 짐작해 도와준다)'}"""


def pick_for_student(sessions: List[dict], name: str) -> Optional[dict]:
    """학생이 들어 있는 진행 중 수업(여럿이면 가장 늦게 켠 것)."""
    mine = [s for s in sessions if s.get("status") == "running" and name in (s.get("students") or [])]
    return max(mine, key=lambda s: float(s.get("started") or 0)) if mine else None


def room_busy(sessions: List[dict], room: str) -> Optional[dict]:
    room = clean_room(room)
    return next((s for s in sessions if s.get("status") == "running" and s.get("room") == room), None)


# ── 학생별 할 일 ───────────────────────────────────────
def clean_task(text) -> str:
    return " ".join(str(text or "").split())[:TASK_MAX]


def visible_tasks(rows: List[dict], today: str) -> List[dict]:
    """학생 홈에 보일 할 일: 안 한 것 전부 + 최근 DONE_KEEP_DAYS 안에 한 것. 안 한 것 먼저, 기한 빠른 순."""
    from datetime import date, timedelta
    cut = (date.fromisoformat(today) - timedelta(days=DONE_KEEP_DAYS)).isoformat()
    out = [r for r in rows if not r.get("done_at") or str(r["done_at"])[:10] > cut]
    out.sort(key=lambda r: (bool(r.get("done_at")), r.get("due") or "9999", str(r.get("created") or "")))
    return out


def now_sec() -> float:
    return time.time()
