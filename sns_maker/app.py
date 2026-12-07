"""홍보글 공장 — 학원 인스타그램 · 블로그 글을 만들어 주는 프로그램.

켜는 법:  python -m sns_maker   (자세한 내용은 sns_maker/README.md)
"""

import asyncio
import hashlib
import hmac
import io
import os
import secrets
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from . import catalog, homepage, research, schedule
from question_maker.login import install_login

from .ai import make_ai
from .cards import render_card, render_zip
from .generator import (GenerationError, check_post, collect_refs, generate_post, merge_profile, normalize_request,
                        reflow_post, request_title, revise_post, suggest_ideas)
from .instagram import InstagramError, build_caption, make_client
from .storage import KST, Store, now_str

STATIC = Path(__file__).parent / "static"


class PostReq(BaseModel):
    request: dict


class ReviseReq(BaseModel):
    instruction: str


class DataReq(BaseModel):
    data: dict


class ProfileReq(BaseModel):
    profile: dict


class IdeasReq(BaseModel):
    count: int = 8
    subject: str = ""


class ScheduleReq(BaseModel):
    enabled: Optional[bool] = None
    time: Optional[str] = None


class TopicsReq(BaseModel):
    text: str
    subject: str = ""
    start_date: str = ""
    kind: str = ""


class ItemReq(BaseModel):
    topic: Optional[str] = None
    date: Optional[str] = None
    subject: Optional[str] = None
    kind: Optional[str] = None


class PublishReq(BaseModel):
    theme: str = ""
    force: bool = False   # 이미 올린 글을 한 번 더 올릴 때


STUCK_SECONDS = 360   # 보통 1분 안에 끝난다. 6분이 넘으면 멈춘 것으로 본다.
STUCK_MESSAGE = "AI가 너무 오래 답을 하지 않아 멈췄습니다. '다시 만들기'를 눌러 주세요."


