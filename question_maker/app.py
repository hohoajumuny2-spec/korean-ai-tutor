"""문제 공장 — 지문을 주면 원하는 난이도·종류·유형·스타일로 문제를 만들어 두는 프로그램.

켜는 법:  python -m question_maker   (자세한 내용은 question_maker/README.md)
"""

import asyncio
import os
import random
import re
import secrets
import threading
import time
import traceback
import types
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from . import catalog, gpt_check
from .ai import AIError, make_ai
from .login import install_login
from .generator import (GenerationError, generate_set, merge_style, normalize_question,
                        normalize_recipe, renumber, revise_set)
from .render import render_paper
from .storage import KST, Store
from .telegram_bot import TelegramBot

STATIC = Path(__file__).parent / "static"

DAILY_DEFAULT = {
    "enabled": False,
    "time": "07:00",
    "per_day": 1,
    "weekdays": [0, 1, 2, 3, 4, 5, 6],   # 0=월요일
    "recipe": catalog.DEFAULT_RECIPE,
}


def daily_due(settings: dict, now: datetime, last_run: str) -> bool:
    """오늘 매일 출제를 돌릴 차례인지."""
    if not settings.get("enabled"):
        return False
    today = now.strftime("%Y-%m-%d")
    if last_run == today:
        return False
    if now.weekday() not in (settings.get("weekdays") or []):
        return False
    try:
        hh, mm = [int(x) for x in str(settings.get("time", "07:00")).split(":")[:2]]
    except ValueError:
        hh, mm = 7, 0
    return (now.hour, now.minute) >= (hh, mm)


# ─────────────────────────────────────────────────────────
# 요청 모양
# ─────────────────────────────────────────────────────────
class PassageReq(BaseModel):
    title: str = ""
    text: str
    subject: str = "국어"
    recipe: Optional[dict] = None


class PassageUpdateReq(BaseModel):
    title: Optional[str] = None
    text: Optional[str] = None
    subject: Optional[str] = None
    recipe: Optional[dict] = None
    clear_recipe: bool = False
    status: Optional[str] = None


class MoveReq(BaseModel):
    direction: int


class NewSetReq(BaseModel):
    title: str = ""
    text: str
    subject: str = "국어"
    recipe: dict
    save_passage: bool = False


class SetUpdateReq(BaseModel):
    title: Optional[str] = None
    data: Optional[dict] = None
    style_id: Optional[int] = None


class ReviseReq(BaseModel):
    instruction: str
    targets: List[int] = []


class StyleReq(BaseModel):
    data: dict


class GptCheckReq(BaseModel):
    text: str
    name: str = ""


class DailyReq(BaseModel):
    enabled: bool
    time: str = "07:00"
    per_day: int = 1
    weekdays: List[int] = [0, 1, 2, 3, 4, 5, 6]
    recipe: dict


