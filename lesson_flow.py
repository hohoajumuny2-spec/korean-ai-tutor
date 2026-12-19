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
"""
import time
from typing import Dict, List, Optional

KINDS = ["활동", "문제 풀이", "스마트 어휘", "숙제 확인", "정리"]
STEP_MAX = 15
TITLE_MAX = 40
NOTE_MAX = 300
MIN_MINUTES, MAX_MINUTES = 1, 180
STUDENT_MAX = 6
ROOM_MAX = 20
TASK_MAX = 120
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
        out.append({"kind": kind, "title": title,
                    "minutes": max(MIN_MINUTES, min(MAX_MINUTES, _int(s.get("minutes"), 10))),
                    "note": str(s.get("note") or "").strip()[:NOTE_MAX],
                    "tnote": str(s.get("tnote") or "").strip()[:NOTE_MAX]})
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


def _timing(s: dict, now: float) -> dict:
    i = s.get("cur", 0)
    el, lim = step_elapsed(s, now), step_limit(s, i)
    return {"cur": i, "elapsed": el, "limit": lim, "remaining": lim - el, "paused": bool(s.get("paused_at")),
            "total": int(sum(int(x) for x in s.get("spent") or []) + el), "server_now": now}


def student_view(s: dict, name: str, now: float) -> dict:
    """학생 태블릿에 보낼 것: 선생님 메모(tnote) · 다른 학생 기록은 빼고."""
    return {"id": s["id"], "title": s["title"], "room": s["room"], "status": s["status"],
            "steps": [{k: st[k] for k in ("kind", "title", "minutes", "note")} for st in s["steps"]],
            "limits": [step_limit(s, i) for i in range(len(s["steps"]))],
            "mine": (s.get("done") or {}).get(name, {}), "classmates": len(s.get("students", [])) - 1,
            **_timing(s, now)}


def teacher_view(s: dict, now: float) -> dict:
    return {**{k: s[k] for k in ("id", "title", "room", "students", "steps", "teacher", "status", "date",
                                   "started", "spent", "done")},
            "limits": [step_limit(s, i) for i in range(len(s["steps"]))], **_timing(s, now)}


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
