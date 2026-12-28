"""첫 화면(로그인 전)에 보여 줄 것 (2026-12-27 원장님): 공지 새 글 · 팝업 안내창 · 계절 장식.

  GET  /api/landing              누구나. 전체 공지(반 · 학생을 고르지 않은 공지)의 새 글 3개, 팝업으로 고른 공지 하나, 계절
  POST /api/admin/landing/popup  원장님. 팝업으로 띄울 공지를 고르거나(post_id) 내린다(빈 값)
  GET · POST /api/admin/landing/curriculum  원장님. 첫 화면 커리큘럼(단계 · 설명 · 교재와 강좌)을 읽고 저장한다
  GET · POST /api/admin/landing/faq         원장님. 첫 화면 '자주 묻는 질문'을 읽고 저장한다

2026-12-28 원장님: "국어 프로그램을 내신과 수능, 문해력으로 나눠서 커리큘럼을 만들어줘. 그리고 반영해줘."
  커리큘럼에 mode 가 생겼다 — 'steps'(1단계 → 2단계로 이어지는 흐름, 예전 그대로) 또는 'tracks'(과정별로 나란히).
  과정에는 대상(who)을 적을 수 있다. KOREAN_TRACKS 는 학원 홈페이지(logyedu.com 재학생관 국어 소개)에 이미 적혀 있는
  내용으로 만든 것이고, 서버가 켜질 때 한 번만 넣는다(seed_once) — 원장님이 이미 적어 둔 커리큘럼이 있으면 건드리지 않는다.

2026-12-28 원장님: 첫 화면이 프로그램 홍보가 되게 — 원장님이 고른 수업 영상(videos)과 자주 묻는 질문(faq)도 함께 준다.
faq 는 원장님이 한 번도 저장하지 않았으면 None(앱이 이용 안내에서 뽑은 기본 질문을 보여 준다), 저장했으면 그 목록(비우면 안 보임).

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
ITEM_TAG = re.compile(r"^\s*\[([^\]]{1,8})\]\s*(.+)$")   # 꼬리표는 8자까지('개별 프로그램' = 7자)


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


FOCUS_ITEMS = 6


def clean_focus(raw) -> dict:
    """커리큘럼 위에 크게 강조해 보여 주는 칸(예: 학생마다 다른 자료 · 프로그램). 제목이 없으면 첫 화면에 나오지 않는다."""
    raw = raw if isinstance(raw, dict) else {}
    items = [x for x in (clean_item(i) for i in (raw.get("items") if isinstance(raw.get("items"), list) else [])) if x][:FOCUS_ITEMS]
    return {"title": _text(raw.get("title"), 60), "desc": _text(raw.get("desc"), 300), "items": items}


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
        steps.append({"name": name, "who": _text(st.get("who"), 40), "desc": _text(st.get("desc"), 300), "items": items})
    return {"title": _text(raw.get("title"), 60), "intro": _text(raw.get("intro"), 300),
            "mode": "tracks" if raw.get("mode") == "tracks" else "steps", "focus": clean_focus(raw.get("focus")),
            "steps": steps[:STEP_MAX]}


# 국어 커리큘럼(내신 · 수능 · 문해력). 학원 홈페이지의 국어 소개에 이미 적힌 내용만 담았다 — 새로 지어낸 약속은 없다.
SEED_ID = "korean_tracks_20261228"
KOREAN_TRACKS = {
    "title": "로지에듀 국어 커리큘럼",
    "intro": "글을 정확하게 읽는 문해력을 바탕으로 학교 내신과 수능까지 이어 갑니다. "
             "중등부부터 고3까지 모든 수업은 원장 직강이고, 클리닉 자료와 과제는 학생마다 따로 만듭니다.",
    "mode": "tracks",
    # 2026-12-28 원장님: "개별 자료, 개별 프로그램에 대한 내용이 좀 있었으면 좋겠고, 강조했으면 좋겠어."
    "focus": {
        "title": "학생마다 다른 자료, 학생마다 다른 프로그램",
        "desc": "수업은 함께 듣지만 약점은 학생마다 다릅니다. 그래서 수업에서 약점을 직접 본 원장이 "
                "그 학생에게 맞는 클리닉 자료를 손수 만들고, 그 학생에게만 나가는 과제를 냅니다.",
        "items": ["[진단] 입학 테스트와 매주 과제 · 테스트 결과로 학생별 약점 목록",
                  "[개별 자료] 약점에 맞춰 원장이 손수 만드는 학생별 클리닉 자료",
                  "[개별 프로그램] 학생별 정기 클리닉 시간과 그 학생에게만 나가는 맞춤 과제",
                  "[재확인] 유사 문항으로 다시 확인하고, 결과는 학부모 상담에 공유"],
    },
    "steps": [
        {"name": "내신", "who": "학교 시험을 준비하는 중 · 고등학생",
         "desc": "학교별 교과서와 부교재, 시험 범위와 출제 포인트를 분석해 실제 학교 시험에 필요한 내용을 단계적으로 학습합니다.",
         "items": ["[1단계] 학교별 교과서 · 부교재와 시험 범위 분석", "[2단계] 작품 · 문법 · 독서 내용 학습",
                   "[3단계] 서술형 쓰기와 고쳐 쓰기", "[4단계] 테스트로 확인하고 틀린 이유 분석",
                   "[개별 자료] 틀린 개념만 골라 다시 설명하는 학생별 클리닉 자료",
                   "[개별 프로그램] 쓴 서술형 답안을 한 명씩 함께 고쳐 쓰기"]},
        {"name": "수능", "who": "예비 고3 · 올패스반",
         "desc": "독서와 문학 지문을 구조적으로 분석하고, 문제의 근거를 지문에서 정확하게 찾아내는 훈련을 합니다.",
         "items": ["[1단계] 독서 — 밑줄 · 대비 표시 · 번호로 구조를 잡으며 읽기", "[2단계] 문학 — 선지 하나하나의 근거를 지문에서 찾기",
                   "[3단계] 시간을 정해 풀고, 시간 제한 없이 다시 풀기", "[4단계] 주차별 워크북을 매일 조금씩",
                   "[개별 자료] 약점 유형에 맞춘 학생별 독서 · 문학 클리닉 자료",
                   "[개별 프로그램] 세트별 시간 기록을 보고 그 학생의 풀이 순서 조정"]},
        {"name": "문해력", "who": "중등부 · 고등 예비 과정",
         "desc": "문장과 문단의 관계, 글의 구조와 핵심 내용을 파악하고, 읽은 내용을 스스로 정리해 설명하는 읽기 능력을 기릅니다.",
         "items": ["[1단계] 어휘 · 개념어 — 매 수업 쪽지 시험", "[2단계] 문장 → 문단 → 글 전체로 넓혀 읽기",
                   "[3단계] 읽은 글을 3~5문장으로 요약하기", "[4단계] 조건 · 분량을 지켜 쓰는 서술형",
                   "[개별 자료] 지문 구조 파악이 약한 학생은 문단 요약 자료부터 다시",
                   "[개별 프로그램] 쓴 글은 AI 첨삭 뒤 원장이 최종 확인, 다시 쓰기까지"]},
    ],
}


def seed_once(db) -> str:
    """국어 커리큘럼을 한 번만 넣는다. 돌려주는 값: 'seeded' · 'kept'(원장님이 적어 둔 것이 있어 그대로 둠) · 'done'(이미 함) · 'no-db'."""
    if db is None:
        return "no-db"
    ref = db.collection("settings").document(SETTING)
    snap = ref.get()
    st = (snap.to_dict() or {}) if snap.exists else {}
    if st.get("curriculum_seed") == SEED_ID:
        return "done"
    if clean_curriculum(st.get("curriculum"))["steps"]:
        ref.set({"curriculum_seed": SEED_ID}, merge=True)
        return "kept"
    ref.set({"curriculum": clean_curriculum(KOREAN_TRACKS), "curriculum_seed": SEED_ID}, merge=True)
    _cache["data"] = None
    return "seeded"


FAQ_MAX = 12


def clean_faq(raw):
    """[{q, a}] 로 다듬는다. 질문이나 답이 빈 줄은 버린다. 저장한 적이 없으면(None) None."""
    if raw is None:
        return None
    out = []
    for it in (raw if isinstance(raw, list) else [])[:FAQ_MAX * 2]:
        if not isinstance(it, dict):
            continue
        q, a = _text(it.get("q"), 80), re.sub(r"[ \t]+", " ", str(it.get("a") or "")).strip()[:600]
        if q and a:
            out.append({"q": q, "a": a})
    return out[:FAQ_MAX]


HERO_YOUTUBE = re.compile(r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|embed/|live/))([A-Za-z0-9_-]{11})")
HERO_FILE = re.compile(r"^https://[^\s\"'<>\\]+\.(mp4|webm)(\?[^\s\"'<>\\]*)?$", re.I)
HERO_URL_MAX = 500


def clean_hero_video(url) -> Optional[dict]:
    """첫 화면 맨 위 배경 영상. 유튜브 주소이거나 https 로 시작하는 mp4 · webm 파일 주소만 받는다.
    → {url, youtube_id} 또는 {url, src}. 그 밖의 주소 · 빈 값은 None."""
    u = str(url or "").strip()
    if not u or len(u) > HERO_URL_MAX:
        return None
    if not re.match(r"^https?://", u, re.I) and re.match(r"^(www\.|m\.)?(youtube\.com|youtu\.be)/", u, re.I):
        u = "https://" + u
    if re.match(r"^https?://(www\.|m\.)?(youtube\.com|youtu\.be)/\S+$", u, re.I):
        m = HERO_YOUTUBE.search(u)
        return {"url": u, "youtube_id": m.group(1)} if m else None
    return {"url": u, "src": u} if HERO_FILE.match(u) else None


def shown_hero_video(raw) -> Optional[dict]:
    """첫 화면에 내보낼 모양(틀 때 필요한 것만)."""
    v = clean_hero_video((raw or {}).get("url") if isinstance(raw, dict) else raw)
    return None if not v else ({"youtube_id": v["youtube_id"]} if v.get("youtube_id") else {"src": v["src"]})


# 2026-12-28 원장님이 주신 수업 영상 — 배포할 때 한 번만 넣는다. 그 뒤로는 관리자 화면에서 바꾸거나 끈 것이 그대로 간다.
HERO_SEED_ID = "hero_video_20261228"
HERO_SEED_URL = "https://youtu.be/F0qSlMtLglM"


def seed_hero_once(db) -> str:
    """첫 화면 배경 영상을 한 번만 넣는다. 'seeded' · 'kept'(이미 넣어 둔 영상이 있어 그대로 둠) · 'done'(이미 함) · 'no-db'."""
    if db is None:
        return "no-db"
    ref = db.collection("settings").document(SETTING)
    snap = ref.get()
    st = (snap.to_dict() or {}) if snap.exists else {}
    if st.get("hero_video_seed") == HERO_SEED_ID:
        return "done"
    if shown_hero_video(st.get("hero_video")):
        ref.set({"hero_video_seed": HERO_SEED_ID}, merge=True)
        return "kept"
    ref.set({"hero_video": clean_hero_video(HERO_SEED_URL), "hero_video_seed": HERO_SEED_ID}, merge=True)
    _cache["data"] = None
    return "seeded"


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


class HeroVideoReq(BaseModel):
    url: str = ""


class FaqReq(BaseModel):
    items: list = []


class CurriculumReq(BaseModel):
    title: str = ""
    intro: str = ""
    mode: str = ""
    focus: Optional[dict] = None
    steps: list = []


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]

    @app.on_event("startup")
    def _seed_curriculum():
        import threading

        def run():
            try:
                print("[첫 화면] 국어 커리큘럼 넣기:", seed_once(H["db"]()))
            except Exception as e:                      # 실패해도 서버는 그대로 켜진다
                print("[첫 화면] 국어 커리큘럼 넣기 실패:", type(e).__name__)
            try:
                print("[첫 화면] 배경 영상 넣기:", seed_hero_once(H["db"]()))
            except Exception as e:
                print("[첫 화면] 배경 영상 넣기 실패:", type(e).__name__)
        threading.Thread(target=run, daemon=True).start()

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
        empty = {"notices": [], "popup": None, "season": season(today), "curriculum": clean_curriculum(None), "videos": [], "faq": None, "hero_video": None}
        if db is None:
            return {"success": True, **empty}
        now = time.time()
        if _cache["data"] is None or now - _cache["at"] > CACHE_SEC:
            try:
                rows = H["board_rows"](db) if H.get("board_rows") else _rows(db)
                st = _setting(db)
                try:
                    videos = H["public_videos"]() if H.get("public_videos") else []
                except Exception as e:
                    print("[첫 화면] 영상 읽기 실패:", type(e).__name__)
                    videos = []
                _cache.update(at=now, data={**build(rows, str(st.get("popup_post_id") or ""), today),
                                            "curriculum": clean_curriculum(st.get("curriculum")),
                                            "videos": videos, "faq": clean_faq(st.get("faq")),
                                            "hero_video": shown_hero_video(st.get("hero_video"))})
            except Exception as e:
                print("[첫 화면] 공지 읽기 실패:", type(e).__name__)
                return {"success": True, **empty}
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
        cur = clean_curriculum({"title": req.title, "intro": req.intro, "mode": req.mode, "focus": req.focus, "steps": req.steps})
        db.collection("settings").document(SETTING).set({"curriculum": cur}, merge=True)
        _cache["data"] = None
        return {"success": True, "curriculum": cur}

    @app.get("/api/admin/landing/faq", dependencies=[Depends(verify_admin)])
    def faq_now():
        db = H["db"]()
        return {"success": True, "faq": clean_faq(_setting(db).get("faq") if db is not None else None)}

    @app.post("/api/admin/landing/faq", dependencies=[Depends(verify_admin)])
    def save_faq(req: FaqReq):
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        faq = clean_faq(req.items)
        db.collection("settings").document(SETTING).set({"faq": faq}, merge=True)
        _cache["data"] = None
        return {"success": True, "faq": faq}

    @app.get("/api/admin/landing/hero_video", dependencies=[Depends(verify_admin)])
    def hero_video_now():
        db = H["db"]()
        v = clean_hero_video((_setting(db).get("hero_video") or {}).get("url")) if db is not None else None
        return {"success": True, "hero_video": v}

    @app.post("/api/admin/landing/hero_video", dependencies=[Depends(verify_admin)])
    def save_hero_video(req: HeroVideoReq):
        """주소를 비워 보내면 배경 영상을 끈다."""
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        url = (req.url or "").strip()
        v = clean_hero_video(url)
        if url and not v:
            return {"success": False, "detail": "유튜브 주소나 https 로 시작하는 mp4 · webm 파일 주소만 넣을 수 있어요."}
        db.collection("settings").document(SETTING).set({"hero_video": v}, merge=True)
        _cache["data"] = None
        return {"success": True, "hero_video": v}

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
