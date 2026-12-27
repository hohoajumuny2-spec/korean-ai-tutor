"""첫 화면(로그인 전)에 보여 줄 것 (2026-12-27 원장님): 공지 새 글 · 팝업 안내창 · 계절 장식.

  GET  /api/landing              누구나. 전체 공지(반 · 학생을 고르지 않은 공지)의 새 글 3개, 팝업으로 고른 공지 하나, 계절
  POST /api/admin/landing/popup  원장님. 팝업으로 띄울 공지를 고르거나(post_id) 내린다(빈 값)
  GET · POST /api/admin/landing/curriculum  원장님. 첫 화면 커리큘럼(단계 · 설명 · 교재와 강좌)을 읽고 저장한다

커리큘럼은 원장님이 관리자 화면에서 직접 적는다(프로그램이 지어내지 않는다). 단계가 하나도 없으면 첫 화면에 나오지 않는다.

로그인 전 화면이라 누구에게나 보인다 — 그래서 반이나 학생을 골라 올린 공지는 제목도 내보내지 않는다.
팝업은 공지 하나를 골라 띄우는 것이라 따로 글이나 그림을 올릴 필요가 없다(공지에 붙인 첫 그림이 팝업 그림이 된다).
"""
import re
import time
from datetime import date
from typing import Optional

from fastapi import Depends
from pydantic import BaseModel

H: dict = {}
SETTING = "landing"
WEEK = "월화수목금토일"
IMAGE = re.compile(r"\.(png|jpe?g|webp|gif)(\?|$)", re.I)
CACHE_SEC = 60
_cache = {"at": 0.0, "data": None}


def is_public(row: dict) -> bool:
    """반도 학생도 고르지 않은 공지(전체 공지)만 첫 화면에 내보낸다."""
    row = row or {}
    return not [x for x in (row.get("target_students") or []) if x] and not H["task_target_classes"](row)


def day_parts(created_at) -> dict:
    s = str(created_at or "")[:10]
    try:
        d = date.fromisoformat(s)
    except ValueError:
        return {"date": "", "day": ""}
    return {"date": f"{d.month}.{d.day:02d}", "day": WEEK[d.weekday()]}


def season(today: date) -> str:
    """winter = 12 ~ 2월(눈). 그 밖의 달은 장식 없음."""
    return "winter" if today.month in (12, 1, 2) else ""


def first_image(files: list) -> str:
    return next((u for u in files or [] if IMAGE.search(str(u))), "")


STEP_MAX, ITEM_MAX = 12, 20
ITEM_TAG = re.compile(r"^\s*\[([^\]]{1,8})\]\s*(.+)$")


def _text(v, n: int) -> str:
    return re.sub(r"[ \t]+", " ", str(v or "")).strip()[:n]


def clean_item(v) -> Optional[dict]:
    """'[강좌] 겨울 특강' → {"tag": "강좌", "name": "겨울 특강"}. 꼬리표가 없으면 tag는 빈 값."""
    if isinstance(v, dict):
        tag, name = _text(v.get("tag"), 8), _text(v.get("name"), 60)
    else:
        m = ITEM_TAG.match(str(v or ""))
        tag, name = (_text(m.group(1), 8), _text(m.group(2), 60)) if m else ("", _text(v, 60))
    return {"tag": tag, "name": name} if name else None


def clean_curriculum(raw) -> dict:
    """원장님이 적은 커리큘럼을 다듬는다. 이름도 교재도 없는 단계는 버린다."""
    raw = raw if isinstance(raw, dict) else {}
    steps = []
    for st in (raw.get("steps") if isinstance(raw.get("steps"), list) else [])[:STEP_MAX * 2]:
        if not isinstance(st, dict):
            continue
        items = [x for x in (clean_item(i) for i in (st.get("items") if isinstance(st.get("items"), list) else [])) if x][:ITEM_MAX]
        name = _text(st.get("name"), 40)
        if not name and not items:
            continue
        steps.append({"name": name, "desc": _text(st.get("desc"), 300), "items": items})
    return {"title": _text(raw.get("title"), 60), "intro": _text(raw.get("intro"), 300), "steps": steps[:STEP_MAX]}


