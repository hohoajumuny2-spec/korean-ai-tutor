"""홈페이지(logyedu.com) 관리자 화면에 보여 줄 '스마트 프로그램 소식' (2026-12-28 원장님).

  GET /api/site/feed?days=3            새로 올린 공지 · 과제, 학생이 낸 과제 · 시험 · 클리닉 결과, 반 · 학생 명단
  GET /api/site/feed?since=<시각>       그 시각부터 새로 생긴 것만 (화면이 1분마다 묻는다)
  GET /api/site/feed?since=…&roster=1   새로 생긴 것 + 명단

홈페이지 서버만 부른다 — 두 서버가 같이 아는 NOTIFY_SECRET 을 X-Notify-Secret 머리말로 보내야 답한다
(학생 이름 · 점수 · 반이라서). 읽기만 하고 아무것도 바꾸지 않는다.

💡 화면이 열려 있는 동안 1분마다 묻기 때문에, 그때마다 기록을 통째로 읽으면 하루 읽기 한도를 금방 쓴다.
   그래서 since 가 오면 그때부터 생긴 문서만 골라 읽고, 명단은 달라고 할 때만 읽는다.
   (파일을 올리느라 저장이 몇 초 늦는 글이 있어, 화면은 since 를 조금 앞당겨 묻고 겹친 것은 스스로 걸러 낸다.)
"""
import os
import re
import secrets
from datetime import timedelta
from typing import Optional

from fastapi import Header, HTTPException

H: dict = {}
MAX_DAYS = 14
MAX_ROWS = 300
STAMP = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?$")
# 학생이 한 일 가운데 화면에 보여 줄 것 (앱에 들어온 기록 같은 것은 뺀다)
RESULT_TYPES = ("과제 제출", "모의고사", "타임어택 퀴즈", "영어 단어 시험", "출제 문제", "논술 첨삭", "클리닉")


def clean_since(v) -> str:
    """'2026-12-28 14:02:11' 꼴만 받는다. 아니면 빈 글자(= 처음부터)."""
    t = str(v or "").strip().replace("T", " ")
    return t if STAMP.match(t) else ""


def cutoff(now, days) -> str:
    """days 일 전 0시. 1이면 오늘 0시부터."""
    try:
        n = int(days)
    except (TypeError, ValueError):
        n = 3
    n = max(1, min(MAX_DAYS, n))
    return (now - timedelta(days=n - 1)).strftime("%Y-%m-%d") + " 00:00:00"


def _recent(db, collection: str, field: str, start: str):
    """field 가 start 와 같거나 뒤인 문서를 새것부터."""
    rows = []
    for d in db.collection(collection).where(field, ">=", start).stream():
        row = d.to_dict() or {}
        row["_id"] = d.id
        rows.append(row)
    rows.sort(key=lambda r: str(r.get(field, "")), reverse=True)
    return rows[:MAX_ROWS]


def _who(row: dict) -> dict:
    """받는 사람: 반 목록과 따로 고른 학생 수 (학생 이름은 내보내지 않는다)."""
    classes = H["task_target_classes"](row)
    students = row.get("target_students") or []
    return {"classes": classes, "students": len(students) if isinstance(students, list) else 0}


def post_rows(db, start: str) -> list:
    """새로 올린 공지와 과제. 숨겨 둔 과제는 뺀다."""
    out = []
    for b in _recent(db, "board", "created_at", start):
        out.append({"kind": "공지", "title": str(b.get("title", "")), "group": "", "deadline": "",
                    "created_at": str(b.get("created_at", "")), **_who(b)})
    for h in _recent(db, "homeworks", "created_at", start):
        if h.get("hidden"):
            continue
        clinic = H["normalize_homework_kind"](h.get("kind")) == "clinic"
        out.append({"kind": "클리닉 과제" if clinic else "수업 과제",
                    "title": str(h.get("title", "") or h.get("_id", "")), "group": str(h.get("group", "") or ""),
                    "deadline": str(h.get("deadline", "") or ""),
                    "questions": int(h.get("question_count") or 0),
                    "created_at": str(h.get("created_at", "")), **_who(h)})
    out.sort(key=lambda r: r["created_at"], reverse=True)
    return out[:MAX_ROWS]


def result_rows(db, start: str) -> list:
    """학생이 낸 과제 · 시험 · 클리닉 결과."""
    out = []
    for r in _recent(db, "reports", "submitted_at", start):
        kind = str(r.get("type", ""))
        if kind not in RESULT_TYPES:
            continue
        wrongs = r.get("wrongs")
        row = {"student_name": str(r.get("student_name", "")), "title": str(r.get("task_name", "")),
               "type": kind, "score": str(r.get("score", "")), "percent": H["activity_percent"](r),
               "submitted_at": str(r.get("submitted_at", "")), "late": bool(r.get("late")),
               "wrong_count": len(wrongs) if isinstance(wrongs, list) else None}
        if kind == "과제 제출":
            row["hw_kind"] = H["normalize_homework_kind"](r.get("homework_kind"))
        if kind == "클리닉":
            row["summary"] = str(r.get("clinic_summary", "") or "")[:300]
        out.append(row)
    return out


def roster(db) -> dict:
    """반 목록과 학생별 반. 퇴원한 학생은 withdrawn 으로 표시해 함께 준다(홈페이지 명단과 견주려고)."""
    classes = []
    for d in db.collection("classes").stream():
        c = d.to_dict() or {}
        name = str(c.get("name", "") or d.id).strip()
        if name:
            classes.append({"name": name, "days": str(c.get("days", "") or ""),
                            "start_time": str(c.get("start_time", "") or ""),
                            "end_time": str(c.get("end_time", "") or "")})
    classes.sort(key=lambda c: c["name"])
    students = []
    for d in db.collection("students").stream():
        s = d.to_dict() or {}
        if H["is_preview"](d.id):
            continue
        info = H["targeting_info_from"](s)
        students.append({"name": d.id, "school": str(s.get("school", "") or ""), "grade": str(s.get("grade", "") or ""),
                         "classes": info["all_classes"], "withdrawn": bool(info["withdrawn"])})
    students.sort(key=lambda s: s["name"])
    return {"classes": classes, "students": students}


def build(db, now, days=3, since="", want_roster=None) -> dict:
    since = clean_since(since)
    start = since or cutoff(now, days)
    out = {"success": True, "now": now.strftime("%Y-%m-%d %H:%M:%S"), "from": start,
           "posts": post_rows(db, start), "results": result_rows(db, start)}
    # 처음 열 때는 명단까지, 1분마다 묻는 때는 달라고 할 때만
    if want_roster if want_roster is not None else not since:
        out["roster"] = roster(db)
    return out


def register(app, helpers: dict):
    H.update(helpers)

    @app.get("/api/site/feed")
    def site_feed(days: int = 3, since: str = "", roster: Optional[int] = None,
                  x_notify_secret: Optional[str] = Header(None)):
        secret = os.environ.get("NOTIFY_SECRET", "").strip()
        if not secret or not x_notify_secret or not secrets.compare_digest(secret, x_notify_secret.strip()):
            raise HTTPException(status_code=403, detail="forbidden")
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        try:
            return build(db, H["now_kst"](), days, since, None if roster is None else bool(roster))
        except Exception as e:
            print("스마트 프로그램 소식 실패:", type(e).__name__)
            return {"success": False, "detail": "기록을 불러오지 못했습니다."}