def create_app(db_path: Optional[str] = None, ai="auto", store=None,
               check_login: Optional[Callable[[str, str], bool]] = None,
               check_token: Optional[Callable[[str], bool]] = None,
               public_url: Optional[str] = None, instagram="auto",
               guide_fetch: Optional[Callable[[str], str]] = None,
               searcher="auto", page_reader: Optional[Callable[[str], dict]] = None,
               scheduler: Optional[bool] = None) -> FastAPI:
    """store: 저장소(없으면 SQLite 파일). check_login(이름, 비밀번호): 학원 서버에 붙일 때
    관리자 계정으로 들어오게 하는 함수. 없으면 SNS_PASSWORD 환경 변수로 막는다.
    public_url: 인스타그램이 카드 그림을 가져갈 이 프로그램의 https 주소 (예: https://학원서버/sns).
    instagram: 인스타그램 올리기 (기본은 INSTAGRAM_ACCESS_TOKEN 환경 변수로 만든다).
    searcher: 다른 학원 글을 찾아보는 검색기 (기본은 AI 키로 만든다. None 이면 찾아보지 않는다).
    page_reader: 주소의 글을 읽는 함수 (기본은 webpage.read_page)."""
    if store is None:
        store = Store(db_path or os.environ.get("SNS_DB", str(Path.cwd() / "sns_maker.db")))
    if scheduler is None:
        # 매일 올리기 시계: 진짜 AI로 켤 때만 돈다 (시험 · 둘러보기에서는 schedule_tick 을 직접 부른다)
        scheduler = ai == "auto" and os.environ.get("SNS_SCHEDULER", "1") != "0"
    if searcher == "auto":
        # 연습용 AI 를 넣어 켰을 때(시험 · 둘러보기)는 진짜 검색을 하지 않는다
        searcher = research.make_searcher() if ai == "auto" else None
    if ai == "auto":
        ai = make_ai()
    password = os.environ.get("SNS_PASSWORD", "").strip()
    jobs_sem = threading.Semaphore(2)
    public_url = (public_url or os.environ.get("SNS_PUBLIC_URL", "")).strip().rstrip("/")
    refresher = instagram == "auto"
    if instagram == "auto":
        instagram = make_client(store)

    app = FastAPI(title="홍보글 공장")
    app.state.store = store
    app.state.ai = ai
    app.state.instagram = instagram
    app.state.searcher = searcher

    # 인터넷에 올려 쓸 때는 비밀번호를 꼭 정한다. 아무나 들어와 AI 사용료를 쓰지 못하게.
    # 카드 그림 공개 주소는 인스타그램이 가져가야 하므로 막지 않는다 (서명이 맞아야만 열린다).
    install_login(app, realm="sns-maker", password=password, check_login=check_login, check_token=check_token,
                  open_parts=("/public/cards/",))

    def profile() -> dict:
        return merge_profile(store.get_setting("profile", {}))

    def today() -> str:
        return datetime.now(KST).strftime("%Y-%m-%d (%a)")

    def expire_stuck(row: dict) -> dict:
        """AI가 너무 오래 답을 안 하면 '만드는 중'에 계속 묶어 두지 않고 멈췄다고 알린다."""
        if row.get("status") != "working":
            return row
        try:
            started = datetime.strptime(str(row.get("updated_at")), "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
        except ValueError:
            return row
        if (datetime.now(KST) - started).total_seconds() < STUCK_SECONDS:
            return row
        has_data = bool(row.get("data")) if "data" in row else row.get("created_at") != row.get("updated_at")
        fields = dict(status="done" if has_data else "error", error=STUCK_MESSAGE, progress="")
        store.update_post(row["id"], **fields)
        row.update(fields)
        return row

    def need_post(pid: int) -> dict:
        row = store.get_post(pid)
        if not row:
            raise HTTPException(404, "글을 찾을 수 없습니다.")
        return expire_stuck(row)

    # ── 글 쓰기 작업 (뒤에서 돌림) ─────────────────────
    def run_generate(pid: int, req: dict, prev=None):
        with jobs_sem:
            try:
                req = normalize_request(req)
                # 먼저 참고할 것을 모은다: 원장님이 준 주소의 글 · 다른 학원 글
                refs = collect_refs(req, profile(), app.state.searcher, page_reader,
                                    lambda msg: store.update_post(pid, progress=msg))
                if not req["topic"]:      # 주제를 비우고 주소만 준 글: 읽은 글의 제목을 주제로 삼는다
                    req["topic"] = refs["topic"]
                    store.update_post(pid, title=request_title(req), request=req)
                store.update_post(pid, progress="AI가 글을 쓰는 중…")
                notes = ""
                if req.get("intro_mode") != "custom":
                    subs, _ = homepage.load(guide_fetch)
                    notes = homepage.notes_for(subs, str(req.get("subject") or "").strip())
                data = generate_post(app.state.ai, req, profile(), today(), notes, refs)
                store.update_post(pid, status="done", data=data, prev=prev, error=None, progress="")
            except GenerationError as e:
                store.update_post(pid, status="error" if prev is None else "done", error=str(e), progress="")
            except Exception as e:
                traceback.print_exc()
                store.update_post(pid, status="error" if prev is None else "done", error=f"알 수 없는 오류: {e}",
                                  progress="")

    def run_revise(pid: int, instruction: str):
        row = store.get_post(pid)
        with jobs_sem:
            try:
                data = revise_post(app.state.ai, row["data"], instruction, row["request"], profile())
                store.update_post(pid, status="done", data=data, prev=row["data"], error=None, progress="")
            except Exception as e:
                if not isinstance(e, GenerationError):
                    traceback.print_exc()
                store.update_post(pid, status="done", error=str(e), progress="")

    def start(target, *args):
        threading.Thread(target=target, args=args, daemon=True).start()

    # ── 인스타그램에 올리기 ───────────────────────────
    def card_secret() -> bytes:
        key = store.get_setting("card_secret")
        if not key:
            key = secrets.token_hex(32)
            store.set_setting("card_secret", key)
        return key.encode()

    def card_sig(pid: int, n: int, theme: str) -> str:
        return hmac.new(card_secret(), f"{pid}:{n}:{theme}".encode(), hashlib.sha256).hexdigest()

    def ig_state(row: dict) -> dict:
        ig = dict(row.get("instagram") or {})
        # 올리는 도중 서버가 다시 켜졌다면 '올리는 중'이 영영 끝나지 않는다
        if ig.get("status") == "working" and time.time() - ig.get("started", 0) > 600:
            ig.update(status="error", error="올리는 도중 끊겼습니다. 인스타그램에 올라갔는지 확인한 뒤 다시 올려 주세요.")
        return ig

    def run_publish(pid: int, theme: str):
        row = store.get_post(pid)
        ig = row["data"]["instagram"]
        state = {"status": "working", "started": time.time(), "at": now_str(), "progress": ""}

        def progress(msg):
            state["progress"] = msg
            store.update_post(pid, instagram=dict(state))
        try:
            urls = [f"{public_url}/public/cards/{pid}/{n}.jpg?theme={theme}&sig={card_sig(pid, n, theme)}"
                    for n in range(len(ig["slides"]))]
            done = app.state.instagram.publish(urls, build_caption(ig), progress)
            store.update_post(pid, instagram={"status": "done", "at": now_str(), "theme": theme, **done})
        except InstagramError as e:
            store.update_post(pid, instagram={"status": "error", "at": now_str(), "error": str(e)})
        except Exception as e:
            traceback.print_exc()
            store.update_post(pid, instagram={"status": "error", "at": now_str(), "error": f"알 수 없는 오류: {e}"})

    # ── 매일 올리기 ───────────────────────────────────
    # 원장님이 적어 둔 주제를 날마다 하나씩: 올리는 시각 3시간 전에 글을 쓰고, 그 시각에 인스타그램에 올린다.
    sched_lock = threading.RLock()

    def sched_load() -> dict:
        return schedule.load(store.get_setting("schedule"))

    def sched_save(sch: dict):
        schedule.sort_items(sch)
        store.set_setting("schedule", sch)

    def ig_ready() -> bool:
        return bool(app.state.instagram and app.state.instagram.configured and public_url)

    def sync_item(it: dict) -> bool:
        """만든 글의 상태를 보고 주제의 상태를 맞춘다. 바뀌었으면 True."""
        if it["status"] not in ("writing", "ready", "posting"):
            return False
        row = store.get_post(it["post_id"]) if it.get("post_id") else None
        new = {}
        if not row:
            new = {"status": "failed", "error": "만든 글이 없어졌습니다. '지금 쓰기'로 다시 써 주세요."}
        elif it["status"] == "writing":
            row = expire_stuck(row)
            if row["status"] == "error":
                new = {"status": "failed", "error": row.get("error") or "글을 쓰지 못했습니다."}
            elif row["status"] == "done":
                new = {"status": "ready", "error": ""}
        else:
            ig = ig_state(row)
            if ig.get("status") == "done":
                new = {"status": "posted", "error": "", "permalink": ig.get("permalink", "")}
            elif it["status"] == "posting" and ig.get("status") == "error":
                new = {"status": "failed", "error": ig.get("error") or "인스타그램에 올리지 못했습니다."}
        if not new:
            return False
        it.update(new, at=now_str())
        return True

    def sync_one(item_id: str):
        with sched_lock:
            sch = sched_load()
            it = schedule.find(sch, item_id)
            if it and sync_item(it):
                sched_save(sch)

    def write_item(item_id: str, allowed=("queued",)):
        """주제 하나로 인스타그램 글을 쓴다. 차지(writing)와 글 만들기를 한 번에 해서 두 번 쓰지 않는다."""
        with sched_lock:
            sch = sched_load()
            it = schedule.find(sch, item_id)
            if not it or it["status"] not in allowed:
                return
            try:
                req = normalize_request(schedule.request_for(it))
            except GenerationError as e:
                it.update(status="failed", error=str(e), at=now_str())
                sched_save(sch)
                return
            pid = store.create_post(request_title(req), req)
            it.update(status="writing", post_id=pid, error="", permalink="", at=now_str())
            sched_save(sch)
        run_generate(pid, req)
        sync_one(item_id)

    def publish_item(item_id: str, pid: int):
        row = store.get_post(pid)
        ig = ((row or {}).get("data") or {}).get("instagram") or {}
        if not ig.get("slides"):
            with sched_lock:
                sch = sched_load()
                it = schedule.find(sch, item_id)
                if it:
                    it.update(status="failed", error="카드뉴스가 없는 글입니다.", at=now_str())
                    sched_save(sch)
            return
        store.update_post(pid, instagram={"status": "working", "started": time.time(), "at": now_str(),
                                          "progress": "매일 올리기로 올리는 중…"})
        run_publish(pid, theme_of(""))
        sync_one(item_id)

    def schedule_tick(now: Optional[datetime] = None):
        """1분마다 부른다. 지난 주제는 '놓침', 오늘 주제는 쓸 시각에 쓰고 올릴 시각에 올린다."""
        now = now or datetime.now(KST)
        today = now.date()
        write_id = post = None
        with sched_lock:
            sch = sched_load()
            changed = False
            for it in sch["items"]:
                changed |= sync_item(it)
                day = schedule.parse_day(it["date"])
                if it["status"] == "queued" and day and day < today:
                    it.update(status="missed", error="그 날에 글을 쓰지 못했습니다. 날짜를 바꾸거나 '지금 쓰기'를 눌러 주세요.",
                              at=now_str())
                    changed = True
            if sch["enabled"]:
                mine = [it for it in sch["items"] if it["date"] == today.isoformat()]
                queued = [it for it in mine if it["status"] == "queued"]
                if queued and now >= schedule.prep_time(sch, today, KST):
                    write_id = queued[0]["id"]
                ready = [it for it in mine if it["status"] == "ready"]
                if ready and now >= schedule.post_time(sch, today, KST):
                    it = ready[0]
                    if not ig_ready():
                        if it.get("error") != schedule.NOT_CONNECTED:
                            it.update(error=schedule.NOT_CONNECTED, at=now_str())
                            changed = True
                    else:     # 먼저 '올리는 중'으로 적어 두어 두 번 올리지 않는다
                        it.update(status="posting", error="", at=now_str())
                        changed = True
                        post = (it["id"], it["post_id"])
            if changed:
                sched_save(sch)
        if write_id:
            write_item(write_id)
        if post:
            publish_item(*post)

    app.state.schedule_tick = schedule_tick

    if scheduler:
        def schedule_loop():
            time.sleep(20)
            while True:
                try:
                    schedule_tick()
                except Exception:
                    traceback.print_exc()
                time.sleep(60)
        threading.Thread(target=schedule_loop, daemon=True).start()

    if refresher and instagram:
        # 접속 키는 60일이 지나면 끊긴다. 하루 한 번 살펴 일주일마다 새로 받는다.
        def keep_token_fresh():
            while True:
                try:
                    instagram.maybe_refresh()
                except Exception:
                    pass
                time.sleep(86400)
        threading.Thread(target=keep_token_fresh, daemon=True).start()

    # ── 화면 ──────────────────────────────────────────
    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/meta")
    def meta():
        return {
            "channels": catalog.CHANNELS,
            "kinds": {k: {"name": v[0], "promo": v[2]} for k, v in catalog.KINDS.items()},
            "tones": {k: v[0] for k, v in catalog.TONES.items()},
            "audiences": catalog.AUDIENCES,
            "blog_lengths": {k: v[0] for k, v in catalog.BLOG_LENGTHS.items()},
            "themes": {k: {"name": catalog.THEME_NAMES[k], "colors": v} for k, v in catalog.THEMES.items()},
            "max_slides": catalog.MAX_SLIDES,
            "month_hint": catalog.MONTH_HINTS[datetime.now(KST).month],
            "ai": app.state.ai.name if app.state.ai else None,
            "instagram": bool(app.state.instagram and app.state.instagram.configured),
            "search": bool(app.state.searcher),      # 다른 학원 글 찾아보기를 쓸 수 있는지
        }

    @app.get("/api/homepage")
    def homepage_preview(subject: str = ""):
        """새 글 화면의 '홈페이지 과목 소개' 미리보기."""
        subs, err = homepage.load(guide_fetch)
        return {"text": homepage.notes_for(subs, subject.strip()), "error": err,
                "subjects": [str(x.get("name")) for x in subs]}

    # ── 학원 정보 ─────────────────────────────────────
    @app.get("/api/profile")
    def get_profile():
        return {"profile": profile()}

    @app.put("/api/profile")
    def put_profile(body: ProfileReq):
        p = merge_profile(body.profile)
        store.set_setting("profile", p)
        return {"profile": p}

    # ── 글 ────────────────────────────────────────────
    @app.post("/api/posts")
    def create_post(body: PostReq):
        if app.state.ai is None:
            raise HTTPException(400, "AI 키(GOOGLE_API_KEY)가 없습니다. 키를 넣고 다시 켜 주세요.")
        try:
            req = normalize_request(body.request)
        except GenerationError as e:
            raise HTTPException(400, str(e))
        pid = store.create_post(request_title(req), req)
        start(run_generate, pid, req)
        return {"id": pid}

    @app.get("/api/posts")
    def list_posts():
        return {"posts": [expire_stuck(r) for r in store.list_posts()]}

    @app.get("/api/posts/{pid}")
    def get_post(pid: int):
        row = need_post(pid)
        row["instagram"] = ig_state(row)
        return {"post": row}

    @app.put("/api/posts/{pid}")
    def save_post(pid: int, body: DataReq):
        """손으로 고친 글을 저장한다. 살펴볼 점도 다시 단다."""
        row = need_post(pid)
        if row["status"] == "working":
            raise HTTPException(409, "AI가 아직 쓰는 중입니다.")
        data = {k: body.data[k] for k in ("instagram", "blog") if k in body.data}
        if (row.get("data") or {}).get("refs"):      # 참고한 글 기록은 그대로 둔다(똑같은 문장 검사에 쓴다)
            data["refs"] = row["data"]["refs"]
        data["notes"] = check_post(data, row["request"], profile())
        store.update_post(pid, data=data, prev=row["data"], error=None)
        return {"post": store.get_post(pid)}

    @app.post("/api/posts/{pid}/revise")
    def revise(pid: int, body: ReviseReq):
        row = need_post(pid)
        if row["status"] != "done" or not row.get("data"):
            raise HTTPException(409, "다 만들어진 글만 고칠 수 있습니다.")
        if not body.instruction.strip():
            raise HTTPException(400, "어떻게 고칠지 적어주세요.")
        store.update_post(pid, status="working", progress="AI가 고치는 중…", error=None)
        start(run_revise, pid, body.instruction.strip())
        return {"ok": True}

    @app.post("/api/posts/{pid}/reflow")
    def reflow(pid: int):
        """블로그 본문을 짧게 끊어 쓴다. AI를 쓰지 않아 바로 끝난다."""
        row = need_post(pid)
        if row["status"] == "working":
            raise HTTPException(409, "AI가 아직 쓰는 중입니다.")
        if not (row.get("data") or {}).get("blog"):
            raise HTTPException(400, "블로그 글이 없는 글입니다.")
        data = reflow_post(row["data"], row["request"], profile())
        if data["blog"] == row["data"]["blog"]:
            return {"post": row, "same": True}
        store.update_post(pid, data=data, prev=row["data"], error=None)
        return {"post": store.get_post(pid), "same": False}

    @app.post("/api/posts/{pid}/regenerate")
    def regenerate(pid: int):
        row = need_post(pid)
        if row["status"] == "working":
            raise HTTPException(409, "AI가 아직 쓰는 중입니다.")
        store.update_post(pid, status="working", progress="AI가 새로 쓰는 중…", error=None)
        start(run_generate, pid, row["request"], row.get("data"))
        return {"ok": True}

    @app.post("/api/posts/{pid}/undo")
    def undo(pid: int):
        row = need_post(pid)
        if not row.get("prev"):
            raise HTTPException(400, "되돌릴 것이 없습니다.")
        store.update_post(pid, data=row["prev"], prev=row["data"], error=None)
        return {"post": store.get_post(pid)}

    @app.delete("/api/posts/{pid}")
    def delete_post(pid: int):
        store.delete_post(pid)
        return {"ok": True}

    # ── 카드뉴스 그림 ─────────────────────────────────
    def slides_of(pid: int):
        """카드 목록과, 카드 아래에 적을 이름(학원 이름 · 과목)."""
        row = need_post(pid)
        slides = ((row.get("data") or {}).get("instagram") or {}).get("slides") or []
        if not slides:
            raise HTTPException(404, "카드뉴스가 없습니다.")
        subject = (row.get("request") or {}).get("subject", "")
        label = " · ".join(x for x in (profile()["name"], subject) if x)
        return slides, label

    def theme_of(theme: str) -> str:
        return theme if theme in catalog.THEMES else profile()["theme"]

    @app.get("/api/posts/{pid}/cards/{n}.png")
    def card_png(pid: int, n: int, theme: str = ""):
        slides, label = slides_of(pid)
        if not 0 <= n < len(slides):
            raise HTTPException(404, "그런 장이 없습니다.")
        png = render_card(slides[n], n, len(slides), label, theme_of(theme))
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/api/posts/{pid}/cards.zip")
    def cards_zip(pid: int, theme: str = ""):
        slides, label = slides_of(pid)
        z = render_zip(slides, label, theme_of(theme))
        return Response(z, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="cardnews_{pid}.zip"'})

    @app.get("/public/cards/{pid}/{n}.jpg")
    def card_public_jpg(pid: int, n: int, sig: str = "", theme: str = ""):
        """인스타그램이 가져갈 카드 그림. 로그인 없이 열리므로 서명이 맞을 때만 준다."""
        if not hmac.compare_digest(sig, card_sig(pid, n, theme)):
            raise HTTPException(403, "주소가 맞지 않습니다.")
        slides, label = slides_of(pid)
        if not 0 <= n < len(slides):
            raise HTTPException(404, "그런 장이 없습니다.")
        png = render_card(slides[n], n, len(slides), label, theme_of(theme))
        from PIL import Image   # 인스타그램은 JPEG만 받는다
        buf = io.BytesIO()
        Image.open(io.BytesIO(png)).convert("RGB").save(buf, "JPEG", quality=92)
        return Response(buf.getvalue(), media_type="image/jpeg")

    @app.get("/api/instagram")
    async def instagram_info():
        """인스타그램 연결 상태. 접속 키는 절대 돌려주지 않는다."""
        ig = app.state.instagram
        if not (ig and ig.configured):
            return {"configured": False}
        try:
            acc = await asyncio.to_thread(ig.account)
            return {"configured": True, "username": acc.get("username", "")}
        except InstagramError as e:
            return {"configured": True, "error": str(e)}

    @app.post("/api/posts/{pid}/instagram/publish")
    def publish_instagram(pid: int, body: PublishReq):
        if not (app.state.instagram and app.state.instagram.configured):
            raise HTTPException(400, "학원 서버에 INSTAGRAM_ACCESS_TOKEN을 넣어야 올릴 수 있습니다.")
        if not public_url:
            raise HTTPException(400, "이 프로그램의 공개 주소(SNS_PUBLIC_URL)를 몰라 인스타그램이 그림을 가져갈 수 없습니다.")
        row = need_post(pid)
        if row["status"] == "working":
            raise HTTPException(409, "AI가 아직 쓰는 중입니다.")
        ig = (row.get("data") or {}).get("instagram")
        if not ig or not ig.get("slides"):
            raise HTTPException(400, "인스타그램 카드뉴스가 없는 글입니다.")
        state = ig_state(row)
        if state.get("status") == "working":
            raise HTTPException(409, "지금 올리는 중입니다.")
        if state.get("status") == "done" and not body.force:
            raise HTTPException(409, "이미 인스타그램에 올린 글입니다.")
        theme = theme_of(body.theme)
        store.update_post(pid, instagram={"status": "working", "started": time.time(), "at": now_str(),
                                          "progress": "올릴 준비 중…"})
        start(run_publish, pid, theme)
        return {"ok": True}

    # ── 매일 올리기 화면 ──────────────────────────────
    def schedule_view() -> dict:
        now = datetime.now(KST)
        with sched_lock:
            sch = sched_load()
            if any([sync_item(it) for it in sch["items"]]):
                sched_save(sch)
        titles = {}
        for it in sch["items"]:
            if it.get("post_id"):
                row = store.get_post(it["post_id"])
                titles[str(it["post_id"])] = row["title"] if row else ""
        return {**sch, "today": now.date().isoformat(), "prep_hours": schedule.PREP_HOURS,
                "first_free": schedule.first_free_day(sch, now).isoformat(),
                "instagram": ig_ready(), "titles": titles}

    def need_item(sch: dict, item_id: str) -> dict:
        it = schedule.find(sch, item_id)
        if not it:
            raise HTTPException(404, "그 주제를 찾을 수 없습니다.")
        return it

    @app.get("/api/schedule")
    def get_schedule():
        return schedule_view()

    @app.put("/api/schedule")
    def put_schedule(body: ScheduleReq):
        with sched_lock:
            sch = sched_load()
            if body.enabled is not None:
                sch["enabled"] = body.enabled
            if body.time is not None:
                sch["time"] = schedule.clean_time(body.time)
            sched_save(sch)
        return schedule_view()

    @app.post("/api/schedule/items")
    def add_schedule_items(body: TopicsReq):
        with sched_lock:
            sch = sched_load()
            added = schedule.add_topics(sch, body.text, body.subject, body.start_date, datetime.now(KST), body.kind)
            if not added:
                raise HTTPException(400, "올릴 주제를 한 줄에 하나씩 적어 주세요.")
            sched_save(sch)
        return {**schedule_view(), "added": len(added)}

    @app.patch("/api/schedule/items/{item_id}")
    def edit_schedule_item(item_id: str, body: ItemReq):
        with sched_lock:
            sch = sched_load()
            it = need_item(sch, item_id)
            if it["status"] not in schedule.EDITABLE:
                raise HTTPException(409, "이미 쓴 주제입니다. 만든 글에서 고쳐 주세요.")
            if body.topic is not None:
                if not body.topic.strip():
                    raise HTTPException(400, "주제를 적어 주세요.")
                it["topic"] = body.topic.strip()[:300]
            if body.subject is not None:
                it["subject"] = body.subject.strip()[:20]
            if body.kind is not None and body.kind in catalog.KINDS:
                it["kind"] = body.kind
            if body.date is not None:
                day = schedule.parse_day(body.date)
                if not day or day < datetime.now(KST).date():
                    raise HTTPException(400, "오늘이나 그 뒤의 날짜를 골라 주세요.")
                if any(o["id"] != item_id and o["date"] == day.isoformat() and o["status"] in schedule.TAKEN
                       for o in sch["items"]):
                    raise HTTPException(409, "그 날에는 이미 올릴 주제가 있습니다.")
                it["date"] = day.isoformat()
            it.update(status="queued", post_id=None, error="", at=now_str())
            sched_save(sch)
        return schedule_view()

    @app.delete("/api/schedule/items/{item_id}")
    def delete_schedule_item(item_id: str):
        with sched_lock:
            sch = sched_load()
            it = need_item(sch, item_id)
            if it["status"] in ("writing", "posting"):
                raise HTTPException(409, "지금 쓰거나 올리는 중입니다. 끝난 뒤에 지워 주세요.")
            sch["items"].remove(it)     # 이미 만든 글은 '만든 글'에 그대로 남는다
            sched_save(sch)
        return schedule_view()

    @app.post("/api/schedule/items/{item_id}/now")
    def write_schedule_item_now(item_id: str):
        if app.state.ai is None:
            raise HTTPException(400, "AI 키(GOOGLE_API_KEY)가 없습니다.")
        with sched_lock:
            it = need_item(sched_load(), item_id)
            if it["status"] not in schedule.EDITABLE:
                raise HTTPException(409, "이미 쓴 주제입니다.")
        start(write_item, item_id, schedule.EDITABLE)
        return {"ok": True}

    # ── 올릴 거리 추천 ────────────────────────────────
    @app.post("/api/ideas")
    async def ideas(body: IdeasReq):
        recent = [p["title"] for p in store.list_posts(30)]
        try:
            items = await asyncio.to_thread(suggest_ideas, app.state.ai, profile(), datetime.now(KST),
                                            recent, max(3, min(15, body.count)), body.subject)
        except GenerationError as e:
            raise HTTPException(400, str(e))
        return {"ideas": items}

    @app.exception_handler(Exception)
    async def on_error(request: Request, exc: Exception):
        traceback.print_exc()
        return JSONResponse({"detail": f"서버 오류: {exc}"}, status_code=500)

    return app