def build(rows: list, popup_id: str, today: date) -> dict:
    """rows: 공지(새 글부터). → 첫 화면에 보낼 것."""
    pub = [r for r in rows if is_public(r) and str(r.get("title") or "").strip()]
    notices = [{"id": r.get("id", ""), "title": str(r["title"]).strip()[:80], **day_parts(r.get("created_at"))} for r in pub[:3]]
    popup = None
    hit = next((r for r in pub if popup_id and r.get("id") == popup_id), None)
    if hit:
        popup = {"id": hit["id"], "title": str(hit["title"]).strip()[:80], "desc": str(hit.get("desc") or "").strip()[:600],
                 "image": first_image(H["board_post_files"](hit))}
    return {"notices": notices, "popup": popup, "season": season(today)}


class PopupReq(BaseModel):
    post_id: Optional[str] = ""


class CurriculumReq(BaseModel):
    title: str = ""
    intro: str = ""
    steps: list = []


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]

    def _setting(db) -> dict:
        d = db.collection("settings").document(SETTING).get()
        return (d.to_dict() or {}) if d.exists else {}

    def _popup_id(db) -> str:
        return str(_setting(db).get("popup_post_id") or "")

    def _rows(db) -> list:
        from google.cloud import firestore as fs
        q = db.collection("board").order_by("created_at", direction=fs.Query.DESCENDING).limit(60)
        return [{"id": d.id, **(d.to_dict() or {})} for d in q.stream()]

    @app.get("/api/landing")
    def landing():
        db = H["db"]()
        today = H["now_kst"]().date()
        if db is None:
            return {"success": True, "notices": [], "popup": None, "season": season(today), "curriculum": clean_curriculum(None)}
        now = time.time()
        if _cache["data"] is None or now - _cache["at"] > CACHE_SEC:
            try:
                rows = H["board_rows"](db) if H.get("board_rows") else _rows(db)
                st = _setting(db)
                _cache.update(at=now, data={**build(rows, str(st.get("popup_post_id") or ""), today),
                                            "curriculum": clean_curriculum(st.get("curriculum"))})
            except Exception as e:
                print("[첫 화면] 공지 읽기 실패:", type(e).__name__)
                return {"success": True, "notices": [], "popup": None, "season": season(today), "curriculum": clean_curriculum(None)}
        return {"success": True, **_cache["data"]}

    @app.get("/api/admin/landing/curriculum", dependencies=[Depends(verify_admin)])
    def curriculum_now():
        db = H["db"]()
        return {"success": True, "curriculum": clean_curriculum(_setting(db).get("curriculum") if db is not None else None)}

    @app.post("/api/admin/landing/curriculum", dependencies=[Depends(verify_admin)])
    def save_curriculum(req: CurriculumReq):
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        cur = clean_curriculum({"title": req.title, "intro": req.intro, "steps": req.steps})
        db.collection("settings").document(SETTING).set({"curriculum": cur}, merge=True)
        _cache["data"] = None
        return {"success": True, "curriculum": cur}

    @app.get("/api/admin/landing/popup", dependencies=[Depends(verify_admin)])
    def popup_now():
        db = H["db"]()
        return {"success": True, "post_id": _popup_id(db) if db is not None else ""}

    @app.post("/api/admin/landing/popup", dependencies=[Depends(verify_admin)])
    def set_popup(req: PopupReq):
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        pid = (req.post_id or "").strip()
        if pid:
            d = db.collection("board").document(pid).get()
            if not d.exists:
                return {"success": False, "detail": "지워진 공지입니다."}
            if not is_public(d.to_dict() or {}):
                return {"success": False, "detail": "반이나 학생을 골라 올린 공지는 첫 화면 팝업으로 띄울 수 없어요. 첫 화면은 누구나 보기 때문입니다."}
        db.collection("settings").document(SETTING).set({"popup_post_id": pid}, merge=True)
        _cache["data"] = None
        return {"success": True, "post_id": pid}
