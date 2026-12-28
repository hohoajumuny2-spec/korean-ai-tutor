"""수업 영상 (2026-12-28 원장님: 수업 영상 · 릴스 영상을 학생이 더 편하게 보게).

영상은 유튜브에 올리고 주소만 붙인다(파일은 서버에 올리지 않는다). 학생 앱이 그 주소로 앱 안에서 바로 틀어 준다.

  GET    /api/lectures?student_name=   누구나. 학생 이름을 주면 그 학생 반에 보이는 영상만
  POST   /api/admin/lecture            원장님. 새로 올리거나(id 없음) 고친다(id 있음)
  DELETE /api/admin/lecture/{id}       원장님

영상마다 묶음 이름(예: '1주차 독서')과 받는 반을 붙일 수 있다. 반을 안 고르면 모두에게 보인다.
유튜브 '쇼츠' 주소이거나 원장님이 짧은 영상으로 고른 것은 kind 가 'short' — 학생 앱이 세로로 넘겨 보게 따로 모은다.

원장님이 '첫 화면에 보이기'(featured)를 켠 영상만 로그인 전 첫 화면에 나온다(public_rows). 첫 화면은 누구나 보므로
켜지 않은 영상은 내보내지 않고, 반을 골라 올린 영상은 켤 수 없다.
"""
import re
from typing import Optional

from fastapi import Depends
from pydantic import BaseModel

H: dict = {}
YOUTUBE = re.compile(r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|embed/|live/))([A-Za-z0-9_-]{11})")
TITLE_MAX, GROUP_MAX, DESC_MAX, URL_MAX = 120, 60, 500, 500


def youtube_id(url) -> str:
    m = YOUTUBE.search(str(url or ""))
    return m.group(1) if m else ""


def clean_url(url) -> str:
    """http(s) 주소만 받는다. 앞에 https:// 를 빼고 붙여 넣은 유튜브 주소는 채워 준다."""
    u = str(url or "").strip()
    if u and not re.match(r"^https?://", u, re.I) and re.match(r"^(www\.|m\.)?(youtube\.com|youtu\.be)/", u, re.I):
        u = "https://" + u
    if not re.match(r"^https?://[^\s]+$", u, re.I) or len(u) > URL_MAX:
        return ""
    return u


def kind_of(url, picked="") -> str:
    """'short'(짧은 영상) 또는 'lecture'. 원장님이 고른 것이 먼저, 없으면 쇼츠 주소인지로 정한다."""
    p = str(picked or "").strip().lower()
    if p in ("short", "lecture"):
        return p
    return "short" if "/shorts/" in str(url or "") else "lecture"


def clean(data: dict):
    """저장할 줄을 만든다. 돌려주는 값: (줄, 안 되는 까닭)."""
    title = re.sub(r"\s+", " ", str(data.get("title", "") or "")).strip()[:TITLE_MAX]
    url = clean_url(data.get("video_url"))
    if not title:
        return None, "영상 제목을 적어 주세요."
    if not url:
        return None, "영상 주소가 올바르지 않습니다. 유튜브에서 '공유'를 눌러 나온 주소를 붙여 넣어 주세요."
    targets = H["normalize_target_classes"](data.get("target_classes"))
    featured = bool(data.get("featured"))
    if featured and targets:
        return None, "반을 골라 올린 영상은 첫 화면에 보일 수 없어요. 첫 화면은 누구나 보기 때문입니다. 반을 비우거나 '첫 화면에 보이기'를 꺼 주세요."
    if featured and not youtube_id(url):
        return None, "첫 화면에는 유튜브 영상만 보일 수 있어요."
    return {"title": title, "desc": str(data.get("desc", "") or "").strip()[:DESC_MAX], "video_url": url,
            "group": re.sub(r"\s+", " ", str(data.get("group", "") or "")).strip()[:GROUP_MAX],
            "target_classes": targets, "kind": kind_of(url, data.get("kind")), "featured": featured}, ""


def shown(doc_id: str, row: dict) -> dict:
    """화면에 줄 모양. 예전에 올린 영상(묶음 · 반 · 종류 없음)도 같은 모양으로 맞춘다."""
    url = str(row.get("video_url", "") or "")
    return {"id": doc_id, "title": str(row.get("title", "") or ""), "desc": str(row.get("desc", "") or ""),
            "video_url": url, "youtube_id": youtube_id(url), "group": str(row.get("group", "") or ""),
            "target_classes": H["task_target_classes"](row), "kind": kind_of(url, row.get("kind")),
            "featured": bool(row.get("featured")), "created_at": str(row.get("created_at", "") or "")}


PUBLIC_MAX = 8


def public_rows(db) -> list:
    """로그인 전 첫 화면에 내보낼 영상: 원장님이 '첫 화면에 보이기'를 켠 유튜브 영상만, 새 것부터.
    제목 · 유튜브 번호 · 종류만 준다(묶음 · 반 같은 것은 내보내지 않는다)."""
    if db is None:
        return []
    rows = [shown(d.id, d.to_dict() or {}) for d in db.collection("lectures").stream()]
    rows = [r for r in rows if r["featured"] and r["youtube_id"] and not r["target_classes"]]
    rows.sort(key=lambda r: r["created_at"], reverse=True)
    return [{"title": r["title"], "youtube_id": r["youtube_id"], "kind": r["kind"]} for r in rows[:PUBLIC_MAX]]


class LectureRequest(BaseModel):
    title: str = ""
    desc: str = ""
    video_url: str = ""
    group: str = ""
    target_classes: Optional[list] = None
    kind: str = ""
    featured: bool = False
    id: str = ""


def register(app, helpers: dict):
    H.update(helpers)

    def _changed():
        if H.get("on_change"):          # 첫 화면이 기억해 둔 것을 지워 바로 반영되게
            H["on_change"]()

    @app.get("/api/lectures")
    def get_lectures(student_name: str = ""):
        db = H["db"]()
        if db is None:
            return {"success": False, "lectures": []}
        rows = [shown(d.id, d.to_dict() or {}) for d in db.collection("lectures").stream()]
        name = str(student_name or "").strip()
        if name:
            info = H["student_targeting_info"](name)     # 명단은 한 번만 읽는다
            rows = [r for r in rows if H["task_visible_to_student"]("", r["target_classes"], name, info)]
        rows.sort(key=lambda r: r["created_at"], reverse=True)
        return {"success": True, "lectures": rows}

    @app.post("/api/admin/lecture", dependencies=[Depends(H["verify_admin"])])
    def save_lecture(req: LectureRequest):
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        row, why = clean(req.dict())
        if row is None:
            return {"success": False, "detail": why}
        lid = str(req.id or "").strip()
        if lid:
            ref = db.collection("lectures").document(lid)
            if not ref.get().exists:
                return {"success": False, "detail": "그 영상을 찾지 못했습니다(이미 지웠을 수 있습니다)."}
            ref.set(row, merge=True)                    # 올린 때(created_at)는 그대로 둔다
            _changed()
            return {"success": True, "id": lid}
        row["created_at"] = H["now_kst"]().strftime("%Y-%m-%d %H:%M:%S")
        db.collection("lectures").add(row)
        _changed()
        return {"success": True}

    @app.delete("/api/admin/lecture/{lecture_id}", dependencies=[Depends(H["verify_admin"])])
    def delete_lecture(lecture_id: str):
        db = H["db"]()
        if db is not None:
            db.collection("lectures").document(lecture_id).delete()
            _changed()
        return {"success": True}