def create_app(db_path: Optional[str] = None, ai="auto", start_scheduler: bool = True,
               store=None, check_login: Optional[Callable[[str, str], bool]] = None,
               telegram="auto", public_url: Optional[str] = None,
               check_token: Optional[Callable[[str], bool]] = None, homework=None) -> FastAPI:
    """store: 저장소(없으면 SQLite 파일). check_login(이름, 비밀번호): 학원 서버에 붙일 때
    관리자 계정으로 들어오게 하는 함수. 없으면 QM_PASSWORD 환경 변수로 막는다.
    homework: 학생 앱 과제로 내는 다리(학원 서버가 넘겨 준다). classes() → 반 이름 목록,
              publish(row, style, kind, target_class) → {title, question_count, audience}. 없으면 과제로 내기를 숨긴다."""
    if store is None:
        store = Store(db_path or os.environ.get("QM_DB", str(Path.cwd() / "question_maker.db")))
    if ai == "auto":
        ai = make_ai()
    password = os.environ.get("QM_PASSWORD", "").strip()
    jobs_sem = threading.Semaphore(2)   # AI에 동시에 너무 많이 보내지 않게

    app = FastAPI(title="문제 공장")
    app.state.store = store
    app.state.ai = ai

    # 인터넷에 올려 쓸 때는 QM_PASSWORD를 꼭 정한다. 아무나 들어와 AI 사용료를 쓰지 못하게.
    # 매일 출제 깨우기 주소는 비밀번호 없이 연다 (하루 한 번 정해진 일만 하므로 안전)
    # 텔레그램이 보내는 주소도 연다 (주소 속 비밀값과 머리글 비밀값으로 따로 확인한다)
    install_login(app, realm="question-maker", password=password, check_login=check_login,
                  check_token=check_token, open_paths=("/api/daily/tick",), open_parts=("/telegram/",))

    def style_for(style_id) -> dict:
        row = store.get_style(style_id) if style_id else None
        return merge_style(row["data"] if row else None)

    # ── 출제 작업 ──────────────────────────────────────
    def run_set(set_id: int):
        row = store.get_set(set_id)
        if not row:
            return
        with jobs_sem:
            try:
                style = style_for(row["style_id"])
                data = generate_set(
                    app.state.ai, source_text=row["source_text"], subject=row["subject"],
                    recipe=row["recipe"], style=style,
                    progress=lambda msg: store.update_set(set_id, progress=msg),
                    rng=random.Random())
                store.update_set(set_id, data=data, status="done", progress="완성", error="")
                if row["passage_id"]:
                    store.update_passage(row["passage_id"], status="done", error="", set_id=set_id)
            except (GenerationError, AIError) as e:
                store.update_set(set_id, status="error", progress="실패", error=str(e))
                if row["passage_id"]:
                    store.update_passage(row["passage_id"], status="error", error=str(e))
            except Exception as e:
                traceback.print_exc()
                store.update_set(set_id, status="error", progress="실패", error=f"예상하지 못한 오류: {e}")
                if row["passage_id"]:
                    store.update_passage(row["passage_id"], status="error", error=str(e))

    def start_from_passage(passage: dict, origin: str, wait: bool = False) -> int:
        recipe = passage.get("recipe") or (store.get_setting("daily", DAILY_DEFAULT) or DAILY_DEFAULT)["recipe"]
        recipe = normalize_recipe(recipe)
        stamp = datetime.now(KST).strftime("%m/%d")
        set_id = store.create_set(f"{passage['title']} ({stamp})", passage["subject"], passage["text"],
                                  recipe, recipe.get("style_id"), passage["id"], origin)
        store.update_passage(passage["id"], status="working", error="", set_id=set_id,
                             used_at=datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"))
        if wait:
            run_set(set_id)
        else:
            threading.Thread(target=run_set, args=(set_id,), daemon=True).start()
        return set_id

    def extract_from_bytes(name: str, ctype: str, data: bytes) -> str:
        """txt·pdf·사진에서 글을 꺼낸다. 못 읽는 파일이면 ValueError."""
        name = (name or "").lower()
        ctype = ctype or ""
        if name.endswith(".txt") or ctype.startswith("text/"):
            for enc in ("utf-8", "cp949"):
                try:
                    return data.decode(enc)
                except UnicodeDecodeError:
                    continue
            raise ValueError(f"{name}: 글자를 읽지 못했습니다.")
        if name.endswith(".pdf") or ctype == "application/pdf":
            text = ""
            try:
                import fitz
                doc = fitz.open(stream=data, filetype="pdf")
                text = "\n".join(page.get_text() for page in doc)
                doc.close()
            except ImportError:
                pass
            if len(text.strip()) < 50 and app.state.ai:
                text = app.state.ai.transcribe(data, "application/pdf")
            return text
        if ctype.startswith("image/") or name.endswith((".jpg", ".jpeg", ".png", ".webp", ".heic")):
            if not app.state.ai:
                raise ValueError("사진에서 글을 읽으려면 AI 키가 필요합니다.")
            return app.state.ai.transcribe(data, ctype if ctype.startswith("image/") else "image/jpeg")
        raise ValueError(f"{name or '파일'}: txt, pdf, 사진 파일만 읽을 수 있습니다.")

    def do_revise(set_id: int, instruction: str, targets: list) -> str:
        row = store.get_set(set_id)
        if not row:
            raise GenerationError("없는 문제 세트입니다.")
        if row["status"] != "done" or not row["data"]:
            raise GenerationError("출제가 끝난 뒤에 고칠 수 있습니다.")
        new, summary = revise_set(app.state.ai, source_text=row["source_text"], data=row["data"],
                                  instruction=instruction, targets=targets,
                                  style=style_for(row["style_id"]))
        store.push_revision(set_id, row["data"], f"'{instruction.strip()[:40]}' 고치기 전")
        store.update_set(set_id, data=new)
        return summary

    def run_daily(now: datetime) -> list:
        settings = store.get_setting("daily", DAILY_DEFAULT) or DAILY_DEFAULT
        if not app.state.ai:
            return []   # 키가 없으면 지문을 꺼내지 않는다 (실패로 소모되지 않게)
        if not store.claim_daily(now.strftime("%Y-%m-%d")):
            return []   # 오늘 몫은 이미 (다른 서버가) 맡았다
        made = []
        for p in store.next_waiting(max(1, int(settings.get("per_day", 1)))):
            try:
                made.append(start_from_passage(p, "daily", wait=True))
            except GenerationError as e:
                store.update_passage(p["id"], status="error", error=str(e))
        bot = app.state.telegram
        if bot:
            try:
                if not made:
                    bot.send("⏰ 오늘 매일 출제할 지문이 보관함에 없어요. 지문을 보내고 [보관함에 넣기]를 눌러 주세요.")
                for i, sid in enumerate(made):
                    bot.send_set(sid, header=f"⏰ 오늘의 문제 ({i + 1}/{len(made)})")
            except Exception:
                traceback.print_exc()
        return made

    app.state.run_daily = run_daily

    def daily_check() -> bool:
        """매일 출제할 때가 됐으면 돌린다. 돌렸으면 True."""
        now = datetime.now(KST)
        settings = store.get_setting("daily", DAILY_DEFAULT) or DAILY_DEFAULT
        if daily_due(settings, now, store.get_setting("daily_last_run", "")):
            return bool(run_daily(now))
        return False

    def scheduler_loop():
        while True:
            try:
                daily_check()
            except Exception:
                traceback.print_exc()
            time.sleep(30)

    if start_scheduler:
        threading.Thread(target=scheduler_loop, daemon=True).start()

    # ── 텔레그램 봇 ──────────────────────────────────
    def bot_create_set(title, text, recipe):
        recipe = normalize_recipe(recipe or (store.get_setting("daily", DAILY_DEFAULT) or DAILY_DEFAULT)["recipe"])
        set_id = store.create_set(title, "국어", text, recipe, recipe.get("style_id"), None, "telegram")
        run_set(set_id)
        return set_id

    def bot_regenerate(set_id):
        row = store.get_set(set_id)
        if row and row["status"] != "working":
            if row["data"]:
                store.push_revision(set_id, row["data"], "다시 출제하기 전")
            store.update_set(set_id, status="working", progress="다시 출제합니다...", error="")
            run_set(set_id)

    def bot_render(set_id):
        row = store.get_set(set_id)
        if not row or not row["data"]:
            return ""
        return render_paper([row], style_for(row["style_id"]), "both")

    app.state.telegram = None
    if telegram == "auto":
        token = (os.environ.get("QM_TELEGRAM_TOKEN") or os.environ.get("TELEGRAM_TOKEN")
                 or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
        chat = (os.environ.get("QM_TELEGRAM_CHAT_ID") or os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
        telegram = TelegramBot(token, chat, None) if token and chat else None
    def publish_set(set_id: int, kind: str, target_class: str) -> dict:
        """만든 문제 세트를 학생 앱 과제 · 클리닉으로 낸다 (2026-11-10)."""
        if not homework:
            raise GenerationError("이 서버에는 학생 앱과 잇는 길이 없습니다.")
        row = store.get_set(set_id)
        if not row:
            raise GenerationError("없는 문제 세트입니다.")
        if row["status"] != "done" or not (row.get("data") or {}).get("questions"):
            raise GenerationError("출제가 끝난 세트만 과제로 낼 수 있습니다.")
        return homework.publish(row, style_for(row["style_id"]), "clinic" if kind == "clinic" else "class",
                                (target_class or "").strip())

    if telegram:
        telegram.h = types.SimpleNamespace(
            publish=publish_set if homework else None,
            homework_classes=(lambda: homework.classes()) if homework else None,
            store=store, extract=extract_from_bytes, create_set=bot_create_set, revise=do_revise,
            regenerate=bot_regenerate, render=bot_render,
            default_recipe=lambda: normalize_recipe(
                (store.get_setting("daily", DAILY_DEFAULT) or DAILY_DEFAULT)["recipe"]),
            daily_settings=lambda: store.get_setting("daily", DAILY_DEFAULT) or DAILY_DEFAULT)
        app.state.telegram = telegram
        url = (public_url or os.environ.get("QM_PUBLIC_URL", "")).strip().rstrip("/")
        if url.startswith("https://"):
            # 서버가 켜질 때마다 텔레그램에 '받은 말은 이 주소로 보내 달라'고 알려 둔다
            threading.Thread(target=lambda: telegram.set_webhook(f"{url}/telegram/{telegram.secret}"),
                             daemon=True).start()

    @app.post("/telegram/{secret}")
    async def telegram_webhook(secret: str, request: Request):
        bot = app.state.telegram
        if not bot or not secrets.compare_digest(secret, bot.secret) or not secrets.compare_digest(
                request.headers.get("x-telegram-bot-api-secret-token", ""), bot.secret):
            return Response(status_code=404)
        update = await request.json()
        # 출제는 1~2분 걸리므로 텔레그램에는 바로 '받았다'고 답하고 일은 따로 한다
        threading.Thread(target=bot.handle, args=(update,), daemon=True).start()
        return {"ok": True}

    # ── 화면 ──────────────────────────────────────────
    @app.get("/", response_class=HTMLResponse)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/meta")
    def meta():
        return {
            "kinds": catalog.KINDS,
            "difficulties": {k: v[0] for k, v in catalog.DIFFICULTIES.items()},
            "difficulty_rules": {k: v[1] for k, v in catalog.DIFFICULTIES.items()},
            "types": catalog.QUESTION_TYPES,
            "default_style": catalog.DEFAULT_STYLE,
            "default_recipe": catalog.DEFAULT_RECIPE,
            "max_questions": catalog.MAX_QUESTIONS,
            "ai": app.state.ai.name if app.state.ai else None,
            "telegram": bool(app.state.telegram),
            "now": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
        }

    # ── 지문 보관함 ───────────────────────────────────
    @app.get("/api/passages")
    def list_passages():
        return {"passages": store.list_passages()}

    @app.post("/api/passages")
    def add_passage(req: PassageReq):
        text = req.text.strip()
        if len(text) < 20:
            raise HTTPException(400, "지문이 너무 짧습니다.")
        try:
            recipe = normalize_recipe(req.recipe) if req.recipe else None
        except GenerationError as e:
            raise HTTPException(400, str(e))
        title = req.title.strip() or " ".join(text.split())[:20]
        return {"id": store.add_passage(title, text, req.subject.strip() or "국어", recipe)}

    @app.put("/api/passages/{pid}")
    def update_passage(pid: int, req: PassageUpdateReq):
        if not store.get_passage(pid):
            raise HTTPException(404, "없는 지문입니다.")
        fields = {k: v for k, v in req.model_dump().items()
                  if k in ("title", "text", "subject") and v is not None}
        if req.recipe is not None:
            try:
                fields["recipe"] = normalize_recipe(req.recipe)
            except GenerationError as e:
                raise HTTPException(400, str(e))
        if req.clear_recipe:
            fields["recipe"] = None
        if req.status == "waiting":
            fields.update(status="waiting", error="")
        store.update_passage(pid, **fields)
        return {"ok": True}

    @app.delete("/api/passages/{pid}")
    def delete_passage(pid: int):
        store.delete_passage(pid)
        return {"ok": True}

    @app.post("/api/passages/{pid}/move")
    def move_passage(pid: int, req: MoveReq):
        store.move_passage(pid, req.direction)
        return {"ok": True}

    @app.post("/api/passages/{pid}/generate")
    def generate_passage_now(pid: int):
        p = store.get_passage(pid)
        if not p:
            raise HTTPException(404, "없는 지문입니다.")
        if p["status"] == "working":
            raise HTTPException(409, "이미 출제 중입니다.")
        if not app.state.ai:
            raise HTTPException(400, "AI 키가 없습니다. README의 'AI 키 넣기'를 따라 해주세요.")
        try:
            return {"set_id": start_from_passage(p, "manual")}
        except GenerationError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/extract")
    async def extract_text(files: List[UploadFile] = File(...)):
        """txt·pdf·사진에서 글을 꺼낸다. 꺼낸 글은 저장하기 전에 화면에서 확인·수정한다."""
        texts = []
        for f in files:
            data = await f.read()
            try:
                texts.append(await asyncio.to_thread(extract_from_bytes, f.filename or "", f.content_type or "", data))
            except ValueError as e:
                raise HTTPException(400, str(e))
        return {"text": "\n\n".join(t.strip() for t in texts if t and t.strip())}

    @app.post("/api/import-exam")
    async def import_exam(files: List[UploadFile] = File(...)):
        """기존 시험지(PDF · 사진 여러 장)를 AI가 읽어 '문제지 만들기' 글 모양으로 옮긴다 (2026-11-10).
        지문 · 문제 · 선택지 · <보기> · (있으면) 정답 · 해설까지. 문제지 만들기가 이 글을 그대로 편집한다."""
        if not app.state.ai:
            raise HTTPException(400, "AI 키가 없습니다. README의 'AI 키 넣기'를 따라 해주세요.")
        parts, total = [], 0
        for f in files:
            data = await f.read()
            total += len(data)
            name, ctype = (f.filename or "").lower(), (f.content_type or "")
            if name.endswith(".pdf") or ctype == "application/pdf":
                parts.append((data, "application/pdf"))
            elif ctype.startswith("image/") or name.endswith((".jpg", ".jpeg", ".png", ".webp")):
                parts.append((data, ctype if ctype.startswith("image/") else "image/jpeg"))
            else:
                raise HTTPException(400, f"{f.filename or '파일'}: PDF나 사진 파일만 읽을 수 있습니다.")
        if not parts:
            raise HTTPException(400, "시험지 파일을 골라 주세요.")
        if total > 40 * 1024 * 1024:
            raise HTTPException(400, "파일이 너무 큽니다(40MB 넘음). 몇 쪽씩 나눠서 올려 주세요.")
        try:
            text = await asyncio.to_thread(app.state.ai.read_exam, parts)
        except AIError as e:
            raise HTTPException(400, str(e))
        text = re.sub(r"^\s*```[a-zA-Z]*\s*|\s*```\s*$", "", text or "").strip()
        if not text.strip():
            raise HTTPException(400, "시험지에서 글을 찾지 못했습니다. 더 선명한 파일로 다시 해 주세요.")
        count = len(re.findall(r"(?m)^\s*\d{1,3}\s*[.．]\s", text))
        return {"text": text, "count": count}

    @app.get("/api/gpt-check")
    def gpt_check_ready():
        """GPT 검사를 쓸 수 있는지 (열쇠가 서버에 있는지)만 알려 준다."""
        return {"ready": bool(gpt_check.api_key())}

    @app.post("/api/gpt-check")
    async def gpt_check_run(req: GptCheckReq):
        """문제지 글을 GPT에게 보내 오류를 검사한다 (2026-12-12). 결과: summary · issues · errors · doubts · model"""
        try:
            return await asyncio.to_thread(gpt_check.check, req.text)
        except gpt_check.GptCheckError as e:
            raise HTTPException(400, str(e))

    # ── 문제 세트 ─────────────────────────────────────
    @app.post("/api/sets")
    def new_set(req: NewSetReq):
        text = req.text.strip()
        if len(text) < 20:
            raise HTTPException(400, "지문이 너무 짧습니다.")
        if not app.state.ai:
            raise HTTPException(400, "AI 키가 없습니다. README의 'AI 키 넣기'를 따라 해주세요.")
        try:
            recipe = normalize_recipe(req.recipe)
        except GenerationError as e:
            raise HTTPException(400, str(e))
        title = req.title.strip() or " ".join(text.split())[:20]
        subject = req.subject.strip() or "국어"
        pid = None
        if req.save_passage:
            pid = store.add_passage(title, text, subject, recipe)
            store.update_passage(pid, status="working")
        set_id = store.create_set(title, subject, text, recipe, recipe.get("style_id"), pid, "manual")
        threading.Thread(target=run_set, args=(set_id,), daemon=True).start()
        return {"set_id": set_id}

    @app.get("/api/homework-classes")
    def homework_classes():
        return {"enabled": bool(homework), "classes": homework.classes() if homework else []}

    @app.post("/api/sets/{set_id}/publish")
    def publish_api(set_id: int, req: dict):
        try:
            return publish_set(set_id, str(req.get("kind") or "class"), str(req.get("target_class") or ""))
        except GenerationError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/sets")
    def list_sets():
        return {"sets": store.list_sets()}

    @app.get("/api/sets/{set_id}")
    def get_set(set_id: int):
        row = store.get_set(set_id)
        if not row:
            raise HTTPException(404, "없는 문제 세트입니다.")
        row["revisions"] = store.list_revisions(set_id)
        return row

    @app.put("/api/sets/{set_id}")
    def update_set(set_id: int, req: SetUpdateReq):
        row = store.get_set(set_id)
        if not row:
            raise HTTPException(404, "없는 문제 세트입니다.")
        fields = {}
        if req.title is not None and req.title.strip():
            fields["title"] = req.title.strip()
        if req.style_id is not None:
            fields["style_id"] = req.style_id or None
        if req.data is not None:
            if row["status"] != "done":
                raise HTTPException(409, "출제가 끝난 뒤에 고칠 수 있습니다.")
            style = style_for(fields.get("style_id", row["style_id"]))
            try:
                qs = [normalize_question(q, style) for q in req.data.get("questions") or []]
            except GenerationError as e:
                raise HTTPException(400, str(e))
            if not qs:
                raise HTTPException(400, "문항이 하나도 없습니다.")
            renumber(qs)
            new = dict(row["data"] or {})
            for k in ("intro", "passage", "source_note"):
                if k in req.data:
                    new[k] = str(req.data[k] or "")
            new["questions"] = qs
            store.push_revision(set_id, row["data"], "직접 고치기 전")
            fields["data"] = new
        if fields:
            store.update_set(set_id, **fields)
        return {"ok": True}

    @app.post("/api/sets/{set_id}/revise")
    def revise(set_id: int, req: ReviseReq):
        row = store.get_set(set_id)
        if not row:
            raise HTTPException(404, "없는 문제 세트입니다.")
        if row["status"] != "done" or not row["data"]:
            raise HTTPException(409, "출제가 끝난 뒤에 고칠 수 있습니다.")
        try:
            summary = do_revise(set_id, req.instruction, req.targets)
        except (GenerationError, AIError) as e:
            raise HTTPException(400, str(e))
        return {"ok": True, "summary": summary}

    @app.post("/api/sets/{set_id}/undo")
    def undo(set_id: int):
        prev = store.pop_revision(set_id)
        if not prev:
            raise HTTPException(400, "되돌릴 기록이 없습니다.")
        store.update_set(set_id, data=prev["data"])
        return {"ok": True, "note": prev["note"]}

    @app.post("/api/sets/{set_id}/regenerate")
    def regenerate(set_id: int):
        row = store.get_set(set_id)
        if not row:
            raise HTTPException(404, "없는 문제 세트입니다.")
        if row["status"] == "working":
            raise HTTPException(409, "이미 출제 중입니다.")
        if row["data"]:
            store.push_revision(set_id, row["data"], "다시 출제하기 전")
        store.update_set(set_id, status="working", progress="다시 출제합니다...", error="")
        threading.Thread(target=run_set, args=(set_id,), daemon=True).start()
        return {"ok": True}

    @app.delete("/api/sets/{set_id}")
    def delete_set(set_id: int):
        store.delete_set(set_id)
        return {"ok": True}

    @app.get("/print", response_class=HTMLResponse)
    def print_view(ids: str, mode: str = "both", style_id: Optional[int] = None):
        sets = []
        for part in ids.split(","):
            if part.strip().isdigit():
                row = store.get_set(int(part))
                if row and row["data"]:
                    sets.append(row)
        if not sets:
            raise HTTPException(404, "인쇄할 문제 세트가 없습니다.")
        style = style_for(style_id if style_id is not None else sets[0]["style_id"])
        if mode not in ("paper", "answers", "both"):
            mode = "both"
        return HTMLResponse(render_paper(sets, style, mode))

    # ── 스타일 ───────────────────────────────────────
    @app.get("/api/styles")
    def list_styles():
        return {"styles": store.list_styles()}

    @app.post("/api/styles")
    def add_style(req: StyleReq):
        return {"id": store.save_style(merge_style(req.data) | {"name": req.data.get("name") or "새 스타일"})}

    @app.put("/api/styles/{sid}")
    def update_style(sid: int, req: StyleReq):
        if not store.get_style(sid):
            raise HTTPException(404, "없는 스타일입니다.")
        store.save_style(merge_style(req.data) | {"name": req.data.get("name") or "이름 없는 스타일"}, sid)
        return {"ok": True}

    @app.delete("/api/styles/{sid}")
    def delete_style(sid: int):
        store.delete_style(sid)
        return {"ok": True}

    # ── 매일 출제 ─────────────────────────────────────
    @app.get("/api/daily")
    def get_daily():
        settings = store.get_setting("daily", DAILY_DEFAULT) or DAILY_DEFAULT
        return {"settings": settings, "last_run": store.get_setting("daily_last_run", ""),
                "waiting": len(store.next_waiting(10000))}

    @app.put("/api/daily")
    def save_daily(req: DailyReq):
        try:
            hh, mm = [int(x) for x in req.time.split(":")[:2]]
            assert 0 <= hh < 24 and 0 <= mm < 60
        except (ValueError, AssertionError):
            raise HTTPException(400, "시각은 07:30 처럼 적어주세요.")
        try:
            recipe = normalize_recipe(req.recipe)
        except GenerationError as e:
            raise HTTPException(400, str(e))
        settings = {
            "enabled": req.enabled, "time": f"{hh:02d}:{mm:02d}",
            "per_day": max(1, min(20, req.per_day)),
            "weekdays": sorted({d for d in req.weekdays if 0 <= d <= 6}),
            "recipe": recipe,
        }
        store.set_setting("daily", settings)
        return {"ok": True, "settings": settings}

    @app.api_route("/api/daily/tick", methods=["GET", "POST"])
    def daily_tick():
        """서버가 잠들어 있다 깨어나도 매일 출제를 놓치지 않게, 바깥에서 아침마다 이 주소를
        한 번 불러 준다(cron-job.org 등). 할 때가 아니면 아무 일도 하지 않는다."""
        threading.Thread(target=lambda: daily_check(), daemon=True).start()
        return {"ok": True, "now": datetime.now(KST).strftime("%Y-%m-%d %H:%M")}

    @app.post("/api/daily/run-now")
    def daily_run_now():
        settings = store.get_setting("daily", DAILY_DEFAULT) or DAILY_DEFAULT
        if not app.state.ai:
            raise HTTPException(400, "AI 키가 없습니다. README의 'AI 키 넣기'를 따라 해주세요.")
        made = []
        for p in store.next_waiting(max(1, int(settings.get("per_day", 1)))):
            try:
                made.append(start_from_passage(p, "daily"))
            except GenerationError as e:
                store.update_passage(p["id"], status="error", error=str(e))
        if not made:
            raise HTTPException(400, "대기 중인 지문이 없습니다.")
        return {"set_ids": made}

    @app.exception_handler(Exception)
    async def on_error(request: Request, exc: Exception):
        traceback.print_exc()
        return JSONResponse({"detail": f"서버 오류: {exc}"}, status_code=500)

    return app
