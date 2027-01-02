import io
import os
import re
import json
import time
import uuid
import base64
import hashlib
import secrets
import random
import requests
import pywebpush
from py_vapid import Vapid01
import threading
import allpass_classes
import mimetypes
import urllib.parse
import asyncio
from collections import defaultdict
from fastapi import (
    FastAPI, HTTPException, UploadFile, File, Form, WebSocket,
    WebSocketDisconnect, Response, Request, Header, Depends
)
from fastapi.responses import JSONResponse, FileResponse, StreamingResponse, RedirectResponse, HTMLResponse
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from typing import List, Optional
import firebase_admin
from firebase_admin import credentials, firestore, storage
import google.generativeai as genai
from datetime import datetime, timedelta, timezone

# 💡 서버 컴퓨터(클라우드)의 시계는 영국 표준시라, datetime.now()로 적은 제출·등록 시각이
#    전부 9시간 이르게 저장되고 있었다(오후 1시 35분 공지가 '04:35'). 프로그램이 뜨자마자
#    이 프로세스의 시간대를 한국 시각으로 바꿔, 모든 datetime.now()가 한국 시각이 되게 한다.
#    'KST-9'는 시간대 자료 파일 없이도 되는 표기다(한국은 서머타임이 없다).
os.environ["TZ"] = "KST-9"
if hasattr(time, "tzset"):      # 윈도우에는 없다 — 윈도우 PC는 원래 한국 시각이다
    time.tzset()

import fitz
import omr_sheet
import study_extras
import edit_limits   # 문항마다 2번까지만 고치기 (2026-11-10)
import explain_video  # 해설 영상: 사람 같은 목소리 + 움직이는 화면
import video_diagrams  # 해설 영상: 내용에 맞춘 도표 장면
import homework_bank   # 과제 · 클리닉으로 올린 문제도 문제 보관함에 남기기 (2026-11-22)
import homework_file_bank   # 과제에 올린 파일 글 · 정답 · 해설도 문제 보관함에 (2026-11-28)
import homework_titles   # 같은 제목 과제를 반마다 따로 (2026-12-01)
import qna_problem       # 학생 질문 옆에 그 문제 · 지문 보여 주기 (2026-12-02)
import explain_pages     # 문제 + 해설 한 파일이면 해설 쪽만 AI 에게 (2026-12-03)
import explain_local     # 모양이 일정한 해설지는 AI 없이 바로 읽기 (2026-12-03)
import admin_roles       # 원장님 · 관리자 · 조교 역할 (2026-12-15)
from PIL import Image

# ─────────────────────────────────────────────────────────
# 디렉토리 생성
# ─────────────────────────────────────────────────────────
for folder in ["exams", "homeworks", "board", "chat", "profiles", "explain_videos", "qna", "quiz", "exam_photos"]:
    os.makedirs(f"uploads/{folder}", exist_ok=True)

app = FastAPI()

# 💡 상담 화면은 입결 자료 수천 줄을 한 번에 받아 간다. 글자로 된 답이라 눌러 보내면
#    크기가 1/8 안팎으로 줄어든다. 브라우저가 알아서 풀어 쓰므로 화면 쪽은 손댈 것이 없다.
app.add_middleware(GZipMiddleware, minimum_size=1024)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    print(f"Global Error: {str(exc)}")
    return JSONResponse(
        status_code=500,
        content={"success": False, "detail": "서버 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해주세요."},
        headers={"Access-Control-Allow-Origin": "*"},
    )


XP_REWARD_LOGIN = 20
XP_REWARD_HOMEWORK = 60
XP_REWARD_PROFILE = 80
XP_REWARD_QUIZ_BASE = 30
XP_REWARD_EXAM_BASE = 50
# 💡 틀린 문제를 다시 풀어 하나도 남김없이 고쳤을 때 준다. 시험 하나당 한 번만.
#    질문을 많이 하거나 글을 많이 내는 것보다, 틀린 것을 끝까지 붙잡는 쪽에
#    포인트를 주는 편이 실제 공부에 가깝다.
XP_REWARD_RETRY_CLEAR = 100

# ─────────────────────────────────────────────────────────
# 🌱 성장 레벨 시스템 ("씨앗의 여정") — 학생 xp 누적치로 10단계 레벨 계산
# ─────────────────────────────────────────────────────────
LEVELS = [
    {"level": 1, "name": "씨앗", "icon": "🌰", "threshold": 0, "unlock_item": None},
    {"level": 2, "name": "새싹", "icon": "🌱", "threshold": 300, "unlock_item": {"id": "sprout", "emoji": "🌱", "label": "새싹 배지"}},
    {"level": 3, "name": "떡잎", "icon": "🌿", "threshold": 700, "unlock_item": {"id": "clover", "emoji": "🍀", "label": "네잎클로버"}},
    {"level": 4, "name": "줄기", "icon": "🪴", "threshold": 1200, "unlock_item": {"id": "bamboo", "emoji": "🎍", "label": "대나무 장식"}},
    {"level": 5, "name": "봉오리", "icon": "🌸", "threshold": 1800, "unlock_item": {"id": "flowerpin", "emoji": "🌸", "label": "꽃 머리핀"}},
    {"level": 6, "name": "꽃", "icon": "🌼", "threshold": 2600, "unlock_item": {"id": "wreath", "emoji": "🌻", "label": "화관"}},
    {"level": 7, "name": "열매", "icon": "🍏", "threshold": 3600, "unlock_item": {"id": "grapes", "emoji": "🍇", "label": "열매 목걸이"}},
    {"level": 8, "name": "잘 익은 열매", "icon": "🍎", "threshold": 4800, "unlock_item": {"id": "crown", "emoji": "👑", "label": "작은 왕관"}},
    {"level": 9, "name": "빛나는 열매", "icon": "🍎", "threshold": 6400, "unlock_item": {"id": "sparkle", "emoji": "✨", "label": "반짝이는 오라"}},
    {"level": 10, "name": "황금 열매", "icon": "🏆", "threshold": 8400, "unlock_item": {"id": "trophy", "emoji": "🏆", "label": "황금 트로피"}},
]


# ── 아바타 꾸미기 ──────────────────────────────────────
#   레벨마다 배지 하나씩만 주던 것을 여러 갈래로 늘렸다.
#   갈래(slot)마다 따로 고를 수 있어 조합이 많아진다.
#   level은 그 항목이 열리는 레벨. 1이면 처음부터 쓸 수 있다.
AVATAR_SLOTS = [
    {"key": "animal", "name": "동물",    "icon": "🐾"},
    {"key": "face",   "name": "표정·소품", "icon": "🙂"},
    {"key": "color",  "name": "색깔",    "icon": "🎨"},
    {"key": "outfit", "name": "옷",      "icon": "👕"},
    {"key": "hat",    "name": "머리",    "icon": "🎩"},
    {"key": "pet",    "name": "친구",    "icon": "🐾"},
    {"key": "badge",  "name": "배지",    "icon": "🏅"},
    {"key": "effect", "name": "효과",    "icon": "✨"},
]

# 내 사진을 아바타로 쓸 수 있게 되는 레벨
PHOTO_UNLOCK_LEVEL = 3

AVATAR_ITEMS = {
    # 💡 여우 한 가지만 있던 캐릭터를 동물 여러 종에서 고르게 한다. 모두 처음부터 열려 있다.
    "animal": [
        {"id": "fox",     "emoji": "🦊", "label": "여우",   "level": 1},
        {"id": "cat",     "emoji": "🐱", "label": "고양이", "level": 1},
        {"id": "dog",     "emoji": "🐶", "label": "강아지", "level": 1},
        {"id": "bunny",   "emoji": "🐰", "label": "토끼",   "level": 1},
        {"id": "bear",    "emoji": "🐻", "label": "곰",     "level": 1},
        {"id": "panda",   "emoji": "🐼", "label": "판다",   "level": 1},
        {"id": "hamster", "emoji": "🐹", "label": "햄스터", "level": 1},
        {"id": "tiger",   "emoji": "🐯", "label": "호랑이", "level": 1},
    ],
    "face": [
        {"id": "boy",      "emoji": "👦", "label": "남학생",   "level": 1},
        {"id": "girl",     "emoji": "👧", "label": "여학생",   "level": 1},
        {"id": "student",  "emoji": "🧑‍🎓", "label": "졸업생",  "level": 2},
        {"id": "nerd",     "emoji": "🤓", "label": "안경",     "level": 2},
        {"id": "cool",     "emoji": "😎", "label": "선글라스", "level": 4},
        {"id": "star",     "emoji": "🤩", "label": "반짝눈",   "level": 5},
        {"id": "ninja",    "emoji": "🥷", "label": "닌자",     "level": 6},
        {"id": "wizard",   "emoji": "🧙", "label": "마법사",   "level": 7},
        {"id": "astro",    "emoji": "🧑‍🚀", "label": "우주인",  "level": 8},
        {"id": "hero",     "emoji": "🦸", "label": "영웅",     "level": 9},
        {"id": "dragon",   "emoji": "🐉", "label": "용",       "level": 10},
    ],
    "color": [
        {"id": "blue",    "label": "바다",     "css": "linear-gradient(135deg,#1e3a8a,#2563eb)", "ring": "#3b82f6", "level": 1},
        {"id": "green",   "label": "새싹",     "css": "linear-gradient(135deg,#14532d,#16a34a)", "ring": "#22c55e", "level": 1},
        {"id": "pink",    "label": "벚꽃",     "css": "linear-gradient(135deg,#831843,#db2777)", "ring": "#ec4899", "level": 2},
        {"id": "purple",  "label": "포도",     "css": "linear-gradient(135deg,#4c1d95,#7c3aed)", "ring": "#8b5cf6", "level": 3},
        {"id": "orange",  "label": "노을",     "css": "linear-gradient(135deg,#7c2d12,#ea580c)", "ring": "#f97316", "level": 4},
        {"id": "teal",    "label": "민트",     "css": "linear-gradient(135deg,#134e4a,#0d9488)", "ring": "#14b8a6", "level": 5},
        {"id": "red",     "label": "불꽃",     "css": "linear-gradient(135deg,#7f1d1d,#dc2626)", "ring": "#ef4444", "level": 6},
        {"id": "night",   "label": "밤하늘",   "css": "linear-gradient(135deg,#0f172a,#334155)", "ring": "#64748b", "level": 7},
        {"id": "candy",   "label": "솜사탕",   "css": "linear-gradient(135deg,#db2777,#38bdf8)", "ring": "#f472b6", "level": 8},
        {"id": "aurora",  "label": "오로라",   "css": "linear-gradient(135deg,#059669,#7c3aed,#0ea5e9)", "ring": "#a78bfa", "level": 9},
        {"id": "gold",    "label": "황금",     "css": "linear-gradient(135deg,#78350f,#f59e0b,#fde68a)", "ring": "#fbbf24", "level": 10},
    ],
    "outfit": [
        {"id": "none",   "emoji": "",   "label": "없음",         "level": 1},
        {"id": "tshirt", "emoji": "👕", "label": "티셔츠",       "level": 2},
        {"id": "vest",   "emoji": "🦺", "label": "조끼",         "level": 3},
        {"id": "hoodie", "emoji": "🧥", "label": "후드티",       "level": 5},
        {"id": "jacket", "emoji": "🧥", "label": "재킷",         "level": 6},
        {"id": "cape",   "emoji": "🦸", "label": "망토",         "level": 7},
        {"id": "suit",   "emoji": "🤵", "label": "정장",         "level": 8},
        {"id": "royal",  "emoji": "👑", "label": "황금 로브",    "level": 10},
    ],
    "hat": [
        {"id": "none",     "emoji": "",   "label": "없음",       "level": 1},
        {"id": "cap",      "emoji": "🧢", "label": "야구모자",   "level": 3},
        {"id": "ribbon",   "emoji": "🎀", "label": "리본",       "level": 4},
        {"id": "headband", "emoji": "🎧", "label": "헤드폰",     "level": 5},
        {"id": "gradcap",  "emoji": "🎓", "label": "학사모",     "level": 6},
        {"id": "tophat",   "emoji": "🎩", "label": "중절모",     "level": 7},
        {"id": "crown",    "emoji": "👑", "label": "왕관",       "level": 8},
        {"id": "halo",     "emoji": "😇", "label": "천사 고리",  "level": 10},
    ],
    "pet": [
        {"id": "none",   "emoji": "",   "label": "없음",     "level": 1},
        {"id": "chick",  "emoji": "🐣", "label": "병아리",   "level": 3},
        {"id": "cat",    "emoji": "🐱", "label": "고양이",   "level": 4},
        {"id": "dog",    "emoji": "🐶", "label": "강아지",   "level": 5},
        {"id": "rabbit", "emoji": "🐰", "label": "토끼",     "level": 6},
        {"id": "fox",    "emoji": "🦊", "label": "여우",     "level": 7},
        {"id": "owl",    "emoji": "🦉", "label": "부엉이",   "level": 8},
        {"id": "unicorn","emoji": "🦄", "label": "유니콘",   "level": 9},
        {"id": "phoenix","emoji": "🔥", "label": "불사조",   "level": 10},
    ],
    # 예전에 레벨마다 하나씩 주던 아이템들 — id를 그대로 두어 이미 고른 학생 것이 유지된다
    "badge": [
        {"id": "none",      "emoji": "",   "label": "없음",           "level": 1},
        {"id": "sprout",    "emoji": "🌱", "label": "새싹 배지",      "level": 2},
        {"id": "clover",    "emoji": "🍀", "label": "네잎클로버",     "level": 3},
        {"id": "bamboo",    "emoji": "🎍", "label": "대나무 장식",    "level": 4},
        {"id": "flowerpin", "emoji": "🌸", "label": "꽃 머리핀",      "level": 5},
        {"id": "wreath",    "emoji": "🌻", "label": "화관",           "level": 6},
        {"id": "grapes",    "emoji": "🍇", "label": "열매 목걸이",    "level": 7},
        {"id": "crown",     "emoji": "👑", "label": "작은 왕관",      "level": 8},
        {"id": "sparkle",   "emoji": "✨", "label": "반짝이는 오라",  "level": 9},
        {"id": "trophy",    "emoji": "🏆", "label": "황금 트로피",    "level": 10},
    ],
    "effect": [
        {"id": "none",    "emoji": "",   "label": "없음",       "level": 1},
        {"id": "twinkle", "emoji": "✨", "label": "반짝임",     "level": 4},
        {"id": "hearts",  "emoji": "💖", "label": "하트",       "level": 5},
        {"id": "stars",   "emoji": "🌟", "label": "별빛",       "level": 6},
        {"id": "comet",   "emoji": "💫", "label": "혜성",       "level": 7},
        {"id": "flame",   "emoji": "🔥", "label": "불꽃",       "level": 8},
        {"id": "rainbow", "emoji": "🌈", "label": "무지개",     "level": 9},
        {"id": "galaxy",  "emoji": "🌌", "label": "은하",       "level": 10},
    ],
}

AVATAR_DEFAULTS = {"animal": "fox", "face": "boy", "color": "blue", "outfit": "none", "hat": "none",
                   "pet": "none", "badge": "none", "effect": "none"}


def avatar_unlocks(level: int) -> dict:
    """그 레벨에서 쓸 수 있는 항목 id 목록을 갈래별로."""
    return {slot: [it["id"] for it in items if it["level"] <= level]
            for slot, items in AVATAR_ITEMS.items()}


def new_items_at_level(level: int) -> list:
    """이번 레벨에서 새로 열린 것들 (레벨업 축하 화면용)."""
    out = []
    for slot, items in AVATAR_ITEMS.items():
        name = next((s["name"] for s in AVATAR_SLOTS if s["key"] == slot), slot)
        for it in items:
            if it["level"] == level:
                out.append({"slot": slot, "slot_name": name,
                            "emoji": it.get("emoji", "🎨"), "label": it["label"]})
    if level == PHOTO_UNLOCK_LEVEL:
        out.append({"slot": "photo", "slot_name": "내 사진", "emoji": "📷",
                    "label": "내 사진을 아바타로 쓰기"})
    return out


def sanitize_avatar(raw: dict, level: int) -> dict:
    """학생이 보낸 꾸미기 값을 레벨에 맞게 걸러낸다. 아직 못 여는 것은 기본값으로."""
    raw = raw or {}
    unlocked = avatar_unlocks(level)
    out = {}
    for slot, default in AVATAR_DEFAULTS.items():
        want = str(raw.get(slot, "") or "").strip()
        out[slot] = want if want in unlocked.get(slot, []) else default
    out["use_photo"] = bool(raw.get("use_photo")) and level >= PHOTO_UNLOCK_LEVEL
    return out


@app.get("/api/student/avatar_catalog")
def get_avatar_catalog():
    """꾸미기 항목 전체 목록 — 어느 레벨에 열리는지 함께."""
    return {"success": True, "slots": AVATAR_SLOTS, "items": AVATAR_ITEMS,
            "defaults": AVATAR_DEFAULTS, "photo_level": PHOTO_UNLOCK_LEVEL}


def compute_level_info(xp) -> dict:
    """누적 xp로 현재 레벨/다음 레벨까지 필요한 양/지금까지 잠금해제된 꾸미기 아이템을 계산한다."""
    try:
        xp = max(0, int(xp or 0))
    except (TypeError, ValueError):
        xp = 0

    current = LEVELS[0]
    idx = 0
    for i, lv in enumerate(LEVELS):
        if xp >= lv["threshold"]:
            current = lv
            idx = i
        else:
            break

    next_lv = LEVELS[idx + 1] if idx + 1 < len(LEVELS) else None
    unlocked_items = [lv["unlock_item"] for lv in LEVELS[: idx + 1] if lv["unlock_item"]]
    lv_num = current["level"]

    return {
        "level": current["level"],
        "name": current["name"],
        "icon": current["icon"],
        "xp": xp,
        "current_threshold": current["threshold"],
        "next_threshold": next_lv["threshold"] if next_lv else None,
        "next_name": next_lv["name"] if next_lv else None,
        "is_max": next_lv is None,
        "unlocked_items": unlocked_items,
        "unlocked": avatar_unlocks(lv_num),
        "new_at_this_level": new_items_at_level(lv_num),
        "photo_unlocked": lv_num >= PHOTO_UNLOCK_LEVEL,
        "photo_level": PHOTO_UNLOCK_LEVEL,
    }


def level_up_info(old_xp, delta):
    """xp가 old_xp에서 old_xp+delta로 늘어날 때 레벨이 오르면 축하 화면에 쓸 정보를 반환, 아니면 None."""
    if not delta:
        return None
    old_lv = compute_level_info(old_xp)
    new_lv = compute_level_info((old_xp or 0) + delta)
    if new_lv["level"] > old_lv["level"]:
        # 건너뛴 레벨이 있을 수 있으니 그 사이에 열린 것을 모두 모은다
        gained = []
        for lv in range(old_lv["level"] + 1, new_lv["level"] + 1):
            gained += new_items_at_level(lv)
        return {"from": old_lv["level"], "to": new_lv["level"], "name": new_lv["name"],
                "icon": new_lv["icon"], "unlocked": gained}
    return None

# 💡 해결: 파일 업로드 제한을 25MB에서 100MB로 대폭 상향 조정
ALLOWED_EXTENSIONS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".hwp", ".doc", ".docx",
    ".txt", ".ppt", ".pptx", ".mp4", ".mov",
    # 💡 2026-12-03: 새 한글 파일(.hwpx) · 아이폰 사진(.heic) · 웹 사진(.webp) · 엑셀은 '허용되지 않는 형식'으로
    #    막혀 과제 파일이 안 올라갔다(과제 파일 글 읽기는 hwpx 도 읽는데 저장이 막혔다).
    ".hwpx", ".heic", ".heif", ".webp", ".xlsx", ".xls",
}
MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100MB

# ─────────────────────────────────────────────────────────
# Firebase 초기화
# ─────────────────────────────────────────────────────────
firebase_key_str = os.environ.get("FIREBASE_KEY")
db = None
bucket = None
if firebase_key_str:
    try:
        cred_dict = json.loads(firebase_key_str)
        cred = credentials.Certificate(cred_dict)
        project_id = cred_dict.get("project_id")
        # 💡 2024년 10월 이후 새로 만든 Firebase 프로젝트는 기본 버킷 이름이
        # "프로젝트ID.appspot.com"이 아니라 "프로젝트ID.firebasestorage.app"이다.
        # FIREBASE_BUCKET 환경변수가 없을 때는(설정을 깜빡했을 때) 예전 방식 대신
        # 이 새 방식을 기본값으로 쓴다 — 실제 버킷 이름과 안 맞아 업로드가 전부
        # 임시 저장소로 빠지던 문제(logyedu24h 프로젝트에서 실제로 겪음)의 재발 방지.
        bucket_name = os.environ.get("FIREBASE_BUCKET", f"{project_id}.firebasestorage.app").replace("gs://", "").strip("/")

        if not firebase_admin._apps:
            firebase_admin.initialize_app(cred, {"storageBucket": bucket_name})
        db = firestore.client()
        bucket = storage.bucket()
    except Exception as e:
        print("Firebase Init Error:", e)


# ─────────────────────────────────────────────────────────
# 관리자 인증
# ─────────────────────────────────────────────────────────
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "1234")
# 💡 학생 가입 코드는 코드에 적지 않는다. 이 저장소는 공개라, 여기 적은 기본값은 곧 누구나 아는 코드가 된다
#    (예전 기본값이 그랬다 — 그 값으로 아무나 가입할 수 있었다). Render 환경 변수 STUDENT_SIGNUP_CODE 에만 둔다.
#    값이 없거나, 6자보다 짧거나, 이미 공개된 예전 기본값이면 회원가입을 닫는다(로그인은 그대로 된다).
_BURNED_SIGNUP_CODES = {"logyedu2024"}
SIGNUP_CODE_MIN_LEN = 6
SIGNUP_CLOSED_DETAIL = "지금은 회원가입이 닫혀 있습니다. 원장님께 문의해 주세요."


def student_signup_code() -> str:
    """지금 쓸 수 있는 가입 코드. 쓸 수 없는 상태면 빈 문자열(= 회원가입 닫힘)."""
    code = os.environ.get("STUDENT_SIGNUP_CODE", "").strip()
    if len(code) < SIGNUP_CODE_MIN_LEN or code in _BURNED_SIGNUP_CODES:
        return ""
    return code


# 가입 코드를 틀린 횟수(주소별). 코드를 마구 넣어 보며 맞히는 것을 막는다.
SIGNUP_FAIL_LIMIT = 20
SIGNUP_FAIL_WINDOW = 600
_signup_fails: dict[str, list[float]] = {}

# 💡 관리자는 이제 한 명("원장님")이 아니라 여러 명일 수 있다. 각자 이름과 비밀번호로
# 로그인하고, 자기 비밀번호는 스스로 바꿀 수 있다. 다만 이 관리자 권한은 학습실 화면
# 안에서의 역할일 뿐이며, 서버 코드나 배포에는 전혀 접근할 수 없다.
_admin_tokens = {}   # token -> 관리자 이름


def _hash_password(raw: str, salt: str) -> str:
    return hashlib.sha256((salt + ":" + raw).encode("utf-8")).hexdigest()


def _new_salt() -> str:
    return secrets.token_hex(8)


def get_admin_doc(name: str):
    if db is None or not name:
        return None
    doc = db.collection("admins").document(name).get()
    return doc.to_dict() if doc.exists else None


def ensure_owner_admin():
    """처음 실행될 때, 환경변수 비밀번호로 '원장님' 계정을 DB에 만들어 둔다.
    이후로는 이 계정의 비밀번호도 DB에서 관리되며, 마이페이지에서 직접 바꿀 수 있다.
    (즉 한 번 만들어지고 나면 ADMIN_PASSWORD 환경변수를 바꿔도 반영되지 않는다 —
    비밀번호는 그때부터 원장님이 직접 관리하는 것이기 때문이다.)"""
    if db is None:
        return
    ref = db.collection("admins").document("원장님")
    if not ref.get().exists:
        salt = _new_salt()
        ref.set({
            "name": "원장님",
            "password_hash": _hash_password(ADMIN_PASSWORD, salt),
            "salt": salt,
            "is_owner": True,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })


def issue_admin_token(name: str) -> str:
    token = uuid.uuid4().hex
    _admin_tokens[token] = name
    # 💡 토큰을 메모리에만 두면, 코드를 배포할 때마다(서버 재시작) 로그인해 있던
    # 관리자가 전부 강제 로그아웃됐다 — 그것도 화면에 이유가 안 보이는 채로.
    # DB에도 함께 저장해 재시작 후에도 같은 토큰이 계속 통하게 한다.
    if db is not None:
        try:
            db.collection("admin_sessions").document(token).set({
                "name": name, "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            })
        except Exception:
            pass
    return token


def _resolve_admin_token(token: str):
    """메모리 캐시에 먼저 있는지 보고, 없으면(막 재시작된 서버) DB에서 찾아 캐시를 채운다."""
    if token in _admin_tokens:
        return _admin_tokens[token]
    if db is None:
        return None
    try:
        doc = db.collection("admin_sessions").document(token).get()
    except Exception:
        return None
    if not doc.exists:
        return None
    name = (doc.to_dict() or {}).get("name")
    if name:
        _admin_tokens[token] = name
    return name


# 💡 2026-12-15 원장님 요청서: 조교 계정은 정해 둔 메뉴 주소만 통한다(admin_roles.ASSISTANT_RULES).
ADMIN_ROLES = admin_roles.RoleCache(lambda n: get_admin_doc(n))


def admin_role_of(name: str) -> str:
    """'owner' · 'admin' · 'assistant'. 원장님 계정은 늘 owner."""
    if not name:
        return ""
    return admin_roles.OWNER if name == "원장님" else ADMIN_ROLES.get(name)


def admin_is_assistant(x_admin_token: Optional[str]) -> bool:
    name = _resolve_admin_token(x_admin_token) if x_admin_token else None
    return bool(name) and admin_role_of(name) == admin_roles.ASSISTANT


def _gate_assistant(request: Optional[Request], name: str):
    if request is None or admin_role_of(name) != admin_roles.ASSISTANT:
        return
    if not admin_roles.assistant_allowed(request.method, request.url.path):
        raise HTTPException(status_code=403, detail="조교 계정으로는 쓸 수 없는 메뉴입니다.")


def verify_admin(request: Request = None, x_admin_token: Optional[str] = Header(None)):
    name = _resolve_admin_token(x_admin_token) if x_admin_token else None
    if name is None:
        raise HTTPException(status_code=401, detail="관리자 인증이 필요합니다.")
    _gate_assistant(request, name)
    return True


def current_admin_name(request: Request = None, x_admin_token: Optional[str] = Header(None)) -> str:
    name = _resolve_admin_token(x_admin_token) if x_admin_token else None
    if not name:
        raise HTTPException(status_code=401, detail="관리자 인증이 필요합니다.")
    _gate_assistant(request, name)
    return name


# ─────────────────────────────────────────────────────────
# 레벨업 룰렛
#   레벨업할 때마다 한 번, 그 레벨 전용 룰렛을 돌려 상품을 받는다.
#   상품 내용은 원장님이 직접 적고, 레벨이 높을수록 더 좋은 상품을 넣을 수 있다.
#   기본값은 꽝이 압도적으로 많고, 꽝 칸을 상품 칸 바로 옆에 둬서
#   "아깝게 꽝"이 되는 느낌을 자주 주도록 배치했다.
# ─────────────────────────────────────────────────────────
def _default_roulette_config():
    def miss():
        return {"label": "꽝", "is_miss": True}

    def prize(label):
        return {"label": label, "is_miss": False}

    def wheel(prizes):
        """꽝 6~7칸 사이사이에 상품을 끼워 넣는다 — 상품 옆은 항상 꽝이라
        '조금만 더 갔으면...' 하는 느낌이 나도록."""
        slices = [miss() for _ in range(7)]
        for i, p in enumerate(prizes):
            pos = 1 + i * 3
            slices.insert(min(pos, len(slices)), p)
        return slices

    return {
        "1": wheel([prize("칭찬 한마디 🌟")]),
        "2": wheel([prize("사탕 1개 🍬")]),
        "3": wheel([prize("칭찬 스티커 🏅")]),
        "4": wheel([prize("간식 교환권 🍪")]),
        "5": wheel([prize("숙제 힌트 카드 💡")]),
        "6": wheel([prize("간식 교환권 🍪"), prize("칭찬 상장 📜")]),
        "7": wheel([prize("작은 선물 🎁")]),
        "8": wheel([prize("작은 선물 🎁"), prize("특별 간식 🍰")]),
        "9": wheel([prize("특별 선물 🎁")]),
        "10": wheel([prize("원장님 특별 선물 🏆"), prize("깜짝 선물 🎉")]),
    }


def get_roulette_config():
    """레벨(1~10)별 룰렛 칸 구성. 원장님이 저장한 값이 있으면 그걸, 없는 레벨은 기본값으로 채운다."""
    defaults = _default_roulette_config()
    if db is None:
        return defaults
    doc = db.collection("settings").document("roulette_config").get()
    saved = (doc.to_dict() or {}).get("levels") if doc.exists else None
    levels = dict(defaults)
    if saved:
        for k, v in saved.items():
            if v:
                levels[str(k)] = v
    return levels


@app.get("/api/admin/roulette_config", dependencies=[Depends(verify_admin)])
def get_roulette_config_admin():
    return {"success": True, "levels": get_roulette_config()}


class RouletteConfigReq(BaseModel):
    level: int
    slices: list


@app.post("/api/admin/roulette_config", dependencies=[Depends(verify_admin)])
def save_roulette_config(req: RouletteConfigReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    if req.level < 1 or req.level > 10:
        return {"success": False, "detail": "레벨은 1~10 사이여야 합니다."}
    slices = []
    for s in (req.slices or []):
        label = str((s or {}).get("label", "")).strip()
        if not label:
            return {"success": False, "detail": "빈 칸 내용이 있습니다."}
        slices.append({"label": label, "is_miss": bool((s or {}).get("is_miss"))})
    if len(slices) < 2:
        return {"success": False, "detail": "룰렛 칸은 최소 2개 이상이어야 합니다."}
    levels = get_roulette_config()
    levels[str(req.level)] = slices
    db.collection("settings").document("roulette_config").set({"levels": levels}, merge=True)
    return {"success": True}


@app.get("/api/student/roulette_config")
def get_roulette_config_student(level: int = 1):
    levels = get_roulette_config()
    level = max(1, min(10, int(level or 1)))
    slices = levels.get(str(level)) or levels.get("1")
    return {"success": True, "level": level, "slices": slices}


@app.get("/api/student/roulette/eligible")
def roulette_eligible(student_name: str):
    """학습실에 들어왔을 때, 아직 안 돌린 룰렛이 있는지 조용히 확인한다."""
    if db is None:
        return {"success": True, "eligible": False}
    doc = db.collection("students").document(student_name.strip()).get()
    if not doc.exists:
        return {"success": True, "eligible": False}
    data = doc.to_dict()
    info = compute_level_info(data.get("xp"))
    last = _num(data.get("roulette_last_level")) or 0
    return {"success": True, "eligible": info["level"] > last, "level": info["level"]}


class RouletteSpinReq(BaseModel):
    student_name: str


@app.post("/api/student/roulette/spin")
async def spin_roulette(req: RouletteSpinReq):
    """당첨 여부는 반드시 서버가 정한다 — 학생이 보내는 레벨/결과 값은 신뢰하지 않고,
    학생 명단에 저장된 실제 경험치로 지금 레벨을 다시 계산한다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    doc = await asyncio.to_thread(lambda: db.collection("students").document(name).get())
    if not doc.exists:
        return {"success": False, "detail": "학생 명단에서 찾을 수 없습니다."}
    data = doc.to_dict()
    info = compute_level_info(data.get("xp"))
    level = info["level"]
    last = _num(data.get("roulette_last_level")) or 0
    if level <= last:
        return {"success": False, "detail": "지금 레벨에서는 이미 룰렛을 돌렸습니다. 다음 레벨업을 기다려주세요."}

    levels = get_roulette_config()
    slices = levels.get(str(level)) or levels.get("1")
    idx = random.randrange(len(slices))
    won = slices[idx]

    await asyncio.to_thread(
        lambda: db.collection("students").document(name).set({"roulette_last_level": level}, merge=True)
    )
    await asyncio.to_thread(
        lambda: db.collection("reports").add({
            "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "student_name": name, "school": data.get("school", ""), "grade": data.get("grade", ""),
            "task_name": f"Lv.{level} 룰렛", "type": "룰렛", "score": won["label"],
        })
    )
    if not won["is_miss"]:
        send_telegram_message(f"🎰 [룰렛 당첨]\n{name} 학생이 Lv.{level} 룰렛에서 '{won['label']}'에 당첨됐습니다!")

    return {"success": True, "level": level, "index": idx, "slices": slices,
            "label": won["label"], "is_miss": won["is_miss"]}



# ─────────────────────────────────────────────────────────
# 파일 저장 (경로 조작 방지 + 확장자/용량 검증)
# ─────────────────────────────────────────────────────────
def get_safe_filename(filename: str) -> str:
    if not filename:
        return "unnamed_file"
    return os.path.basename(filename).replace(" ", "_")


def validate_upload(filename: str, file_bytes: bytes):
    safe_name = get_safe_filename(filename)
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"허용되지 않는 파일 형식입니다: {ext}")
    # 💡 100MB 초과 시 에러 메시지
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="파일 용량이 100MB를 초과했습니다. 더 작은 파일로 분할해 주세요.")


def save_bytes(file_bytes: bytes, filename: str, folder: str, content_type: str) -> str:
    safe_name = get_safe_filename(filename)
    validate_upload(filename, file_bytes)
    unique_name = f"{uuid.uuid4()}_{safe_name}"
    filepath = f"uploads/{folder}/{unique_name}"

    if bucket:
        try:
            blob = bucket.blob(filepath)
            mt, _ = mimetypes.guess_type(safe_name)
            blob.upload_from_string(file_bytes, content_type=mt or content_type or "application/octet-stream")
            return f"/{filepath}"
        except Exception as e:
            print("Storage Upload Error:", e)
            # 💡 영구 저장소(Firebase Storage) 업로드가 실패해 임시 저장소로 대체되면 즉시 알림
            # (서버 재배포 시 임시 저장소의 파일은 사라질 수 있어 확인이 필요함)
            send_telegram_message(f"⚠️ [저장소 경고]\n'{safe_name}' 파일을 영구 저장소에 올리지 못해 임시 저장소에 저장했습니다.\n서버가 재배포되면 이 파일은 사라질 수 있습니다. 확인이 필요합니다.\n오류: {e}")

    with open(filepath, "wb") as buffer:
        buffer.write(file_bytes)
    return f"/{filepath}"


def sanitize_doc_id(value: str, fallback: str = "unnamed") -> str:
    if not value or not value.strip():
        return fallback
    cleaned = value.strip().replace("/", "_").replace("\\", "_")
    if cleaned in (".", ".."):
        return fallback
    return cleaned[:200]


def same_school(a, b) -> bool:
    """학교 이름이 같은지 — 띄어쓰기는 무시한다.
    💡 '대치고'와 '대치 고'가 다른 학교로 취급되어 로그인이 막히던 일을 없앤다."""
    return re.sub(r"\s+", "", str(a or "")) == re.sub(r"\s+", "", str(b or ""))


def normalize_grade(value: str) -> str:
    """'고1', '1학년', '1' 처럼 표기가 달라도 같은 학년으로 인식하도록 숫자만 추출해서 비교용으로 씀."""
    if not value:
        return ""
    m = re.search(r"\d+", value)
    return m.group(0) if m else value.strip()


# 💡 올린 파일은 같은 이름이면 내용이 바뀌지 않는다(새로 올리면 이름도 새로 생긴다).
#    그래서 브라우저가 오래 갖고 있어도 안전하다. 이 머리글이 없어서 프로필 사진·학습자료가
#    화면을 열 때마다 통째로 다시 내려왔고, 그게 서버 전송량을 다 잡아먹었다.
UPLOAD_CACHE_HEADER = "public, max-age=604800, immutable"   # 7일
# 파일 주소를 구글 저장소로 바로 넘길 때 그 주소가 살아 있는 시간
UPLOAD_SIGNED_URL_MINUTES = 60


@app.get("/uploads/{folder}/{filename}")
def get_upload_file(folder: str, filename: str):
    safe_filename = get_safe_filename(filename)
    safe_folder = get_safe_filename(folder)
    filepath = f"uploads/{safe_folder}/{safe_filename}"

    mt, _ = mimetypes.guess_type(safe_filename)
    encoded_filename = urllib.parse.quote(safe_filename.encode("utf-8"))
    is_inline = mt in ["application/pdf", "image/jpeg", "image/png", "image/gif"]
    disposition = "inline" if is_inline else "attachment"
    content_disposition = f"{disposition}; filename*=UTF-8''{encoded_filename}"

    if bucket:
        try:
            blob = bucket.blob(filepath)
            if blob.exists():
                # ① 되도록 구글 저장소 주소로 넘겨준다 — 파일 자체가 우리 서버를
                #    지나가지 않으므로 서버 전송량을 거의 쓰지 않는다.
                try:
                    url = blob.generate_signed_url(
                        version="v4",
                        expiration=timedelta(minutes=UPLOAD_SIGNED_URL_MINUTES),
                        method="GET",
                        response_disposition=content_disposition,
                        response_type=mt or "application/octet-stream",
                    )
                    return RedirectResponse(
                        url, status_code=307,
                        # 넘겨주는 주소보다 짧게 — 주소가 만료된 뒤에도 쓰이지 않도록
                        headers={"Cache-Control": f"private, max-age={(UPLOAD_SIGNED_URL_MINUTES - 5) * 60}"},
                    )
                except Exception as e:
                    print("저장소 주소 넘기기 실패, 직접 보냄:", e)
                # ② 넘기지 못하면 예전처럼 직접 보내되, 브라우저가 갖고 있게 한다
                return Response(
                    content=blob.download_as_bytes(),
                    media_type=mt or "application/octet-stream",
                    headers={"Content-Disposition": content_disposition,
                             "Cache-Control": UPLOAD_CACHE_HEADER},
                )
        except Exception:
            pass

    if os.path.exists(filepath):
        return FileResponse(
            filepath,
            media_type=mt or "application/octet-stream",
            headers={"Content-Disposition": content_disposition,
                     "Cache-Control": UPLOAD_CACHE_HEADER},
        )
    raise HTTPException(status_code=404, detail="파일을 찾을 수 없습니다.")


def send_telegram_message(text: str):
    # 💡 Render에는 TELEGRAM_TOKEN이라는 이름으로 저장돼 있는데 코드는 TELEGRAM_BOT_TOKEN을
    # 찾고 있어서, 값이 설정돼 있어도 계속 못 찾아 알림이 전혀 안 가던 문제. 두 이름 다 확인.
    token = os.environ.get("TELEGRAM_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Telegram 알림 건너뜀: TELEGRAM_TOKEN 또는 TELEGRAM_CHAT_ID 환경변수가 설정되지 않았습니다.")
        return

    def _send():
        try:
            res = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": text},
                timeout=5,
            )
            if not res.ok:
                print(f"Telegram 알림 전송 실패: [{res.status_code}] {res.text}")
        except Exception as e:
            print(f"Telegram 알림 전송 오류: {e}")

    threading.Thread(target=_send).start()


# ─────────────────────────────────────────────────────────
# AI 모델 (캐싱 유지)
# ─────────────────────────────────────────────────────────
_cached_model = None
_cached_quality_model = None

# 💡 채팅처럼 빈도가 높고 속도가 중요한 기능은 빠른 모델(flash)을,
# 문제 출제/논술 첨삭/해설자료처럼 결과물의 품질이 곧 산출물인 기능은
# 더 똑똑한 모델(pro)을 우선 사용하도록 분리. (예전엔 flash가 pro보다
# 먼저 선택되게 되어 있어, 출제되는 문제의 질이 낮다는 피드백이 있었음)
# 💡 원래 gemini-3.6-flash가 최우선이었는데, FAST/QUALITY로 목록을 나누며 실수로
# 빠뜨렸었음 — list_models()에 이 이름이 없으면 available[0]로 대체되는데, 그게
# 하필 단종된 gemini-2.5-flash였어서 "AI 응답 실패" 오류로 이어졌음. 복구.
FAST_MODEL_PREFERENCE = ["gemini-3.6-flash", "gemini-1.5-flash", "gemini-1.5-pro", "gemini-pro"]
# 💡 gemini-2.5-pro가 이 계정에서 단종되어 "This model ... is no longer available to
# new users. ... use models/gemini-3.1-pro-preview" 오류가 발생했음 — 구글이 안내한
# 대체 모델을 최우선으로, 혹시 이후 이것도 바뀔 경우를 대비해 기존 후보들도 순서대로 남겨둠
QUALITY_MODEL_PREFERENCE = ["gemini-3.1-pro-preview", "gemini-2.5-pro", "gemini-1.5-pro-latest", "gemini-1.5-pro", "gemini-1.5-flash", "gemini-pro"]


def get_best_model(prefer_quality: bool = False):
    global _cached_model, _cached_quality_model
    if prefer_quality and _cached_quality_model:
        return _cached_quality_model
    if not prefer_quality and _cached_model:
        return _cached_model

    api_key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise Exception("API 키가 설정되지 않았습니다.")
    genai.configure(api_key=api_key.strip().replace('"', "").replace("'", ""))

    try:
        models = genai.list_models()
        available = [m.name.replace("models/", "") for m in models if "generateContent" in m.supported_generation_methods]
        preference = QUALITY_MODEL_PREFERENCE if prefer_quality else FAST_MODEL_PREFERENCE
        target_model = next(
            (m for m in preference if m in available),
            available[0] if available else None,
        )
        if not target_model:
            raise Exception("사용 가능한 구글 AI 모델이 없습니다.")

        model = genai.GenerativeModel(target_model)
        if prefer_quality:
            _cached_quality_model = model
        else:
            _cached_model = model
        return model
    except Exception as e:
        raise Exception(f"AI 모델 초기화 실패: {str(e)}")


# 💡 휴대폰으로 찍은 문제지 사진은 보통 3000~4000px가 넘는다. 구글 AI는 이미지를
#    타일 단위로 쪼개 토큰을 매기는데, 일정 해상도(약 2000px)를 넘어가면 글자를
#    읽는 정확도는 더 좋아지지 않으면서 토큰만 그만큼 더 나간다 — 문항 수가 많아
#    여러 번 나눠 보낼 때마다 똑같은 사진을 매번 다시 통째로 보내는 구조라 이 낭비가
#    그대로 여러 배가 된다. 읽는 데 필요한 해상도는 그대로 유지하면서 크기만 줄인다.
IMAGE_MAX_DIM_FOR_AI = 2000


def compress_image_for_ai(data: bytes, content_type: str = "") -> tuple:
    """AI에게 보내기 전, 너무 큰 사진만 축소한다(글자를 읽는 데는 지장이 없는 선).
    이미지가 아니거나(예: PDF 원본) 이미 작거나 처리에 실패하면 원본을 그대로 돌려준다."""
    if not (content_type or "").startswith("image/"):
        return data, content_type
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        w, h = img.size
        if max(w, h) <= IMAGE_MAX_DIM_FOR_AI:
            return data, content_type
        scale = IMAGE_MAX_DIM_FOR_AI / max(w, h)
        img = img.convert("RGB").resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=85)
        return out.getvalue(), "image/jpeg"
    except Exception:
        return data, content_type


def safe_generate(contents, stream=False, prefer_quality=False, timeout=None):
    model = get_best_model(prefer_quality=prefer_quality)
    if timeout:   # 💡 2026-12-03: AI가 답을 안 주면 끝없이 기다리던 것 — 이 시간(초)이 지나면 그만둔다
        return model.generate_content(contents, stream=stream, request_options={"timeout": timeout})
    return model.generate_content(contents, stream=stream)


def friendly_ai_error(err) -> str:
    """구글 AI가 돌려주는 영어 오류를 무슨 일인지 바로 알 수 있는 말로 바꾼다.
    💡 '429 Your prepayment credits are depleted...' 같은 문구가 그대로 화면에 떠서
       결제 문제인지 프로그램 문제인지 구분할 수 없던 적이 있다. 원문도 함께 남겨
       원인 추적은 그대로 되게 한다."""
    raw = str(err or "").strip()
    low = raw.lower()

    if "prepayment credits are depleted" in low or "billing" in low and "credit" in low:
        head = ("AI 사용 크레딧이 모두 떨어졌습니다. 프로그램 문제가 아니라 결제 문제입니다.\n"
                "Google AI Studio(https://ai.studio/projects)에서 크레딧을 충전하시거나 결제 수단을 연결해주세요.\n"
                "충전되면 출제·해설 영상·채점 등 AI 기능이 곧바로 다시 동작합니다.")
    elif ("billing account" in low or "payment" in low or "verification issue" in low
          or "project-unavailable" in low or "aistudio.google.com/billing" in low):
        # 💡 '403 Your billing account has a payment or verification issue' 는 키 문제가
        #    아닌데 아래 403 갈래로 빠져 'API 키가 없다'고 잘못 안내된 적이 있다.
        head = ("구글 결제 계정에 결제 또는 인증 문제가 있습니다. 프로그램이나 API 키 문제가 아닙니다.\n"
                "Google AI Studio 결제 화면(https://aistudio.google.com/billing)에서 카드·결제 정보를 확인해주세요.\n"
                "결제 문제가 풀리면 AI 기능이 곧바로 다시 동작합니다.")
    elif "quota" in low or "resource_exhausted" in low or "rate limit" in low or low.startswith("429"):
        head = ("지금 AI 요청이 한도를 넘었습니다(하루 사용량 또는 분당 횟수 초과).\n"
                "잠시 뒤 다시 시도하시거나, Google AI Studio에서 사용 한도를 올려주세요.")
    elif "api key" in low or "permission" in low or "unauthenticated" in low or low.startswith("401") or low.startswith("403"):
        head = ("AI 열쇠(API 키)가 없거나 권한이 없습니다. 서버 설정의 GOOGLE_API_KEY를 확인해주세요.")
    elif "no longer available" in low or "not found" in low and "model" in low:
        head = ("쓰던 AI 모델이 더 이상 제공되지 않습니다. 잠시 뒤 다시 시도해주세요.\n"
                "계속 같은 오류가 나면 모델 목록을 손봐야 합니다.")
    elif "safety" in low or "blocked" in low:
        head = ("AI가 안전 정책을 이유로 이 자료에 대한 답을 막았습니다.\n"
                "자료의 표현을 조금 바꾸거나 일부를 덜어내고 다시 시도해주세요.")
    elif "deadline" in low or "timeout" in low or "timed out" in low:
        head = ("AI 응답이 제한 시간을 넘겼습니다. 자료를 조금 줄여서 다시 시도해주세요.")
    else:
        return raw

    return f"{head}\n\n(원래 오류: {raw[:300]})"


# ─────────────────────────────────────────────────────────
# 간단한 요청 속도 제한 (AI 호출은 비용이 들기 때문에, 로그인 없이도 호출
# 가능한 /api/chat, /api/essay/grade를 무제한으로 외부에서 두들기지 못하게 막는 용도)
# ─────────────────────────────────────────────────────────
_rate_limit_hits: dict[str, list[float]] = defaultdict(list)
_rate_limit_lock = threading.Lock()


def check_rate_limit(request: Request, bucket: str, max_calls: int, window_seconds: int):
    client_ip = request.client.host if request.client else "unknown"
    key = f"{bucket}:{client_ip}"
    now = time.time()
    cutoff = now - window_seconds
    with _rate_limit_lock:
        hits = _rate_limit_hits[key]
        while hits and hits[0] < cutoff:
            hits.pop(0)
        if len(hits) >= max_calls:
            raise HTTPException(
                status_code=429,
                detail=f"요청이 너무 잦습니다. {window_seconds}초 후 다시 시도해주세요.",
            )
        hits.append(now)


# ─────────────────────────────────────────────────────────
# WebSocket
# ─────────────────────────────────────────────────────────
class ConnectionManager:
    def __init__(self):
        self.active_connections = {}

    async def connect(self, ws: WebSocket, room: str):
        await ws.accept()
        self.active_connections.setdefault(room, []).append(ws)

    def disconnect(self, ws: WebSocket, room: str):
        if room in self.active_connections and ws in self.active_connections[room]:
            self.active_connections[room].remove(ws)

    async def broadcast(self, message: str, room: str, sender: WebSocket):
        for c in self.active_connections.get(room, []):
            if c != sender:
                try:
                    await c.send_text(message)
                except Exception:
                    pass

manager = ConnectionManager()

@app.websocket("/ws/exam/{room}")
async def websocket_endpoint(websocket: WebSocket, room: str):
    await manager.connect(websocket, room)
    try:
        while True:
            data = await websocket.receive_text()
            await manager.broadcast(data, room, sender=websocket)
    except WebSocketDisconnect:
        manager.disconnect(websocket, room)


# ─────────────────────────────────────────────────────────
# 인증
# ─────────────────────────────────────────────────────────
class AuthRequest(BaseModel):
    school: str = ""
    grade: str = ""
    student_name: str
    admin_password: str = ""


# 💡 2026-12-21 원장님 요청: 고2 국어반을 올패스 A · B · C 로 정리한다(미사고 · 하남고 · 풍산고 → B,
#    미강고 토요일반 → A, 일요일반 → C, 지정 학생 두 명). 배포 뒤 서버가 켜질 때 딱 한 번만 돈다.
#    끝나면 settings/allpass_classes_20261221 에 결과(숫자만)를 남겨 다시 돌지 않는다.
ALLPASS_MARKER = "allpass_classes_20261221"
ALLPASS_NAMED = {"김주아": allpass_classes.B, "박예선": allpass_classes.C}
_allpass_result = {}


def run_allpass_classes_once():
    """올패스 반 정리. 이미 했으면 결과만 읽어 온다. 실패해도 서버는 그대로 켜진다."""
    global _allpass_result
    if db is None:
        return
    try:
        marker = db.collection("settings").document(ALLPASS_MARKER)
        snap = marker.get()
        if snap.exists:
            _allpass_result = dict((snap.to_dict() or {}).get("result") or {}, done=True)
            return
        result = allpass_classes.run(
            db, doc_id=sanitize_doc_id, move_students=_move_students_class,
            rename_targets=_rename_class_targets, assign_fields=class_assignment_fields,
            is_withdrawn=is_withdrawn, named=ALLPASS_NAMED)
        marker.set({"result": result, "done_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
        _allpass_result = dict(result, done=True)
        print("[올패스 반 정리] 완료:", result)          # 숫자만 — 학생 이름은 남기지 않는다
        m, st = result["merged"], result["students"]
        send_telegram_message(
            "✅ [올패스 반 정리]\n"
            f"올패스 A: 반 {m[allpass_classes.A]}개 합침 · 학생 {st[allpass_classes.A]}명\n"
            f"올패스 B: 반 {m[allpass_classes.B]}개 합침 · 학생 {st[allpass_classes.B]}명\n"
            f"올패스 C: 반 {m[allpass_classes.C]}개 합침 · 학생 {st[allpass_classes.C]}명\n"
            f"지정 학생: {result['named_moved']}명 옮김 · {result['named_missing']}명 못 찾음\n"
            f"요일을 알 수 없어 건너뛴 미강고 2학년 반: {result['unclear_classes']}개")
    except Exception as e:
        _allpass_result = {"done": False, "error": type(e).__name__}
        print("[올패스 반 정리] 실패:", repr(e))


# 💡 2026-12-28 원장님 요청: 반 이름 바꾸기(올패스 → 고3 올패스, 고1 하남고 · 미강고 → 고2, 중3 두 반 → 통합국어 1학년 A · B).
#    배포 뒤 서버가 켜질 때 딱 한 번만 돈다. 끝나면 settings/class_rename_20261228 에 결과(반 이름 · 숫자)를 남긴다.
_class_rename_result = {}


def run_class_rename_once():
    """반 이름 바꾸기. 이미 했으면 결과만 읽어 온다. 실패해도 서버는 그대로 켜진다."""
    global _class_rename_result
    if db is None:
        return
    try:
        import class_rename_once
        total = {"pairs": [], "renamed": 0, "missing": 0}
        for marker_id, pairs, aliases in class_rename_once.BATCHES:      # 묶음마다 한 번씩만
            marker = db.collection("settings").document(marker_id)
            snap = marker.get()
            if snap.exists:
                result = dict((snap.to_dict() or {}).get("result") or {})
            else:
                result = class_rename_once.run(db, doc_id=sanitize_doc_id, move_students=_move_students_class,
                                               rename_targets=_rename_class_targets, pairs=pairs, aliases=aliases)
                marker.set({"result": result, "done_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
                print("[반 이름 바꾸기] 완료:", result)   # 반 이름 · 숫자만 — 학생 이름은 남기지 않는다
                send_telegram_message(class_rename_once.message(result))
            total["pairs"] += list(result.get("pairs") or [])
            total["renamed"] += int(result.get("renamed") or 0)
            total["missing"] += int(result.get("missing") or 0)
        _class_rename_result = dict(total, done=True)
    except Exception as e:
        _class_rename_result = {"done": False, "error": type(e).__name__}
        print("[반 이름 바꾸기] 실패:", repr(e))


def _run_once_jobs():
    run_allpass_classes_once()          # 순서대로 — 반을 합친 뒤에 이름을 바꾼다
    run_class_rename_once()


@app.on_event("startup")
def _startup_once_jobs():
    threading.Thread(target=_run_once_jobs, daemon=True).start()


@app.get("/api/health")
def health_check():
    # 서버가 한국 시각으로 도는지 바로 확인할 수 있게 지금 시각도 함께 준다
    out = {"status": "ok", "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    if _allpass_result:
        out["allpass_classes"] = _allpass_result      # 반 · 학생 '수'만 — 이름은 없다
    if _class_rename_result:
        out["class_rename"] = _class_rename_result    # 반 이름 · 숫자만
    return out


@app.post("/api/auth")
async def authenticate(req: AuthRequest):
    if req.admin_password:
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        await asyncio.to_thread(ensure_owner_admin)
        # 이름 칸을 비워둔 채 비밀번호만 넣으면(예전 방식) 원장님 계정으로 시도한다.
        admin_name = req.student_name.strip()
        if admin_name in ("", "관리자"):
            admin_name = "원장님"
        adoc = await asyncio.to_thread(get_admin_doc, admin_name)
        # 💡 예전에는 이름 칸이 뭘 넣든 무시되고 비밀번호만 맞으면 원장님으로 로그인됐다.
        #    그 습관대로 아무 이름(예: 원장님 본명)을 넣는 분들이 있으니, 등록된 관리자
        #    이름이 아니더라도 비밀번호가 원장님 것과 같으면 원장님으로 로그인시킨다.
        if not adoc and admin_name != "원장님":
            owner_doc = await asyncio.to_thread(get_admin_doc, "원장님")
            if owner_doc and _hash_password(req.admin_password, owner_doc.get("salt", "")) == owner_doc.get("password_hash"):
                adoc, admin_name = owner_doc, "원장님"
        if adoc and _hash_password(req.admin_password, adoc.get("salt", "")) == adoc.get("password_hash"):
            token = issue_admin_token(admin_name)
            return {
                "success": True, "is_admin": True, "admin_token": token,
                "admin_name": admin_name, "is_owner": bool(adoc.get("is_owner")),
                "role": admin_roles.OWNER if admin_name == "원장님" else admin_roles.normalize_role(adoc),
            }
        return {"success": False, "detail": "관리자 이름 또는 비밀번호가 올바르지 않습니다."}

    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}

    student_name = req.student_name.strip()
    school = req.school.strip()
    grade = req.grade.strip()

    # 원장님 체험 — 명부에 없어도 들어간다. 대신 출석 점수도, 로그인 기록도 남기지
    # 않는다. 입구는 관리자 화면 버튼뿐이라, 학생이 이 이름을 알아도 의미가 없다.
    if is_preview(student_name):
        return {"success": True, "is_admin": False, "preview": True, "level_up": None}

    doc = await asyncio.to_thread(lambda: db.collection("students").document(student_name).get())
    if doc.exists and is_withdrawn(doc.to_dict()):
        return {"success": False, "withdrawn": True, "detail": WITHDRAWN_DETAIL}
    if doc.exists:
        data = doc.to_dict()
        # 💡 '대치고'와 '대치 고'처럼 띄어쓰기만 다른 것 때문에 로그인이 막히면
        #    학생도 원장님도 원인을 알 수 없다. 띄어쓰기는 무시하고 견준다.
        if same_school(data.get("school", ""), school) and normalize_grade(str(data.get("grade", ""))) == normalize_grade(grade):
            # 출석 점수는 한 곳에서만 계산한다 (자동 로그인 때도 같은 함수를 쓴다)
            att = await asyncio.to_thread(grant_daily_attendance, student_name, data)
            lvl_up = att["level_up"]
            # 💡 로그인 자체는 reports 컬렉션에 전혀 기록되지 않아, 관리자 화면의
            # "로그인 이력"이 항상 비어있던 버그 수정 — 매 로그인마다 기록을 남김
            await asyncio.to_thread(
                lambda: db.collection("reports").add(
                    {
                        "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "student_name": student_name,
                        "school": school,
                        "grade": grade,
                        "task_name": "로그인",
                        "type": "로그인",
                        "score": "",
                    }
                )
            )
            send_telegram_message(f"🔔 [접속 알림]\n{school} {grade}학년 {student_name} 학생이 스마트 학습실에 로그인했습니다.")
            return {"success": True, "is_admin": False, "level_up": lvl_up}
    # 💡 "이름이 없거나 정보가 틀립니다"로 뭉뚱그리면 무엇을 고쳐야 할지 알 수 없다.
    #    이름이 아예 없는 것과, 이름은 맞는데 학교·학년이 다른 것을 갈라서 알려준다.
    #    (명부에 적힌 값 자체는 알려주지 않는다 — 남의 정보를 떠볼 수 있게 되므로.)
    if doc.exists:
        return {"success": False,
                "detail": f"'{student_name}' 학생은 명부에 있는데 학교나 학년이 명부와 다릅니다. "
                          f"입력하신 것: {school} {grade}. 원장님께 명부에 적힌 학교·학년을 여쭤보세요."}
    return {"success": False,
            "detail": f"명부에서 '{student_name}' 학생을 찾지 못했습니다. 이름의 띄어쓰기나 오타를 확인해주시고, "
                      f"그래도 안 되면 원장님께 명부 등록을 부탁드리세요."}


# ─────────────────────────────────────────────────────────
# 관리자 계정 관리
#   - 목록/추가/삭제는 원장님(is_owner)만
#   - 비밀번호 변경은 로그인한 그 관리자 본인만, 현재 비밀번호를 확인한 뒤에
# ─────────────────────────────────────────────────────────
@app.get("/api/admin/admins", dependencies=[Depends(verify_admin)])
def list_admins():
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    rows = []
    for d in db.collection("admins").stream():
        a = d.to_dict() or {}
        rows.append({
            "name": a.get("name", d.id),
            "is_owner": bool(a.get("is_owner")),
            "role": admin_roles.normalize_role(a),
            "created_at": a.get("created_at", ""),
        })
    rows.sort(key=lambda x: (not x["is_owner"], x["name"]))
    return {"success": True, "admins": rows}


class AdminCreateReq(BaseModel):
    name: str
    password: str
    role: str = "admin"          # admin(관리자) · assistant(조교)


@app.post("/api/admin/admins")
def create_admin(req: AdminCreateReq, name: str = Depends(current_admin_name)):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    me = get_admin_doc(name)
    if not me or not me.get("is_owner"):
        return {"success": False, "detail": "원장님 계정만 관리자를 추가할 수 있습니다."}
    new_name = req.name.strip()
    if not new_name:
        return {"success": False, "detail": "이름을 입력해 주세요."}
    if len(req.password) < 4:
        return {"success": False, "detail": "비밀번호는 4자 이상이어야 합니다."}
    if get_admin_doc(new_name):
        return {"success": False, "detail": "이미 있는 관리자 이름입니다."}
    salt = _new_salt()
    db.collection("admins").document(new_name).set({
        "name": new_name,
        "password_hash": _hash_password(req.password, salt),
        "salt": salt,
        "is_owner": False,
        "role": admin_roles.ASSISTANT if req.role == admin_roles.ASSISTANT else admin_roles.ADMIN,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    ADMIN_ROLES.forget(new_name)
    return {"success": True}


class AdminDeleteReq(BaseModel):
    name: str


@app.post("/api/admin/admins/delete")
def delete_admin(req: AdminDeleteReq, name: str = Depends(current_admin_name)):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    me = get_admin_doc(name)
    if not me or not me.get("is_owner"):
        return {"success": False, "detail": "원장님 계정만 관리자를 삭제할 수 있습니다."}
    target = req.name.strip()
    if target == "원장님":
        return {"success": False, "detail": "원장님 계정은 삭제할 수 없습니다."}
    db.collection("admins").document(target).delete()
    ADMIN_ROLES.forget(target)
    # 지운 계정으로 로그인해 둔 기기도 바로 막는다
    for tok, who in list(_admin_tokens.items()):
        if who == target:
            _admin_tokens.pop(tok, None)
    try:
        for d in db.collection("admin_sessions").where("name", "==", target).stream():
            d.reference.delete()
    except Exception:
        pass
    return {"success": True}


class AdminPasswordReq(BaseModel):
    current_password: str
    new_password: str


@app.post("/api/admin/change_password")
def change_admin_password(req: AdminPasswordReq, name: str = Depends(current_admin_name)):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    me = get_admin_doc(name)
    if not me:
        return {"success": False, "detail": "계정 정보를 찾을 수 없습니다."}
    if _hash_password(req.current_password, me.get("salt", "")) != me.get("password_hash"):
        return {"success": False, "detail": "현재 비밀번호가 올바르지 않습니다."}
    if len(req.new_password) < 4:
        return {"success": False, "detail": "새 비밀번호는 4자 이상이어야 합니다."}
    salt = _new_salt()
    db.collection("admins").document(name).update({
        "password_hash": _hash_password(req.new_password, salt),
        "salt": salt,
    })
    return {"success": True}


@app.get("/api/student/profile/{student_name}")
def get_student_profile(student_name: str):
    if db is None:
        return {"success": False}
    # 원장님 체험은 명부에 없다. 비어 있는 프로필을 돌려줘서 학생 바탕화면이
    # 그대로 열리게 한다 — 기록이 없으니 화면도 새 학생처럼 보인다.
    if is_preview(student_name):
        profile = {"student_name": PREVIEW_NAME, "school": "체험", "grade": "-",
                   "xp": 0, "subjects": list(SUBJECTS), "preview": True}
        return {"success": True, "profile": profile, "reports": [],
                "level_info": compute_level_info(0)}
    doc = db.collection("students").document(student_name).get()
    if not doc.exists:
        return {"success": False}
    # 💡 '이름으로 거르기 + 날짜순 정렬'을 한꺼번에 시키면 Firestore 묶음 색인이
    #    필요하다. 색인이 없으면 기록이 있는 학생에서만 터져서(빈 학생은 멀쩡해서)
    #    원인을 찾기 어려웠다. 정렬은 여기서 직접 한다.
    try:
        reports = [r.to_dict() for r in db.collection("reports")
                   .where("student_name", "==", student_name)
                   .limit(1200).stream()]
        reports.sort(key=lambda r: str(r.get("submitted_at", "")), reverse=True)
        reports = reports[:100]
    except Exception as e:
        print("학생 기록 조회 실패:", student_name, repr(e))
        reports = []
    profile = doc.to_dict()
    if not profile.get("subjects"):
        profile["subjects"] = ["korean"]   # 과목 등록 전 예전 학생은 국어만 듣던 학생들이었다
    return {"success": True, "profile": profile, "reports": reports, "level_info": compute_level_info(profile.get("xp"))}


EXPLANATION_MAX_CHARS = 2000      # 문항 하나당 해설 길이 상한 (2026-12-24: 선지별 해설 + 오답 분석이 1200자를 넘는다)


def parse_explanation_map(raw) -> dict:
    """문항 번호 -> 해설 글 묶음을 안전하게 정리한다.
    문자열(JSON), 딕셔너리, 목록 어느 형태로 와도 {"1": "...", "2": "..."} 로 맞춘다."""
    if not raw:
        return {}
    data = raw
    if isinstance(raw, str):
        txt = raw.strip()
        if not txt:
            return {}
        try:
            data = json.loads(txt)
        except Exception:
            return {}
    out = {}
    if isinstance(data, dict):
        pairs = data.items()
    elif isinstance(data, list):
        # [{"no":1,"text":"..."}] 또는 ["1번 해설", ...] 두 형태를 모두 받는다
        pairs = []
        for i, item in enumerate(data):
            if isinstance(item, dict):
                pairs.append((item.get("no", i + 1), item.get("text", item.get("explanation", ""))))
            else:
                pairs.append((i + 1, item))
    else:
        return {}
    for k, v in pairs:
        num = _num(k)
        text = str(v or "").strip()
        if num is None or not text:
            continue
        n = int(num)
        if n >= 1:
            out[str(n)] = text[:EXPLANATION_MAX_CHARS]
    return out


def homework_expl_locked(hw: dict) -> bool:
    """과제 해설·해답지를 아직 학생에게 잠가 둘 때인지.

    💡 해설에는 보통 정답이 적혀 있다('따라서 ③이 적절하다'). 제출하자마자 해설을 보면
       답을 고쳐 다시 낼 수 있으므로, 기한이 있는 과제는 마감이 지난 뒤에 연다.
       기한이 없는 과제는 원장님 뜻에 따라 지금처럼 바로 보여준다."""
    dl = str((hw or {}).get("deadline") or "").strip()
    return bool(dl) and not deadline_passed(dl)


def homework_doc(title: str) -> dict:
    if db is None or not title:
        return {}
    d = db.collection("homeworks").document(sanitize_doc_id(title)).get()
    return (d.to_dict() or {}) if d.exists else {}


def explanations_for(kind: str, title: str, for_student: bool = False) -> dict:
    """그 과제·시험·퀴즈에 저장해둔 문항별 해설을 꺼낸다. 없으면 빈 묶음.
    for_student 면 마감 전인 과제의 해설은 비워서 준다 (homework_expl_locked)."""
    if db is None or not title:
        return {}
    try:
        if kind in ("과제 제출", "homework"):
            hw = homework_doc(title)
            if for_student and homework_expl_locked(hw):
                return {}
            return parse_explanation_map(hw.get("explanations"))
        if kind in ("모의고사", "exam"):
            d = db.collection("exams").document(sanitize_doc_id(title)).get()
            return parse_explanation_map((d.to_dict() or {}).get("explanations")) if d.exists else {}
        if kind in ("출제 문제", "bank"):
            for d in db.collection("questions").stream():
                row = d.to_dict() or {}
                if str(row.get("title", "")).strip() != str(title).strip():
                    continue
                parsed = parse_question_bank_content(row.get("content", ""))
                return {str(n): str(t).strip()[:EXPLANATION_MAX_CHARS]
                        for n, t in parsed["explanations"].items() if str(t).strip()}
            return {}
        if kind in ("타임어택 퀴즈", "quiz"):
            d = db.collection("quizzes").document(sanitize_doc_id(title)).get()
            if not d.exists:
                return {}
            out = {}
            for i, q in enumerate((d.to_dict() or {}).get("questions") or []):
                txt = str(q.get("explanation", "") or "").strip()
                if txt:
                    out[str(i + 1)] = txt[:EXPLANATION_MAX_CHARS]
            return out
    except Exception as e:
        print("해설 불러오기 실패:", kind, title, e)
    return {}


def qmeta_for(kind: str, title: str, for_student: bool = False) -> dict:
    """문항별 유형 · 요약 해설 · 해설 영상 {"1": {tag, summary, video}}.
    퀴즈는 문항 안에, 과제 · 시험은 문서의 qmeta 칸에 들어 있다.
    for_student 면 마감 전인 과제는 유형만 남긴다(요약 · 영상에 정답이 드러날 수 있어서)."""
    if db is None or not title:
        return {}
    try:
        if kind in ("타임어택 퀴즈", "quiz"):
            d = db.collection("quizzes").document(sanitize_doc_id(title)).get()
            if not d.exists:
                return {}
            out = {}
            for i, q in enumerate((d.to_dict() or {}).get("questions") or []):
                m = study_extras.quiz_question_meta(q or {})
                if m:
                    out[str(i + 1)] = m
            return out
        if kind in ("과제 제출", "homework"):
            hw = homework_doc(title)
            meta = study_extras.parse_meta_map(hw.get("qmeta"))
            if for_student and homework_expl_locked(hw):
                meta = {k: {"tag": v["tag"]} for k, v in meta.items() if v.get("tag")}
            return meta
        if kind in ("모의고사", "exam"):
            d = db.collection("exams").document(sanitize_doc_id(title)).get()
            return study_extras.parse_meta_map((d.to_dict() or {}).get("qmeta")) if d.exists else {}
    except Exception as e:
        print("문항 정보 불러오기 실패:", kind, title, e)
    return {}


def meta_fields(meta: dict, no: int) -> dict:
    """화면에 실어 보낼 문항 정보 세 칸(없으면 빈 글자)."""
    m = (meta or {}).get(str(no)) or {}
    return {"tag": m.get("tag", ""), "summary": m.get("summary", ""), "video": m.get("video", "")}


def grant_daily_attendance(student_name: str, data: dict) -> dict:
    """하루에 한 번 출석 점수를 준다. 이미 오늘 받았으면 아무것도 하지 않는다.

    💡 예전에는 로그인 처리 안에만 있었다. 그런데 앱을 다시 열면 저장해둔 세션으로
       자동 로그인되어 로그인 요청을 아예 보내지 않는다 — 그래서 매일 들어와도
       출석 점수가 오르지 않았다. 따로 부를 수 있게 떼어냈다."""
    today = datetime.now().strftime("%Y-%m-%d")
    if str(data.get("last_login", "")) == today:
        return {"granted": False, "level_up": None, "xp_gain": 0}
    lvl_up = level_up_info(data.get("xp", 0), XP_REWARD_LOGIN)
    db.collection("students").document(student_name).set(
        {"last_login": today, "xp": firestore.Increment(XP_REWARD_LOGIN)}, merge=True)
    return {"granted": True, "level_up": lvl_up, "xp_gain": XP_REWARD_LOGIN}


class CheckinReq(BaseModel):
    student_name: str
    school: str = ""
    grade: str = ""


@app.post("/api/student/checkin")
async def student_checkin(req: CheckinReq):
    """저장된 세션으로 들어왔을 때도 출석 점수를 받을 수 있게 한다."""
    if db is None:
        return {"success": False, "granted": False}
    name = (req.student_name or "").strip()
    if not name:
        return {"success": False, "granted": False}

    doc = await asyncio.to_thread(lambda: db.collection("students").document(name).get())
    if not doc.exists:
        return {"success": False, "granted": False, "detail": "명단에 없는 학생입니다."}
    data = doc.to_dict() or {}
    # 저장된 세션으로 들어와도 퇴원한 학생은 들여보내지 않는다(화면이 로그아웃시킨다)
    if is_withdrawn(data):
        return {"success": False, "granted": False, "withdrawn": True, "detail": WITHDRAWN_DETAIL}

    # 이름을 바꿔 남의 점수를 올리지 못하도록 학교·학년이 맞는지 확인한다
    if req.school and str(data.get("school", "")).strip() != req.school.strip():
        return {"success": False, "granted": False, "detail": "학생 정보가 맞지 않습니다."}
    if req.grade and normalize_grade(str(data.get("grade", ""))) != normalize_grade(req.grade):
        return {"success": False, "granted": False, "detail": "학생 정보가 맞지 않습니다."}

    res = await asyncio.to_thread(grant_daily_attendance, name, data)
    if res["granted"]:
        # 출석 기록도 하루에 한 번만 남긴다 (예전에는 열 때마다 쌓여 기록이 넘쳤다)
        await asyncio.to_thread(lambda: db.collection("reports").add({
            "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "student_name": name,
            "school": data.get("school", ""),
            "grade": data.get("grade", ""),
            "task_name": "출석",
            "type": "로그인",
            "score": "",
        }))
    return {"success": True, **res}


# 점수가 매겨지는 기록만 — '로그인'·'룰렛' 같은 기록은 복습 대상이 아니다
SCORED_TYPES = {"과제 제출", "모의고사", "타임어택 퀴즈", "영어 단어 시험", "출제 문제"}


def task_source_questions(kind: str, title: str) -> list:
    """그 과제·시험·퀴즈의 문항 목록을 [{text,answer,answer_text,options}] 로 꺼낸다.
    못 찾으면 빈 목록. (모의고사·과제는 실제 문제 글이 PDF/OMR로만 있어 text가 비어 있다.)"""
    out = []
    if db is None:
        return out
    try:
        if kind == "타임어택 퀴즈":
            d = db.collection("quizzes").document(sanitize_doc_id(title)).get()
            for q in ((d.to_dict() or {}).get("questions") or []) if d.exists else []:
                opts = q.get("options") or []
                ans = q.get("answer", "")
                # 💡 "1/3"(둘 중 아무거나)이면 "가 또는 다", "1+3"(둘 다)이면 "가와 다".
                groups = []
                for slot in answer_slots(ans):
                    texts = []
                    for n in answer_picks(slot):
                        ni = _num(n)
                        if ni and 1 <= int(ni) <= len(opts) and opts[int(ni) - 1]:
                            texts.append(opts[int(ni) - 1])
                    if texts:
                        groups.append("와 ".join(texts))
                label = " 또는 ".join(groups) if groups else str(ans)
                out.append({"text": q.get("q_text", ""), "answer": str(ans), "answer_text": label,
                            "options": opts, "bogi": q.get("bogi", ""), "image": q.get("image", ""),
                            "qtype": str(q.get("qtype", "choice") or "choice"),
                            "rubric": q.get("rubric", "")})
        elif kind == "모의고사":
            d = db.collection("exams").document(sanitize_doc_id(title)).get()
            if d.exists:
                data = json.loads((d.to_dict() or {}).get("exam_data") or "{}")
                for q in (data.get("questions") or []):
                    ans = q.get("ans", "")
                    out.append({"text": "", "answer": str(ans), "answer_text": "",
                                "options": [], "bogi": "", "image": "", "qtype": slot_kind(ans)})
        elif kind == "과제 제출":
            d = db.collection("homeworks").document(sanitize_doc_id(title)).get()
            for a in ((d.to_dict() or {}).get("answers") or []) if d.exists else []:
                out.append({"text": "", "answer": str(a), "answer_text": "", "options": [], "bogi": "", "image": "",
                            "qtype": slot_kind(a)})
        elif kind == "영어 단어 시험":
            # 단어시험은 제출할 때 document(title) 그대로 읽는다 — 같은 열쇠를 쓴다
            d = db.collection("vocab_tests").document(title).get()
            qs = ((d.to_dict() or {}).get("questions") or []) if d.exists else []
            for q in sorted(qs, key=lambda q: _num(q.get("no")) or 0):
                ans = str(q.get("answer", ""))
                out.append({"text": str(q.get("prompt", "")), "answer": ans, "answer_text": ans,
                            "options": [], "bogi": "", "image": "", "qtype": "short"})
        elif kind == "출제 문제":
            # 출제본은 제목으로만 이어져 있다(채점 때 본문을 화면에서 받는다). 같은 제목의 첫 출제본.
            for d in db.collection("questions").stream():
                row = d.to_dict() or {}
                if str(row.get("title", "")).strip() != str(title).strip():
                    continue
                parsed = parse_question_bank_content(row.get("content", ""))
                last = max(list(parsed["answers"].keys()) + list(parsed["problems"].keys()) or [0])
                for no in range(1, last + 1):
                    raw = str(parsed["answers"].get(no, "")).strip()
                    num = _extract_option_number(raw)
                    out.append({"text": parsed["problems"].get(no, ""), "answer": str(num) if num else raw,
                                "answer_text": raw, "options": [], "bogi": "", "image": "", "qtype": "choice"})
                break
    except Exception as e:
        print("문항 되짚기 실패:", kind, title, e)
    return out


VIEW_RESULT_KINDS = {"과제 제출", "모의고사", "타임어택 퀴즈", "영어 단어 시험", "출제 문제"}


@app.get("/api/admin/student_reports/{student_name}", dependencies=[Depends(verify_admin)])
def admin_student_reports(student_name: str):
    """관리자 학생 명단 → 한 학생의 기록.

    💡 예전에는 '전체 학생의 최근 300건' 을 받아 화면에서 이름으로 걸렀다.
       학생이 많아지면 한 학생의 기록이 300건 밖으로 밀려나 안 보였다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = urllib.parse.unquote(student_name or "").strip()
    try:
        rows = [r.to_dict() for r in db.collection("reports").where("student_name", "==", name).limit(1500).stream()]
    except Exception as e:
        print("학생 기록 조회 실패:", name, repr(e))
        return {"success": False, "detail": "기록을 불러오지 못했습니다."}
    rows.sort(key=lambda r: str(r.get("submitted_at", "")), reverse=True)
    return {"success": True, "reports": rows[:600]}


def is_admin_request(x_admin_token: Optional[str]) -> bool:
    """관리자 토큰이 실려 온 요청인지 (학생 화면과 같은 주소를 원장님도 쓸 때 가른다)."""
    return bool(x_admin_token) and _resolve_admin_token(x_admin_token) is not None


def hide_answers_for_student(kind: str, x_admin_token: Optional[str] = None) -> bool:
    """💡 과제는 학생에게 정답을 보여주지 않고 해설만 보여준다. 답을 고쳐 다시 낼
    수 있으므로, 정답이 보이면 베껴서 고치는 꼴이 된다. 원장님은 그대로 본다."""
    return kind == "과제 제출" and not is_admin_request(x_admin_token)


@app.get("/api/student/view_result")
def view_result(student_name: str, title: str, kind: str,
                x_admin_token: Optional[str] = Header(None)):
    """제출한 뒤 나갔다 와도, 채점 직후 봤던 문항별 결과를 그대로 다시 본다.

    💡 나중에 원장님이 정답표를 고쳐도 이 학생이 실제로 맞고 틀렸던 결과는
       바뀌면 안 되므로, 저장해둔 wrongs/unsure(채점 당시 판정)를 그대로 쓰고
       정답·문항 내용만 지금 등록된 것에서 가져온다."""
    name = urllib.parse.unquote(student_name or "").strip()
    task = urllib.parse.unquote(title or "").strip()
    k = urllib.parse.unquote(kind or "").strip()
    if not name or not task:
        return {"success": False, "detail": "학생 또는 항목 정보가 없습니다."}
    if k not in VIEW_RESULT_KINDS:
        return {"success": False, "detail": "이 종류는 결과를 다시 볼 수 없습니다."}

    rid, rep = find_report(name, task, k)
    if not rid:
        return {"success": False, "detail": "이 항목을 제출한 기록이 없습니다."}

    qs = task_source_questions(k, task)
    hide = hide_answers_for_student(k, x_admin_token)
    if hide:
        qs = [{**q, "answer": "", "answer_text": ""} for q in qs]
    # 💡 2026-12-29 원장님: 워크북을 미리 내고 '해설 지금 보기'를 누른 학생은 마감 전이어도 해설이 열려 있다
    import expl_early
    hw_for_lock = homework_doc(task) if (hide and k == "과제 제출") else {}
    dl_locked = bool(hw_for_lock) and homework_expl_locked(hw_for_lock)
    expl_locked = expl_early.locked_for(hw_for_lock, rep, dl_locked)
    wb_anytime = k == "과제 제출" and homework_anytime(hw_for_lock or {"title": task})
    expl = explanations_for(k, task, for_student=hide and expl_locked)
    meta = qmeta_for(k, task, for_student=hide and expl_locked)
    reasons = rep.get("reasons") or {}
    marks = understood_map(rep)
    wrongs = {int(w) for w in (rep.get("wrongs") or []) if _num(w) is not None}
    unsure = {int(u) for u in (rep.get("unsure") or []) if _num(u) is not None}
    mine = rep.get("mine") or []
    ai_feedback = rep.get("ai_feedback") or {}
    total_q = max(len(qs), len(mine), max(wrongs) if wrongs else 0)

    items = []
    for no in range(1, total_q + 1):
        q = qs[no - 1] if 0 < no <= len(qs) else {}
        items.append({
            "no": no,
            "qtype": q.get("qtype", "choice"), "rubric": q.get("rubric", ""),
            "ai_feedback": ai_feedback.get(str(no), ""),
            "text": q.get("text", ""), "bogi": q.get("bogi", ""), "image": q.get("image", ""),
            "options": q.get("options", []),
            "mine": str(mine[no - 1]) if no - 1 < len(mine) and mine[no - 1] not in (None, "") else "",
            "answer": q.get("answer", ""), "answer_text": q.get("answer_text", ""),
            "explanation": expl.get(str(no), ""),
            **meta_fields(meta, no),
            "reason": str(reasons.get(str(no), "") or ""),
            "is_wrong": no in wrongs, "is_unsure": no in unsure,
            "understood": marks.get(str(no)),
        })

    return {
        "success": True, "title": task, "kind": k,
        "submitted_at": rep.get("submitted_at", ""),
        "score": rep.get("score", ""), "total_score": rep.get("total_score", ""),
        "correct_count": rep.get("correct_count", ""), "question_count": len(items),
        "retry": rep.get("retry") or {},
        "answers_hidden": hide,
        "first_score": rep.get("first_score", ""),
        "updated_at": rep.get("updated_at", ""),
        "edit_count": rep.get("edit_count", 0),
        # 워크북은 날짜와 상관없이 내는 과제 — 예전에 남은 '기한 후 제출' 표시도 보여 주지 않는다
        "late": bool(rep.get("late")) and not wb_anytime, "late_edit": bool(rep.get("late_edit")) and not wb_anytime,
        "deadline": rep.get("deadline", ""),
        # 마감 전이라 해설을 잠가 둔 과제 — 화면에 '마감 후 공개'라고 알려준다
        "expl_locked": expl_locked, "expl_open_at": hw_for_lock.get("deadline", "") if expl_locked else "",
        # 미리 낸 워크북 — '해설 지금 보기' 단추를 보여 줄지 · 이미 열어서 답을 더 못 고치는지
        "expl_can_open": expl_early.can_open(hw_for_lock, rep, dl_locked),
        "expl_opened": expl_early.edit_blocked(hw_for_lock, rep, dl_locked),
        "items": items,
    }


# 💡 이 주소가 실수로 task_source_questions 에 붙어 있었다. 그래서
#    ① 학생 화면의 '틀린 문제 모아보기'가 늘 422 오류로 비어 있었고
#    ② 그 함수는 정답까지 돌려주는 내부 함수라, 주소만 알면 정답표를
#       통째로 볼 수 있었다. 제자리로 돌려놓는다.
@app.get("/api/student/wrong_questions/{student_name}")
def get_wrong_questions(student_name: str, limit: int = 30):
    """학생이 그동안 틀린 문항을 한자리에 모아 준다.
    💡 '몇 점'만 남으면 무엇을 틀렸는지 알 수 없어 복습이 안 된다. 그래서 채점 때 남겨둔
    틀린 문항 번호를 가지고, 원래 문제(퀴즈·모의고사·과제)를 되짚어 문제 내용과 정답까지 붙여준다."""
    if db is None:
        return {"success": False, "tasks": []}
    name = urllib.parse.unquote(student_name).strip()
    if not name:
        return {"success": False, "tasks": []}

    # 💡 로그인할 때마다 reports 에 '로그인' 기록이 한 줄씩 쌓인다. 최근 몇 건만
    #    보면 자주 접속한 학생은 그게 전부 로그인 기록이라 틀린 문제가 하나도
    #    안 나온다. 그래서 채점 기록(SCORED_TYPES)만 골라 본다.
    #    정렬도 파이썬에서 한다 — 묶음 색인(student_name+submitted_at)에 기대지 않기 위해.
    try:
        raw_rows = [r.to_dict() for r in db.collection("reports")
                    .where("student_name", "==", name)
                    .limit(1200).stream()]
    except Exception as e:
        print("틀린 문제 조회 실패:", name, repr(e))
        return {"success": False, "tasks": [], "total_wrong": 0, "task_count": 0,
                "detail": f"기록을 불러오지 못했습니다: {type(e).__name__}"}

    rows = [r for r in raw_rows if str(r.get("type", "")) in SCORED_TYPES]
    rows.sort(key=lambda r: str(r.get("submitted_at", "")), reverse=True)
    rows = rows[:300]

    tasks, total_wrong = [], 0
    for r in rows:
        wrongs = [int(w) for w in (r.get("wrongs") or []) if _num(w) is not None]
        unsure = {int(u) for u in (r.get("unsure") or []) if _num(u) is not None}
        kind = r.get("type", "")
        title = r.get("task_name", "")
        # 💡 번호만 알려주면 왜 틀렸는지 알 수 없다. 저장해둔 문항별 해설을 같이 붙여
        #    학생이 눌러서 바로 확인할 수 있게 한다.
        # 해설을 미리 연 워크북(expl_early.py)은 마감 전이어도 여기서 해설이 보인다
        early = bool(r.get("expl_opened_at")) and kind == "과제 제출" and bool(homework_doc(title).get("workbook"))
        expl = explanations_for(kind, title, for_student=not early)
        meta = qmeta_for(kind, title, for_student=not early)
        reasons = r.get("reasons") or {}
        marks = understood_map(r)
        # 💡 전부 맞힌 시험도 해설이 있으면 남겨 둔다 — 찍어서 맞힌 걸 되짚어 보려면
        #    다 맞은 시험이야말로 확인이 필요하다. 볼 것이 아무것도 없을 때만 건너뛴다.
        if not wrongs and not expl:
            continue
        qs = task_source_questions(kind, title)
        if kind == "과제 제출":   # 과제는 정답 없이 해설만
            qs = [{**q, "answer": "", "answer_text": ""} for q in qs]
        def make_item(no):
            q = qs[no - 1] if 0 < no <= len(qs) else {}
            return {"no": no, "text": q.get("text", ""),
                    "answer": q.get("answer", ""), "answer_text": q.get("answer_text", ""),
                    "options": q.get("options", []),
                    "explanation": expl.get(str(no), ""),
                    **meta_fields(meta, no),
                    "reason": str(reasons.get(str(no), "") or ""),
                    "is_wrong": no in wrongs,
                    "is_unsure": no in unsure,
                    "understood": marks.get(str(no))}

        items = [make_item(no) for no in sorted(wrongs)]
        # 💡 맞힌 문제도 해설을 보고 싶다는 요청이 있었다. 찍어서 맞힌 것도 있으니
        #    전체 문항을 함께 내려주고, 화면에서 '틀린 것만/전체'로 골라 보게 한다.
        total_q = max(len(qs), max(wrongs) if wrongs else 0,
                      len(expl) and max(int(k) for k in expl))
        all_items = [make_item(no) for no in range(1, total_q + 1)]
        total_wrong += len(items)
        tasks.append({
            "title": title, "type": kind,
            "has_explanation": any(i["explanation"] for i in items),
            "unsure_count": len(unsure),
            # 다시 풀어 고친 문항은 표시해 준다 (원래 점수는 그대로 둔다)
            "retry": r.get("retry") or {},
            # 💡 '다시 풀 수 있는 종류'(RETRY_KINDS)와 '재응시를 부탁할 수 있는
            #    종류'(RETRY_TARGETS)는 다른 표다. 여기는 전자를 봐야 한다.
            #    한때 후자를 보게 되어 모의고사·출제문제의 '다시 풀기'가 사라졌었다.
            "can_retry": kind in RETRY_KINDS,
            "submitted_at": r.get("submitted_at", ""),
            "score": r.get("score", ""),
            "subject": r.get("subject", ""),
            "wrong_count": len(items), "items": items,
            "all_items": all_items, "question_count": len(all_items),
        })
        if len(tasks) >= max(1, min(100, limit)):
            break

    return {"success": True, "student": name, "tasks": tasks,
            "total_wrong": total_wrong, "task_count": len(tasks)}


@app.get("/api/student/wrong_questions_debug/{student_name}")
def wrong_questions_debug(student_name: str):
    """왜 틀린 문제가 안 나오는지 스스로 짚어 준다 (숫자만, 내용은 없음)."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = urllib.parse.unquote(student_name).strip()
    try:
        raw = [r.to_dict() for r in db.collection("reports")
               .where("student_name", "==", name).limit(1200).stream()]
    except Exception as e:
        return {"success": False, "detail": f"{type(e).__name__}: {e}"}
    kinds = {}
    for r in raw:
        kinds[str(r.get("type", ""))] = kinds.get(str(r.get("type", "")), 0) + 1
    scored = [r for r in raw if str(r.get("type", "")) in SCORED_TYPES]
    return {
        "success": True, "student": name,
        "기록_전체": len(raw),
        "종류별": kinds,
        "채점_기록": len(scored),
        "틀린게_있는_기록": sum(1 for r in scored if (r.get("wrongs") or [])),
    }


class AvatarSaveRequest(BaseModel):
    student_name: str
    gender: str = ""          # 예전 방식 (boy/girl) — 넘어오면 face로 옮긴다
    item: str = ""            # 예전 방식 (배지 하나)
    avatar: dict = None       # 새 방식 {face,color,hat,pet,badge,effect,use_photo}


@app.post("/api/student/avatar")
async def save_avatar(req: AvatarSaveRequest):
    if db is None:
        return {"success": False}

    s_ref = db.collection("students").document(sanitize_doc_id(req.student_name))
    doc = await asyncio.to_thread(s_ref.get)
    if not doc.exists:
        return {"success": False, "detail": "학생 정보를 찾을 수 없습니다."}

    data = doc.to_dict() or {}
    info = compute_level_info(data.get("xp"))

    raw = dict(req.avatar or {})
    # 예전 화면에서 온 요청도 받아준다
    if not raw:
        if req.gender in ("boy", "girl"):
            raw["face"] = req.gender
        if req.item:
            raw["badge"] = req.item
        prev = data.get("avatar_look") or {}
        for k, v in prev.items():
            raw.setdefault(k, v)

    look = sanitize_avatar(raw, info["level"])
    await asyncio.to_thread(lambda: s_ref.set({
        "avatar_look": look,
        # 예전 화면이 읽던 항목도 함께 맞춰 둔다
        "avatar_gender": look["face"] if look["face"] in ("boy", "girl") else data.get("avatar_gender", "boy"),
        "avatar_item": look["badge"],
    }, merge=True))
    return {"success": True, "avatar": look, "level_info": info}


# ── 관리자 아바타 ──────────────────────────────────────
#   원장님은 학생 명단에 없어 xp가 쌓이지 않는다. 늘 최고 레벨로 두어
#   모든 꾸미기를 직접 보고 학생에게 보여줄 수 있게 한다.
MAX_LEVEL_XP = LEVELS[-1]["threshold"]


@app.get("/api/admin/avatar", dependencies=[Depends(verify_admin)])
def get_admin_avatar():
    info = compute_level_info(MAX_LEVEL_XP)
    look = dict(AVATAR_DEFAULTS)
    look["use_photo"] = False
    image = ""
    if db is not None:
        doc = db.collection("settings").document("admin_avatar").get()
        if doc.exists:
            data = doc.to_dict() or {}
            look.update(data.get("look") or {})
            image = data.get("profile_image", "")
    return {"success": True, "avatar": sanitize_avatar(look, info["level"]),
            "level_info": info, "profile_image": image}


class AdminAvatarReq(BaseModel):
    avatar: dict = None


@app.post("/api/admin/avatar", dependencies=[Depends(verify_admin)])
def save_admin_avatar(req: AdminAvatarReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    info = compute_level_info(MAX_LEVEL_XP)
    look = sanitize_avatar(req.avatar or {}, info["level"])
    db.collection("settings").document("admin_avatar").set({"look": look}, merge=True)
    return {"success": True, "avatar": look, "level_info": info}


@app.post("/api/admin/avatar/photo", dependencies=[Depends(verify_admin)])
async def upload_admin_photo(file: UploadFile = File(...)):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    if not file or not file.filename:
        return {"success": False, "detail": "파일이 없습니다."}
    raw = await file.read()
    if not raw:
        return {"success": False, "detail": "빈 파일입니다."}
    if not (file.content_type or "").lower().startswith("image/"):
        return {"success": False, "detail": "그림 파일만 올릴 수 있습니다."}
    try:
        url = save_bytes(raw, file.filename, "profiles", file.content_type)
    except HTTPException as e:
        return {"success": False, "detail": str(e.detail)}
    db.collection("settings").document("admin_avatar").set({"profile_image": url}, merge=True)
    return {"success": True, "url": url}


@app.post("/api/student/profile_update")
async def update_profile(
    student_name: str = Form(...),
    motto: str = Form(""),
    avatar: str = Form(""),
    file: Optional[UploadFile] = File(None),
):
    if db is None:
        return {"success": False}
    s_ref = db.collection("students").document(student_name)
    doc = await asyncio.to_thread(s_ref.get)
    if not doc.exists:
        return {"success": False}

    update_data = {"motto": motto, "avatar": avatar}
    if not doc.to_dict().get("profile_setup_done"):
        update_data["xp"] = firestore.Increment(XP_REWARD_PROFILE)
        update_data["profile_setup_done"] = True

    if file and file.filename:
        file_bytes = await file.read()
        update_data["profile_image"] = save_bytes(file_bytes, file.filename, "profiles", file.content_type)
        update_data["avatar"] = ""

    await asyncio.to_thread(lambda: s_ref.set(update_data, merge=True))
    return {"success": True}


@app.get("/api/classes")
def get_classes():
    """로그인 화면 자동완성용 — 등록된 학교/학년 조합만 공개 (이름 등 개인정보 제외)."""
    if db is None:
        return {"success": False, "classes": []}
    seen = set()
    classes = []
    for d in db.collection("students").stream():
        data = d.to_dict()
        if is_withdrawn(data):
            continue
        school, grade = str(data.get("school", "")).strip(), str(data.get("grade", "")).strip()
        if not school and not grade:
            continue
        key = (school, grade)
        if key in seen:
            continue
        seen.add(key)
        classes.append({"school": school, "grade": grade})
    return {"success": True, "classes": classes}


class StudentRegisterRequest(BaseModel):
    school: str
    grade: str
    name: str
    code: str


@app.post("/api/student/register")
async def register_student(req: StudentRegisterRequest, request: Request):
    """학생 자가 회원가입 — 가입 코드(STUDENT_SIGNUP_CODE)를 아는 사람만 스스로 명단에 등록할 수 있음."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}

    code = student_signup_code()
    if not code:
        return {"success": False, "detail": SIGNUP_CLOSED_DETAIL}

    # 틀린 횟수가 넘으면 맞는 코드도 잠시 받지 않는다 — 그래야 마구 넣어 보는 것이 소용없다
    ip = request.client.host if request.client else "unknown"
    now = time.time()
    fails = [t for t in _signup_fails.get(ip, []) if t > now - SIGNUP_FAIL_WINDOW]
    if len(fails) >= SIGNUP_FAIL_LIMIT:
        _signup_fails[ip] = fails
        return {"success": False, "detail": "가입 코드를 여러 번 틀렸습니다. 10분쯤 뒤에 다시 해 주세요."}
    if not secrets.compare_digest(req.code.strip().encode("utf-8"), code.encode("utf-8")):
        fails.append(now)
        _signup_fails[ip] = fails
        return {"success": False, "detail": "가입 코드가 올바르지 않습니다. 원장님께 문의해주세요."}

    school = req.school.strip()
    grade = req.grade.strip()
    name = req.name.strip()
    if not school or not grade or not name:
        return {"success": False, "detail": "학교, 학년, 이름을 모두 입력해주세요."}

    doc_id = sanitize_doc_id(name)
    s_ref = db.collection("students").document(doc_id)
    doc = await asyncio.to_thread(s_ref.get)
    if doc.exists:
        data = doc.to_dict()
        if is_withdrawn(data):
            return {"success": False, "detail": WITHDRAWN_DETAIL}
        existing_school = str(data.get("school", "")).strip()
        existing_grade = normalize_grade(str(data.get("grade", "")))
        if existing_school == school and existing_grade == normalize_grade(grade):
            # 이미 동일 인물(같은 학교/학년)로 등록되어 있음 — 데이터를 덮어쓰지 않고 그대로 로그인 가능
            return {"success": True, "already_existed": True}
        return {"success": False, "detail": "이미 등록된 이름입니다. 동명이인이거나 정보가 다르다면 원장님께 문의해주세요."}

    await asyncio.to_thread(lambda: s_ref.set({"school": school, "grade": grade}, merge=True))
    send_telegram_message(f"🆕 [학생 자가 회원가입]\n{school} {grade} {name} 학생이 스스로 회원가입했습니다.")
    return {"success": True, "already_existed": False}


# ─────────────────────────────────────────────────────────
# 관리자 - 학생 관리
# ─────────────────────────────────────────────────────────
@app.get("/api/admin/students")
def get_students(_: bool = Depends(verify_admin)):
    if db is None:
        return {"success": False, "students": []}
    return {"success": True, "students": [{"id": d.id, "student_name": d.id, **d.to_dict()} for d in db.collection("students").stream()]}

class SingleStudentRequest(BaseModel):
    school: str
    grade: str
    name: str
    class_name: str = ""
    class_names: dict = None
    subjects: list = None

@app.post("/api/admin/student")
def add_single_student(req: SingleStudentRequest, _: bool = Depends(verify_admin)):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    # 💡 이미 있는 학생을 다른 과목 반으로 다시 추가해도 있던 과목 · 반을 지우지 않는다(student_classes.py)
    from student_classes import merge_added_student
    ref = db.collection("students").document(sanitize_doc_id(req.name))
    doc = ref.get()
    payload = merge_added_student(doc.to_dict() if doc.exists else {}, req.school, req.grade,
                                  req.class_name, req.class_names, req.subjects)
    ref.set(payload, merge=True)
    return {"success": True}

class BulkDeleteReq(BaseModel):
    ids: list = None

@app.post("/api/admin/student/delete_bulk")
def delete_students_bulk(req: BulkDeleteReq, _: bool = Depends(verify_admin)):
    if db and req.ids:
        for t in req.ids: db.collection("students").document(t).delete()
    return {"success": True}

class WithdrawReq(BaseModel):
    ids: list = []
    withdrawn: bool = True


@app.post("/api/admin/student/withdraw", dependencies=[Depends(verify_admin)])
def withdraw_students(req: WithdrawReq):
    """퇴원 처리 / 다시 다니기.

    💡 지우면 성적 · 과제 · 상담 기록과 이어진 이름이 명단에서 사라진다. 퇴원은 지우지 않고
       표시만 해서 기록은 그대로 두고, 로그인 · 과제 · 알림 대상에서만 뺀다. 다시 다니면 되돌린다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    ids = [str(x).strip() for x in (req.ids or []) if str(x).strip()][:500]
    if not ids:
        return {"success": False, "detail": "학생을 골라주세요."}
    done = 0
    for sid in ids:
        ref = db.collection("students").document(sanitize_doc_id(sid))
        if not ref.get().exists:
            continue
        if req.withdrawn:
            ref.set({"withdrawn": True, "withdrawn_at": now_kst().strftime("%Y-%m-%d")}, merge=True)
            # 공지 알림(전체 보내기)도 가지 않게 그 학생 기기 알림 등록을 지운다. 돌아오면 다시 켜면 된다.
            for p in db.collection("push_subs").where("student_name", "==", sid).stream():
                p.reference.delete()
            for hook in WITHDRAW_HOOKS:   # 시험지 사진 등 퇴원하면 바로 지울 것
                try:
                    hook(sid)
                except Exception as e:
                    print("퇴원 처리 후속 실패:", e)
        else:
            ref.update({"withdrawn": firestore.DELETE_FIELD, "withdrawn_at": firestore.DELETE_FIELD})
        done += 1
    return {"success": True, "count": done}


class StudentUpdateReq(BaseModel):
    old_id: str
    new_name: str
    school: str
    grade: str
    class_name: str = None
    class_names: dict = None
    subjects: list = None

@app.post("/api/admin/student/update")
def update_student(req: StudentUpdateReq, _: bool = Depends(verify_admin)):
    if db is None: return {"success": False}
    doc_ref = db.collection("students").document(req.old_id)
    doc = doc_ref.get()
    if doc.exists:
        data = doc.to_dict()
        data['school'] = req.school; data['grade'] = req.grade
        if req.class_name is not None:
            data['class_name'] = req.class_name.strip()
        if req.class_names is not None:
            # 💡 화면에서 국어반/수학반/영어반을 한 번에 같이 보내므로, 통째로 덮어쓰면
            # 안 되고 기존 값과 합쳐야 한다 — 안 그러면 다른 과목 칸을 그대로 뒀을 뿐인데
            # (빈 문자열로 넘어와) 이미 지정해둔 반이 지워져 버린다.
            merged = dict(data.get('class_names') or {})
            merged.update({normalize_subject(k): str(v or "").strip() for k, v in req.class_names.items()})
            data['class_names'] = merged
        if req.subjects is not None:
            data['subjects'] = [normalize_subject(s) for s in req.subjects] or ["korean"]
        if req.old_id != req.new_name:
            db.collection("students").document(req.new_name).set(data)
            doc_ref.delete()
        else: doc_ref.set(data, merge=True)
    return {"success": True}

# ─────────────────────────────────────────────────────────
# 관리자 - 반(班) 관리
#   학생 명단을 반별로 묶고, 반마다 수업 요일/시간을 기록한다.
#   로그인 방식(학교+학년+이름)과는 완전히 분리되어 있어서,
#   반을 만들거나 바꿔도 학생 로그인에는 아무 영향이 없다.
# ─────────────────────────────────────────────────────────
DAY_ORDER = ["월", "화", "수", "목", "금", "토", "일"]


def _class_doc(d) -> dict:
    data = d.to_dict() or {}
    return {
        "id": d.id,
        "name": str(data.get("name") or d.id),
        "days": str(data.get("days") or ""),
        "start_time": str(data.get("start_time") or ""),
        "end_time": str(data.get("end_time") or ""),
        "memo": str(data.get("memo") or ""),
    }


def _class_sort_key(c: dict):
    """요일(월→일) → 시작 시각 → 이름 순으로 시간표처럼 정렬."""
    days = [x.strip() for x in c.get("days", "").split(",") if x.strip()]
    first_day = min((DAY_ORDER.index(x) for x in days if x in DAY_ORDER), default=99)
    return (first_day, c.get("start_time") or "99:99", c.get("name", ""))


@app.get("/api/admin/classes")
def get_admin_classes(_: bool = Depends(verify_admin)):
    if db is None:
        return {"success": False, "classes": []}
    classes = [_class_doc(d) for d in db.collection("classes").stream()]
    classes.sort(key=_class_sort_key)
    return {"success": True, "classes": classes}


class ClassUpsertReq(BaseModel):
    old_name: str = ""
    name: str
    days: str = ""
    start_time: str = ""
    end_time: str = ""
    memo: str = ""


@app.post("/api/admin/class")
def upsert_class(req: ClassUpsertReq, _: bool = Depends(verify_admin)):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.name.strip()
    if not name:
        return {"success": False, "detail": "반 이름을 입력해주세요."}

    old_name = (req.old_name or "").strip()
    payload = {
        "name": name,
        "days": req.days.strip(),
        "start_time": req.start_time.strip(),
        "end_time": req.end_time.strip(),
        "memo": req.memo.strip(),
    }
    db.collection("classes").document(sanitize_doc_id(name)).set(payload, merge=True)

    # 반 이름을 바꾼 경우 — 예전 반 문서를 지우고, 그 반에 속한 학생들도 새 이름으로 옮겨준다
    #   이미 있는 반 이름으로 바꾸면 두 반이 합쳐진다(예: 미사고 · 하남고 반 → 올패스 B)
    retargeted = 0
    if old_name and old_name != name:
        db.collection("classes").document(sanitize_doc_id(old_name)).delete()
        _move_students_class(old_name, name)
        retargeted = _rename_class_targets(old_name, name)
    return {"success": True, "retargeted": retargeted}


# 💡 2026-12-19: 과제 · 시험 · 공지 등은 '대상 반' 이름을 그대로 들고 있다. 반 이름만 바꾸면 학생은 새 반으로
#    옮겨 가는데 자료는 옛 반 이름을 대상으로 남아, 그 학생들에게서 과제 · 시험이 사라졌다. 같이 바꾼다.
CLASS_TARGET_COLLECTIONS = ("homeworks", "quizzes", "exams", "vocab_tests", "board", "clinic_polls", "surveys",
                            "kvocab_hw", "kvocab_auto", "lectures", "materials")
CLASS_TARGET_COLLECTIONS += ("step_clinics",)      # 단계 클리닉(step_clinic.py)도 받는 반 이름을 들고 있다


def _rename_class_targets(old_name: str, new_name: str) -> int:
    """대상 반 목록(target_classes · 옛 한 칸 target_class)에서 old_name 을 new_name 으로 바꾼다. 바꾼 자료 수."""
    n = 0
    for coll in CLASS_TARGET_COLLECTIONS:
        try:
            seen = set()
            for d in db.collection(coll).where("target_classes", "array_contains", old_name).stream():
                cur = list((d.to_dict() or {}).get("target_classes") or [])
                new_list = list(dict.fromkeys(new_name if c == old_name else c for c in cur))
                d.reference.set({"target_classes": new_list}, merge=True)
                seen.add(d.id)
            for d in db.collection(coll).where("target_class", "==", old_name).stream():
                d.reference.set({"target_class": new_name}, merge=True)
                seen.add(d.id)
            n += len(seen)
        except Exception as e:
            print(f"[반 이름 바꾸기] {coll} 대상 반 고치기 실패:", repr(e))
    try:                                   # 키오스크 클리닉 프로그램은 대상 반을 class_names 칸에 둔다
        for d in db.collection("clinic_programs").where("class_names", "array_contains", old_name).stream():
            cur = list((d.to_dict() or {}).get("class_names") or [])
            d.reference.set({"class_names": list(dict.fromkeys(new_name if c == old_name else c for c in cur))}, merge=True)
            n += 1
    except Exception as e:
        print("[반 이름 바꾸기] clinic_programs 대상 반 고치기 실패:", repr(e))
    return n


def _move_students_class(old_name: str, new_name: str) -> int:
    """old_name 반에 든 학생을 전부 new_name 반으로 옮긴다(new_name이 비면 '미배정').

    💡 예전에는 옛 한 칸(class_name)만 바꿔서, 과목별 반 칸(class_names.korean/math/english)에
       든 학생은 반 이름을 바꾸거나 지운 뒤에도 옛 이름을 그대로 들고 있었다. 그 학생은 반 목록에
       없는 반 이름을 갖게 되어 명단에서 '반 미배정'으로 떨어졌다. 이제 모든 칸을 같이 고친다."""
    moved = set()
    for d in db.collection("students").where("class_name", "==", old_name).stream():
        d.reference.set({"class_name": new_name}, merge=True)
        moved.add(d.id)
    for key in SUBJECTS:
        for d in db.collection("students").where(f"class_names.{key}", "==", old_name).stream():
            d.reference.set({"class_names": {key: new_name}}, merge=True)
            moved.add(d.id)
    return len(moved)


class ClassDeleteReq(BaseModel):
    name: str


@app.post("/api/admin/class/delete")
def delete_class(req: ClassDeleteReq, _: bool = Depends(verify_admin)):
    """반만 삭제한다. 학생은 절대 지우지 않고 '미배정'으로 돌려놓을 뿐이다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.name.strip()
    if not name:
        return {"success": False, "detail": "반 이름이 비어 있습니다."}
    db.collection("classes").document(sanitize_doc_id(name)).delete()
    moved = _move_students_class(name, "")
    return {"success": True, "unassigned": moved}


class AssignClassReq(BaseModel):
    ids: list = None
    class_name: str = ""
    # 💡 어느 과목의 반으로 넣는지(korean · math · english). 비우면 반 이름으로 짐작한다
    #    ('수학' → 수학, '영어' → 영어, 나머지 → 국어).
    subject: str = ""


# 반 이름 → 과목 짐작 · 한 과목 반만 바꾸기: student_classes.py (DB 없이 시험한다)
from student_classes import guess_class_subject, class_assignment_fields


@app.post("/api/admin/student/assign_class")
def assign_class(req: AssignClassReq, _: bool = Depends(verify_admin)):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    target = (req.class_name or "").strip()
    subject = normalize_subject(req.subject) if (req.subject or "").strip() else guess_class_subject(target)
    subject = normalize_subject(subject)
    count = 0
    for sid in (req.ids or []):
        ref = db.collection("students").document(sid)
        doc = ref.get()
        ref.set(class_assignment_fields(doc.to_dict() if doc.exists else {}, subject, target), merge=True)
        count += 1
    return {"success": True, "updated": count, "subject": subject}


class AssignSubjectsReq(BaseModel):
    ids: list = None
    subjects: list = None


@app.post("/api/admin/student/assign_subjects")
def assign_subjects(req: AssignSubjectsReq, _: bool = Depends(verify_admin)):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    subjects = [normalize_subject(s) for s in (req.subjects or [])] or ["korean"]
    count = 0
    for sid in (req.ids or []):
        db.collection("students").document(sid).set({"subjects": subjects}, merge=True)
        count += 1
    return {"success": True, "updated": count}


# ─────────────────────────────────────────────────────────
# 시험 일정(중간고사 등)과 클리닉 일정
# 💡 학생이 가장 자주 궁금해하는 두 가지다 — "시험이 며칠 남았지?",
#    "내 클리닉이 언제지?". 여태 둘 다 프로그램 밖(카톡·구두)에 있었다.
# ─────────────────────────────────────────────────────────
WEEKDAY_LABELS = ["월", "화", "수", "목", "금", "토", "일"]


def _today():
    return datetime.now().date()


def parse_ymd(s):
    """'2026-10-13' → 날짜. 못 읽으면 None."""
    t = re.sub(r"[./]", "-", str(s or "").strip())
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", t)
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
    except ValueError:
        return None


def days_until(d) -> Optional[int]:
    """오늘부터 며칠 남았는지. 오늘이면 0, 지났으면 음수."""
    day = parse_ymd(d)
    return (day - _today()).days if day else None


def dday_label(n) -> str:
    """D-12 / D-DAY / D+3 — 시험지에서 보던 그 표기."""
    if n is None:
        return ""
    if n == 0:
        return "D-DAY"
    return ("D-%d" % n) if n > 0 else ("D+%d" % (-n))


def exam_dates_for(school: str, grade: str) -> list:
    """그 학교 그 학년 학생에게 보여줄 시험 일정 — 아직 안 지난 것만, 가까운 순."""
    if db is None:
        return []
    want_school = re.sub(r"\s+", "", str(school or ""))
    want_grade = normalize_grade(grade)
    out = []
    for d in db.collection("exam_dates").stream():
        r = d.to_dict() or {}
        # 학교를 비워 둔 일정은 '학원 전체 공통'으로 본다
        r_school = re.sub(r"\s+", "", str(r.get("school", "")))
        if r_school and want_school and r_school != want_school:
            continue
        r_grade = normalize_grade(r.get("grade", ""))
        if r_grade and want_grade and r_grade != want_grade:
            continue
        left = days_until(r.get("date"))
        if left is None or left < 0:      # 이미 지난 시험은 빼고 보여준다
            continue
        out.append({"id": d.id, "title": r.get("title", "시험"),
                    "date": r.get("date", ""), "school": r.get("school", ""),
                    "grade": r.get("grade", ""), "memo": r.get("memo", ""),
                    "d_left": left, "d_day": dday_label(left)})
    out.sort(key=lambda x: x["d_left"])
    return out


def clinics_for(student_name: str) -> dict:
    """그 학생의 클리닉 — 매주 고정과 날짜를 따로 잡은 보강을 함께 돌려준다."""
    empty = {"weekly": [], "upcoming": []}
    if db is None or not student_name:
        return empty
    weekly, upcoming = [], []
    for d in db.collection("clinics").where("student_name", "==", student_name).stream():
        r = d.to_dict() or {}
        row = {"id": d.id, "time": r.get("time", ""), "memo": r.get("memo", ""),
               "subject": r.get("subject", "")}
        if str(r.get("kind", "")) == "once":
            left = days_until(r.get("date"))
            if left is None or left < 0:   # 지난 보강은 안 보여준다
                continue
            row.update({"date": r.get("date", ""), "d_left": left, "d_day": dday_label(left)})
            upcoming.append(row)
        else:
            try:
                wd = int(r.get("weekday", 0)) % 7
            except (TypeError, ValueError):
                wd = 0
            row.update({"weekday": wd, "weekday_label": WEEKDAY_LABELS[wd]})
            weekly.append(row)
    weekly.sort(key=lambda x: (x["weekday"], x["time"]))
    upcoming.sort(key=lambda x: (x["d_left"], x["time"]))
    return {"weekly": weekly, "upcoming": upcoming}


@app.get("/api/student/schedule")
def get_student_schedule(student_name: str = ""):
    """학생 화면 맨 위에 띄울 '내 시험 D-day'와 '내 전체 클리닉'."""
    name = urllib.parse.unquote(student_name or "").strip()
    if not name:
        return {"success": False, "detail": "학생 이름이 없습니다."}
    school = grade = ""
    if db is not None:
        doc = db.collection("students").document(name).get()
        if doc.exists:
            data = doc.to_dict() or {}
            school, grade = data.get("school", ""), data.get("grade", "")
    exams = exam_dates_for(school, grade)
    return {"success": True, "student": name, "school": school, "grade": grade,
            "exams": exams, "next_exam": exams[0] if exams else None,
            "clinics": clinics_for(name)}


@app.get("/api/admin/schedule_overview", dependencies=[Depends(verify_admin)])
def schedule_overview(days: int = 7):
    """원장님 화면용 — 오늘 오는 클리닉과 다가오는 시험을 한눈에.

    💡 원장님이 제일 자주 묻는 건 '오늘 누가 오지?'다. 학생별로 흩어진
       클리닉을 날짜로 다시 묶어 준다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    span = max(1, min(int(days or 7), 31))
    today = _today()

    # 퇴원한 학생의 클리닉은 '오늘 누가 오지?'에 넣지 않는다(기록은 남겨 둔다)
    left_names = {d.id for d in db.collection("students").where("withdrawn", "==", True).stream()}
    rows = []
    for d in db.collection("clinics").stream():
        r = d.to_dict() or {}
        who = str(r.get("student_name", "")).strip()
        if not who or who in left_names:
            continue
        base = {"id": d.id, "student_name": who, "time": str(r.get("time", "")),
                "subject": str(r.get("subject", "")), "memo": str(r.get("memo", ""))}
        if str(r.get("kind", "")) == "once":
            day = parse_ymd(r.get("date"))
            if day and 0 <= (day - today).days < span:
                rows.append({**base, "date": day.strftime("%Y-%m-%d"),
                             "weekday": day.weekday(), "once": True})
        else:
            try:
                wd = int(r.get("weekday", 0)) % 7
            except (TypeError, ValueError):
                wd = 0
            # 매주 오는 클리닉은 앞으로 span일 안에 해당하는 날짜마다 한 번씩 놓는다
            for n in range(span):
                day = today + timedelta(days=n)
                if day.weekday() == wd:
                    rows.append({**base, "date": day.strftime("%Y-%m-%d"),
                                 "weekday": wd, "once": False})

    by_day = {}
    for r in rows:
        by_day.setdefault(r["date"], []).append(r)
    days_out = []
    for n in range(span):
        day = today + timedelta(days=n)
        key = day.strftime("%Y-%m-%d")
        items = sorted(by_day.get(key, []), key=lambda x: (x["time"] or "99", x["student_name"]))
        days_out.append({"date": key, "weekday_label": WEEKDAY_LABELS[day.weekday()],
                         "d_left": n, "items": items})

    exams = []
    for d in db.collection("exam_dates").stream():
        r = d.to_dict() or {}
        left = days_until(r.get("date"))
        if left is None or left < 0:
            continue
        exams.append({"id": d.id, "title": r.get("title", "시험"), "date": r.get("date", ""),
                      "school": r.get("school", ""), "grade": r.get("grade", ""),
                      "memo": r.get("memo", ""), "d_left": left, "d_day": dday_label(left)})
    exams.sort(key=lambda x: x["d_left"])

    return {"success": True, "today": today.strftime("%Y-%m-%d"),
            "days": days_out, "today_count": len(days_out[0]["items"]) if days_out else 0,
            "exams": exams}


class ExamDateReq(BaseModel):
    id: str = ""
    school: str = ""
    grade: str = ""
    title: str = "중간고사"
    date: str = ""
    memo: str = ""


@app.get("/api/admin/exam_dates", dependencies=[Depends(verify_admin)])
def list_exam_dates():
    if db is None:
        return {"success": False, "rows": []}
    rows = []
    for d in db.collection("exam_dates").stream():
        r = d.to_dict() or {}
        left = days_until(r.get("date"))
        rows.append({"id": d.id, **r, "d_left": left, "d_day": dday_label(left)})
    rows.sort(key=lambda x: str(x.get("date", "")))
    return {"success": True, "rows": rows}


@app.post("/api/admin/exam_date", dependencies=[Depends(verify_admin)])
def save_exam_date(req: ExamDateReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    if not parse_ymd(req.date):
        return {"success": False, "detail": "날짜를 2026-10-13 형식으로 적어주세요."}
    row = {"school": req.school.strip(), "grade": req.grade.strip(),
           "title": (req.title or "시험").strip(), "date": req.date.strip(),
           "memo": req.memo.strip()}
    if req.id:
        db.collection("exam_dates").document(req.id).set(row, merge=True)
    else:
        db.collection("exam_dates").add(row)
    return {"success": True}


@app.post("/api/admin/exam_date/delete", dependencies=[Depends(verify_admin)])
def delete_exam_date(req: ExamDateReq):
    if db is not None and req.id:
        db.collection("exam_dates").document(req.id).delete()
    return {"success": True}


class ClinicReq(BaseModel):
    id: str = ""
    student_name: str = ""
    student_names: list = []      # 여러 학생에게 한 번에 잡아줄 때
    kind: str = "weekly"          # weekly(매주 고정) / once(날짜 하나)
    weekday: int = 0              # 0=월 … 6=일
    date: str = ""
    time: str = ""
    subject: str = ""
    memo: str = ""


@app.get("/api/admin/clinics", dependencies=[Depends(verify_admin)])
def list_clinics(student_name: str = ""):
    if db is None:
        return {"success": False, "rows": []}
    q = db.collection("clinics")
    if student_name:
        q = q.where("student_name", "==", student_name.strip())
    rows = []
    for d in q.stream():
        r = d.to_dict() or {}
        wd = r.get("weekday")
        rows.append({"id": d.id, **r,
                     "weekday_label": WEEKDAY_LABELS[int(wd) % 7] if wd is not None else ""})
    rows.sort(key=lambda x: (str(x.get("student_name", "")), str(x.get("kind", "")),
                             x.get("weekday", 0) or 0, str(x.get("date", "")),
                             str(x.get("time", ""))))
    return {"success": True, "rows": rows}


@app.post("/api/admin/clinic", dependencies=[Depends(verify_admin)])
def save_clinic(req: ClinicReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    kind = "once" if str(req.kind).strip() == "once" else "weekly"
    if kind == "once" and not parse_ymd(req.date):
        return {"success": False, "detail": "날짜를 2026-10-03 형식으로 적어주세요."}
    names = [n.strip() for n in (req.student_names or []) if str(n).strip()]
    if not names and req.student_name.strip():
        names = [req.student_name.strip()]
    if not names:
        return {"success": False, "detail": "학생을 골라주세요."}

    base = {"kind": kind, "time": req.time.strip(),
            "subject": req.subject.strip(), "memo": req.memo.strip()}
    if kind == "once":
        base["date"] = req.date.strip()
    else:
        try:
            base["weekday"] = int(req.weekday) % 7
        except (TypeError, ValueError):
            base["weekday"] = 0

    if req.id and len(names) == 1:
        db.collection("clinics").document(req.id).set({**base, "student_name": names[0]}, merge=True)
        return {"success": True, "saved": 1}
    for n in names:
        db.collection("clinics").add({**base, "student_name": n})
    return {"success": True, "saved": len(names)}


@app.post("/api/admin/clinic/delete", dependencies=[Depends(verify_admin)])
def delete_clinic(req: ClinicReq):
    if db is not None and req.id:
        db.collection("clinics").document(req.id).delete()
    return {"success": True}


class ClinicDeleteManyReq(BaseModel):
    ids: list = []


@app.post("/api/admin/clinic/delete_many", dependencies=[Depends(verify_admin)])
def delete_clinics(req: ClinicDeleteManyReq):
    """클리닉 · 보강 일정 여러 개를 한 번에 지운다(지난 보강 정리, 2026-11-27)."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    n = 0
    for i in dict.fromkeys(str(x or "").strip() for x in (req.ids or [])[:500]):
        if i:
            db.collection("clinics").document(i).delete()
            n += 1
    return {"success": True, "count": n}


# ─────────────────────────────────────────────────────────
# 반별 과제 제출표 — 반을 고르면 학생(줄) × 최근 과제(열)로 냈는지 한눈에
# ─────────────────────────────────────────────────────────
def class_roster(class_name: str) -> list:
    """그 반 학생 이름(퇴원생 제외), 가나다순."""
    if db is None or not class_name:
        return []
    out = []
    for d in db.collection("students").stream():
        info = targeting_info_from(d.to_dict() or {})
        if not info.get("withdrawn") and class_name in info["all_classes"]:
            out.append(d.id)
    return sorted(out)


@app.get("/api/admin/homework_grid", dependencies=[Depends(verify_admin)])
def homework_grid(class_name: str = "", limit: int = 10, kind: str = ""):
    """kind: 'class'(수업 과제) · 'clinic'(클리닉 과제) · 비우면 둘 다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import homework_status as hs
    cls = urllib.parse.unquote(class_name or "").strip()
    if not cls:
        return {"success": False, "detail": "반을 골라 주세요."}
    names = class_roster(cls)
    homeworks = [{"title": d.id, **(d.to_dict() or {})} for d in db.collection("homeworks").stream()]
    want_kind = normalize_homework_kind(kind) if str(kind or "").strip() else ""
    if want_kind:
        homeworks = [h for h in homeworks if normalize_homework_kind(h.get("kind")) == want_kind]

    class Reports(dict):
        # 표에 들어가는 과제만 그때그때 읽는다
        def get(self, title, default=None):
            if title not in self:
                rows = (db.collection("reports").where("task_name", "==", title)
                        .where("type", "==", "과제 제출").stream())
                self[title] = [r.to_dict() or {} for r in rows]
            return dict.get(self, title, default)

    def for_class(hw):
        targets = task_target_classes(hw)
        return not targets or cls in targets

    try:
        grid = hs.class_grid(now_kst().date(), homeworks, names, Reports(), for_class,
                             deadline_passed, max(1, min(int(limit or 10), 20)))
    except Exception as e:
        print("[반별 과제표] 실패:", repr(e))
        return {"success": False, "detail": "과제 기록을 불러오지 못했습니다."}
    return {"success": True, "class_name": cls, "kind": want_kind, **grid}


@app.get("/api/admin/homework_by_grade", dependencies=[Depends(verify_admin)])
def homework_by_grade(grade: str = "", kind: str = "", limit: int = 15):
    """학년을 고르면 그 학년에 나간 최근 과제 · 클리닉마다 정답이 올라갔는지와 낸 학생 · 안 낸 학생.
    grade 를 비우면 학년 목록(학생 수)만 준다. kind: 'class' · 'clinic' · 비우면 둘 다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import homework_status as hs
    want = urllib.parse.unquote(grade or "").strip()
    students = []
    for d in db.collection("students").stream():
        data = d.to_dict() or {}
        if is_withdrawn(data):
            continue
        students.append((d.id, hs.grade_key(data.get("school"), data.get("grade")), targeting_info_from(data)))
    counts = {}
    for _, g, _ in students:
        counts[g] = counts.get(g, 0) + 1
    grades = [{"grade": g, "students": n} for g, n in sorted(counts.items(), key=lambda x: (hs.grade_rank(x[0]), x[0]))]
    if not want:
        return {"success": True, "grades": grades, "homeworks": []}
    mine = sorted([(n, info) for n, g, info in students if g == want], key=lambda x: x[0])
    names = [n for n, _ in mine]
    infos = dict(mine)
    want_kind = normalize_homework_kind(kind) if str(kind or "").strip() else ""
    homeworks = [{"title": d.id, **(d.to_dict() or {})} for d in db.collection("homeworks").stream()]
    if want_kind:
        homeworks = [h for h in homeworks if normalize_homework_kind(h.get("kind")) == want_kind]

    class Reports(dict):
        def get(self, title, default=None):
            if title not in self:
                rows = (db.collection("reports").where("task_name", "==", title)
                        .where("type", "==", "과제 제출").stream())
                self[title] = [r.to_dict() or {} for r in rows]
            return dict.get(self, title, default)

    try:
        board = hs.grade_board(now_kst().date(), homeworks, names, Reports(),
                               lambda hw, n: homework_visible_to_student(hw, n, info=infos.get(n)),
                               deadline_passed, max(1, min(int(limit or 15), 30)))
    except Exception as e:
        print("[학년별 과제] 실패:", repr(e))
        return {"success": False, "detail": "과제 기록을 불러오지 못했습니다."}
    return {"success": True, "grades": grades, "grade": want, "students": len(names), "kind": want_kind, "homeworks": board}


# ─────────────────────────────────────────────────────────
# 클리닉 시간 신청 — 원장님이 매주 시간들을 열면, 학생은 가능한 시간을 모두 고르고,
# 원장님이 학생마다 하나를 확정한다(확정하면 '매주 고정 클리닉'으로 들어간다).
# ─────────────────────────────────────────────────────────
class ClinicPollReq(BaseModel):
    id: str = ""
    title: str = "클리닉 시간 신청"
    note: str = ""
    slots: list = []              # [{weekday: 0~6, time: "17:00"}]
    target_classes: list = []     # 비우면 전체 학생
    deadline: str = ""            # "2026-11-03T22:00" (비우면 마감 없음)
    subject: str = ""
    open: bool = True
    push: bool = True


class ClinicPollAnswerReq(BaseModel):
    poll_id: str
    student_name: str
    slot_ids: list = []
    memo: str = ""


class ClinicPollConfirmReq(BaseModel):
    poll_id: str
    student_name: str
    slot_id: str = ""             # 비우면 확정 취소


def _poll_answer_id(poll_id: str, name: str) -> str:
    return sanitize_doc_id(f"{poll_id}__{name}")


def _poll_audience(poll: dict) -> list:
    if db is None:
        return []
    targets = normalize_target_classes(poll.get("target_classes"))
    return sorted(d.id for d in db.collection("students").stream()
                  if task_visible_to_student("", targets, d.id, info=targeting_info_from(d.to_dict() or {})))


# ── 클리닉 출석 · 메모 (날짜별) ─────────────────────────────
#   💡 2026-11-19: 원장님 요청 — 관리자 화면에서 그날 클리닉에 온 학생을 체크하고 메모를 남긴다.
class ClinicCheckReq(BaseModel):
    date: str
    student_name: str
    attended: Optional[bool] = None   # None이면 그대로 두고 메모만 바꾼다
    memo: Optional[str] = None
    time: str = ""


def clinic_check_id(date: str, name: str) -> str:
    return sanitize_doc_id(f"{date}__{name}")


@app.get("/api/admin/clinic_checks", dependencies=[Depends(verify_admin)])
def list_clinic_checks(date: str = "", student_name: str = ""):
    """date를 주면 그날 기록 전부, student_name을 주면 그 학생의 지난 기록(최신순)."""
    if db is None:
        return {"success": False, "rows": []}
    q = db.collection("clinic_checks")
    if date.strip():
        if not parse_ymd(date.strip()):
            return {"success": False, "detail": "날짜를 2026-11-19 형식으로 주세요.", "rows": []}
        q = q.where("date", "==", date.strip())
    elif student_name.strip():
        q = q.where("student_name", "==", student_name.strip())
    else:
        return {"success": False, "detail": "날짜나 학생을 골라 주세요.", "rows": []}
    rows = [d.to_dict() or {} for d in q.stream()]
    rows.sort(key=lambda r: (str(r.get("date", "")), str(r.get("time", ""))), reverse=bool(student_name.strip()) and not date.strip())
    return {"success": True, "rows": rows}


@app.post("/api/admin/clinic_check", dependencies=[Depends(verify_admin)])
def save_clinic_check(req: ClinicCheckReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    date, name = (req.date or "").strip(), (req.student_name or "").strip()
    if not parse_ymd(date) or not name:
        return {"success": False, "detail": "날짜와 학생을 확인해 주세요."}
    ref = db.collection("clinic_checks").document(clinic_check_id(date, name))
    row = {"date": date, "student_name": name, "updated_at": now_kst().strftime("%Y-%m-%d %H:%M")}
    if req.time.strip():
        row["time"] = req.time.strip()[:10]
    if req.attended is not None:
        row["attended"] = bool(req.attended)
    if req.memo is not None:
        row["memo"] = req.memo.strip()[:1000]
    ref.set(row, merge=True)
    return {"success": True, "row": (ref.get().to_dict() or row)}


def _poll_is_open(poll: dict) -> bool:
    if not poll.get("open"):
        return False
    dl = str(poll.get("deadline") or "").strip()
    return not (dl and deadline_passed(dl))


@app.post("/api/admin/clinic_poll", dependencies=[Depends(verify_admin)])
def save_clinic_poll(req: ClinicPollReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import clinic_poll as cp
    slots = cp.normalize_slots(req.slots)
    if not slots:
        return {"success": False, "detail": "요일과 시간(예: 17:00)을 하나 이상 넣어 주세요."}
    row = {"title": (req.title or "클리닉 시간 신청").strip()[:60], "note": req.note.strip()[:500],
           "slots": slots, "target_classes": normalize_target_classes(req.target_classes),
           "deadline": req.deadline.strip(), "subject": req.subject.strip(), "open": bool(req.open)}
    if req.id:
        ref = db.collection("clinic_polls").document(req.id)
        if not ref.get().exists:
            return {"success": False, "detail": "신청을 찾지 못했습니다."}
        ref.set(row, merge=True)
        return {"success": True, "id": req.id}
    row["created_at"] = now_kst().strftime("%Y-%m-%d %H:%M")
    ref = db.collection("clinic_polls").document()
    ref.set(row)
    pushed = 0
    if req.push and row["open"]:
        try:
            pushed = send_push_to_audience("", row["target_classes"], "🗓️ 클리닉 시간을 골라 주세요",
                                           f"{row['title']} — 가능한 시간을 모두 체크해 주세요.", "/", "clinic-poll")
        except Exception as e:
            print("[클리닉 신청 알림] 실패:", repr(e))
    return {"success": True, "id": ref.id, "pushed": pushed}


@app.get("/api/admin/clinic_polls", dependencies=[Depends(verify_admin)])
def list_clinic_polls():
    if db is None:
        return {"success": False, "rows": []}
    rows = []
    for d in db.collection("clinic_polls").stream():
        r = d.to_dict() or {}
        answered = sum(1 for _ in db.collection("clinic_poll_answers").where("poll_id", "==", d.id).stream())
        rows.append({"id": d.id, "title": r.get("title", ""), "deadline": r.get("deadline", ""),
                     "open": _poll_is_open(r), "closed_by_admin": not r.get("open"),
                     "target_classes": r.get("target_classes", []), "slot_count": len(r.get("slots") or []),
                     "created_at": r.get("created_at", ""), "answered": answered})
    rows.sort(key=lambda x: str(x["created_at"]), reverse=True)
    return {"success": True, "rows": rows}


@app.get("/api/admin/clinic_poll", dependencies=[Depends(verify_admin)])
def get_clinic_poll(id: str = ""):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import clinic_poll as cp
    doc = db.collection("clinic_polls").document(id).get() if id else None
    if not doc or not doc.exists:
        return {"success": False, "detail": "신청을 찾지 못했습니다."}
    poll = doc.to_dict() or {}
    answers = [a.to_dict() or {} for a in db.collection("clinic_poll_answers").where("poll_id", "==", id).stream()]
    return {"success": True, "poll": {"id": id, **poll, "is_open": _poll_is_open(poll)},
            **cp.summary(poll.get("slots") or [], answers, _poll_audience(poll))}


@app.post("/api/admin/clinic_poll/confirm", dependencies=[Depends(verify_admin)])
def confirm_clinic_poll(req: ClinicPollConfirmReq):
    """학생 한 명의 클리닉 시간을 확정한다 → 매주 고정 클리닉으로 넣는다(전에 확정한 것은 바꾼다)."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    doc = db.collection("clinic_polls").document(req.poll_id).get()
    if not doc.exists:
        return {"success": False, "detail": "신청을 찾지 못했습니다."}
    poll = doc.to_dict() or {}
    name = req.student_name.strip()
    if not name:
        return {"success": False, "detail": "학생을 골라 주세요."}
    slot = next((s for s in poll.get("slots") or [] if s.get("id") == req.slot_id), None)
    if req.slot_id and slot is None:
        return {"success": False, "detail": "열어 둔 시간이 아닙니다."}
    aref = db.collection("clinic_poll_answers").document(_poll_answer_id(req.poll_id, name))
    adoc = aref.get()
    ans = (adoc.to_dict() or {}) if adoc.exists else {}
    old_clinic = str(ans.get("clinic_id") or "")
    if old_clinic:
        db.collection("clinics").document(old_clinic).delete()
    patch = {"poll_id": req.poll_id, "student_name": name, "confirmed_slot": "", "clinic_id": ""}
    if slot is not None:
        cref = db.collection("clinics").document()
        cref.set({"kind": "weekly", "weekday": int(slot["weekday"]), "time": slot["time"],
                  "subject": str(poll.get("subject") or ""), "memo": str(poll.get("title") or "클리닉"),
                  "student_name": name, "poll_id": req.poll_id})
        patch.update({"confirmed_slot": slot["id"], "clinic_id": cref.id,
                      "confirmed_at": now_kst().strftime("%Y-%m-%d %H:%M")})
    aref.set(patch, merge=True)
    if slot is not None:
        try:
            send_push_to_names([name], "🗓️ 클리닉 시간이 정해졌어요",
                               f"매주 {slot['label']} 클리닉입니다.", "/", "clinic-poll")
        except Exception as e:
            print("[클리닉 확정 알림] 실패:", repr(e))
    return {"success": True, "confirmed": slot["label"] if slot else ""}


@app.post("/api/admin/clinic_poll/delete", dependencies=[Depends(verify_admin)])
def delete_clinic_poll(req: ClinicPollReq):
    """신청만 지운다. 이미 확정해 넣은 매주 클리닉은 그대로 둔다."""
    if db is None or not req.id:
        return {"success": False, "detail": "신청을 찾지 못했습니다."}
    for a in db.collection("clinic_poll_answers").where("poll_id", "==", req.id).stream():
        a.reference.delete()
    db.collection("clinic_polls").document(req.id).delete()
    return {"success": True}


@app.get("/api/student/clinic_polls")
def student_clinic_polls(student_name: str = ""):
    """학생 화면: 나에게 열린 클리닉 신청과 내가 고른 시간."""
    name = urllib.parse.unquote(student_name or "").strip()
    if db is None or not name:
        return {"success": False, "polls": []}
    sdoc = db.collection("students").document(name).get()
    info = targeting_info_from(sdoc.to_dict() or {}) if sdoc.exists else None
    out = []
    for d in db.collection("clinic_polls").stream():
        poll = d.to_dict() or {}
        if not task_visible_to_student("", task_target_classes(poll), name, info=info):
            continue
        adoc = db.collection("clinic_poll_answers").document(_poll_answer_id(d.id, name)).get()
        ans = (adoc.to_dict() or {}) if adoc.exists else {}
        is_open = _poll_is_open(poll)
        if not is_open and not ans.get("confirmed_slot"):
            continue
        slots = poll.get("slots") or []
        conf = next((s["label"] for s in slots if s.get("id") == ans.get("confirmed_slot")), "")
        out.append({"id": d.id, "title": poll.get("title", ""), "note": poll.get("note", ""),
                    "deadline": str(poll.get("deadline") or "").replace("T", " ")[:16],
                    "slots": [{"id": s["id"], "label": s["label"]} for s in slots],
                    "open": is_open, "my_slot_ids": ans.get("slot_ids") or [], "my_memo": ans.get("memo", ""),
                    "answered": bool(ans.get("updated_at")), "confirmed": conf,
                    "created_at": poll.get("created_at", "")})
    out.sort(key=lambda x: str(x["created_at"]), reverse=True)
    return {"success": True, "polls": out}


@app.post("/api/student/clinic_poll/answer")
def answer_clinic_poll(req: ClinicPollAnswerReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import clinic_poll as cp
    name = req.student_name.strip()
    if not name or is_preview(name):
        return {"success": False, "detail": "원장님 체험에서는 신청이 저장되지 않습니다." if name else "이름이 없습니다."}
    doc = db.collection("clinic_polls").document(req.poll_id).get()
    if not doc.exists:
        return {"success": False, "detail": "신청을 찾지 못했습니다."}
    poll = doc.to_dict() or {}
    if not task_visible_to_student("", task_target_classes(poll), name):
        return {"success": False, "detail": "이 신청 대상이 아닙니다."}
    if not _poll_is_open(poll):
        return {"success": False, "detail": "신청이 마감되었습니다. 원장님께 말씀해 주세요."}
    chosen = cp.clean_choice(req.slot_ids, poll.get("slots") or [])
    if not chosen:
        return {"success": False, "detail": "가능한 시간을 하나 이상 골라 주세요."}
    db.collection("clinic_poll_answers").document(_poll_answer_id(req.poll_id, name)).set(
        {"poll_id": req.poll_id, "student_name": name, "slot_ids": chosen, "memo": req.memo.strip()[:200],
         "updated_at": now_kst().strftime("%Y-%m-%d %H:%M")}, merge=True)
    return {"success": True, "count": len(chosen)}


# ─────────────────────────────────────────────────────────
# 설문조사 — 2026-11-09. 원장님이 질문을 만들어 반 · 학생에게 보내고, 학생은 바탕화면 맨 위에서 답한다.
#   계산은 survey.py. 대상 규칙은 공지와 같다(반 · 학생 지정, 비우면 전체).
# ─────────────────────────────────────────────────────────
class SurveyReq(BaseModel):
    id: str = ""
    title: str = ""
    note: str = ""
    questions: list = []
    target_classes: list = []
    target_students: list = []
    deadline: str = ""
    anonymous: bool = False
    open: bool = True
    push: bool = True
    # 💡 올릴 때 학생 카톡(알림톡)으로도 알린다 — 공지와 같은 '새 글 알림' 틀
    kakao: bool = False
    # 다시 보내기(/api/admin/survey/kakao): 아직 답하지 않은 학생에게만
    only_missing: bool = True


class SurveyAnswerReq(BaseModel):
    survey_id: str
    student_name: str
    answers: dict = {}


def _survey_answer_id(sid: str, name: str) -> str:
    return sanitize_doc_id(f"{sid}__{name}")


def _survey_open(sv_row: dict) -> bool:
    if not sv_row.get("open"):
        return False
    dl = str(sv_row.get("deadline") or "").strip()
    return not (dl and deadline_passed(dl))


@app.post("/api/admin/survey", dependencies=[Depends(verify_admin)])
def save_survey(req: SurveyReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import survey as sv
    title = (req.title or "").strip()[:80]
    if not title:
        return {"success": False, "detail": "설문 제목을 넣어 주세요."}
    qs = sv.normalize_questions(req.questions)
    if not qs:
        return {"success": False, "detail": "질문을 하나 이상 넣어 주세요. (고르기 질문은 보기가 2개 이상이어야 합니다)"}
    row = {"title": title, "note": (req.note or "").strip()[:500], "questions": qs,
           "target_classes": normalize_target_classes(req.target_classes),
           "target_students": normalize_target_students(req.target_students),
           "deadline": str(req.deadline or "").strip().replace(" ", "T")[:16],
           "anonymous": bool(req.anonymous), "open": bool(req.open),
           "updated_at": now_kst().strftime("%Y-%m-%d %H:%M")}
    if req.id:
        ref = db.collection("surveys").document(sanitize_doc_id(req.id))
        if not ref.get().exists:
            return {"success": False, "detail": "설문을 찾지 못했습니다."}
        ref.set(row, merge=True)
        return {"success": True, "id": ref.id}
    row["created_at"] = row["updated_at"]
    ref = db.collection("surveys").document()
    ref.set(row)
    out = {"success": True, "id": ref.id}
    if row["open"] and (req.push or req.kakao):
        names = board_audience_names(row)
        if req.push:
            send_push_to_names(names, "📝 설문에 답해 주세요", title[:120], "/#dashboard", "survey")
        if req.kakao:
            out["kakao"] = _survey_kakao(title, row["deadline"], names)
    return out


def _survey_kakao(title: str, deadline: str, names: list) -> dict:
    """설문 카톡(새 글 알림 틀, 종류 '설문조사'). 결과는 관리자 화면에 그대로 보여 준다."""
    try:
        return kakao_new_post_now("설문조사", title, deadline_label(deadline) if deadline else "", names)
    except Exception as e:
        print(f"[카톡 설문 알림] 실패: {e}")
        return {"sent": 0, "no_phone": [], "unknown": [], "error": "카톡을 보내는 중 오류가 났습니다."}


@app.post("/api/admin/survey/kakao", dependencies=[Depends(verify_admin)])
def survey_kakao(req: SurveyReq):
    """이미 올린 설문을 카톡으로 (다시) 알린다. only_missing 이면 아직 답하지 않은 학생에게만."""
    if db is None or not req.id:
        return {"success": False, "detail": "설문을 찾지 못했습니다."}
    doc = db.collection("surveys").document(sanitize_doc_id(req.id)).get()
    if not doc.exists:
        return {"success": False, "detail": "설문을 찾지 못했습니다."}
    r = doc.to_dict() or {}
    if not _survey_open(r):
        return {"success": False, "detail": "마감된 설문입니다. '다시 받기'를 누른 뒤 보내 주세요."}
    names = board_audience_names(r)
    if req.only_missing:
        done = {str((a.to_dict() or {}).get("student_name") or "").strip()
                for a in db.collection("survey_answers").where("survey_id", "==", doc.id).stream()}
        names = [n for n in names if n not in done]
    if not names:
        return {"success": False, "detail": "보낼 학생이 없습니다. (모두 답했어요)" if req.only_missing else "보낼 학생이 없습니다."}
    return {"success": True, "count": len(names),
            "kakao": _survey_kakao(r.get("title", ""), str(r.get("deadline") or ""), names)}


@app.get("/api/admin/surveys", dependencies=[Depends(verify_admin)])
def list_surveys():
    if db is None:
        return {"success": False, "surveys": []}
    out = []
    for d in db.collection("surveys").stream():
        r = d.to_dict() or {}
        n = sum(1 for _ in db.collection("survey_answers").where("survey_id", "==", d.id).stream())
        out.append({"id": d.id, "title": r.get("title", ""), "open": _survey_open(r), "closed_by_hand": not r.get("open"),
                    "deadline": str(r.get("deadline") or "").replace("T", " "), "answered": n,
                    "question_count": len(r.get("questions") or []), "created_at": r.get("created_at", "")})
    out.sort(key=lambda x: str(x["created_at"]), reverse=True)
    return {"success": True, "surveys": out}


@app.get("/api/admin/survey", dependencies=[Depends(verify_admin)])
def get_survey(id: str = ""):
    if db is None or not id:
        return {"success": False, "detail": "설문을 찾지 못했습니다."}
    import survey as sv
    doc = db.collection("surveys").document(sanitize_doc_id(id)).get()
    if not doc.exists:
        return {"success": False, "detail": "설문을 찾지 못했습니다."}
    r = doc.to_dict() or {}
    rows = [a.to_dict() or {} for a in db.collection("survey_answers").where("survey_id", "==", doc.id).stream()]
    result = sv.summary(r.get("questions") or [], rows, board_audience_names(r), bool(r.get("anonymous")))
    return {"success": True, "survey": {"id": doc.id, **r, "is_open": _survey_open(r)}, "result": result}


@app.post("/api/admin/survey/delete", dependencies=[Depends(verify_admin)])
def delete_survey(req: SurveyReq):
    if db is None or not req.id:
        return {"success": False, "detail": "설문을 찾지 못했습니다."}
    sid = sanitize_doc_id(req.id)
    for a in db.collection("survey_answers").where("survey_id", "==", sid).stream():
        a.reference.delete()
    db.collection("surveys").document(sid).delete()
    return {"success": True}


@app.get("/api/student/surveys")
def student_surveys(student_name: str = ""):
    """학생 화면: 나에게 온 열린 설문과 내 답."""
    name = urllib.parse.unquote(student_name or "").strip()
    if db is None or not name:
        return {"success": False, "surveys": []}
    sdoc = db.collection("students").document(name).get()
    info = targeting_info_from(sdoc.to_dict() or {}) if sdoc.exists else None
    out = []
    for d in db.collection("surveys").stream():
        r = d.to_dict() or {}
        if not _survey_open(r) or not board_visible_to_student(r, name, info=info):
            continue
        adoc = db.collection("survey_answers").document(_survey_answer_id(d.id, name)).get()
        mine = (adoc.to_dict() or {}) if adoc.exists else {}
        out.append({"id": d.id, "title": r.get("title", ""), "note": r.get("note", ""), "questions": r.get("questions") or [],
                    "deadline": str(r.get("deadline") or "").replace("T", " ")[:16], "anonymous": bool(r.get("anonymous")),
                    "my_answers": mine.get("answers") or {}, "answered": bool(mine.get("updated_at")),
                    "created_at": r.get("created_at", "")})
    out.sort(key=lambda x: str(x["created_at"]), reverse=True)
    return {"success": True, "surveys": out}


@app.post("/api/student/survey/answer")
def answer_survey(req: SurveyAnswerReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import survey as sv
    name = req.student_name.strip()
    if not name or is_preview(name):
        return {"success": False, "detail": "이름이 없습니다."}
    doc = db.collection("surveys").document(sanitize_doc_id(req.survey_id)).get()
    if not doc.exists:
        return {"success": False, "detail": "설문을 찾지 못했습니다."}
    r = doc.to_dict() or {}
    if not board_visible_to_student(r, name):
        return {"success": False, "detail": "이 설문 대상이 아닙니다."}
    if not _survey_open(r):
        return {"success": False, "detail": "설문이 마감되었습니다."}
    qs = r.get("questions") or []
    answers = sv.clean_answers(qs, req.answers)
    miss = sv.missing_required(qs, answers)
    if miss:
        return {"success": False, "detail": f"{', '.join(map(str, miss))}번 질문에 답해 주세요."}
    db.collection("survey_answers").document(_survey_answer_id(doc.id, name)).set(
        {"survey_id": doc.id, "student_name": name, "answers": answers, "updated_at": now_kst().strftime("%Y-%m-%d %H:%M")})
    return {"success": True}


@app.get("/api/admin/reports")
def get_reports(_: bool = Depends(verify_admin)):
    if db is None:
        return {"success": False, "reports": []}
    docs = db.collection("reports").order_by("submitted_at", direction=firestore.Query.DESCENDING).limit(300).stream()
    return {"success": True, "reports": [{"id": d.id, **d.to_dict()} for d in docs]}


# ─────────────────────────────────────────────────────────
# 챗봇 — 답변 자율성 부여 (족쇄 해제)
# ─────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────
# 과목 — 24시간 AI 튜터를 국어뿐 아니라 수학·영어로 확장.
#   과목마다 자료학습(knowledge)과 AI 답변 원칙(ai_guidelines)을 완전히 분리해서
#   국어 지문 자료가 수학·영어 질문에 섞여 들어가지 않게 한다.
# ─────────────────────────────────────────────────────────
SUBJECTS = {
    "korean": {
        "label": "국어", "persona": "국최", "greeting_persona": "스마트 국최",
        "role": "국어학원", "expertise": "국어 개념(문법, 표현법 등)",
    },
    "math": {
        "label": "수학", "persona": "수학쌤", "greeting_persona": "스마트 수학쌤",
        "role": "수학학원", "expertise": "수학 개념(공식, 풀이 과정 등)",
    },
    "english": {
        "label": "영어", "persona": "영어쌤", "greeting_persona": "스마트 영어쌤",
        "role": "영어학원", "expertise": "영어 개념(문법, 어휘, 독해 등)",
    },
}


def normalize_subject(subject) -> str:
    s = str(subject or "korean").strip().lower()
    return s if s in SUBJECTS else "korean"


def student_subjects(student_name: str):
    """학생이 듣는 과목 목록을 학생 명단에서 가져온다.
    명단에 없는 이름(관리자 등)이면 None을 돌려줘 과목 제한 없이 통과시킨다.
    과목을 아직 등록하지 않은(예전부터 있던) 학생은 국어만 듣던 학생들이었으므로 국어로 간주한다."""
    if db is None or not student_name:
        return None
    doc = db.collection("students").document(student_name).get()
    if not doc.exists:
        return None
    subs = doc.to_dict().get("subjects")
    if not subs:
        return ["korean"]
    return [normalize_subject(s) for s in subs]


def get_student_class_for_subject(student_name: str, subject: str) -> str:
    """학생의 과목별 반을 가져온다. 과목별로 따로 지정한 반이 없으면(예전 방식으로
    반 하나만 쓰던 학생) 기존 단일 반 값을 그대로 대신 쓴다."""
    if db is None or not student_name:
        return ""
    doc = db.collection("students").document(student_name).get()
    if not doc.exists:
        return ""
    data = doc.to_dict()
    subj_key = normalize_subject(subject)
    class_names = data.get("class_names") or {}
    val = class_names.get(subj_key)
    if val:
        return str(val).strip()
    # 💡 예전에는 반이 하나뿐이었고, 그 학생들은 전부 국어만 듣던 학생들이었다
    # (student_subjects와 같은 전제). 그래서 국어만 그 값을 그대로 물려받고,
    # 수학·영어는 따로 지정하지 않았다면 "미배정"으로 본다.
    if subj_key == "korean":
        return str(data.get("class_name", "") or "").strip()
    return ""


def normalize_target_classes(value, legacy="") -> list:
    """대상 반을 하나의 형태(이름 목록)로 맞춘다. 빈 목록이면 '전체 대상'.

    💡 예전에는 반을 딱 하나만 고를 수 있어 target_class 한 칸에 이름을 적었다.
       이제 여러 반을 고를 수 있으므로 target_classes 목록을 쓰는데, 이미 올려둔
       자료는 예전 칸에 들어 있다. 읽을 때 여기서 함께 받아 주므로, 원장님이
       예전 자료를 다시 손볼 필요가 없다."""
    out = []
    if isinstance(value, str):
        value = re.split(r"[,\n|]", value)
    elif not isinstance(value, (list, tuple, set)):
        # 글자도 목록도 아닌 것(값을 아예 안 넘긴 경우 등)은 '안 고름'으로 본다
        value = []
    for v in (value or []):
        s = str(v or "").strip()
        if s and s not in out:
            out.append(s)
    if not out and isinstance(legacy, str):
        s = legacy.strip()
        if s:
            out = [s]
    return out


def task_target_classes(doc: dict) -> list:
    """저장된 자료에서 대상 반 목록을 꺼낸다 (예전 한 칸짜리도 함께 읽는다)."""
    doc = doc or {}
    return normalize_target_classes(doc.get("target_classes"), doc.get("target_class", ""))


def student_targeting_info(student_name: str):
    """대상 판정에 필요한 것(듣는 과목, 과목별 반)을 학생 명단에서 한 번에 읽는다.
    명단에 없는 이름(관리자 등)이면 None — 제한 없이 통과시킨다.

    💡 과목과 반을 따로 읽으면 학생 한 명당 명단을 두 번 읽는다. 푸시를 보낼 때는
       학생 수만큼 이 판정을 돌리므로, 한 번만 읽도록 묶었다."""
    if db is None or not student_name:
        return None
    doc = db.collection("students").document(student_name).get()
    if not doc.exists:
        return None
    return targeting_info_from(doc.to_dict() or {})


def targeting_info_from(data: dict) -> dict:
    """학생 명단 한 줄(이미 읽어 둔 것)에서 student_targeting_info 와 같은 것을 만든다."""
    subs = data.get("subjects")
    subjects = [normalize_subject(s) for s in subs] if subs else ["korean"]
    class_names = data.get("class_names") or {}
    legacy = str(data.get("class_name", "") or "").strip()
    classes = {}
    for key in SUBJECTS:
        val = str(class_names.get(key, "") or "").strip()
        # 예전에는 반이 하나뿐이었고 그 학생들은 전부 국어만 들었다 (student_subjects와 같은 전제)
        if not val and key == "korean":
            val = legacy
        classes[key] = val
    return {"subjects": subjects, "classes": classes,
            "all_classes": [c for c in dict.fromkeys(classes.values()) if c],
            "withdrawn": is_withdrawn(data)}


# ─────────────────────────────────────────────────────────
# 원장님 체험 모드
#   원장님이 학생 화면에 직접 들어가 퀴즈·단어시험·모의고사·과제를 풀어보실 수
#   있게 하는 신분이다. 학생과 똑같이 보이되 다음이 다르다.
#     · 명부에 없어도 들어간다
#     · 반·과목·마감 시한에 걸리지 않고, 몇 번이든 다시 푼다
#     · 결과를 기록에 남기지 않는다 — 남기면 원장님 점수가 학생 통계와
#       순위, 오답 목록에 섞여 들어간다
# ─────────────────────────────────────────────────────────
PREVIEW_NAME = "원장님(체험)"


WITHDRAWN_DETAIL = "퇴원 처리된 학생이라 들어올 수 없습니다. 다시 다니게 되면 원장님께 말씀해 주세요."


def is_withdrawn(data) -> bool:
    """퇴원 처리된 학생인지(관리자 → 학생 명단 → 선택 퇴원)."""
    return bool((data or {}).get("withdrawn"))


def is_preview(student_name) -> bool:
    return str(student_name or "").strip() == PREVIEW_NAME


# 재촉(nudge_api.py)이 연결되면 여기에 함수를 건다. 실패해도 제출은 그대로 되게 그쪽에서 오류를 삼킨다.
ACTIVITY_HOOKS: list = []
XP_HOOKS: list = []
WITHDRAW_HOOKS: list = []   # 퇴원 처리할 때 부른다(학생 이름) — 시험지 사진 지우기(assist_api)
QNA_HOOKS: dict = {}        # 수업 질문(assist_api): created(row, id) · principal_answered(post, id, text, admin)


def save_report(payload: dict):
    """제출 기록을 남긴다.

    원장님 체험으로 푼 것은 남기지 않는다. 남기면 학생 성적표·통계·순위·
    오답 목록에 원장님 기록이 섞여 들어간다."""
    if is_preview(payload.get("student_name")):
        return None
    res = db.collection("reports").add(payload)
    for hook in ACTIVITY_HOOKS:   # 재촉(nudge_api): 오늘을 '공부한 날'로
        hook(payload.get("student_name"))
    return res

def add_xp(student_name: str, amount: int):
    """학생 점수를 올린다.

    원장님 체험은 올리지 않는다. 레벨업 표시는 화면에 그대로 뜨는데,
    원장님이 학생 눈에 무엇이 보이는지 확인하시려면 그게 보여야 한다.
    다만 실제로 쌓이면 순위표가 뒤집히므로 저장만 건너뛴다."""
    if is_preview(student_name):
        return
    db.collection("students").document(student_name).set(
        {"xp": firestore.Increment(amount)}, merge=True)
    for hook in XP_HOOKS:         # 재촉(nudge_api): 반별 주간 리그
        hook(student_name, amount)



_NO_INFO = object()


def task_visible_to_student(subject: str, target_class, student_name: str, info=_NO_INFO) -> bool:
    """이 자료가 이 학생에게 보여도 되는지.

    - 원장님 체험 신분은 전부 본다 (점검하려면 다 보여야 한다).
    - 과목을 지정한 자료(퀴즈·모의고사·단어시험)는 그 과목을 듣는 학생만 본다.
    - 과목이 없는 자료(과제·공지)는 과목을 따지지 않고, 학생이 속한 어느 반이든
      대상에 들어 있으면 본다.
    - 대상 반을 하나도 안 고르면 전체 공개다.
    """
    if is_preview(student_name):
        return True
    # 💡 여러 자료를 한꺼번에 따질 때는 명단을 한 번만 읽어 넘겨받는다 (info)
    if info is _NO_INFO:
        info = student_targeting_info(student_name)
    # 퇴원한 학생에게는 아무 자료도 보이지 않는다(과제 · 시험 · 알림 대상에서도 빠진다)
    if info is not None and info.get("withdrawn"):
        return False
    subj_key = normalize_subject(subject) if subject else ""
    if subj_key and info is not None and subj_key not in info["subjects"]:
        return False
    targets = normalize_target_classes(target_class)
    if not targets:
        return True
    if info is None:          # 명단에 없는 이름(관리자 등)은 막지 않는다
        return True
    mine = [info["classes"][subj_key]] if subj_key else info["all_classes"]
    return any(c and c in targets for c in mine)


def normalize_target_students(value) -> list:
    """공지를 받을 학생 이름 목록(쉼표 · 줄바꿈으로 이어 와도 된다). 비면 '학생 지정 없음'."""
    if isinstance(value, str):
        value = re.split(r"[,\n|]", value)
    elif not isinstance(value, (list, tuple, set)):
        value = []
    return [s for s in dict.fromkeys(str(v or "").strip() for v in value) if s][:500]


def board_visible_to_student(row: dict, student_name: str, info=_NO_INFO) -> bool:
    """이 공지가 이 학생에게 보이는지.

    - 반도 학생도 고르지 않으면 전체 공지다.
    - 학생을 고르면 그 학생에게 보인다. 반도 함께 골랐다면 그 반 학생에게도 보인다.
    - 퇴원생에게는 보이지 않는다."""
    row = row or {}
    names = normalize_target_students(row.get("target_students"))
    classes = task_target_classes(row)
    if not names:
        return task_visible_to_student("", classes, student_name, info=info)
    if is_preview(student_name):
        return True
    if info is _NO_INFO:
        info = student_targeting_info(student_name)
    if info is not None and info.get("withdrawn"):
        return False
    if str(student_name or "").strip() in names:
        return True
    return bool(classes) and task_visible_to_student("", classes, student_name, info=info)


def homework_visible_to_student(hw: dict, student_name: str, info=_NO_INFO) -> bool:
    """이 과제가 이 학생에게 보이는지.
    💡 2026-11-08: 과제도 특정 학생에게만 낼 수 있게. target_students 가 비면 지금까지처럼 반만 본다.
    💡 2026-11-28 원장님: 김지유 학생 과제를 올렸는데 다른 학생들에게도 카톡이 갔다.
       반이 함께 골라져 있으면(묶음으로 이어 올릴 때 반 선택이 남는 등) 그 반 학생 모두에게 나갔다.
       과제는 학생을 고르면 '그 학생에게만' 간다 — 반 선택은 보지 않는다(공지는 예전 규칙 그대로)."""
    hw = hw or {}
    if normalize_target_students(hw.get("target_students")):
        hw = {**hw, "target_classes": [], "target_class": ""}
    return board_visible_to_student(hw, student_name, info=info)


def task_visibility_denied_reason(subject: str, target_class, student_name: str) -> str:
    """💡 예전에는 응시가 막힌 이유를 "응시할 수 없는 시험입니다"로만 뭉뚱그려서,
    과목 미등록 때문인지 반이 달라서인지 학생도 원장님도 알 수 없었다. 어느
    조건에서 막혔는지 구체적으로 짚어서 알려준다(task_visible_to_student와
    반드시 같은 판정 순서를 따라야 한다)."""
    info = student_targeting_info(student_name)
    subj_key = normalize_subject(subject) if subject else ""
    subj_label = SUBJECTS[subj_key]["label"] if subj_key else ""
    if subj_key and info is not None and subj_key not in info["subjects"]:
        return f"'{student_name}' 학생은 {subj_label} 과목에 등록되어 있지 않아 응시할 수 없습니다. 학생 명단에서 {subj_label} 과목을 등록해주세요."
    targets = normalize_target_classes(target_class)
    if targets:
        if info is None:
            mine = "(명단에 없는 학생)"
        elif subj_key:
            mine = info["classes"][subj_key] or "(반 미배정)"
        else:
            mine = ", ".join(info["all_classes"]) or "(반 미배정)"
        where = f"{subj_label} 반" if subj_label else "반"
        return (f"'{', '.join(targets)}' 반 학생만 응시할 수 있는 시험입니다. "
                f"('{student_name}' 학생의 {where}: {mine})")
    return "응시할 수 없는 시험입니다."


def with_subject_prefix(title: str, subject: str) -> str:
    """퀴즈/모의고사 제목 앞에 과목 표시를 붙인다. 이미 다른 과목 표시가 붙어 있으면
    (과목을 바꿔 수정한 경우) 떼어내고 새로 붙인다."""
    label = SUBJECTS[normalize_subject(subject)]["label"]
    t = (title or "").strip()
    for s in SUBJECTS.values():
        if t.startswith(f"[{s['label']}]"):
            t = t[len(f"[{s['label']}]"):].lstrip()
            break
    return f"[{label}] {t}"


# 💡 학생이 한 번 질문할 때마다 학원 자료를 통째로 실어 보내고 있었다. 자료가 50개면
#    질문 한 줄에 수십만 글자가 따라붙어, 질문 한 번의 사용료가 자료 양에 그대로
#    비례해 불어난다. 학생 수 × 질문 수만큼 곱해지므로 여기가 제일 크게 샌다.
#    ① 글자 수에 상한을 둔다 ② 명단을 5분간 기억해 같은 자료를 계속 다시 읽지 않는다
#    ③ 순서를 고정한다 — 앞부분이 매번 똑같아야 구글이 알아서 깎아 준다(프롬프트 캐시)
KNOWLEDGE_CHAR_BUDGET = 12000      # 대략 A4 6~7쪽 분량
KNOWLEDGE_CACHE_TTL = 300.0        # 5분
_knowledge_cache = {}              # {과목: (읽은시각, 자료목록)}
_guidelines_cache = {}             # {과목: (읽은시각, 원칙글)}


def invalidate_knowledge_cache():
    """자료나 답변 원칙을 고친 직후 — 다음 질문은 새로 읽어오게 한다."""
    _knowledge_cache.clear()
    _guidelines_cache.clear()


def _knowledge_rows(subject: str) -> list:
    now = time.time()
    hit = _knowledge_cache.get(subject)
    if hit and now - hit[0] < KNOWLEDGE_CACHE_TTL:
        return hit[1]
    rows = [d.to_dict() for d in db.collection("knowledge").stream()]
    rows = [r for r in rows if normalize_subject(r.get("subject")) == subject]
    rows.sort(key=lambda r: str(r.get("created_at", "")), reverse=True)
    _knowledge_cache[subject] = (now, rows)
    return rows


def build_safe_knowledge_context(subject: str = "korean") -> str:
    """학생 챗봇에 노출해도 안전한 자료만, 그 과목 것만 모은다 (정답/해설 필드 제외)."""
    if db is None:
        return ""
    subject = normalize_subject(subject)
    rows = _knowledge_rows(subject)
    out, used = [], 0
    for r in rows[:50]:
        piece = f"[{r.get('title')}] {r.get('content')}"
        if used + len(piece) > KNOWLEDGE_CHAR_BUDGET:
            # 남은 자리에 들어갈 만큼만 넣고 멈춘다 (한 자료가 통째로 잘려 나가는 것보다 낫다)
            room = KNOWLEDGE_CHAR_BUDGET - used
            if room > 200:
                out.append(piece[:room] + " …(이하 생략)")
            break
        out.append(piece)
        used += len(piece) + 1
    return "\n".join(out)


def get_ai_guidelines(subject: str = "korean") -> str:
    """원장님이 설정한 'AI 답변 원칙'(수업 방식/설명 스타일 지침)을 과목별로 가져온다.
    💡 질문마다 다시 읽던 것을 5분간 기억한다 — 좀처럼 바뀌지 않는 글이다."""
    if db is None:
        return ""
    subject = normalize_subject(subject)
    now = time.time()
    hit = _guidelines_cache.get(subject)
    if hit and now - hit[0] < KNOWLEDGE_CACHE_TTL:
        return hit[1]

    text = ""
    doc = db.collection("settings").document(f"ai_guidelines_{subject}").get()
    if doc.exists:
        text = doc.to_dict().get("text", "")
    elif subject == "korean":
        # 과목 구분이 생기기 전에 적어둔 원칙은 국어 원칙으로 그대로 이어받는다.
        legacy = db.collection("settings").document("ai_guidelines").get()
        if legacy.exists:
            text = legacy.to_dict().get("text", "")
    _guidelines_cache[subject] = (now, text)
    return text


@app.post("/api/chat")
async def chat_with_ai(
    request: Request,
    prompt: str = Form(...),
    subject: str = Form("korean"),
    school: str = Form("미상"),
    grade: str = Form("미상"),
    student_name: str = Form("미상"),
    files: Optional[List[UploadFile]] = File(None),
):
    subj_key = normalize_subject(subject)
    subj = SUBJECTS[subj_key]
    check_rate_limit(request, f"chat_{subj_key}", max_calls=15, window_seconds=60)

    # 💡 국어를 듣는 학생과 수학·영어를 듣는 학생은 구분되어야 한다.
    #    화면에서 숨겨도 요청을 직접 보내면 우회될 수 있으니, 서버에서 학생 명단의
    #    실제 수강 과목을 다시 확인한다(클라이언트가 보낸 값은 신뢰하지 않음).
    allowed = await asyncio.to_thread(student_subjects, student_name)
    if allowed is not None and subj_key not in allowed:
        return {
            "success": False,
            "reply": f"아직 {subj['label']} 수업에 등록되어 있지 않아 {subj['persona']}를 이용할 수 없어요. {subj['label']}에 등록하면 이 AI를 포함한 다양한 학습 프로그램을 이용할 수 있으니, 선생님께 등록을 문의해주세요!",
            "detail": "not_enrolled",
        }

    send_telegram_message(f"💬 [질문 알림]\n{student_name} 학생이 {subj['persona']}에게 질문을 남겼습니다.\n\nQ: {prompt}")

    # 💡 예전에는 아래 준비 과정(자료 조회, 프롬프트 조립, 파일 읽기)이 try 밖에
    # 있어서, 여기서 뭐가 하나라도 실패하면 전역 오류 처리기가 "서버 처리 중 오류가
    # 발생했습니다"라는 뭉뚱그린 500 오류로만 돌려줘 원인을 전혀 알 수 없었다.
    # 이제 이 함수의 준비 과정과 AI 호출을 통째로 하나의 try로 묶어서, 어디서
    # 실패하든 실제 원인이 화면에 그대로 나오게 한다.
    try:
        knowledge_base = await asyncio.to_thread(build_safe_knowledge_context, subject)
        ai_guidelines = await asyncio.to_thread(get_ai_guidelines, subject)

        has_images = bool(files) and any(f.filename for f in files)
        # 💡 수학은 사진 속 수식(분수, 지수, 루트, 그리스 문자, 손글씨 등)을 한 글자라도
        # 잘못 읽으면 완전히 다른 문제가 돼버린다. 이미지가 있을 때는 "먼저 보이는 대로
        # 정확히 옮겨 적고, 그다음에 풀라"고 못 박아서 대충 짐작해 답하는 것을 막는다.
        # 채팅창이 이제 KaTeX으로 LaTeX 수식을 실제로 그려주므로($...$는 줄 안에,
        # $$...$$는 독립된 줄에 쓰면 분수·제곱근·지수가 교과서처럼 그려진다),
        # 억지로 캐럿(^)이나 슬래시로 풀어쓰게 하지 않고 정식 LaTeX을 쓰게 한다.
        math_image_note = ""
        if subj_key == "math":
            math_image_note = """

[수식 표기 방법 — 반드시 지킬 것]
이 채팅창은 LaTeX 수식을 실제 기호(분수, 제곱근, 지수 등)로 그려줍니다.
수식은 반드시 LaTeX 문법으로 쓰고, 줄 안에 섞인 수식은 $...$ 로, 독립된 한 줄을
차지하는 수식(중요한 식이나 최종 답)은 $$...$$ 로 감싸세요.
예: 분수는 $\\frac{1}{4}$, 지수는 $9^{\\frac{1}{4}}$, 제곱근은 $\\sqrt{3}$,
곱셈은 $\\times$, 극한은 $\\lim_{h \\to 0}$, 시그마는 $\\sum_{k=1}^{4}$,
구간별 함수는 $$f(x) = \\begin{cases} 3x-2 & (x < 1) \\\\ x^2-3x+a & (x \\ge 1) \\end{cases}$$
처럼 정상적인 LaTeX 문법을 그대로 쓰면 됩니다. 수식이 아닌 설명 글은 평소처럼
자연스러운 한국어 문장으로 쓰세요.

[풀이가 여러 단계로 이어질 때 구성 방법]
- 풀이 과정이 두세 단계를 넘어가면, "1. OOO 구하기", "2. OOO의 관계" 처럼
  단계마다 짧은 소제목을 붙여 구간을 나누세요(소제목은 **굵게** 표시).
- 각 단계 안에서는 [식 제시] → [그 식이 왜 성립하는지 한두 줄 설명] → [다음 식]
  순서로, 계산 과정을 건너뛰지 말고 이어가세요.
- 마지막에 구한 핵심 결과(최종 답이나 그 문제의 핵심 식)는 $$\\boxed{...}$$ 로
  감싸서 한눈에 띄게 표시하세요."""
            if has_images:
                math_image_note += """

[사진이 첨부되었을 때 반드시 지킬 것]
1. 답을 하기 전에, 사진 속 수식과 숫자를 빠짐없이 정확하게(위 표기법으로) 옮겨 적으세요
   (분수는 분자/분모를 각각, 지수·아래첨자·루트·시그마·적분 기호·그리스 문자까지
   놓치지 말고, 읽은 그대로 먼저 옮겨 적으세요).
2. 글씨가 흐리거나 겹쳐서 확실하지 않은 부분이 있으면, 짐작해서 넘어가지 말고
   "이 부분이 OOO인지 XXX인지 확실하지 않다"고 먼저 말하고, 가장 그럴듯한 해석으로
   풀이하되 그 사실을 학생에게 알려주세요.
3. 사진에 문제가 여러 개 보이고 학생이 어떤 문제인지 말하지 않았다면, 모든 문제를
   한꺼번에 풀지 말고 먼저 "사진에 문제가 여러 개 있는데 몇 번 문제가 궁금해?"처럼
   되물어서 원하는 문제 하나에만 집중하세요. 학생이 이미 번호나 내용을 콕 짚었다면
   바로 그 문제만 풀어주세요.
4. 그 문제만 옮겨 적은 뒤, 풀이 과정을 단계별로 보여주고 답을 제시하세요."""

        system_prompt = f"""당신은 로지에듀 {subj['role']} AI 튜터 '{subj['persona']}'입니다.
아래 [원장님 답변 원칙]이 있다면 그 방식과 관점을 최우선으로 따라서 설명하세요.
그 다음으로 [학원 누적 자료]를 참고하여 다정하고 명쾌하게 답변하세요.
만약 학생이 묻는 내용이 자료에 없더라도, {subj['label']} 전문가로서의 지식을 활용해 {subj['expertise']}을 친절하게 설명해 주세요. "자료에 없어서 모른다"는 말은 절대 하지 마세요.
단, 모의고사나 퀴즈의 정답을 직접적으로 물어볼 때는 정답 대신 힌트만 제공하세요.
답변은 너무 길고 formal하게 늘어놓지 말고, 채팅으로 대화하듯 간결하고 이해하기 쉽게 답하세요.{math_image_note}

[원장님 답변 원칙]
{ai_guidelines or f"(설정된 원칙 없음 - 일반적인 {subj['label']} 교육 원칙에 따라 설명)"}

[학원 누적 자료]
{knowledge_base}

[학생 질문]
{prompt}"""

        contents = [system_prompt]
        if files:
            for f in files:
                if f.filename:
                    file_bytes = await f.read()
                    contents.append({"mime_type": f.content_type or "application/octet-stream", "data": file_bytes})

        # 💡 사진 속 수식을 읽어내는 건 빠른(저렴한) 모델이 자주 틀린다 — 수학 + 사진일 때만
        # 정밀한(비싼) 모델을 쓴다. 그 외(텍스트 질문, 국어·영어)는 기존처럼 빠른 모델 그대로.
        use_quality_model = subj_key == "math" and has_images
        response = await asyncio.to_thread(safe_generate, contents, False, use_quality_model)
        # 💡 질문에는 포인트를 주지 않는다. 포인트를 받으려고 아무 말이나 물어보는
        #    일이 생기고, 그건 공부가 아니다. 대신 틀린 문제를 끝까지 고쳤을 때 준다.
        return {"success": True, "reply": response.text, "level_up": None}
    except Exception as e:
        # 💡 예전엔 무슨 오류든 "AI 응답 지연"으로만 뭉뚱그려서 원인 파악이 불가능했음.
        # 실제 예외 메시지(모델 단종, 레이트리밋 등)를 그대로 보여주도록 수정.
        return {"success": False, "reply": f"AI 응답 실패\n{friendly_ai_error(e)}"}


@app.post("/api/essay/grade")
async def grade_essay(
    request: Request,
    school: str = Form(""),
    grade: str = Form(""),
    student_name: str = Form(""),
    topic: str = Form(...),
    file: UploadFile = File(...),
):
    check_rate_limit(request, "essay_grade", max_calls=8, window_seconds=60)
    send_telegram_message(f"✍️ [논술 제출 알림]\n{student_name} 학생이 '{topic}' 논술을 제출했습니다.")
    file_bytes = await file.read()
    ai_guidelines = await asyncio.to_thread(get_ai_guidelines)
    prompt = f"""다음은 학생이 작성한 논술/요약문입니다. 논제: {topic}
이 글을 분석하고, 빨간펜 선생님처럼 다정하지만 예리하게 칭찬과 개선점, 첨삭 피드백을 HTML 형식으로 작성해주세요.

[원장님 답변/채점 원칙 - 최우선으로 반영]
{ai_guidelines or "(설정된 원칙 없음 - 일반적인 논술 첨삭 기준에 따라 평가)"}"""

    try:
        # 💡 비용 절감: 논술 첨삭도 빠른(저렴한) 모델 사용. pro 모델은 '문제 출제'에만 적용
        response = await asyncio.to_thread(safe_generate, [prompt, {"mime_type": file.content_type, "data": file_bytes}], False)
        lvl_up = None
        if db is not None:
            file_url = await asyncio.to_thread(save_bytes, file_bytes, file.filename, "homeworks", file.content_type)
            await asyncio.to_thread(
                lambda: db.collection("reports").add(
                    {
                        "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "student_name": student_name,
                        "school": school,
                        "grade": grade,
                        "task_name": topic,
                        "type": "논술 첨삭",
                        "score": "완료",
                        "file_url": file_url,
                    }
                )
            )
        # 논술 첨삭에도 포인트를 주지 않는다 (위 질문과 같은 까닭)
        return {"success": True, "feedback": response.text, "level_up": None}
    except Exception as e:
        return {"success": False, "detail": f"첨삭 처리 중 오류 발생: {e}"}


# ─────────────────────────────────────────────────────────
# 관리자 - 시험
# ─────────────────────────────────────────────────────────
@app.post("/api/admin/exam")
async def create_exam(
    title: str = Form(...),
    objective: str = Form(""),
    exam_data: str = Form(...),
    video_url: str = Form(""),
    explanation_text: str = Form(""),
    explanations: str = Form(""),
    subject: str = Form("korean"),
    target_class: str = Form(""),
    # 💡 여러 반을 고를 수 있다. 쉼표로 이어 보낸다. 비우면 전체 대상.
    target_classes: str = Form(""),
    file: Optional[UploadFile] = File(None),
    ans_file: Optional[UploadFile] = File(None),
    _: bool = Depends(verify_admin),
):
    if db is None:
        return {"success": False, "detail": "DB 오류"}

    try:
        json.loads(exam_data)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="exam_data 형식이 올바르지 않습니다.")

    pdf_url, ans_pdf_url = "", ""
    if file and file.filename:
        pdf_url = await asyncio.to_thread(save_bytes, await file.read(), file.filename, "exams", file.content_type)
    if ans_file and ans_file.filename:
        ans_pdf_url = await asyncio.to_thread(save_bytes, await ans_file.read(), ans_file.filename, "exams", ans_file.content_type)

    # 💡 문서 id는 화면/제출 요청이 그대로 쓰는 제목(과목 접두어 포함)과 같아야 한다.
    subj_key = normalize_subject(subject)
    title = with_subject_prefix(title, subj_key)
    safe_title = sanitize_doc_id(title)
    tclasses = normalize_target_classes(target_classes, target_class)
    prev = await asyncio.to_thread(lambda: db.collection("exams").document(safe_title).get())
    is_new = not prev.exists
    created_at = (prev.to_dict() or {}).get("created_at") if prev.exists else None
    created_at = created_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    await asyncio.to_thread(
        lambda: db.collection("exams").document(safe_title).set(
            {
                "title": title,
                "subject": subj_key,
                "target_classes": tclasses,
                "objective": objective,
                "exam_data": exam_data,
                "pdf_url": pdf_url,
                "ans_pdf_url": ans_pdf_url,
                "video_url": video_url,
                "explanation_text": explanation_text,
                # 문항별 해설 — 학생이 채점 결과에서 번호를 눌러 바로 볼 수 있다
                "explanations": parse_explanation_map(explanations),
                "created_at": created_at,
            }
        )
    )
    know_content = "\n\n".join(t for t in (objective, explanation_text) if t.strip())
    if know_content:
        await asyncio.to_thread(sync_knowledge_from_source, f"exam_{safe_title}", f"[모의고사] {title}", know_content, subj_key, "exam")
    if is_new:
        await asyncio.to_thread(
            send_push_to_audience, subj_key, tclasses, "새 모의고사",
            f"'{title}' 모의고사가 열렸어요. 응시해보세요!", "/#prog-classroom", "exam")
        kakao_new_post("모의고사", title, "", subj_key, tclasses)
    return {"success": True, "title": title, "is_new": is_new}


class ExamFileDeleteReq(BaseModel):
    title: str
    which: str = "pdf"       # pdf(시험지) | ans(해답지) | video(영상)


@app.post("/api/admin/exam/file/delete", dependencies=[Depends(verify_admin)])
def delete_exam_file(req: ExamFileDeleteReq):
    """모의고사에 붙여둔 파일을 떼어낸다 — 잘못 올렸을 때 시험 자체를 지우지 않고 파일만."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    field = {"pdf": "pdf_url", "ans": "ans_pdf_url", "video": "video_url"}.get(req.which)
    if not field:
        return {"success": False, "detail": "어떤 파일을 뗄지 알 수 없습니다."}
    ref = db.collection("exams").document(sanitize_doc_id(req.title))
    doc = ref.get()
    if not doc.exists:
        return {"success": False, "detail": "그런 모의고사가 없습니다."}
    if not (doc.to_dict() or {}).get(field):
        return {"success": False, "detail": "이미 비어 있습니다."}
    ref.set({field: ""}, merge=True)
    return {"success": True, "which": req.which}


def strip_exam_answers(exam: dict) -> dict:
    """학생에게 보내기 전에 exam_data 안 문항에서 정답(ans)만 지우고, 그 자리가
    객관식인지 단답형인지만 남긴다(OMR 화면에 알맞은 입력칸을 그리는 용도)."""
    out = dict(exam)
    try:
        data = json.loads(exam.get("exam_data") or "{}")
        for q in (data.get("questions") or []):
            q["qtype"] = slot_kind(q.get("ans", ""))
            q.pop("ans", None)
        out["exam_data"] = json.dumps(data, ensure_ascii=False)
    except Exception:
        pass
    return out


@app.get("/api/exams")
def get_exams(student_name: str = ""):
    if db is None:
        return {"success": False, "exams": []}
    rows = [{"id": d.id, **d.to_dict()} for d in db.collection("exams").order_by("created_at", direction=firestore.Query.DESCENDING).stream()]
    if student_name:
        rows = [e for e in rows if task_visible_to_student(e.get("subject", "korean"), task_target_classes(e), student_name)]
        rows = [strip_exam_answers(e) for e in rows]
    return {"success": True, "exams": rows}


@app.delete("/api/admin/exam/{title}")
def delete_exam(title: str, _: bool = Depends(verify_admin)):
    if db:
        db.collection("exams").document(title).delete()
        delete_synced_knowledge(f"exam_{sanitize_doc_id(title)}")
    return {"success": True}


class ExamSubmitRequest(BaseModel):
    school: str
    grade: str
    student_name: str
    title: str
    answers: list


@app.post("/api/admin/extract_quiz", dependencies=[Depends(verify_admin)])
async def extract_quiz(files: List[UploadFile] = File(...)):
    """문제지를 찍거나 캡처한 이미지, 또는 PDF에서 객관식 문항을 읽어낸다.
    퀴즈를 낼 때 문제와 보기를 하나하나 타이핑하지 않아도 되도록 추가."""
    parts = []
    for f in files:
        if not f.filename:
            continue
        raw = await f.read()
        if not raw:
            continue
        name = f.filename.lower()
        if name.endswith(".pdf"):
            # PDF는 페이지를 그림으로 바꿔 넘긴다 (표·기호가 많아 글자만 뽑으면 어긋난다)
            try:
                doc = fitz.open(stream=raw, filetype="pdf")
                for page in doc[:8]:
                    pix = page.get_pixmap(dpi=150)
                    parts.append({"mime_type": "image/png", "data": pix.tobytes("png")})
                doc.close()
            except Exception as e:
                return {"success": False, "detail": f"PDF를 읽지 못했습니다: {e}"}
        else:
            cdata, ctype = compress_image_for_ai(raw, f.content_type or "image/png")
            parts.append({"mime_type": ctype, "data": cdata})

    if not parts:
        return {"success": False, "detail": "읽을 수 있는 파일이 없습니다. 이미지나 PDF를 올려주세요."}

    prompt = """첨부된 자료는 객관식 문제지입니다. 여기 실린 문항을 모두 읽어내세요.

[반드시 지킬 것]
- 오직 JSON만 출력하세요. 설명, 인사말, 코드블록 표시(```)를 절대 붙이지 마세요.
- 형식:
{"questions":[{"q_text":"문제 내용","bogi":"<보기> 상자 안의 글","options":["선택지1","선택지2","선택지3","선택지4","선택지5"],"answer":3,"score":10}]}
- q_text에는 문항 번호를 빼고 발문만 적으세요.
- bogi에는 그 문항에 딸린 <보기> 상자 안의 내용을 그대로 옮기세요. 상자가 없으면 빈 문자열("")로 두세요. <보기>라는 글자 자체는 빼고 안의 내용만 담습니다.
- options는 보기를 순서대로 담되, ①②③④⑤ 같은 번호 기호는 빼고 내용만 적으세요.
- 보기가 5개보다 적으면 있는 만큼만 담고, 빈 칸을 지어내지 마세요.
- answer는 정답 보기의 번호(1~5)입니다. 자료에 정답이 표시되어 있지 않으면 null로 두세요. 절대 추측하지 마세요.
- score는 배점입니다. 자료에 배점이 적혀 있으면 그 숫자를, 없으면 2를 쓰세요.
- 서술형·주관식 문항은 건너뛰세요. 객관식만 담습니다.
- 자료가 여러 장이면 모두 합쳐 하나의 JSON으로 만드세요. 같은 문항이 두 번 들어가지 않게 하세요."""

    try:
        resp = await asyncio.to_thread(lambda: safe_generate([prompt] + parts))
        text = (resp.text or "").strip()
    except Exception as e:
        return {"success": False, "detail": f"문제를 읽지 못했습니다: {str(e)}"}

    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {"success": False, "detail": "문항을 찾지 못했습니다. 문제와 보기가 또렷하게 보이는 자료인지 확인해주세요."}
    try:
        parsed = json.loads(match.group(0))
    except ValueError:
        return {"success": False, "detail": "읽어낸 내용을 정리하지 못했습니다. 조금 더 선명한 자료로 다시 시도해주세요."}

    questions, no_answer = [], 0
    for q in (parsed.get("questions") or []):
        q_text = str(q.get("q_text", "") or "").strip()
        if not q_text:
            continue
        opts = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()]
        if len(opts) < 2:
            continue
        opts = (opts + ["", "", "", "", ""])[:5]

        ans = q.get("answer")
        try:
            ans = int(ans)
            if not (1 <= ans <= 5) or not opts[ans - 1]:
                ans = None
        except (TypeError, ValueError):
            ans = None
        if ans is None:
            no_answer += 1

        try:
            score = int(q.get("score", 10))
        except (TypeError, ValueError):
            score = 10

        questions.append({"q_text": q_text[:500],
                          "bogi": str(q.get("bogi", "") or "").strip()[:2000],
                          "options": opts,
                          "answer": ans, "score": max(1, min(100, score))})
        if len(questions) >= 60:
            break

    if not questions:
        return {"success": False, "detail": "객관식 문항을 찾지 못했습니다. 문제와 보기가 함께 보이는 자료여야 합니다."}

    return {"success": True, "questions": questions, "count": len(questions),
            "no_answer": no_answer, "pages": len(parts)}


@app.post("/api/admin/extract_answers_image", dependencies=[Depends(verify_admin)])
async def extract_answers_image(files: List[UploadFile] = File(...)):
    """정답표를 찍거나 캡처한 이미지에서 문항별 정답을 읽어낸다.
    해답지를 PDF로 만들어 올리는 것이 번거롭다는 요청으로 추가 — 화면을 캡처해
    그대로 붙여넣으면 된다. 여러 장을 한 번에 올려도 합쳐서 읽는다."""
    parts = []
    for f in files:
        if not f.filename:
            continue
        raw = await f.read()
        if raw:
            cdata, ctype = compress_image_for_ai(raw, f.content_type or "image/png")
            parts.append({"mime_type": ctype, "data": cdata})
    if not parts:
        return {"success": False, "detail": "이미지를 찾지 못했습니다."}

    # 💡 해설도 '이 한 번의 호출'에서 같이 받아온다. 따로 부르면 사용료가 두 배가 된다.
    prompt = """첨부된 이미지는 시험의 정답표 또는 해설지입니다.
문항 번호와 그 문항의 정답을 모두 읽어내고, 해설이 적혀 있으면 해설도 함께 읽어내세요.

[반드시 지킬 것]
- 오직 JSON만 출력하세요. 설명, 인사말, 코드블록 표시(```)를 절대 붙이지 마세요.
- 형식: {"answers": {"1": 3, "2": 5, "3": "3/4", "4": "2x+1"}, "explanations": {"1": "...", "2": "..."}}
- answers 의 키는 문항 번호를 큰따옴표로 감싼 문자열입니다.
- 객관식(①~⑤ 중 고르는 문항)의 값은 1~5 사이의 정수입니다. ①②③④⑤ 같은 원문자는 1,2,3,4,5로 바꾸세요.
- 단답형(숫자 · 분수 · 식 · 낱말을 쓰는 문항)의 값은 문자열로 그대로 적으세요.
  분수는 "3/4", 대분수는 "1 1/2", 소수는 "0.75", 음수는 "-2", 식은 "2x+1", 거듭제곱은 "x^2", 제곱근은 "√3" 처럼 적으세요.
  답이 여러 개인 단답형은 "x=1, x=3" 처럼 쉼표로 이으세요.
- 이미지에 보이지 않는 문항은 아예 넣지 마세요. 추측해서 채우지 마세요.
- explanations 에는 이미지에 실제로 적혀 있는 해설 문장을 그대로 옮겨 적으세요.
  해설이 없는 문항은 넣지 마세요. 없는 해설을 지어내지 마세요.
- 해설은 문항당 400자를 넘기지 말고, 넘치면 핵심만 간추리세요.
- 이미지가 여러 장이면 모두 합쳐서 하나의 JSON으로 만드세요."""

    try:
        resp = await asyncio.to_thread(lambda: safe_generate([prompt] + parts))
        text = (resp.text or "").strip()
    except Exception as e:
        return {"success": False, "detail": f"이미지 분석 실패: {friendly_ai_error(e)}"}

    # 코드블록이나 앞뒤 군말이 섞여 와도 JSON 덩어리만 뽑아낸다
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {"success": False, "detail": "정답을 읽지 못했습니다. 번호와 정답이 또렷하게 보이는 이미지인지 확인해주세요."}

    try:
        parsed = json.loads(match.group(0))
    except ValueError:
        return {"success": False, "detail": "정답을 읽지 못했습니다. 조금 더 선명한 이미지로 다시 시도해주세요."}

    raw_answers = parsed.get("answers", parsed) or {}
    answers = {}
    for k, v in (raw_answers.items() if isinstance(raw_answers, dict) else []):
        try:
            num = int(str(k).strip())
        except (TypeError, ValueError):
            continue
        if num < 1:
            continue
        text_v = str(v if v is not None else "").strip()
        for i, ch in enumerate("①②③④⑤"):
            text_v = text_v.replace(ch, str(i + 1))
        if not text_v:
            continue
        # 객관식 번호는 정수로, 분수 · 식 · 낱말은 글자 그대로(최대 길이만 자른다).
        # 분수 3/4 가 '3번 또는 4번'으로 읽히지 않게 '=' 를 붙여 둔다(is_choice_combo).
        if text_v in ("1", "2", "3", "4", "5"):
            answers[str(num)] = int(text_v)
        else:
            text_v = text_v[:ANSWER_MAX_CHARS]
            answers[str(num)] = ("=" + text_v) if is_choice_combo(text_v) else text_v

    explanations = parse_explanation_map(parsed.get("explanations"))

    if not answers and not explanations:
        return {"success": False, "detail": "이미지에서 문항 번호와 정답을 찾지 못했습니다."}

    # 💡 예전에는 읽은 해설을 돌려주지 않아, 해설 창에서 캡처를 붙여도 '해설을 찾지 못했다'고만 나왔다.
    return {"success": True, "answers": answers, "explanations": explanations, "count": len(answers),
            "max_no": max([int(k) for k in answers] + [int(k) for k in explanations if str(k).isdigit()] or [0])}


EXPLAIN_PDF_PAGES_PER_CALL = 2     # 해설지 PDF는 2쪽씩 나눠 동시에 읽는다(2026-12-03: 3 → 2 — 조각이 작을수록 한 조각이 빨리 끝난다)


# 💡 2026-12-03: 100초 · 170초로 두었더니 AI 가 한 조각에 100초 넘게 걸리는 날에는 전부 '504 Deadline expired'로
#    실패했다(예전엔 느려도 끝까지 읽었다). 화면에 [기다리지 않고 계속하기]가 있으니 넉넉히 기다린다.
EXPLAIN_PART_SECONDS = 280     # 해설지 한 조각을 AI 가 읽는 데 기다리는 최대 시간(초)
EXPLAIN_TOTAL_SECONDS = 290    # 해설지 전체를 기다리는 최대 시간(초) — 넘으면 읽은 것까지만


async def gather_within(coros: list, seconds: float) -> list:
    """모두 돌리되 seconds 가 지나면 끝난 것만 결과로, 못 끝낸 것은 TimeoutError 로 돌려준다(순서 그대로)."""
    tasks = [asyncio.ensure_future(c) for c in coros]
    if not tasks:
        return []
    done, pending = await asyncio.wait(tasks, timeout=seconds)
    for t in pending:
        t.cancel()
    out = []
    for t in tasks:
        if t in pending:
            out.append(asyncio.TimeoutError("해설지 조각을 제한 시간 안에 읽지 못했습니다."))
        elif t.exception() is not None:
            out.append(t.exception())
        else:
            out.append(t.result())
    return out


def split_pdf_for_ai(raw: bytes, pages_per_part: int = EXPLAIN_PDF_PAGES_PER_CALL, first_page: int = 0) -> list:
    """긴 PDF를 몇 쪽씩 나눈 작은 PDF 목록으로. 못 나누면 원본 하나.
    first_page: 이 쪽(0부터)부터만 나눈다 — 문제 + 해설이 한 파일이면 해설 쪽부터(explain_pages)."""
    try:
        src = fitz.open(stream=raw, filetype="pdf")
    except Exception:
        return [raw]
    try:
        first_page = first_page if 0 < first_page < src.page_count else 0
        if first_page == 0 and src.page_count <= pages_per_part:
            return [raw]
        parts = []
        for start in range(first_page, src.page_count, pages_per_part):
            out = fitz.open()
            out.insert_pdf(src, from_page=start, to_page=min(start + pages_per_part, src.page_count) - 1)
            parts.append(out.tobytes())
            out.close()
        return parts
    finally:
        src.close()


def merge_explain_items(results: list) -> dict:
    """나눠 읽은 결과를 번호대로 합친다. 쪽 경계에서 같은 번호가 두 번 나오면 해설을 이어 붙인다."""
    out = {}
    for res in results:
        for no, row in (res or {}).items():
            cur = out.get(no)
            if not cur:
                out[no] = dict(row)
                continue
            if row.get("detail") and row["detail"] not in cur.get("detail", ""):
                cur["detail"] = (cur.get("detail", "") + "\n" + row["detail"]).strip()
            for f in ("summary", "tag", "answer"):
                if not cur.get(f) and row.get(f):
                    cur[f] = row[f]
    return dict(sorted(out.items(), key=lambda kv: int(kv[0])))


@app.post("/api/admin/extract_explanations", dependencies=[Depends(verify_admin)])
async def extract_explanations(files: List[UploadFile] = File(default=[]), text: str = Form(""),
                               known_tags: str = Form("")):
    """해설 창 · 과제 만들기: 해설지 사진 · 캡처 · PDF 또는 붙여넣은 해설지 글에서
    문항별 자세한 해설 · 요약 해설 · 유형 · 정답을 한 번에 읽는다.

    💡 해설을 한 칸씩 손으로 넣기가 너무 불편하다는 요청. 캡처 여러 장, PDF, 글 통째로 모두 받는다.
       정답표가 없는 해설만 있는 캡처도 읽는다(예전 정답표 읽기는 정답이 없으면 실패했다).
    💡 2026-11-13: 해설지 PDF 통째로는 해설이 하나도 안 들어갔다 — 문항이 많으면 AI 답이 중간에
       끊겨 읽을 수 없었다. PDF는 3쪽씩 나눠 동시에 읽고 합치며, 끊긴 답도 읽은 문항까지는 살린다."""
    images, pdf_parts = [], []
    skipped_pages = 0
    local_results = []            # AI 없이 바로 읽은 PDF 들
    for f in files or []:
        if not f or not f.filename:
            continue
        raw = await f.read()
        if not raw:
            continue
        ctype = f.content_type or ""
        if f.filename.lower().endswith(".pdf") or raw[:5] == b"%PDF-":
            ctype = "application/pdf"
        if ctype == "application/pdf":
            # 💡 2026-12-03: 문제 + 해설이 한 파일이면 '정답과 해설' 쪽부터만 AI 에게 보여 준다(문제 쪽은 건너뜀)
            texts = await asyncio.to_thread(explain_pages.pdf_page_texts, raw, fitz)
            first = explain_pages.start_page(texts) if texts else 0
            # 💡 2026-12-03 원장님: 시험지를 올리면 정답이 바로 채워지던 것이 1~2분씩 걸리고 실패했다 —
            #    '3. 정답 ④ [유형] 해설' 처럼 모양이 일정한 해설지는 AI 를 부르지 않고 바로 읽는다(1초 · 무료).
            #    읽지 못하면({}) 아래에서 예전처럼 AI 가 읽는다.
            direct = await asyncio.to_thread(explain_local.read_pdf, raw, fitz, first)
            if direct:
                local_results.append(direct)
                continue
            if first:
                skipped_pages += first
            pdf_parts.extend(await asyncio.to_thread(split_pdf_for_ai, raw, EXPLAIN_PDF_PAGES_PER_CALL, first))
            continue
        if not ctype.startswith("image/"):
            continue
        cdata, ctype = compress_image_for_ai(raw, ctype)
        images.append({"mime_type": ctype, "data": cdata})
    body = (text or "").strip()
    if len(body) > 60000:
        body = body[:60000]
    if not images and not pdf_parts and not body:
        if local_results:
            result = merge_explain_items(local_results)
            return {"success": True, "items": result, "count": len(result), "parts": 0, "local": True,
                    "skipped_pages": 0}
        return {"success": False, "detail": "해설지 사진 · PDF를 올리거나 해설 글을 붙여넣어 주세요."}

    prompt = study_extras.explain_prompt(known_tags)
    # 한 번에 읽을 묶음: 사진 몇 장씩 · PDF 조각 하나씩 · 붙여넣은 글
    batches = [[{"mime_type": "application/pdf", "data": d}] for d in pdf_parts]
    for i in range(0, len(images), 4):
        batches.append(images[i:i + 4])
    if body:
        batches.append(["[해설지 글]\n" + body])

    # 💡 2026-12-03 원장님: 해설지를 읽는다는 화면에서 끝없이 기다렸다 — AI 가 한 조각에 답을 안 주면
    #    전체가 멈췄다. 조각마다 시간을 정하고(EXPLAIN_PART_SECONDS), 전체도 EXPLAIN_TOTAL_SECONDS 안에
    #    읽은 것까지만 돌려준다(못 읽은 조각은 알려 준다). 동시에 읽는 조각도 4 → 8.
    sem = asyncio.Semaphore(8)

    async def read_one(parts):
        async with sem:
            # 여러 조각이면 빠른 모델로, 한 조각뿐이면 지금처럼 꼼꼼한 모델로
            quality = len(batches) == 1
            resp = await asyncio.wait_for(asyncio.to_thread(
                lambda: safe_generate([prompt] + parts, prefer_quality=quality, timeout=EXPLAIN_PART_SECONDS)),
                EXPLAIN_PART_SECONDS + 10)
            return study_extras.parse_explain_reply((resp.text or "").strip())

    got = await gather_within([read_one(b) for b in batches], EXPLAIN_TOTAL_SECONDS)
    errors = [g for g in got if isinstance(g, Exception)]
    result = merge_explain_items(local_results + [g for g in got if isinstance(g, dict)])
    if not result:
        if errors:
            why = friendly_ai_error(errors[0]) if not isinstance(errors[0], asyncio.TimeoutError) else ""
            return {"success": False, "detail": "해설지 읽기 실패: " + (why or "AI가 제한 시간 안에 답하지 않았습니다. "
                    "잠시 뒤 다시 시도하거나, 해설지를 몇 쪽씩 나눠 올려 주세요. 파일은 첨부되어 있으니 그대로 배포해도 됩니다.")}
        return {"success": False, "detail": "해설을 찾지 못했습니다. 문항 번호와 해설 글이 또렷하게 보이는 PDF · 사진(또는 글)인지 확인해 주세요."}
    out = {"success": True, "items": result, "count": len(result), "parts": len(batches), "skipped_pages": skipped_pages}
    if errors:
        out["warning"] = f"{len(batches)}조각 중 {len(errors)}조각은 읽지 못했습니다. 빠진 번호는 직접 확인해 주세요."
    return out


@app.post("/api/exam/submit")
async def submit_exam(req: ExamSubmitRequest):
    if db is None:
        return {"success": False}

    existing = await asyncio.to_thread(
        lambda: list(
            db.collection("reports")
            .where("student_name", "==", req.student_name)
            .where("task_name", "==", req.title)
            .where("type", "==", "모의고사")
            .limit(1)
            .stream()
        )
    )
    허락 = await asyncio.to_thread(retry_allowed, "실시간 모의고사", req.title, req.student_name)
    if existing and not (허락 or is_preview(req.student_name)):
        return {"success": False, "detail": "이미 제출한 시험입니다."}

    doc = await asyncio.to_thread(lambda: db.collection("exams").document(req.title).get())
    data = doc.to_dict() if doc.exists else {}

    if not await asyncio.to_thread(task_visible_to_student, data.get("subject", "korean"), task_target_classes(data), req.student_name):
        reason = await asyncio.to_thread(task_visibility_denied_reason, data.get("subject", "korean"), task_target_classes(data), req.student_name)
        return {"success": False, "detail": reason}

    actual_score = 0
    wrongs = []
    unsures = []

    details = []
    mine = []          # 문항 순서 그대로의 내 답('-' 문항 자리도 지킨다)
    total_possible = 0
    if data:
        exam_data = json.loads(data.get("exam_data", "{}"))
        for i, q in enumerate(exam_data.get("questions", [])):
            student_ans = str(req.answers[i]).strip() if i < len(req.answers) else ""
            correct_ans = str(q.get("ans", "")).strip()
            mine.append(student_ans)
            # 답을 안 내도 되는 문항('-')은 총점에도, 오답에도, 문항별 결과에도 넣지 않는다.
            # 💡 예전에는 이 문항을 다른 열쇠 이름(is_ok)으로 결과에 넣어, 아래 정답 개수를
            #    셀 때(d["ok"]) 오류가 나서 '-' 문항이 있는 모의고사는 제출이 되지 않았다.
            if is_skip_slot(correct_ans):
                continue
            point = int(q.get("score", 0) or 0)
            total_possible += point
            is_unsure = student_ans == UNSURE_MARK
            is_ok = bool(student_ans) and not is_unsure and answer_matches(student_ans, correct_ans)
            if is_ok:
                actual_score += point
            else:
                wrongs.append(i + 1)
                if is_unsure:
                    unsures.append(i + 1)
            # 💡 학생이 제출 직후 "몇 점인지, 무엇을 틀렸는지"를 바로 보려면
            #    문항별 내 답/정답/배점이 필요해서 함께 돌려준다.
            details.append({
                "no": i + 1,
                "my": student_ans,
                "ans": correct_ans,
                "score": point,
                "ok": is_ok,
                "unsure": is_unsure,
                "blank": not student_ans and not is_unsure,
                "tier": str(q.get("tier", "") or ""),
            })

    await asyncio.to_thread(
        lambda: save_report(
            {
                "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "student_name": req.student_name,
                "school": req.school,
                "grade": req.grade,
                "task_name": req.title,
                "type": "모의고사",
                "score": actual_score,
                "wrongs": wrongs,
                "unsure": unsures,
                "total_score": total_possible,
                "question_count": len(details),
                "correct_count": sum(1 for d in details if d["ok"]),
                "mine": mine,
            }
        )
    )
    if 허락:
        await asyncio.to_thread(consume_retry_permission, "실시간 모의고사", req.title, req.student_name)
    # 💡 2026-11-26: 문항 유형(#유형)도 실어 보내 채점 결과에 '이번에 많이 틀린 부분'을 보여 준다
    ex_meta = await asyncio.to_thread(qmeta_for, "모의고사", req.title)
    for d in details:
        d["tag"] = str((ex_meta.get(str(d["no"])) or {}).get("tag", "") or "")
    exam_xp = XP_REWARD_EXAM_BASE + actual_score // 2  # 💡 고득점자가 지나치게 빨리 레벨업하지 않도록 점수 반영 비중을 절반으로 축소
    s_ref = db.collection("students").document(req.student_name)
    s_doc = await asyncio.to_thread(s_ref.get)
    old_xp = s_doc.to_dict().get("xp", 0) if s_doc.exists else 0
    lvl_up = level_up_info(old_xp, exam_xp)
    await asyncio.to_thread(
        lambda: add_xp(req.student_name, exam_xp)
    )
    return {
        "success": True,
        "score": actual_score,
        "total_score": total_possible,
        "wrongs": wrongs,
        "unsure": unsures,
        # 💡 제출 직후가 가장 잘 기억나는 때다. 문항을 눌러 바로 해설을 볼 수 있게 함께 보낸다.
        "explanations": parse_explanation_map(data.get("explanations")),
        "details": details,
        "correct_count": sum(1 for d in details if d["ok"]),
        "question_count": len(details),
        "question_stats": (await asyncio.to_thread(
            lambda: compute_question_stats(req.title, "모의고사")))["questions"],
        "video_url": data.get("video_url", ""),
        "explanation_text": data.get("explanation_text", ""),
        "level_up": lvl_up,
    }


# ─────────────────────────────────────────────────────────
# 관리자 - 학생별 모의고사 성적 분석
# (틀린 문제 / 난이도별 정답률 / 직전 시험 대비 변화)
# ─────────────────────────────────────────────────────────
# 문항 난이도(diff)는 실제 응시자 기준 정답률 구간으로 정의된다.
# a: 정답률 80~100 (하) — b: 65~79 (중) — c: 45~64 (상) — d: 20~44 (준킬러) — e: 0~19 (킬러)
DIFFICULTY_TIER_LABELS = {"a": "하", "b": "중", "c": "상", "d": "준킬러", "e": "킬러"}


def correct_rate_to_tier(correct_rate: float) -> str:
    """정답률(%)을 문항 난이도(a~e) 구간으로 변환."""
    if correct_rate >= 80:
        return "a"
    if correct_rate >= 65:
        return "b"
    if correct_rate >= 45:
        return "c"
    if correct_rate >= 20:
        return "d"
    return "e"


@app.get("/api/admin/exam_report/{student_name}")
def get_student_exam_report(student_name: str, _: bool = Depends(verify_admin)):
    if db is None:
        return {"success": False, "exams": []}

    try:
        # 💡 where() 두 개 + order_by()를 Firestore에 같이 요청하면 복합 색인이 없어
        # 쿼리가 실패한다. 정렬은 대신 아래에서 Python으로 처리해 색인 없이도 동작하게 함.
        report_docs = list(
            db.collection("reports")
            .where("student_name", "==", student_name)
            .where("type", "==", "모의고사")
            .stream()
        )
    except Exception as e:
        return {"success": False, "detail": f"성적 조회 실패: {e}", "exams": []}

    report_docs.sort(key=lambda r: str(r.to_dict().get("submitted_at") or ""))

    def _safe_int(v, default=0):
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    exam_cache: dict = {}

    def get_exam(title: str):
        if title not in exam_cache:
            doc = db.collection("exams").document(sanitize_doc_id(title)).get()
            exam_cache[title] = doc.to_dict() if doc.exists else None
        return exam_cache[title]

    results = []
    for r in report_docs:
        try:
            data = r.to_dict() or {}
            title = data.get("task_name") or ""
            wrongs = {_safe_int(w) for w in (data.get("wrongs") or [])}

            breakdown = {
                key: {"label": label, "total": 0, "correct": 0, "possible_score": 0, "wrong_nums": []}
                for key, label in DIFFICULTY_TIER_LABELS.items()
            }
            total_possible = 0

            exam = get_exam(title)
            if exam:
                try:
                    questions = json.loads(exam.get("exam_data") or "{}").get("questions", [])
                except Exception:
                    questions = []
                for i, q in enumerate(questions):
                    if not isinstance(q, dict):
                        continue
                    tier = q.get("diff", "a")
                    if tier not in breakdown:
                        tier = "a"
                    q_score = _safe_int(q.get("score"), 0)
                    breakdown[tier]["total"] += 1
                    breakdown[tier]["possible_score"] += q_score
                    total_possible += q_score
                    if (i + 1) in wrongs:
                        breakdown[tier]["wrong_nums"].append(i + 1)
                    else:
                        breakdown[tier]["correct"] += 1

            results.append({
                "title": title,
                "submitted_at": data.get("submitted_at") or "",
                "score": _safe_int(data.get("score"), 0),
                "total_possible": total_possible,
                "wrongs": sorted(wrongs),
                "breakdown": breakdown,
            })
        except Exception as e:
            print(f"exam_report: skip malformed report {r.id}: {e}")
            continue

    return {"success": True, "exams": results}


@app.post("/api/admin/exam/{title}/auto_difficulty")
async def auto_difficulty_from_photo(
    title: str,
    file: UploadFile = File(...),
    _: bool = Depends(verify_admin),
):
    """EBS 등에서 제공하는 오답률표 사진을 AI로 읽어, 해당 문항들의 난이도(diff)를
    실제 정답률 구간(a~e)으로 자동 반영한다. 사진에 없는 나머지 문항은 'a'(하)로 둔다."""
    if db is None:
        return {"success": False, "detail": "DB 오류"}

    safe_title = sanitize_doc_id(title)
    doc = await asyncio.to_thread(lambda: db.collection("exams").document(safe_title).get())
    if not doc.exists:
        return {"success": False, "detail": "해당 시험을 찾을 수 없습니다."}

    exam = doc.to_dict()
    try:
        exam_data = json.loads(exam.get("exam_data", "{}"))
    except Exception:
        return {"success": False, "detail": "시험 데이터 형식이 올바르지 않습니다."}

    questions = exam_data.get("questions", [])
    if not questions:
        return {"success": False, "detail": "이 시험에는 등록된 문항이 없습니다."}

    file_bytes = await file.read()
    prompt = """이 이미지는 모의고사/문제집의 오답률(정답률) 통계표입니다.
표에 나온 문항 번호와 오답률(%)을 정확히 읽어서, 다른 설명 없이 아래 형식의 JSON 배열만 출력하세요.

[{"number": 문항번호(정수), "wrong_rate": 오답률(0~100 사이 숫자, % 기호 없이)}, ...]

표에 나오지 않은 문항은 포함하지 마세요."""

    try:
        response = await asyncio.to_thread(
            safe_generate, [prompt, {"mime_type": file.content_type or "image/jpeg", "data": file_bytes}], False
        )
        raw = re.sub(r"^```(?:json)?|```$", "", response.text.strip(), flags=re.MULTILINE).strip()
        extracted = json.loads(raw)
        if not isinstance(extracted, list):
            raise ValueError("응답이 목록 형식이 아닙니다.")
    except Exception as e:
        return {"success": False, "detail": f"사진 분석에 실패했습니다: {e}"}

    applied = []
    for entry in extracted:
        try:
            num = int(entry.get("number"))
            wrong_rate = float(entry.get("wrong_rate"))
        except (TypeError, ValueError, AttributeError):
            continue
        if not (1 <= num <= len(questions)):
            continue
        correct_rate = max(0.0, min(100.0, 100.0 - wrong_rate))
        tier = correct_rate_to_tier(correct_rate)
        questions[num - 1]["diff"] = tier
        applied.append({"number": num, "wrong_rate": wrong_rate, "tier": tier, "tier_label": DIFFICULTY_TIER_LABELS[tier]})

    # 표에 없는 나머지 문항은 기본값 'a'(하)로 설정
    applied_nums = {a["number"] for a in applied}
    for i, q in enumerate(questions):
        if (i + 1) not in applied_nums:
            q["diff"] = "a"

    exam_data["questions"] = questions
    await asyncio.to_thread(
        lambda: db.collection("exams").document(safe_title).set(
            {"exam_data": json.dumps(exam_data, ensure_ascii=False)}, merge=True
        )
    )

    return {
        "success": True,
        "total_questions": len(questions),
        "applied": sorted(applied, key=lambda x: x["number"]),
        "default_count": len(questions) - len(applied),
    }


# ─────────────────────────────────────────────────────────
# 관리자 - 퀴즈
# ─────────────────────────────────────────────────────────
@app.post("/api/admin/quiz")
async def create_quiz(request: Request, _: bool = Depends(verify_admin)):
    if db is None:
        return {"success": False, "detail": "DB 오류"}
    req = await request.json()
    title = req.get("title")
    if not title or not str(title).strip():
        raise HTTPException(status_code=400, detail="퀴즈 제목은 필수입니다.")

    # 💡 문서 id(=제출/시작 API가 그대로 조회 키로 쓰는 문자열)는 화면에 보이는
    # 제목(과목 접두어 포함)과 항상 같아야 한다 — 접두어를 붙이기 전 제목으로 id를
    # 만들면, 학생이 실제로 보내는 값(접두어 붙은 제목)과 어긋나 퀴즈를 찾지 못한다.
    subject = normalize_subject(req.get("subject", "korean"))
    title = with_subject_prefix(title, subject)
    safe_title = sanitize_doc_id(title)

    # 오픈 일시: 원장님이 미리 여러 개 올려 두고, 정한 시각부터 학생이 풀게 한다 (비우면 바로 열림).
    # 예전 제목 문서를 지우기 전에 확인해야, 잘못 적었을 때 퀴즈가 사라지지 않는다.
    open_at = str(req.get("open_at") or "").strip()
    open_dt, close_dt = parse_kst_time(open_at), parse_kst_time(req.get("deadline"), end_of_day=True)
    if open_at and open_dt is None:
        raise HTTPException(status_code=400, detail="오픈 일시를 읽지 못했습니다.")
    if open_dt and close_dt and open_dt >= close_dt:
        raise HTTPException(status_code=400, detail="오픈 일시가 마감 일시보다 앞서야 합니다.")
    waiting = quiz_not_open(open_at)

    # 💡 수정하면서 제목을 바꾼 경우, 예전 이름의 퀴즈가 남아 둘 다 배포되어 버린다.
    #    또한 만든 날짜는 '예전 제목' 문서에서 이어받아야 한다 — 새 제목 문서는
    #    존재한 적이 없어 그냥 보면 늘 비어 있다(제목을 바꿀 때마다 만든 날짜가
    #    오늘로 리셋되던 문제). 이어받은 뒤 예전 제목 문서를 지운다.
    old_title = str(req.get("old_title", "") or "").strip()
    if old_title and sanitize_doc_id(old_title) != safe_title:
        old_doc = await asyncio.to_thread(lambda: db.collection("quizzes").document(sanitize_doc_id(old_title)).get())
        prev_data = old_doc.to_dict() if old_doc.exists else {}
        prev_existed = old_doc.exists
        await asyncio.to_thread(lambda: db.collection("quizzes").document(sanitize_doc_id(old_title)).delete())
    else:
        prev = await asyncio.to_thread(lambda: db.collection("quizzes").document(safe_title).get())
        prev_data = prev.to_dict() if prev.exists else {}
        prev_existed = prev.exists

    created_at = prev_data.get("created_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 고치기(제목을 바꿨든 안 바꿨든)에는 알림을 울리지 않는다
    is_new = prev_existed is False and not old_title
    tclasses = normalize_target_classes(req.get("target_classes"), req.get("target_class", ""))
    questions = req.get("questions", [])
    # 💡 '유형 연습 문제로만 쓰기': 퀴즈 목록에는 안 보이고, 매일 유형 문제에서만 나온다.
    practice_only = bool(req.get("practice_only"))
    await asyncio.to_thread(
        lambda: db.collection("quizzes").document(safe_title).set(
            {
                "title": title,
                "subject": subject,
                "target_classes": tclasses,
                "open_at": open_at,
                "deadline": req.get("deadline"),
                "time_limit": int(req.get("time_limit", 0)),
                # 열리기 전에는 AI 자료실에도 문항을 싣지 않는다 (처음 열릴 때 싣는다)
                "knowledge_pending": waiting,
                "questions": questions,
                "practice_only": practice_only,
                "created_at": created_at,
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    )
    invalidate_practice_pool()
    if is_new and not practice_only:
        await asyncio.to_thread(
            send_push_to_audience, subject, tclasses, "새 타임어택 퀴즈",
            f"'{title}' 퀴즈가 {deadline_label(open_at)}에 열려요. 그때 도전해보세요!" if waiting
            else f"'{title}' 퀴즈가 올라왔어요. 도전해보세요!", "/#prog-classroom", "quiz")
        kakao_new_post("타임어택 퀴즈", title,
                       (f"{deadline_label(open_at)} 열림" if waiting else deadline_label(req.get("deadline")) if req.get("deadline") else ""),
                       subject, tclasses)
    if waiting:
        # 💡 아직 열리지 않은 퀴즈의 문항을 AI가 미리 알면 학생이 물어서 캐낼 수 있다.
        #    (고치면서 오픈을 미룬 경우 이미 실어 둔 것도 내린다)
        await asyncio.to_thread(delete_synced_knowledge, f"quiz_{safe_title}")
        return {"success": True, "title": title}
    await asyncio.to_thread(sync_quiz_knowledge, safe_title, title, questions, subject)
    return {"success": True, "title": title}


def sync_quiz_knowledge(safe_title: str, title: str, questions: list, subject: str):
    # 💡 AI가 '이 퀴즈 몇 번 문제 이해가 안 돼요' 같은 질문을 받을 수 있으려면 문항
    # 내용을 알아야 한다. 다만 정답을 그대로 실으면 학생이 그걸 캐낼 수 있으니
    # (기존 knowledge 업로드의 '정답 필드 제외' 원칙과 동일하게) 문제·보기만 싣는다.
    circles = ["①", "②", "③", "④", "⑤"]
    know_lines = []
    for i, q in enumerate(questions):
        opts = [o for o in (q.get("options") or []) if o]
        opt_text = " ".join(f"{circles[j] if j < len(circles) else j+1}{o}" for j, o in enumerate(opts))
        know_lines.append(f"{i + 1}. {q.get('q_text', '')}\n{opt_text}".strip())
    know_content = "\n\n".join(l for l in know_lines if l)
    if know_content:
        sync_knowledge_from_source(f"quiz_{safe_title}", f"[퀴즈] {title}", know_content, subject, "quiz")


@app.post("/api/admin/quiz/image", dependencies=[Depends(verify_admin)])
async def upload_quiz_image(file: UploadFile = File(...)):
    """퀴즈 문항 하나에 붙일 그림(지문 캡처·도표 등)을 올린다."""
    if not file or not file.filename:
        return {"success": False, "detail": "파일이 없습니다."}
    raw = await file.read()
    if not raw:
        return {"success": False, "detail": "빈 파일입니다."}
    ctype = (file.content_type or "").lower()
    if not ctype.startswith("image/"):
        return {"success": False, "detail": "그림 파일만 붙일 수 있습니다."}
    try:
        url = save_bytes(raw, file.filename, "quiz", ctype)
    except HTTPException as e:
        return {"success": False, "detail": str(e.detail)}
    except Exception as e:
        return {"success": False, "detail": f"올리지 못했습니다: {e}"}
    return {"success": True, "url": url}


def strip_quiz_answers(quiz: dict) -> dict:
    """학생에게 보내기 전에 문항에서 정답만 지운다. 문항 유형은 그대로 둬야
    화면이 객관식/단답형/서술형에 맞는 입력칸을 그릴 수 있다."""
    out = dict(quiz)
    qs = []
    for q in (quiz.get("questions") or []):
        qc = dict(q)
        # 답이 둘인 문항은 '몇 개를 골라야 하는지'를 남겨야 학생이 답을 낼 수 있다.
        # 개수만 알려주므로 정답이 무엇인지는 드러나지 않는다.
        qc["pick"] = slot_pick_count(q.get("answer", ""))
        qc.pop("answer", None)
        qc.pop("explanation", None)   # 해설도 정답을 드러낼 수 있어 함께 지운다
        qc.pop("summary", None)       # 요약 해설 · 해설 영상도 마찬가지
        qc.pop("video", None)
        qs.append(qc)
    out["questions"] = qs
    return out


@app.get("/api/quizzes")
def get_quizzes(student_name: str = ""):
    if db is None:
        return {"success": False, "quizzes": []}
    rows = [{"id": d.id, **d.to_dict()} for d in db.collection("quizzes").order_by("created_at", direction=firestore.Query.DESCENDING).stream()]
    # 💡 student_name이 오면(학생 화면) 그 학생이 듣는 과목이 아니거나, 특정 반 전용으로
    # 지정된 퀴즈인데 그 반이 아니면 목록에서 아예 뺀다. 관리자 화면은 student_name 없이
    # 부르므로 전체가 그대로 보인다.
    if student_name:
        rows = [q for q in rows if not q.get("practice_only")
                and task_visible_to_student(q.get("subject", "korean"), task_target_classes(q), student_name)]
        # 💡 API 응답을 직접 열어봐도 정답이 보이면 안 된다 — 문항 유형만 남기고 지운다.
        rows = [strip_quiz_answers(q) for q in rows]
        # 💡 아직 열리지 않은 퀴즈는 목록에 '언제 열리는지'만 보여 주고 문항은 보내지 않는다.
        #    열린 뒤에는 /api/quiz/start 가 문항을 함께 돌려준다.
        if not is_preview(student_name):
            for q in rows:
                if quiz_not_open(q.get("open_at")):
                    q["question_count"] = len(q.get("questions") or [])
                    q["questions"] = []
                    q["locked"] = True
    return {"success": True, "quizzes": rows}


@app.delete("/api/admin/quiz/{title}")
def delete_quiz(title: str, _: bool = Depends(verify_admin)):
    if db:
        db.collection("quizzes").document(title).delete()
        delete_synced_knowledge(f"quiz_{sanitize_doc_id(title)}")
    return {"success": True}


class QuizStartReq(BaseModel):
    student_name: str
    title: str


# ─────────────────────────────────────────────────────────
# 퀴즈 재응시 요청
#   제한 시간을 넘겼거나 마감이 지나 못 푼 학생이 원장님께 부탁하고,
#   원장님이 허락하면 그 퀴즈를 한 번 더 볼 수 있다.
#   허락은 한 번만 쓴다 — 내고 나면 다시 잠긴다.
# ─────────────────────────────────────────────────────────
RETRY_REQ_COLL = "quiz_retry_requests"
RETRY_REASON_MAX = 200

# 다시 보게 해줄 수 있는 것들 — 기록에 남는 종류 이름 → 자료가 있는 저장소
RETRY_TARGETS = {
    "타임어택 퀴즈": "quizzes",
    "실시간 모의고사": "exams",
    "영어 단어 시험": "vocab_tests",
    "과제 제출": "homeworks",
}
# 기록(reports)에 적히는 이름이 위 이름과 다른 것이 하나 있다
RETRY_REPORT_TYPE = {"실시간 모의고사": "모의고사"}


def normalize_retry_kind(kind) -> str:
    k = str(kind or "").strip()
    return k if k in RETRY_TARGETS else "타임어택 퀴즈"


def retry_request_id(kind: str, title: str, student_name: str) -> str:
    return sanitize_doc_id(f"{normalize_retry_kind(kind)}__{title}__{student_name}")


def retry_request_doc(kind: str, title: str, student_name: str) -> dict:
    """이 학생의 이 과제물에 대한 요청. 없으면 빈 딕셔너리."""
    if db is None:
        return {}
    d = db.collection(RETRY_REQ_COLL).document(retry_request_id(kind, title, student_name)).get()
    return (d.to_dict() or {}) if d.exists else {}


def retry_allowed(kind: str, title: str, student_name: str) -> bool:
    """지금 이 학생이 허락을 받아 다시 볼 수 있는 상태인가."""
    r = retry_request_doc(kind, title, student_name)
    return r.get("status") == "granted" and not r.get("used")


def consume_retry_permission(kind: str, title: str, student_name: str):
    """제출까지 마쳤으면 허락을 다 쓴 것으로 표시한다."""
    if db is None or not retry_allowed(kind, title, student_name):
        return
    db.collection(RETRY_REQ_COLL).document(retry_request_id(kind, title, student_name)).set(
        {"used": True, "used_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}, merge=True)


class RetryRequestReq(BaseModel):
    student_name: str
    title: str
    kind: str = "타임어택 퀴즈"
    reason: str = ""


@app.post("/api/quiz/request_retry")
async def request_quiz_retry(req: RetryRequestReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name, title = req.student_name.strip(), req.title.strip()
    kind = normalize_retry_kind(req.kind)
    if not name or not title:
        return {"success": False, "detail": "학생 이름과 제목이 필요합니다."}

    doc = await asyncio.to_thread(
        lambda: db.collection(RETRY_TARGETS[kind]).document(title).get())
    if not doc.exists:
        return {"success": False, "detail": f"존재하지 않는 {kind}입니다."}

    cur = await asyncio.to_thread(retry_request_doc, kind, title, name)
    if cur.get("status") == "granted" and not cur.get("used"):
        return {"success": True, "status": "granted",
                "detail": "이미 허락을 받았습니다. 바로 풀 수 있어요."}
    if cur.get("status") == "pending":
        return {"success": True, "status": "pending",
                "detail": "이미 요청했습니다. 원장님이 확인하면 알려드릴게요."}

    payload = {
        "student_name": name, "title": title, "kind": kind,
        "reason": req.reason.strip()[:RETRY_REASON_MAX],
        "requested_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "pending", "used": False,
    }
    await asyncio.to_thread(
        lambda: db.collection(RETRY_REQ_COLL).document(retry_request_id(kind, title, name)).set(payload))
    send_telegram_message(
        f"🙋 [재응시 요청]\n{name} 학생이 '{title}' {kind}를 다시 보고 싶어합니다."
        + (f"\n사유: {payload['reason']}" if payload["reason"] else ""))
    return {"success": True, "status": "pending",
            "detail": "원장님께 요청했습니다. 허락하시면 알림으로 알려드릴게요."}


@app.get("/api/quiz/retry_status")
async def quiz_retry_status(student_name: str, title: str, kind: str = "타임어택 퀴즈"):
    """학생 화면이 '요청함 / 허락됨 / 거절됨' 을 보여주기 위해 묻는다."""
    r = await asyncio.to_thread(retry_request_doc, kind, title.strip(), student_name.strip())
    if not r:
        return {"success": True, "status": "none"}
    return {"success": True, "status": r.get("status", "none"),
            "used": bool(r.get("used")), "reason": r.get("reason", "")}


@app.get("/api/admin/quiz_requests", dependencies=[Depends(verify_admin)])
def list_quiz_requests(status: str = ""):
    if db is None:
        return {"success": False, "rows": []}
    rows = []
    for d in db.collection(RETRY_REQ_COLL).stream():
        r = d.to_dict() or {}
        if status and r.get("status") != status:
            continue
        rows.append({"id": d.id, **r})
    # 아직 답을 안 준 요청이 맨 위로, 그다음은 최근 것부터
    rows.sort(key=lambda x: (x.get("status") != "pending",
                             -_retry_sort_key(x.get("requested_at", ""))))
    return {"success": True, "rows": rows,
            "pending": sum(1 for r in rows if r.get("status") == "pending")}


def _retry_sort_key(when: str) -> float:
    try:
        return datetime.strptime(str(when), "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return 0.0


class RetryDecideReq(BaseModel):
    id: str
    approve: bool = True
    admin_name: str = ""


@app.post("/api/admin/quiz_request/decide", dependencies=[Depends(verify_admin)])
async def decide_quiz_request(req: RetryDecideReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    ref = db.collection(RETRY_REQ_COLL).document(req.id.strip())
    doc = await asyncio.to_thread(ref.get)
    if not doc.exists:
        return {"success": False, "detail": "요청을 찾을 수 없습니다."}
    cur = doc.to_dict() or {}
    name, title = cur.get("student_name", ""), cur.get("title", "")
    kind = normalize_retry_kind(cur.get("kind"))

    await asyncio.to_thread(lambda: ref.set({
        "status": "granted" if req.approve else "denied",
        "decided_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "decided_by": req.admin_name.strip() or "원장님",
        "used": False,
    }, merge=True))

    if req.approve:
        # 퀴즈는 제한 시간을 처음부터 다시 준다 — 안 그러면 들어가자마자 끝난다
        if kind == "타임어택 퀴즈":
            await asyncio.to_thread(
                lambda: db.collection("quiz_attempts").document(
                    sanitize_doc_id(f"{title}__{name}")).delete())
        send_push_to_student(name, "재응시 허락",
                             f"'{title}' {kind}를 다시 할 수 있어요. 지금 들어가 보세요!",
                             tag="quiz-retry")
    else:
        send_push_to_student(name, "재응시 요청 결과",
                             f"'{title}' {kind} 재응시가 이번에는 어렵다고 하십니다.",
                             tag="quiz-retry")
    return {"success": True, "granted": bool(req.approve),
            "student_name": name, "title": title, "kind": kind}


@app.post("/api/quiz/start")
async def start_quiz(req: QuizStartReq):
    """💡 '타임어택' 퀴즈인데 예전에는 제한 시간이 브라우저 안의 카운트다운 하나뿐이었다.
    학생이 퀴즈방을 나갔다가 다시 들어오면 타이머가 매번 처음부터 다시 시작돼서,
    정해둔 제한 시간을 넘겨도 계속 풀 수 있는 구멍이 있었다. 이제 학생이 그 퀴즈를
    처음 시작한 시각을 서버에 기록해두고, 다시 들어와도 그 시각부터 남은 시간만
    돌려준다 — 재입장으로 타이머를 리셋할 수 없게 한다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}

    quiz_doc = await asyncio.to_thread(lambda: db.collection("quizzes").document(req.title).get())
    if not quiz_doc.exists:
        return {"success": False, "detail": "존재하지 않는 퀴즈입니다."}
    quiz_data = quiz_doc.to_dict()
    if quiz_data.get("practice_only") and not is_preview(req.student_name):
        return {"success": False, "detail": "유형 연습용 문제 묶음이라 퀴즈로 풀 수 없습니다. '오늘의 유형 문제'에서 나와요."}
    # 원장님이 재응시를 허락했으면 마감도 '이미 완료'도 한 번은 넘어간다
    허락 = await asyncio.to_thread(retry_allowed, "타임어택 퀴즈", req.title, req.student_name)
    free_pass = 허락 or is_preview(req.student_name)
    if deadline_passed(quiz_data.get("deadline")) and not free_pass:
        return {"success": False, "detail": "마감 시한이 지난 퀴즈입니다."}
    # 오픈 전에는 아무도(재응시 허락을 받았어도) 시작할 수 없다. 원장님 미리보기만 예외.
    if quiz_not_open(quiz_data.get("open_at")) and not is_preview(req.student_name):
        return {"success": False, "not_open": True, "open_at": quiz_data.get("open_at", ""),
                "detail": f"아직 열리지 않은 퀴즈입니다. {deadline_label(quiz_data.get('open_at'))}에 열려요."}
    if quiz_data.get("knowledge_pending") and not quiz_not_open(quiz_data.get("open_at")):
        # 예약해 둔 퀴즈가 열렸다 — 이제 AI 자료실에 문항을 싣는다 (한 번만)
        await asyncio.to_thread(sync_quiz_knowledge, req.title, quiz_data.get("title", req.title),
                                quiz_data.get("questions") or [], quiz_data.get("subject", "korean"))
        await asyncio.to_thread(lambda: db.collection("quizzes").document(req.title).update({"knowledge_pending": False}))
    time_limit = int(quiz_data.get("time_limit", 0) or 0)

    if not await asyncio.to_thread(task_visible_to_student, quiz_data.get("subject", "korean"), task_target_classes(quiz_data), req.student_name):
        reason = await asyncio.to_thread(task_visibility_denied_reason, quiz_data.get("subject", "korean"), task_target_classes(quiz_data), req.student_name)
        return {"success": False, "detail": reason}

    existing = await asyncio.to_thread(
        lambda: list(
            db.collection("reports")
            .where("student_name", "==", req.student_name)
            .where("task_name", "==", req.title)
            .where("type", "==", "타임어택 퀴즈")
            .limit(1)
            .stream()
        )
    )
    if existing and not free_pass:
        return {"success": False, "detail": "이미 완료한 퀴즈입니다."}

    attempt_id = sanitize_doc_id(f"{req.title}__{req.student_name}")
    a_ref = db.collection("quiz_attempts").document(attempt_id)
    a_doc = await asyncio.to_thread(a_ref.get)
    if a_doc.exists:
        started_at = a_doc.to_dict().get("started_at")
    else:
        started_at = datetime.now().timestamp()
        await asyncio.to_thread(
            lambda: a_ref.set({
                "student_name": req.student_name, "title": req.title, "started_at": started_at,
            })
        )
    # 오픈 전에 목록을 열어 둔 학생은 문항을 받지 못했으니, 시작할 때 함께 준다 (정답은 뺀다)
    return {"success": True, "started_at": started_at, "time_limit": time_limit,
            "questions": strip_quiz_answers(quiz_data).get("questions", [])}


class QuizSubmitReq(BaseModel):
    school: str
    grade: str
    student_name: str
    title: str
    answers: list


def compute_question_stats(task_name: str, kind: str, with_names: bool = False) -> dict:
    """문항마다 몇 명이 맞고 틀렸는지 센다.
    제출 기록에 남는 wrongs(틀린 문항 번호)를 뒤집어 정답자를 구한다."""
    if db is None:
        return {"questions": [], "submitted": 0}
    try:
        docs = list(
            db.collection("reports")
            .where("task_name", "==", task_name)
            .where("type", "==", kind)
            .stream()
        )
    except Exception:
        return {"questions": [], "submitted": 0}

    # 한 학생이 여러 번 냈으면 가장 나중 것만 본다
    latest = {}
    for d in docs:
        r = d.to_dict() or {}
        name = str(r.get("student_name", "")).strip()
        if not name:
            continue
        when = str(r.get("submitted_at", ""))
        if name not in latest or when >= latest[name][0]:
            latest[name] = (when, r)

    rows = [r for _, r in latest.values()]
    # 예전 기록에는 문항 수가 없을 수 있어 여러 곳에서 찾아본다
    q_count = 0
    for r in rows:
        n = _num(r.get("question_count"))
        if n:
            q_count = max(q_count, int(n))
        for w in (r.get("wrongs") or []):
            wn = _num(w)
            if wn:
                q_count = max(q_count, int(wn))
    if q_count <= 0:
        return {"questions": [], "submitted": len(rows)}

    stats = []
    for no in range(1, q_count + 1):
        correct = wrong = 0
        wrong_names = []
        for r in rows:
            # wrongs가 아예 없는 예전 기록은 셀 수 없으니 건너뛴다
            if "wrongs" not in r:
                continue
            if no in [int(x) for x in (r.get("wrongs") or []) if _num(x) is not None]:
                wrong += 1
                if with_names:
                    wrong_names.append(str(r.get("student_name", "")))
            else:
                correct += 1
        total = correct + wrong
        item = {
            "no": no, "correct": correct, "wrong": wrong, "total": total,
            "rate": round(correct / total * 100) if total else None,
        }
        if with_names:
            item["wrong_names"] = wrong_names[:60]
        stats.append(item)

    counted = sum(1 for r in rows if "wrongs" in r)
    return {"questions": stats, "submitted": counted, "students": len(rows)}


@app.get("/api/stats/questions")
def get_question_stats(title: str, kind: str = "타임어택 퀴즈"):
    """문항별 정답률 — 학생도 볼 수 있다. 이름은 나오지 않는다."""
    if kind not in ("타임어택 퀴즈", "모의고사"):
        return {"success": False, "detail": "알 수 없는 종류입니다."}
    return {"success": True, **compute_question_stats(urllib.parse.unquote(title), kind)}


@app.get("/api/admin/stats/questions", dependencies=[Depends(verify_admin)])
def get_question_stats_admin(title: str, kind: str = "타임어택 퀴즈"):
    """원장님용 — 어느 학생이 틀렸는지까지 함께."""
    if kind not in ("타임어택 퀴즈", "모의고사"):
        return {"success": False, "detail": "알 수 없는 종류입니다."}
    return {"success": True, **compute_question_stats(urllib.parse.unquote(title), kind, with_names=True)}


def compute_rank(task_name: str, kind: str, my_name: str, my_score) -> dict:
    """같은 퀴즈를 푼 학생들 사이에서 몇 등인지 센다.
    점수가 같으면 같은 등수를 주고, 그 다음 등수는 인원만큼 건너뛴다. (1, 2, 2, 4)"""
    if db is None:
        return {}
    try:
        docs = list(
            db.collection("reports")
            .where("task_name", "==", task_name)
            .where("type", "==", kind)
            .stream()
        )
    except Exception:
        return {}

    # 한 학생이 여러 번 들어가 있으면 가장 높은 점수만 센다
    best = {}
    for d in docs:
        r = d.to_dict() or {}
        name = str(r.get("student_name", "")).strip()
        sc = _num(r.get("score"))
        if not name or sc is None:
            continue
        if name not in best or sc > best[name]:
            best[name] = sc

    mine = _num(my_score)
    if mine is not None:
        # 방금 낸 점수가 아직 반영 안 됐을 수 있으니 직접 넣어 준다
        if my_name not in best or mine > best[my_name]:
            best[my_name] = mine

    total = len(best)
    if total == 0 or mine is None:
        return {}

    higher = sum(1 for s in best.values() if s > mine)
    same = sum(1 for s in best.values() if s == mine)
    rank = higher + 1

    if rank == 1 and same == 1:
        message = "🥇 1등입니다! 축하합니다!"
    elif rank == 1:
        message = f"🥇 공동 1등입니다! 축하합니다! ({same}명 공동)"
    elif rank == 2:
        message = "🥈 2등입니다! 아깝습니다, 잘했어요!"
    elif rank == 3:
        message = "🥉 3등입니다! 잘했어요!"
    elif total >= 4 and rank <= max(1, round(total * 0.3)):
        message = "👏 상위권입니다! 잘하고 있어요."
    elif rank == total and total > 1:
        message = "다음엔 더 잘할 수 있어요. 틀린 문제부터 다시 봅시다."
    else:
        message = "끝까지 푼 것만으로도 잘했습니다. 틀린 문제를 챙겨봅시다."

    return {
        "rank": rank,
        "total": total,
        "tied": same,
        "top_score": max(best.values()),
        "percentile": round((total - higher) / total * 100),
        "message": message,
        "text": f"지금까지 {total}명 중 {rank}등입니다" + (f" ({same}명 공동)" if same > 1 else ""),
    }


@app.post("/api/quiz/submit")
async def submit_quiz(req: QuizSubmitReq):
    if db is None:
        return {"success": False}

    existing = await asyncio.to_thread(
        lambda: list(
            db.collection("reports")
            .where("student_name", "==", req.student_name)
            .where("task_name", "==", req.title)
            .where("type", "==", "타임어택 퀴즈")
            .limit(1)
            .stream()
        )
    )
    # 원장님이 허락한 재응시는 마감도 '이미 완료'도 한 번 넘어간다.
    # 다 내고 나면 아래에서 허락을 써버린 것으로 표시해, 두 번은 못 쓰게 한다.
    허락 = await asyncio.to_thread(retry_allowed, "타임어택 퀴즈", req.title, req.student_name)
    free_pass = 허락 or is_preview(req.student_name)
    if existing and not free_pass:
        return {"success": False, "detail": "이미 완료한 퀴즈입니다."}

    # 마감이 지난 뒤에는 내지도 못하게 한다 (시작만 미리 해두는 것을 막는다)
    quiz_doc0 = await asyncio.to_thread(lambda: db.collection("quizzes").document(req.title).get())
    if (quiz_doc0.exists and deadline_passed((quiz_doc0.to_dict() or {}).get("deadline"))
            and not free_pass):
        return {"success": False, "detail": "마감 시한이 지나 제출할 수 없습니다."}
    if (quiz_doc0.exists and quiz_not_open((quiz_doc0.to_dict() or {}).get("open_at"))
            and not is_preview(req.student_name)):
        return {"success": False, "detail": "아직 열리지 않은 퀴즈입니다."}

    doc = await asyncio.to_thread(lambda: db.collection("quizzes").document(req.title).get())
    doc_data = doc.to_dict() or {}
    if doc_data.get("practice_only") and not is_preview(req.student_name):
        return {"success": False, "detail": "유형 연습용 문제 묶음이라 퀴즈로 낼 수 없습니다."}

    if not await asyncio.to_thread(task_visible_to_student, doc_data.get("subject", "korean"), task_target_classes(doc_data), req.student_name):
        reason = await asyncio.to_thread(task_visibility_denied_reason, doc_data.get("subject", "korean"), task_target_classes(doc_data), req.student_name)
        return {"success": False, "detail": reason}

    # 💡 클라이언트 타이머는 재입장으로 우회될 수 있으니(퀴즈방을 나갔다 다시 들어오면
    # 카운트다운이 처음부터 다시 시작됨), 서버에 기록해둔 실제 시작 시각을 기준으로
    # 제한 시간을 넘겼는지 다시 한번 확인한다. 제출 요청이 오가는 시간을 감안해
    # 20초 정도는 너그럽게 봐준다.
    time_limit = int((doc.to_dict() or {}).get("time_limit", 0) or 0) if doc.exists else 0
    if time_limit > 0:
        attempt_id = sanitize_doc_id(f"{req.title}__{req.student_name}")
        a_doc = await asyncio.to_thread(lambda: db.collection("quiz_attempts").document(attempt_id).get())
        if a_doc.exists:
            started_at = a_doc.to_dict().get("started_at")
            if started_at and datetime.now().timestamp() - float(started_at) > time_limit * 60 + 20:
                return {"success": False, "detail": "제한 시간이 지나 제출할 수 없습니다."}

    actual_score = 0
    total_possible = 0
    details = []
    essay_batch = []
    if doc.exists:
        for i, q in enumerate(doc.to_dict().get("questions", [])):
            raw = req.answers[i] if i < len(req.answers) else None
            # 0이나 빈 값은 '고르지 않음'으로 본다 (퀴즈는 0으로 초기화되어 있음)
            my_ans = "" if raw in (None, "", 0, "0") else str(raw).strip()
            correct_ans = str(q.get("answer", "")).strip()
            point = int(q.get("score", 0) or 0)
            total_possible += point
            qtype = str(q.get("qtype", "choice") or "choice")
            # 💡 '모름'은 오답으로 채점하되 따로 표시해, 찍어서 맞힌 것과 구분한다
            is_unsure = my_ans == UNSURE_MARK
            options = [str(o) for o in (q.get("options") or [])]

            def pick(n):
                try:
                    idx = int(n) - 1
                except (TypeError, ValueError):
                    return ""
                return options[idx] if 0 <= idx < len(options) else ""

            if qtype == "essay":
                # 정답이 하나로 정해지지 않으니, AI에게 한꺼번에 모아 보내 채점 기준으로 판단한다
                is_ok = None   # 잠시 비워 두고 아래에서 AI 결과로 채운다
                if my_ans and not is_unsure:
                    essay_batch.append({"no": i + 1, "prompt": str(q.get("q_text", "")),
                                        "rubric": str(q.get("rubric", "") or ""), "student": my_ans})
                my_text, ans_text = "", str(q.get("rubric", "") or "")
            else:
                # 객관식·단답형은 지금처럼 바로 채점한다 (단답형은 복수 정답과 같은
                # answer_matches 를 쓰되, 띄어쓰기·대소문자 차이는 너그럽게 본다)
                is_ok = bool(my_ans) and not is_unsure and answer_matches(my_ans, correct_ans)
                my_text = pick(my_ans) if qtype == "choice" else ""
                ans_text = pick(correct_ans) if qtype == "choice" else correct_ans
                if is_ok:
                    actual_score += point

            # 💡 퀴즈를 내고 나면 점수도 오답도 볼 수 없다는 요청 — 문항 내용과
            #    내가 고른 보기·정답 보기를 그대로 실어 보낸다.
            details.append({
                "no": i + 1,
                "qtype": qtype,
                "q_text": str(q.get("q_text", "")),
                "bogi": str(q.get("bogi", "") or ""),
                "image": str(q.get("image", "") or ""),
                "my": my_ans,
                "my_text": my_text,
                "ans": correct_ans,
                "ans_text": ans_text,
                "score": point,
                "ok": is_ok,
                "unsure": is_unsure,
                "ai_feedback": "",
                # 문항에 적어둔 해설 — 학생이 결과에서 바로 읽을 수 있게 함께 보낸다
                "explanation": str(q.get("explanation", "") or "").strip()[:EXPLANATION_MAX_CHARS],
                **meta_fields({"1": study_extras.quiz_question_meta(q)}, 1),
                "blank": not my_ans and not is_unsure,
            })

    if essay_batch:
        essay_results = await ai_grade_quiz_essays(essay_batch)
        for d in details:
            if d["ok"] is None:   # 서술형이면서 채점 대상이었던 문항
                r = essay_results.get(d["no"], {"ok": False, "feedback": "채점하지 못했습니다. 원장님께 문의해주세요."})
                d["ok"] = r["ok"]
                d["ai_feedback"] = r["feedback"]
                if d["ok"]:
                    actual_score += d["score"]
    # 응답을 안 했거나 '모름'을 골라 AI에 보내지 않은 서술형은 여기서 오답으로 확정한다
    for d in details:
        if d["ok"] is None:
            d["ok"] = False

    await asyncio.to_thread(
        lambda: save_report(
            {
                "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "student_name": req.student_name,
                "school": req.school,
                "grade": req.grade,
                "task_name": req.title,
                "type": "타임어택 퀴즈",
                "score": actual_score,
                "total_score": total_possible,
                "question_count": len(details),
                "correct_count": sum(1 for d in details if d["ok"]),
                "wrongs": [d["no"] for d in details if not d["ok"]],
                "unsure": [d["no"] for d in details if d.get("unsure")],
                "mine": [d["my"] for d in details],
                # 서술형 AI 피드백 — 결과를 다시 볼 때도 왜 그렇게 채점됐는지 보여준다
                "ai_feedback": {str(d["no"]): d["ai_feedback"] for d in details if d.get("ai_feedback")},
            }
        )
    )
    # 재응시 허락을 받아 푼 것이면 여기서 그 허락을 다 쓴 것으로 표시한다.
    # (제출까지 마쳐야 쓴 것이다 — 들어갔다 그냥 나온 것으로는 사라지지 않는다)
    if 허락:
        await asyncio.to_thread(consume_retry_permission, "타임어택 퀴즈", req.title, req.student_name)
    quiz_xp = XP_REWARD_QUIZ_BASE + actual_score // 2  # 💡 고득점자가 지나치게 빨리 레벨업하지 않도록 점수 반영 비중을 절반으로 축소
    s_ref = db.collection("students").document(req.student_name)
    s_doc = await asyncio.to_thread(s_ref.get)
    old_xp = s_doc.to_dict().get("xp", 0) if s_doc.exists else 0
    lvl_up = level_up_info(old_xp, quiz_xp)
    await asyncio.to_thread(
        lambda: add_xp(req.student_name, quiz_xp)
    )
    send_telegram_message(f"⏱️ [퀴즈 완료]\n{req.student_name} 학생이 '{req.title}' 퀴즈를 완료했습니다. (점수: {actual_score}점)")
    rank = await asyncio.to_thread(
        lambda: compute_rank(req.title, "타임어택 퀴즈", req.student_name, actual_score)
    )
    return {
        "success": True,
        "score": actual_score,
        "total_score": total_possible,
        "details": details,
        "correct_count": sum(1 for d in details if d["ok"]),
        "question_count": len(details),
        "wrongs": [d["no"] for d in details if not d["ok"]],
        "unsure": [d["no"] for d in details if d.get("unsure")],
        "rank": rank,
        "question_stats": (await asyncio.to_thread(
            lambda: compute_question_stats(req.title, "타임어택 퀴즈")))["questions"],
        "level_up": lvl_up,
    }


# ─────────────────────────────────────────────────────────
# 영어 단어 시험 — 난이도별(상/중/하) 단어장을 여러 파일 올려두면,
# 원장님이 난이도별로 몇 개씩 뽑을지 정해서 무작위로 출제한다.
# 4가지 형태(단어→뜻, 뜻→단어, 스펠링 빈칸, 구절 해석)를 섞어 낸다.
# 채점은 객관적으로 판정 가능한 유형(뜻→단어, 스펠링)은 정확히 비교하고,
# 뜻을 써야 하는 유형(단어→뜻, 구절 해석)은 동의어도 맞게 봐야 하므로
# AI에게 한 번에 모아 채점을 맡긴다(문항마다 따로 부르지 않아 비용을 아낀다).
# ─────────────────────────────────────────────────────────
VOCAB_CHUNK_SIZE = 500
VOCAB_DIFFICULTIES = {"high": "상", "mid": "중", "low": "하"}


def normalize_vocab_difficulty(d) -> str:
    d = str(d or "mid").strip().lower()
    return d if d in VOCAB_DIFFICULTIES else "mid"


def vocab_difficulty_from_text(value) -> str:
    """'상'/'중'/'하' 또는 high/mid/low 로 적힌 난이도를 내부 키로 바꾼다.
    적혀 있지 않거나 알아볼 수 없으면 빈 문자열 — 그래야 '적히지 않음'과
    '중으로 적힘'을 구분할 수 있다."""
    t = str(value or "").strip().lower()
    if not t:
        return ""
    for key, label in VOCAB_DIFFICULTIES.items():
        if t == key or t == label or label in t:
            return key
    if t in ("high", "상급", "어려움", "hard"):
        return "high"
    if t in ("low", "초급", "쉬움", "easy"):
        return "low"
    if t in ("mid", "middle", "중급", "보통", "normal"):
        return "mid"
    return ""


VOCAB_EXTRACT_PROMPT = """첨부된 자료는 영어 단어장(단어 또는 구절과 그 뜻이 나열된 자료)입니다.
표 형식이든 사진이든 줄글이든 상관없이, 여기 실린 모든 단어(또는 숙어·구절)와 뜻을
정확하게, 빠짐없이 읽어내세요. 열 순서나 번호가 섞여 있어도 어느 것이 영어 단어이고
어느 것이 뜻인지 스스로 판단해서 올바르게 짝지으세요.

[반드시 지킬 것]
- 오직 JSON만 출력하세요. 설명, 인사말, 코드블록 표시(```)를 절대 붙이지 마세요.
- 형식: {"words":[{"word":"영어 단어 또는 구절","meaning":"뜻(한글)","difficulty":"상"}]}
- 단어의 철자를 정확히 옮기세요. 흐릿하거나 확실하지 않은 글자는 가장 가능성 높은 철자로
  적되, 절대 지어내지 마세요.
- 뜻은 자료에 적힌 그대로 옮기세요(여러 뜻이 있으면 '/'로 이어 붙이세요).
- 자료에 난이도(상/중/하)가 적혀 있으면 difficulty에 그대로 옮기세요.
  적혀 있지 않으면 difficulty 자체를 넣지 마세요(임의로 판단하지 마세요).
- 번호, 페이지 번호, 챕터/단원 제목처럼 단어장 내용이 아닌 것은 포함하지 마세요."""


# ── 영어 단어 입력용 표준 양식 ────────────────────────────
# 💡 사진·PDF·아무 엑셀이나 올려도 AI가 읽지만, 처음부터 이 틀에 맞춰 적으면
#    난이도까지 한 파일에 담을 수 있고 읽기도 가장 정확하다.
VOCAB_TEMPLATE_COLUMNS = [
    ("단어", "ubiquitous", "영어 단어 또는 숙어·구절. 예: give up, look forward to"),
    ("뜻", "어디에나 있는", "한글 뜻. 여러 뜻이면 '/'로 이어 적으세요. 예: 포기하다/그만두다"),
    ("난이도", "상", "상 · 중 · 하 중 하나. 비워두면 올릴 때 고른 난이도로 들어갑니다."),
]


def build_vocab_template_xlsx() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = Workbook()
    ws = wb.active
    ws.title = "영어단어"
    head_fill = PatternFill("solid", fgColor="1F3864")
    req_fill = PatternFill("solid", fgColor="C00000")
    white_bold = Font(color="FFFFFF", bold=True, size=11)

    samples = [
        ["ubiquitous", "어디에나 있는", "상"],
        ["give up", "포기하다/그만두다", "중"],
        ["apple", "사과", "하"],
        ["look forward to", "~을 고대하다", ""],
    ]
    widths = [26, 34, 12]
    for i, (label, _ex, _desc) in enumerate(VOCAB_TEMPLATE_COLUMNS, start=1):
        required = label != "난이도"
        c = ws.cell(row=1, column=i, value=label + ("*" if required else ""))
        c.fill = req_fill if required else head_fill
        c.font = white_bold
        c.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[c.column_letter].width = widths[i - 1]
    for r, row in enumerate(samples, start=2):
        for i, v in enumerate(row, start=1):
            ws.cell(row=r, column=i, value=v)
    ws.freeze_panes = "A2"

    guide = wb.create_sheet("작성안내")
    guide.column_dimensions["A"].width = 14
    guide.column_dimensions["B"].width = 22
    guide.column_dimensions["C"].width = 86
    for i, text in enumerate(["열 이름", "예시", "설명"], start=1):
        c = guide.cell(row=1, column=i, value=text)
        c.fill = head_fill
        c.font = white_bold
    for r, (label, example, desc) in enumerate(VOCAB_TEMPLATE_COLUMNS, start=2):
        guide.cell(row=r, column=1, value=label)
        guide.cell(row=r, column=2, value=example)
        guide.cell(row=r, column=3, value=desc)
    for r, line in enumerate([
        "● 첫 줄(열 이름)은 지우지 마세요. 2번째 줄부터 단어를 적으시면 됩니다.",
        "● 예시로 넣어둔 네 줄은 지우고 쓰시면 됩니다.",
        "● 난이도 칸을 비워두면, 파일을 올릴 때 고른 난이도(상·중·하)로 모두 들어갑니다.",
        "● 난이도를 칸마다 다르게 적으면 한 파일로 상·중·하를 한꺼번에 등록할 수 있습니다.",
        "● 띄어쓰기가 들어간 구절(give up 등)은 '구절 해석' 유형 문제로도 출제됩니다.",
        "● 이 양식이 아니어도 괜찮습니다. 쓰시던 엑셀·사진·PDF를 그대로 올리면 AI가 읽습니다.",
    ], start=len(VOCAB_TEMPLATE_COLUMNS) + 3):
        guide.cell(row=r, column=1, value=line)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@app.get("/api/admin/vocab/template", dependencies=[Depends(verify_admin)])
def download_vocab_template():
    try:
        data = build_vocab_template_xlsx()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"양식을 만들지 못했습니다: {e}")
    fname = urllib.parse.quote("영어단어_입력양식.xlsx".encode("utf-8"))
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )

VOCAB_TABLE_ROWS_PER_BATCH = 200  # 표가 아주 크면 한 번에 다 넣지 않고 나눠서 시킨다


async def extract_vocab_words_via_ai(contents: list) -> tuple:
    """AI에게 무엇을 보여주든(표 텍스트/사진/PDF 페이지) 단어장을 읽어
    [{word, meaning, is_phrase}, ...]로 만든다. (단어 목록, 실패 사유) 를 돌려준다 —
    실패 사유가 있어야 "왜 0개가 나왔는지" 화면에서 바로 알 수 있다(예전엔
    무슨 이유든 뭉뚱그려 "단어를 찾지 못했습니다"만 보여줘서 원인 파악이 불가능했음)."""
    try:
        resp = await asyncio.to_thread(lambda: safe_generate(contents))
        text = (resp.text or "").strip()
    except Exception as e:
        return [], f"AI 호출 실패\n{friendly_ai_error(e)}"
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        preview = re.sub(r"\s+", " ", text)[:200]
        return [], f"AI가 단어장 형식으로 답하지 않았습니다" + (f": {preview}" if preview else " (빈 응답)")
    try:
        parsed = json.loads(match.group(0))
    except (ValueError, TypeError) as e:
        return [], f"AI 응답을 해석하지 못했습니다: {e}"
    out = []
    for item in parsed.get("words", []) if isinstance(parsed, dict) else []:
        word = str((item or {}).get("word", "")).strip()
        meaning = str((item or {}).get("meaning", "")).strip()
        if word and meaning:
            row = {"word": word, "meaning": meaning, "is_phrase": " " in word}
            # 자료에 난이도가 적혀 있던 단어만 그 난이도를 따로 들고 간다
            diff = vocab_difficulty_from_text((item or {}).get("difficulty"))
            if diff:
                row["difficulty"] = diff
            out.append(row)
    if not out:
        return [], "AI가 이 자료에서 단어·뜻 쌍을 찾지 못했습니다. 단어와 뜻이 함께 뚜렷하게 보이는 자료인지 확인해주세요."
    return out, ""


@app.post("/api/admin/vocab/upload", dependencies=[Depends(verify_admin)])
async def upload_vocab_file(file: UploadFile = File(...), difficulty: str = Form("mid")):
    """💡 엑셀 열 순서를 규칙(1열=단어, 2열=뜻)으로 미리 짐작하다가, 순번 열이
    섞인 실제 파일에서 단어 대신 번호를 저장해버린 적이 있다 — "어떤 형태의 자료든
    상관없이" 되어야 한다는 요청에 따라, 엑셀/CSV도 규칙으로 추측하지 않고 표
    내용을 AI에게 그대로 보여주고 읽게 한다(사진·PDF와 동일한 방식)."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    diff = normalize_vocab_difficulty(difficulty)
    raw = await file.read()
    name = (file.filename or "").lower()

    if name.endswith((".xlsx", ".csv")):
        try:
            rows = await asyncio.to_thread(_read_sheet, raw, file.filename)
        except ValueError as e:
            return {"success": False, "detail": str(e)}
        data_rows = [[str(c or "").strip() for c in r] for r in rows if any(str(c or "").strip() for c in r)]
        if not data_rows:
            return {"success": False, "detail": "파일에서 읽을 내용이 없습니다."}
        words = []
        last_error = ""
        for i in range(0, len(data_rows), VOCAB_TABLE_ROWS_PER_BATCH):
            batch = data_rows[i:i + VOCAB_TABLE_ROWS_PER_BATCH]
            table_text = "\n".join(" | ".join(r) for r in batch)
            batch_words, err = await extract_vocab_words_via_ai([VOCAB_EXTRACT_PROMPT + "\n\n[표 데이터 — 줄마다 칸을 '|'로 구분]\n" + table_text])
            words += batch_words
            last_error = err or last_error
    else:
        parts = []
        if name.endswith(".pdf"):
            try:
                pdf_doc = fitz.open(stream=raw, filetype="pdf")
                for page in pdf_doc[:15]:
                    pix = page.get_pixmap(dpi=150)
                    parts.append({"mime_type": "image/png", "data": pix.tobytes("png")})
                pdf_doc.close()
            except Exception as e:
                return {"success": False, "detail": f"PDF를 읽지 못했습니다: {e}"}
        elif (file.content_type or "").startswith("image/"):
            cdata, ctype = compress_image_for_ai(raw, file.content_type)
            parts.append({"mime_type": ctype, "data": cdata})
        else:
            return {"success": False, "detail": "엑셀(.xlsx/.csv), 이미지, PDF 파일만 올릴 수 있습니다."}
        words, last_error = await extract_vocab_words_via_ai([VOCAB_EXTRACT_PROMPT] + parts)

    if not words:
        return {"success": False, "detail": last_error or "읽을 수 있는 단어를 찾지 못했습니다. 자료에 단어와 뜻이 함께 있는지 확인해주세요."}

    # 💡 표준 양식의 '난이도' 칸처럼 단어마다 난이도가 적혀 있으면 그것을 따르고,
    #    비어 있는 단어는 올릴 때 고른 난이도로 넣는다. 한 파일로 상·중·하를 한꺼번에.
    by_diff = {}
    for w in words:
        d = w.pop("difficulty", "") or diff
        by_diff.setdefault(normalize_vocab_difficulty(d), []).append(w)

    file_id = uuid.uuid4().hex[:12]
    counts = {k: len(v) for k, v in by_diff.items()}
    await asyncio.to_thread(
        lambda: db.collection("vocab_files").document(file_id).set({
            "label": file.filename, "difficulty": diff, "count": len(words),
            "counts": counts,
            "uploaded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
    )
    seq = 0
    for d_key, group in by_diff.items():
        chunks = [group[i:i + VOCAB_CHUNK_SIZE] for i in range(0, len(group), VOCAB_CHUNK_SIZE)] or [[]]
        for chunk in chunks:
            await asyncio.to_thread(
                lambda seq=seq, chunk=chunk, d_key=d_key: db.collection("vocab_words").document(f"{file_id}_{seq:03d}").set({
                    "file_id": file_id, "difficulty": d_key, "words": chunk,
                })
            )
            seq += 1
    return {"success": True, "file_id": file_id, "count": len(words), "counts": counts}


@app.get("/api/admin/vocab/files", dependencies=[Depends(verify_admin)])
def list_vocab_files():
    if db is None:
        return {"success": False, "files": [], "counts": {}}
    rows = [{"id": d.id, **d.to_dict()} for d in db.collection("vocab_files").stream()]
    rows.sort(key=lambda r: str(r.get("uploaded_at", "")), reverse=True)
    counts = {"high": 0, "mid": 0, "low": 0}
    for r in rows:
        # 한 파일 안에 난이도가 섞여 있으면 그 내역대로, 없으면 파일 난이도로 센다
        per_file = r.get("counts") or {}
        if per_file:
            for k, v in per_file.items():
                counts[normalize_vocab_difficulty(k)] += int(v or 0)
        else:
            counts[normalize_vocab_difficulty(r.get("difficulty"))] += int(r.get("count", 0) or 0)
    return {"success": True, "files": rows, "counts": counts}


@app.delete("/api/admin/vocab/files/{file_id}", dependencies=[Depends(verify_admin)])
async def delete_vocab_file(file_id: str):
    if db is None:
        return {"success": False}
    await asyncio.to_thread(lambda: db.collection("vocab_files").document(file_id).delete())
    docs = await asyncio.to_thread(lambda: list(db.collection("vocab_words").where("file_id", "==", file_id).stream()))
    for d in docs:
        await asyncio.to_thread(d.reference.delete)
    return {"success": True}


def load_vocab_pool(difficulty: str) -> list:
    """그 난이도로 올라와 있는 모든 파일의 단어를 하나로 모은다."""
    if db is None:
        return []
    diff = normalize_vocab_difficulty(difficulty)
    pool = []
    for d in db.collection("vocab_words").where("difficulty", "==", diff).stream():
        pool.extend((d.to_dict() or {}).get("words", []))
    return pool


def blank_word(word: str) -> tuple:
    """단어의 일부 글자를 빈칸(_)으로 바꾼 표시용 문자열을 만든다."""
    letters = list(word)
    idxs = [i for i, c in enumerate(letters) if c.isalpha()]
    if not idxs:
        return word
    n_blank = max(1, min(len(idxs) - 1 if len(idxs) > 1 else 1, round(len(idxs) * 0.4)))
    blanks = set(random.sample(idxs, n_blank))
    return "".join("_" if i in blanks else c for i, c in enumerate(letters))


def build_vocab_question(entry: dict, qtype: int, no: int) -> dict:
    word, meaning, diff = entry["word"], entry["meaning"], entry["difficulty"]
    if qtype == 1:
        return {"no": no, "type": 1, "prompt": word, "answer": meaning, "difficulty": diff}
    if qtype == 2:
        return {"no": no, "type": 2, "prompt": meaning, "answer": word, "difficulty": diff}
    if qtype == 3:
        return {"no": no, "type": 3, "prompt": blank_word(word), "prompt_meaning": meaning, "answer": word, "difficulty": diff}
    return {"no": no, "type": 4, "prompt": word, "answer": meaning, "difficulty": diff}


def generate_vocab_questions(counts: dict) -> list:
    picked_all = []
    for diff_key, n in (counts or {}).items():
        diff_key = normalize_vocab_difficulty(diff_key)
        n = int(n or 0)
        if n <= 0:
            continue
        pool = load_vocab_pool(diff_key)
        if len(pool) < n:
            raise ValueError(f"{VOCAB_DIFFICULTIES[diff_key]} 난이도에 등록된 단어가 {len(pool)}개뿐이라 {n}개를 낼 수 없습니다.")
        for entry in random.sample(pool, n):
            entry = dict(entry)
            entry["difficulty"] = diff_key
            qtype = random.choice([1, 4]) if entry.get("is_phrase") else random.choice([1, 2, 3])
            picked_all.append((entry, qtype))
    random.shuffle(picked_all)
    return [build_vocab_question(entry, qtype, i + 1) for i, (entry, qtype) in enumerate(picked_all)]


class VocabTestCreateReq(BaseModel):
    title: str
    deadline: str = ""
    time_limit: int = 15
    target_class: str = ""          # 예전 한 칸짜리 — 그대로 받아 준다
    target_classes: list = []
    counts: dict = {}
    manual_questions: list = None


@app.get("/api/admin/vocab/words", dependencies=[Depends(verify_admin)])
def list_vocab_words(difficulty: str = "mid"):
    """원장님이 무작위가 아니라 단어를 직접 골라 출제하고 싶을 때, 그 난이도에
    올라와 있는 단어를 목록으로 보여준다(파일 여러 개면 전부 합쳐서).
    difficulty='all'이면 난이도 구분 없이 전체를 한 번에 보여준다."""
    if str(difficulty).strip().lower() == "all":
        words = []
        for d in ("high", "mid", "low"):
            for w in load_vocab_pool(d):
                words.append({"word": w.get("word", ""), "meaning": w.get("meaning", ""), "is_phrase": bool(w.get("is_phrase")), "difficulty": d})
        return {"success": True, "difficulty": "all", "words": words}

    diff = normalize_vocab_difficulty(difficulty)
    pool = load_vocab_pool(diff)
    return {"success": True, "difficulty": diff, "words": [
        {"word": w.get("word", ""), "meaning": w.get("meaning", ""), "is_phrase": bool(w.get("is_phrase")), "difficulty": diff} for w in pool
    ]}


@app.post("/api/admin/vocab_test", dependencies=[Depends(verify_admin)])
async def create_vocab_test(req: VocabTestCreateReq):
    if db is None:
        return {"success": False, "detail": "DB 오류"}
    if not req.title.strip():
        return {"success": False, "detail": "시험 제목은 필수입니다."}

    if req.manual_questions:
        # 💡 무작위가 아니라 원장님이 직접 고른 단어·문제 유형 그대로 문항을 만든다.
        # 그래도 스펠링 빈칸(3번 유형)은 매번 새로 빈칸을 만들어야 하므로
        # build_vocab_question을 그대로 재사용한다.
        questions = []
        for item in req.manual_questions:
            word = str(item.get("word", "")).strip()
            meaning = str(item.get("meaning", "")).strip()
            if not word or not meaning:
                continue
            entry = {"word": word, "meaning": meaning, "difficulty": normalize_vocab_difficulty(item.get("difficulty"))}
            try:
                qtype = int(item.get("type", 1))
            except (TypeError, ValueError):
                qtype = 1
            if qtype not in (1, 2, 3, 4):
                qtype = 1
            questions.append(build_vocab_question(entry, qtype, len(questions) + 1))
        if not questions:
            return {"success": False, "detail": "선택한 문항이 없습니다."}
    else:
        try:
            questions = await asyncio.to_thread(generate_vocab_questions, req.counts)
        except ValueError as e:
            return {"success": False, "detail": str(e)}
        if not questions:
            return {"success": False, "detail": "출제할 단어 수를 1개 이상 입력하세요."}

    title = with_subject_prefix(req.title, "english")
    safe_title = sanitize_doc_id(title)
    await asyncio.to_thread(
        lambda: db.collection("vocab_tests").document(safe_title).set({
            "title": title, "subject": "english",
            "target_classes": normalize_target_classes(req.target_classes, req.target_class),
            "deadline": req.deadline, "time_limit": int(req.time_limit or 0),
            "questions": questions,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
    )
    return {"success": True, "title": title}


def vocab_test_public(data: dict) -> dict:
    """학생에게 보여줄 때는 정답(answer)만 빼고 준다."""
    out = dict(data)
    out["questions"] = [{k: v for k, v in q.items() if k != "answer"} for q in (data.get("questions") or [])]
    out["question_count"] = len(data.get("questions") or [])
    return out


@app.get("/api/vocab_tests")
def get_vocab_tests(student_name: str = ""):
    if db is None:
        return {"success": False, "tests": []}
    rows = [{"id": d.id, **d.to_dict()} for d in db.collection("vocab_tests").order_by("created_at", direction=firestore.Query.DESCENDING).stream()]
    if student_name:
        rows = [vocab_test_public(t) for t in rows if task_visible_to_student(t.get("subject", "english"), task_target_classes(t), student_name)]
    return {"success": True, "tests": rows}


@app.delete("/api/admin/vocab_test/{title}", dependencies=[Depends(verify_admin)])
def delete_vocab_test(title: str):
    if db:
        db.collection("vocab_tests").document(title).delete()
    return {"success": True}


class VocabTestStartReq(BaseModel):
    student_name: str
    title: str


@app.post("/api/vocab_test/start")
async def start_vocab_test(req: VocabTestStartReq):
    """💡 타임어택 퀴즈와 같은 이유로(재입장하면 타이머가 리셋되는 구멍을 막기 위해)
    시작 시각을 서버에 기록해두고, 다시 들어와도 그 시각부터 남은 시간만 돌려준다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}

    doc = await asyncio.to_thread(lambda: db.collection("vocab_tests").document(req.title).get())
    if not doc.exists:
        return {"success": False, "detail": "존재하지 않는 시험입니다."}
    data = doc.to_dict()
    time_limit = int(data.get("time_limit", 0) or 0)

    if not await asyncio.to_thread(task_visible_to_student, data.get("subject", "english"), task_target_classes(data), req.student_name):
        reason = await asyncio.to_thread(task_visibility_denied_reason, data.get("subject", "english"), task_target_classes(data), req.student_name)
        return {"success": False, "detail": reason}

    existing = await asyncio.to_thread(
        lambda: list(
            db.collection("reports")
            .where("student_name", "==", req.student_name)
            .where("task_name", "==", req.title)
            .where("type", "==", "영어 단어 시험")
            .limit(1)
            .stream()
        )
    )
    허락 = await asyncio.to_thread(retry_allowed, "영어 단어 시험", req.title, req.student_name)
    if existing and not (허락 or is_preview(req.student_name)):
        return {"success": False, "detail": "이미 완료한 시험입니다."}

    attempt_id = sanitize_doc_id(f"{req.title}__{req.student_name}")
    a_ref = db.collection("vocab_test_attempts").document(attempt_id)
    a_doc = await asyncio.to_thread(a_ref.get)
    if a_doc.exists:
        started_at = a_doc.to_dict().get("started_at")
    else:
        started_at = datetime.now().timestamp()
        await asyncio.to_thread(
            lambda: a_ref.set({"student_name": req.student_name, "title": req.title, "started_at": started_at})
        )
    return {"success": True, "started_at": started_at, "time_limit": time_limit, "test": vocab_test_public(data)}


def normalize_vocab_answer(s) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip()).lower()


async def ai_grade_vocab_meanings(items: list) -> dict:
    """뜻/해석형 문항(1,4번 유형)을 한 번의 AI 호출로 모아 채점한다.
    items: [{no, word, correct, student}] → {no: True/False}."""
    if not items:
        return {}
    lines = "\n".join(
        f'{{"no": {it["no"]}, "단어또는구절": "{it["word"]}", "모범답안": "{it["correct"]}", "학생답안": "{it["student"]}"}}'
        for it in items
    )
    prompt = f"""다음은 영어 단어/구절 뜻풀이 시험의 채점 대상입니다. 각 문항마다 학생 답안이 모범답안과
뜻이 통하면(동의어거나 표현이 달라도 의미가 같으면) 정답으로 채점하세요. 철자·띄어쓰기·조사가
달라도 의미가 같으면 정답입니다. 의미가 다르거나 답을 안 썼으면 오답입니다.

[채점 대상]
{lines}

[출력 형식 - 반드시 이 JSON 배열 형식으로만, 다른 말 없이 출력하세요]
[{{"no": 1, "ok": true}}, {{"no": 2, "ok": false}}]"""
    try:
        resp = await asyncio.to_thread(safe_generate, [prompt], False, False)
        text = (resp.text or "").strip()
        match = re.search(r"\[.*\]", text, re.S)
        if not match:
            return {}
        parsed = json.loads(match.group(0))
        return {int(p["no"]): bool(p.get("ok")) for p in parsed if "no" in p}
    except Exception:
        return {}


async def ai_grade_quiz_essays(items: list) -> dict:
    """서술형 문항을 한 번의 AI 호출로 모아 채점한다.
    items: [{no, prompt, rubric, student}] → {no: {"ok": bool, "feedback": str}}."""
    if not items:
        return {}
    lines = "\n".join(
        f'{{"no": {it["no"]}, "문제": "{it["prompt"]}", '
        f'"채점기준": "{it["rubric"] or "핵심 내용을 정확하고 논리적으로 서술했는지"}", '
        f'"학생답안": "{it["student"] or "(빈칸)"}"}}'
        for it in items
    )
    prompt = f"""다음은 서술형 문항의 채점 대상입니다. 각 문항마다 '채점기준'에 맞게 학생 답안이
충분한지 통과(true)/미통과(false)로 판단하고, 학생이 바로 이해할 수 있게 한 문장으로 짧게
이유를 적으세요. 표현이 서툴러도 핵심 내용이 맞으면 통과로 보되, 빈칸이거나 핵심을 벗어났으면
미통과로 하세요.

[채점 대상]
{lines}

[출력 형식 - 반드시 이 JSON 배열 형식으로만, 다른 말 없이 출력하세요]
[{{"no": 1, "ok": true, "feedback": "핵심을 정확히 짚었습니다."}}, {{"no": 2, "ok": false, "feedback": "근거 문장이 빠졌습니다."}}]"""
    try:
        resp = await asyncio.to_thread(safe_generate, [prompt], False, False)
        text = (resp.text or "").strip()
        match = re.search(r"\[.*\]", text, re.S)
        if not match:
            return {}
        parsed = json.loads(match.group(0))
        return {int(p["no"]): {"ok": bool(p.get("ok")), "feedback": str(p.get("feedback", "")).strip()[:200]}
                for p in parsed if "no" in p}
    except Exception as e:
        print("서술형 채점 실패:", e)
        return {}


class VocabTestSubmitReq(BaseModel):
    school: str
    grade: str
    student_name: str
    title: str
    answers: list


@app.post("/api/vocab_test/submit")
async def submit_vocab_test(req: VocabTestSubmitReq):
    if db is None:
        return {"success": False}

    existing = await asyncio.to_thread(
        lambda: list(
            db.collection("reports")
            .where("student_name", "==", req.student_name)
            .where("task_name", "==", req.title)
            .where("type", "==", "영어 단어 시험")
            .limit(1)
            .stream()
        )
    )
    허락 = await asyncio.to_thread(retry_allowed, "영어 단어 시험", req.title, req.student_name)
    if existing and not (허락 or is_preview(req.student_name)):
        return {"success": False, "detail": "이미 완료한 시험입니다."}

    doc = await asyncio.to_thread(lambda: db.collection("vocab_tests").document(req.title).get())
    if not doc.exists:
        return {"success": False, "detail": "존재하지 않는 시험입니다."}
    data = doc.to_dict()

    if not await asyncio.to_thread(task_visible_to_student, data.get("subject", "english"), task_target_classes(data), req.student_name):
        reason = await asyncio.to_thread(task_visibility_denied_reason, data.get("subject", "english"), task_target_classes(data), req.student_name)
        return {"success": False, "detail": reason}

    time_limit = int(data.get("time_limit", 0) or 0)
    if time_limit > 0:
        attempt_id = sanitize_doc_id(f"{req.title}__{req.student_name}")
        a_doc = await asyncio.to_thread(lambda: db.collection("vocab_test_attempts").document(attempt_id).get())
        if a_doc.exists:
            started_at = a_doc.to_dict().get("started_at")
            if started_at and datetime.now().timestamp() - float(started_at) > time_limit * 60 + 20:
                return {"success": False, "detail": "제한 시간이 지나 제출할 수 없습니다."}

    questions = data.get("questions") or []
    ai_batch = []
    results = []
    for i, q in enumerate(questions):
        my = str(req.answers[i]).strip() if i < len(req.answers) and req.answers[i] is not None else ""
        results.append({
            "no": q["no"], "type": q["type"], "prompt": q["prompt"], "answer": q["answer"],
            "my": my, "difficulty": q.get("difficulty", "mid"), "ok": None,
        })
        if q["type"] in (1, 4):
            ai_batch.append({"no": q["no"], "word": q["prompt"], "correct": q["answer"], "student": my or "(빈칸)"})
        else:
            results[-1]["ok"] = bool(my) and normalize_vocab_answer(my) == normalize_vocab_answer(q["answer"])

    if ai_batch:
        ai_results = await ai_grade_vocab_meanings(ai_batch)
        for r in results:
            if r["ok"] is None:
                r["ok"] = ai_results.get(r["no"], normalize_vocab_answer(r["my"]) == normalize_vocab_answer(r["answer"]))

    correct_count = sum(1 for r in results if r["ok"])
    actual_score = round(correct_count / len(results) * 100) if results else 0

    diff_stats = {}
    for r in results:
        s = diff_stats.setdefault(r["difficulty"], {"total": 0, "correct": 0})
        s["total"] += 1
        if r["ok"]:
            s["correct"] += 1

    await asyncio.to_thread(
        lambda: save_report({
            "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "student_name": req.student_name, "school": req.school, "grade": req.grade,
            "task_name": req.title, "type": "영어 단어 시험",
            "score": actual_score, "question_count": len(results), "correct_count": correct_count,
            "wrongs": [r["no"] for r in results if not r["ok"]],
            # 원장님이 학생 기록에서 '무엇을 뭐라고 써서 틀렸는지' 보려면 학생 답이 있어야 한다
            "mine": [r["my"] for r in results],
        })
    )

    if 허락:
        await asyncio.to_thread(consume_retry_permission, "영어 단어 시험", req.title, req.student_name)
    vocab_xp = XP_REWARD_QUIZ_BASE + actual_score // 5
    s_ref = db.collection("students").document(req.student_name)
    s_doc = await asyncio.to_thread(s_ref.get)
    old_xp = s_doc.to_dict().get("xp", 0) if s_doc.exists else 0
    lvl_up = level_up_info(old_xp, vocab_xp)
    await asyncio.to_thread(lambda: add_xp(req.student_name, vocab_xp))
    send_telegram_message(f"🔤 [영어 단어 시험 완료]\n{req.student_name} 학생이 '{req.title}' 시험을 완료했습니다. (점수: {actual_score}점)")

    return {
        "success": True, "score": actual_score, "correct_count": correct_count,
        "question_count": len(results), "details": results, "difficulty_stats": diff_stats,
        "level_up": lvl_up,
    }


# ─────────────────────────────────────────────────────────
# 난이도별 출제 원칙 (원장님 지정)
# ─────────────────────────────────────────────────────────
DIFFICULTY_PRINCIPLES = {
    "killer": (
        "킬러 문항 (최상위권 변별)",
        "지문의 정보를 고도로 비틀고 외부 사례를 결합하여 완벽한 논리적 이해를 요구합니다.\n"
        "- 순서 및 인과 도치: 지문에 제시된 인과, 순서, 목적과 방법 등의 내용을 교묘하게 순서를 바꾸어 오답 선지를 설계합니다.\n"
        "- 대조되는 정보의 교차 함정: 두 개 이상의 대상에 대한 공통점과 차이점을 묻는 문제로, 대조되는 정보들의 차이점 중 하나를 섞어서 문제를 내거나 숨겨진 공통점을 찾도록 유도합니다.\n"
        "- 심층적 추론과 해석: 지문에 직접적으로 명시되지 않은 정보라도 주어진 명제와 전제들을 결합하여 논리적으로 타당하게 이끌어 낼 수 있는 생략된 정보를 묻습니다.\n"
        "- 적용적, 비판적 이해: 지문에서 파악한 원리를 구체적인 사례(도표, 그래프, 예시 등)에 대입하여 문제를 해결하게 하거나, 특정 관점에서 다른 관점의 논리적 타당성을 비판하고 평가하도록 출제합니다.",
    ),
    "semi": (
        "준킬러 문항 (상위권 변별)",
        "킬러 문항과 동일한 출제 원리를 적용하되, 정답을 도출하기 위한 단서를 조금 더 명시적으로 제공합니다.\n"
        "- 킬러 문항처럼 순서/인과 도치, 대조 정보 분석, 심층적 추론, 비판적 이해의 원리를 바탕으로 문제를 출제합니다.\n"
        "- 킬러 문항보다는 매력적인 오답(함정)의 개수를 줄이거나 보기(예시)의 복잡도를 낮추어 체감 난이도를 조절합니다.",
    ),
    "high": (
        "난이도 상 (핵심 구조 및 재구성 파악)",
        "지문의 뼈대를 이해하고, 다른 표현으로 바뀐 정보를 정확히 찾아내는 능력을 평가합니다.\n"
        "- 고급 사실적 이해: 지문에 명시된 정보의 일치·불일치를 확인하되, 지문의 정보를 다른 어휘나 문장 구조로 재구성(Paraphrasing)하여 선지의 참·거짓을 판별하게 합니다.\n"
        "- 거시적 구조 파악: 문단별 핵심어, 글 전체의 중심 내용, 표제 및 부제, 글의 전개 방식(서술 방식) 등 지문의 뼈대와 숲을 보는 능력을 묻는 문항으로 설계합니다.",
    ),
    "mid": (
        "난이도 중 (표준 이해력 평가)",
        "상 난이도와 동일한 평가 요소를 가지나, 지문의 문장을 덜 꼬아내어 직관적인 정답 찾기가 가능하도록 출제합니다.\n"
        "- 일반적 사실적 이해: 지문 내용의 일치·불일치를 확인하는 가장 기본적인 문항을 출제합니다.\n"
        "- 주제 및 요지 파악: 글 전체의 중심 내용이나 문단의 요지를 찾는 문제를 평이한 수준의 선지로 구성합니다.",
    ),
    "low": (
        "난이도 하 (기본 내용 확인)",
        "글을 끝까지 읽었는지 확인하는 수준의 가장 기본적인 문항입니다.\n"
        "- 지문의 내용을 단순하게 사실적으로 묻는 문제로 출제합니다.\n"
        "- 복잡한 추론이나 어휘의 변형 없이, 지문에 있는 표현을 거의 그대로 선지에 활용하여 정답을 직관적으로 고를 수 있도록 구성합니다.",
    ),
}


# ─────────────────────────────────────────────────────────
# 관리자 - 오래 걸리는 일은 '작업'으로 맡겨두기
#   문제 출제나 해설 영상 만들기는 1~2분씩 걸린다. 예전에는 그동안 그 화면에
#   붙들려 있어야 했고, 다른 일을 하거나 페이지를 나가면 작업이 끊겼다.
#   이제는 서버에 일을 맡겨두고(작업 등록) 화면을 떠나도 서버가 계속 진행한다.
#   결과는 jobs 컬렉션에 쌓이므로, 나중에 아무 때나 돌아와서 받아 가면 된다.
# ─────────────────────────────────────────────────────────
JOB_STALE_MINUTES = 20      # 이만큼 소식이 없으면 서버가 재시작된 것으로 본다
PARTIAL_KEEP_CHARS = 60000  # 진행 중 보여줄 본문은 이만큼만 (문서 크기 한도 때문)


class MemUpload:
    """업로드된 파일을 메모리에 담아 두는 대역.
    요청이 끝나면 UploadFile은 닫히기 때문에, 작업으로 넘길 때는 미리 읽어 둬야 한다."""

    def __init__(self, filename: str, content_type: str, data: bytes):
        self.filename = filename
        self.content_type = content_type
        self._data = data

    async def read(self) -> bytes:
        return self._data


def job_ref(job_id: str):
    return db.collection("jobs").document(job_id)


def create_job(kind: str, title: str, admin_name: str = "", meta: dict = None) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    job_id = uuid.uuid4().hex[:12]
    job_ref(job_id).set({
        "kind": kind, "title": title or "", "status": "running",
        "progress": "시작하는 중...", "result": "", "detail": "",
        "meta": meta or {}, "admin_name": admin_name,
        "created_at": now, "updated_at": now,
    })
    return job_id


def update_job(job_id: str, **fields):
    fields["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        job_ref(job_id).set(fields, merge=True)
    except Exception as e:
        print("작업 상태 저장 실패:", e)


def job_is_stale(row: dict) -> bool:
    if row.get("status") != "running":
        return False
    try:
        last = datetime.strptime(str(row.get("updated_at", "")), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return (datetime.now() - last).total_seconds() > JOB_STALE_MINUTES * 60


async def run_question_job(job_id: str, params: dict):
    """문제 출제를 백그라운드에서 돌린다. 화면은 이미 떠났을 수 있으므로
    진행 상황과 결과를 모두 jobs 문서에 적어 둔다."""
    def count_questions(text: str) -> int:
        # 💡 [정답 및 해설]에도 '1. 정답 ①'처럼 번호가 붙어 있어, 그대로 세면 두 번 센다.
        #    문항 본문 구간만 잘라서 센다.
        body = text.split("[정답 및 해설]")[0]
        return len(set(PROBLEM_NUM_RE.findall(body)))

    buf, last_saved = [], time.time()
    try:
        resp = await generate_stream(**{k: v for k, v in params.items() if k != "_job_meta"})
        async for chunk in resp.body_iterator:
            buf.append(chunk)
            # 💡 끝날 때만 저장하면 "지금 뭐가 만들어지고 있는지" 볼 방법이 없다.
            #    5초에 한 번씩 여기까지 만든 문제를 그대로 적어둬서, 원장님이 진행 중에도
            #    어떤 문제가 나오고 있는지 눈으로 확인할 수 있게 한다.
            if time.time() - last_saved >= 5:
                text = "".join(buf)
                update_job(job_id, progress=f"{count_questions(text)}문항까지 만들었습니다...",
                           partial=text[-PARTIAL_KEEP_CHARS:])
                last_saved = time.time()
        text = "".join(buf)
        if text.lstrip().startswith("❌"):
            update_job(job_id, status="error", detail=text.strip()[:500], progress="실패")
            return
        n = count_questions(text)
        # 💡 여러 개를 동시에 맡기면 화면은 하나밖에 못 따라간다. 화면이 보고 있든 아니든
        #    서버가 끝나는 즉시 보관함에 넣어, 어느 것도 잃어버리지 않게 한다.
        saved_id = ""
        try:
            meta = params.get("_job_meta") or {}
            saved_id = await asyncio.to_thread(
                store_question_bank, meta.get("title", ""), text, meta.get("subject", "korean"))
        except Exception as e:
            print("출제 결과 보관함 저장 실패:", e)
        update_job(job_id, status="done", result=text, partial="", progress=f"{n}문항 완성",
                   question_id=saved_id,
                   done_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    except Exception as e:
        update_job(job_id, status="error", detail=friendly_ai_error(e)[:900], progress="실패")


async def run_video_job(job_id: str, params: dict):
    """해설 영상 만들기를 백그라운드에서 돌린다."""
    try:
        update_job(job_id, progress="장면을 나누는 중...")
        res = await generate_video(**params)
        if not res.get("success"):
            update_job(job_id, status="error", detail=res.get("detail", "")[:500], progress="실패")
            return
        # 💡 Gemini 음성이 막혀(한도 · 키 문제) 무료 기계 목소리로 만들어졌으면 알려준다
        voice_note = " (기계 목소리로 대신 만듦)" if res.get("voice") == "gtts" else ""
        if res.get("voice_note"):        # 내 목소리 · AI 음성으로 만들려다 실패 → 왜 그랬는지 알려준다
            voice_note += f" · {res['voice_note']}"[:260]
        update_job(job_id, status="done", progress=f"장면 {res.get('scene_count', 0)}개로 완성{voice_note}",
                   result=res.get("url", ""), meta={"title": res.get("title", ""), "video_id": res.get("id", "")},
                   done_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    except Exception as e:
        update_job(job_id, status="error", detail=friendly_ai_error(e)[:900], progress="실패")


@app.post("/api/admin/jobs/questions")
async def start_question_job(
    q_mode: str = Form(...),
    q_types: str = Form(...),
    cnt_killer: int = Form(0),
    cnt_semi: int = Form(0),
    cnt_high: int = Form(0),
    cnt_mid: int = Form(0),
    cnt_low: int = Form(0),
    q_text: str = Form(""),
    q_texts: str = Form(""),
    q_principle: str = Form(""),
    start_num: int = Form(1),
    source_counts: str = Form(""),
    verify: bool = Form(True),
    title: str = Form(""),
    subject: str = Form("korean"),
    files: Optional[List[UploadFile]] = File(None),
    name: str = Depends(current_admin_name),
):
    """문제 출제를 작업으로 맡긴다. 바로 작업 번호만 돌려주고, 출제는 서버가 이어서 한다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    total = cnt_killer + cnt_semi + cnt_high + cnt_mid + cnt_low
    if total <= 0:
        return {"success": False, "detail": "문항 수를 1개 이상 지정해주세요."}

    # 요청이 끝나면 업로드 파일이 닫히므로 지금 다 읽어서 들고 간다
    mem_files = []
    for f in (files or []):
        if f.filename:
            mem_files.append(MemUpload(f.filename, f.content_type or "application/octet-stream", await f.read()))

    params = {
        "q_mode": q_mode, "q_types": q_types,
        "cnt_killer": cnt_killer, "cnt_semi": cnt_semi, "cnt_high": cnt_high,
        "cnt_mid": cnt_mid, "cnt_low": cnt_low,
        "q_text": q_text, "q_texts": q_texts, "q_principle": q_principle,
        "start_num": start_num, "source_counts": source_counts,
        "verify": verify, "subject": subject,
        "files": mem_files or None, "_": True,
    }
    job_title = title or "제목 없는 출제"
    subj = normalize_subject(subject)
    job_id = await asyncio.to_thread(
        create_job, "questions", job_title, name,
        {"total": total, "start_num": start_num, "subject": subj},
    )
    # generate_stream 에 넘길 인자와 섞이지 않게, 작업용 정보는 따로 담아 둔다
    params["_job_meta"] = {"title": job_title, "subject": subj}
    asyncio.create_task(run_question_job(job_id, params))
    return {"success": True, "job_id": job_id}


@app.post("/api/admin/jobs/video")
async def start_video_job(text: str = Form(...), title: str = Form(""), question_no: int = Form(0),
                          script: str = Form(""), my_voice: str = Form("1"),
                          name: str = Depends(current_admin_name)):
    """해설 영상 만들기를 작업으로 맡긴다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    me = get_admin_doc(name)
    if not me or not me.get("is_owner"):
        return {"success": False, "detail": "이 기능은 원장님 계정만 사용할 수 있습니다."}
    if not text.strip():
        return {"success": False, "detail": "영상으로 만들 설명 내용을 입력해주세요."}

    label = (title.strip() or "해설영상") + (f" — {question_no}번" if question_no else "")
    job_id = await asyncio.to_thread(create_job, "video", label, name, {"question_no": question_no})
    asyncio.create_task(run_video_job(job_id, {
        "text": text, "title": title, "question_no": question_no, "script": script, "name": name,
        "my_voice": my_voice,
    }))
    return {"success": True, "job_id": job_id}


@app.get("/api/admin/jobs", dependencies=[Depends(verify_admin)])
def list_jobs(limit: int = 20):
    """맡겨둔 작업들. 화면을 떠났다 돌아와도 여기서 결과를 찾아갈 수 있다."""
    if db is None:
        return {"success": False, "jobs": []}
    rows = [{"id": d.id, **d.to_dict()} for d in db.collection("jobs").stream()]
    rows.sort(key=lambda r: str(r.get("created_at", "")), reverse=True)
    out = []
    for r in rows[:max(1, min(100, limit))]:
        if job_is_stale(r):
            r["status"] = "stalled"
            r["detail"] = r.get("detail") or "서버가 다시 시작되어 작업이 끊긴 것 같습니다. 다시 맡겨주세요."
        # 목록에서는 본문까지 실어 보내지 않는다(길다). 있다는 사실만 알려주고,
        # 실제 내용은 작업 하나를 열어볼 때 준다.
        out.append({k: v for k, v in r.items() if k not in ("result", "partial")}
                   | {"has_result": bool(r.get("result")), "has_partial": bool(r.get("partial"))})
    running = sum(1 for r in out if r["status"] == "running")
    return {"success": True, "jobs": out, "running": running}


@app.get("/api/admin/jobs/{job_id}", dependencies=[Depends(verify_admin)])
def get_job(job_id: str):
    if db is None:
        return {"success": False}
    doc = job_ref(job_id).get()
    if not doc.exists:
        return {"success": False, "detail": "이미 지워졌거나 없는 작업입니다."}
    row = {"id": doc.id, **doc.to_dict()}
    if job_is_stale(row):
        row["status"] = "stalled"
    return {"success": True, "job": row}


@app.delete("/api/admin/jobs/{job_id}", dependencies=[Depends(verify_admin)])
def delete_job(job_id: str):
    if db is not None:
        job_ref(job_id).delete()
    return {"success": True}


# ─────────────────────────────────────────────────────────
# 관리자 - 문제 생성 스트리밍
# ─────────────────────────────────────────────────────────
@app.post("/api/admin/generate_stream")
async def generate_stream(
    q_mode: str = Form(...),
    q_types: str = Form(...),
    cnt_killer: int = Form(0),
    cnt_semi: int = Form(0),
    cnt_high: int = Form(0),
    cnt_mid: int = Form(0),
    cnt_low: int = Form(0),
    q_text: str = Form(""),
    q_texts: str = Form(""),
    q_principle: str = Form(""),
    start_num: int = Form(1),
    source_counts: str = Form(""),
    verify: bool = Form(True),
    subject: str = Form("korean"),
    files: Optional[List[UploadFile]] = File(None),
    _: bool = Depends(verify_admin),
):
    total = cnt_killer + cnt_semi + cnt_high + cnt_mid + cnt_low
    start_num = max(1, start_num)
    subj_key = normalize_subject(subject)

    # 💡 한 번에 너무 많은 문항을 요청하면 응답이 길어져 품질이 떨어지고 실패/비용 부담도 커져서,
    # 20문항씩 나눠 여러 번 요청한 뒤 결과를 합친다.
    QUESTIONS_PER_BATCH = 20
    # 💡 글자로 된 PDF는 텍스트만 뽑아 보내면 원본을 통째로 올릴 때보다 AI에 보내는
    #    양이 크게 줄어 사용료가 절약된다. 이 글자 수에 못 미치면 스캔본(그림)으로
    #    보고 원본을 그대로 보여준다.
    PDF_TEXT_MIN_CHARS = 200

    # 난이도를 미리 섞어둔다 — 자료마다 난이도가 골고루 섞이고,
    # 문항이 난이도 순서대로 줄 서는 것도 자연히 방지된다.
    tier_pool = (
        ["killer"] * cnt_killer + ["semi"] * cnt_semi + ["high"] * cnt_high
        + ["mid"] * cnt_mid + ["low"] * cnt_low
    )
    random.shuffle(tier_pool)

    def build_difficulty_block(tiers):
        """이번 배치에 실제로 포함된 난이도만 원칙과 함께 프롬프트에 싣는다."""
        if q_mode != "신규" or not tiers:
            return ""
        sections = []
        for key in ("killer", "semi", "high", "mid", "low"):
            cnt = tiers.count(key)
            if cnt > 0:
                sections.append(f"■ {DIFFICULTY_PRINCIPLES[key][0]} — {cnt}문항\n{DIFFICULTY_PRINCIPLES[key][1]}")
        return "\n\n[난이도별 출제 원칙 - 지정된 문항 수와 출제 기준을 반드시 지켜서 출제하세요]\n" + "\n\n".join(sections)

    types_block = ""
    if q_mode == "신규" and q_types.strip():
        types_block = f"\n\n[문제 유형]\n다음 유형으로만 문제를 구성하세요: {q_types}"

    principle_block = ""
    if q_principle.strip():
        principle_block = f"""
[출제 원칙 - 원장님이 지정한 지침이므로 아래 형식 규칙 다음으로 최우선 반영]
{q_principle.strip()}
"""

    option_quality_block = """
[선지 품질 기준 - 반드시 지켜야 함]
- 선택지 번호는 반드시 원문자 ①②③④⑤만 사용하세요. "1)", "2)", "1.", "가." 등 다른 번호 형식은 절대 쓰지 마세요.
- 5개 선지는 길이와 문장 구조, 서술 수준을 서로 비슷하게 맞추세요. 정답만 유독 길거나 자세해서 티가 나면 안 됩니다.
- 각 문항의 정답은 지문 내용과 명확하게 일치/도출되는 단 하나여야 합니다. 정답이 여러 개로 해석되거나 애매한 문항은 만들지 마세요.
- 오답 선지도 그럴듯하게 구성하세요: 지문의 다른 부분과 살짝 뒤바꾸거나, 그럴듯하지만 틀린 인과관계를 넣거나, 지문 내용을 미묘하게 왜곡해서 만드세요. 지문과 전혀 무관하거나 상식적으로 말이 안 되는 오답은 넣지 마세요.
- 정답은 반드시 지문 내용만으로 판단해서 정하세요. 절대로 "①②③④⑤①②③④⑤..."처럼 번호를 순서대로 반복하거나, 오름차순/내림차순 등 예측 가능한 규칙으로 정답 번호를 미리 정해두지 마세요. 정답 번호가 문항마다 규칙적인 패턴을 이루면 학생이 지문을 읽지 않고도 정답을 맞힐 수 있으므로 절대 금지입니다. (특정 번호가 한쪽으로 심하게 몰리는 것도 피해야 하지만, 그보다 "패턴이 생기지 않는 것"이 훨씬 중요합니다.)
- [정답 및 해설]에서는 정답 근거와 함께, 왜 나머지 선지들이 틀렸는지도 지문의 구체적인 부분을 근거로 짧게 설명하세요.
- [보기] 박스는 그 문항을 풀기 위해 실제로 별도 참고자료(도표, 추가 지문, 통계 등)가 꼭 필요한 경우에만 사용하세요. 대부분의 문항에는 [보기]가 필요 없으니 억지로 만들지 마세요. 해설·정답표 등 다른 어떤 곳에도 [보기]나 박스형 서식을 쓰지 마세요.
- 문항은 난이도 순서(킬러→준킬러→...→하 또는 그 반대)대로 배치하지 말고, 지정된 난이도별 문항 수는 정확히 지키되 문항이 나오는 순서는 섞어서 배치하세요. 예를 들어 1번이 쉬운 문제, 2번이 어려운 문제, 3번이 중간 난이도인 식으로 난이도를 예측할 수 없게 구성하세요."""

    exam_style_block = """
[시험지 형식 - 실제 학교 시험지/주간지 형식을 그대로 따르세요]
- 지문 앞에는 반드시 "※ 다음 글을 읽고 물음에 답하시오." 같은 안내 발문을 붙이세요. (시(詩)나 짧은 글이면 "※ 다음을 읽고 물음에 답하시오."도 가능)
- 문학 작품(시, 소설, 수필 등)이라면 지문 끝에 반드시 출처를 표기하세요. 형식은 "- 윤동주, 「길」" 처럼 낫표(「 」)를 사용합니다. 비문학 지문은 출처를 쓰지 않습니다.
- 지문 안의 특정 구절이나 단어를 묻는 문항을 낼 때는, 지문의 해당 위치에 ㉠ ㉡ ㉢ (구절/단어용) 또는 ⓐ ⓑ ⓒ (어휘·표현용) 기호를 직접 표시해 넣고, 발문에서 그 기호를 가리키세요. 예: "㉠에 대한 이해로 가장 적절한 것은?", "문맥상 ⓐ와 바꿔 쓰기에 가장 적절한 것은?"
- ★밑줄★ 기호를 붙인 자리는 실제 시험지처럼 반드시 밑줄을 그어야 합니다. 기호 바로 뒤, 밑줄 칠 부분을 <u>와 </u>로 감싸세요. 기호는 밑줄 바깥에 둡니다.
  예: ㉠<u>길에 나아갑니다</u> / 담 저 쪽에 ⓐ<u>내</u>가 남아 있는 까닭이고
  밑줄의 범위는 발문에서 묻는 딱 그만큼으로 정확히 잡으세요. 어디서 시작해 어디서 끝나는지 학생이 알 수 없으면 문항이 성립하지 않습니다.
- "밑줄 친 ~"이라는 표현을 발문에 쓰려면, 반드시 지문에 <u>...</u>로 실제 밑줄이 그어져 있어야 합니다. 밑줄을 긋지 않았으면 그 표현을 쓰지 마세요.
- 밑줄은 이렇게 기호를 붙여 가리키는 자리에만 쓰세요. 강조하고 싶다고 아무 데나 <u>를 쓰면 시험지가 지저분해집니다.
- 지문을 여러 덩어리로 나눠 묻는 문항(구성/전개 방식, 부분별 이해)을 낼 때는, 지문의 각 구획 앞에 [A] [B] [C] [D] [E] 표시를 넣고 발문에서 "[A]~[E]에 대한 이해로 적절하지 않은 것은?" 처럼 가리키세요. 시(詩)는 연 단위, 산문은 문단 단위로 나눕니다.
- 발문은 실제 시험지 문체를 쓰세요: "~에 대한 이해로 가장 적절한 것은?", "~에 대한 설명으로 적절하지 않은 것은?", "윗글과 [보기]를 비교한 내용으로 가장 적절한 것은?", "밑줄 친 시어들 중, 시적 의미와 기능이 ㉠과 가장 유사한 것은?" 등.
- 전체 문항 중 일부는 "적절하지 않은 것은?" 형태의 부정 발문으로 내세요. 모든 문항을 긍정 발문으로만 구성하지 마세요.
- [보기]를 쓰는 문항은 주로 '다른 작품/자료를 제시하고 윗글과 비교'하는 유형입니다. 이때 [보기] 안의 인용 작품에도 "- 김소월, 「나의 집」" 처럼 출처를 표기하세요."""

    example_block = """
[좋은 문항 예시 - 아래와 같은 형식/수준으로 출제하세요. 내용과 문항 번호(1번)는 예시일 뿐이며, 실제로는 주어진 지문 내용과 지정된 시작 번호를 따르세요]
[지문]
※ 다음 글을 읽고 물음에 답하시오.

[A]
잃어버렸습니다.
무얼 어디다 잃었는지 몰라
두 손이 주머니를 더듬어
㉠<u>길에 나아갑니다</u>.

[B]
돌과 돌과 돌이 끝없이 연달아
길은 돌담을 끼고 갑니다.

[C]
풀 한 포기 없는 이 길을 걷는 것은
담 저 쪽에 ⓐ<u>내</u>가 남아 있는 까닭이고

- 윤동주, 「길」

(※ 실제로는 주어진 지문 전체를 한 글자도 바꾸지 말고 그대로 싣고, 위처럼 구획 표시와 기호를 넣습니다. 기호를 붙인 자리는 위 예시처럼 <u>...</u>로 밑줄을 그어 범위를 분명히 합니다. 비문학 지문이면 출처 표기는 생략합니다.)

1. [A]~[C]에 대한 이해로 적절하지 않은 것은?
① [A]에서 화자는 잃어버린 대상을 알지 못한 상태로 그것을 찾기 위한 태도를 보이고 있군.
② [B]에서 길은 공간적으로 연속되지만 돌담으로 인해 단절감을 함께 자아내고 있군.
③ [C]에서 화자는 길을 걷는 행위의 이유를 담 저쪽의 존재와 연결 짓고 있군.
④ [A]와 [C]는 모두 화자가 상실을 인식하고 있음을 드러내고 있군.
⑤ [B]에서 화자는 길을 걷기를 포기하고 돌담 안쪽으로 돌아서고 있군.

2. 문맥을 고려할 때 ㉠의 의미로 가장 적절한 것은?
① 화자가 잃어버린 대상을 되찾기 위해 나아가는 삶의 여정
② 화자가 타인과의 관계를 회복하기 위해 마련한 만남의 장소
③ 화자가 과거의 기억을 지우기 위해 선택한 도피의 통로
④ 화자가 자연과 하나 되기 위해 찾아낸 안식의 공간
⑤ 화자가 현실의 고통을 잊기 위해 상상해 낸 관념의 세계

[정답 및 해설]
1. 정답 ⑤
[B]는 길이 돌담을 끼고 끝없이 이어지는 모습을 제시할 뿐, 화자가 길 걷기를 포기하거나 돌아선다는 내용은 나타나 있지 않으므로 ⑤가 적절하지 않다. ①은 [A]의 "무얼 어디다 잃었는지 몰라"와 "길에 나아갑니다"에서 확인된다. ②는 돌담이 길을 따라 이어지며 경계를 이루는 데서 알 수 있다. ③은 [C]의 "담 저 쪽에 내가 남아 있는 까닭"에서 드러난다. ④는 [A]의 "잃어버렸습니다"와 [C]의 "잃은 것"이라는 인식에서 확인된다.

2. 정답 ①
㉠'길'은 화자가 잃어버린 것을 찾기 위해 걸어 나가는 공간이며, 시 전체에서 삶의 여정을 상징하므로 ①이 적절하다. ② 타인과의 만남을 위한 장소라는 근거는 없다. ③ 기억을 지우려는 도피와는 반대로 잃은 것을 찾으려는 태도가 나타난다. ④ 자연과의 합일을 지향하는 모습은 드러나지 않는다. ⑤ 관념적 상상 공간이 아니라 화자가 실제로 걸어 나가는 공간으로 형상화되어 있다.

[정답표]
1번 ⑤
2번 ①"""

    def build_prompt(tiers, batch_start, include_passage, source=None, multi=False):
        n = len(tiers) if tiers else total
        batch_end = batch_start + n - 1
        source = source or {"label": "", "text": q_text}
        if include_passage:
            order_rule = "- 반드시 다음 순서로, 각 섹션을 정확히 한 번씩만 출력하세요: [지문] (문제 출제에 사용한 지문 전체를 한 글자도 바꾸거나 생략하지 말고 그대로 먼저 제시) → 문항들(①②③④⑤ 선지 포함) → [정답 및 해설] → [정답표]. [지문]이 없으면 학생이 무엇을 보고 푸는지 알 수 없으니 절대 빠뜨리지 마세요."
        else:
            order_rule = "- 지문은 앞 회차에서 이미 제시했으므로 [지문] 섹션을 절대 다시 출력하지 마세요. 곧바로 문항부터 시작해서 문항들 → [정답 및 해설] → [정답표] 순서로만 출력하세요. 단, 지문에 표시했던 ㉠ ⓐ [A] 등의 기호는 앞 회차와 동일한 위치(밑줄 범위까지)를 가리키도록 일관되게 사용하세요."
        # 자료를 여러 개 올린 경우, 이번 회차에는 그중 하나만 첨부해서 보낸다.
        # 그래도 "다른 자료를 기웃거리지 말라"고 못 박아 둬야 결과가 안정적이다.
        source_block = ""
        if multi:
            if source["parts"]:
                where = "지금 첨부된 이 자료"
                spread = f"\n- 이 자료에 지문이 여러 편 담겨 있다면, {n}문항이 그 지문들에 고르게 걸치도록 배분하세요."
            else:
                where = "아래에 주어진 이 지문"
                spread = ""
            source_block = f"""
[이번 회차에 사용할 자료 - 반드시 지킬 것]
- 이번에 출제할 대상은 '{source["label"]}' 하나뿐입니다. {where}의 내용만으로 {n}문항을 모두 출제하세요.{spread}
- 여기에 없는 다른 작품이나 글을 끌어와서 출제하지 마세요. 앞 회차에서 다룬 지문도 다시 쓰지 마세요.
"""

        return f"""다음 지문을 바탕으로 {n}문항의 객관식 문제를 출제해줘.

[출력 형식 규칙 - 반드시 지켜야 함]
- 마크다운 문법을 절대 사용하지 마세요. 굵게 표시하는 ** 기호, 제목에 쓰는 # 또는 ## 기호를 쓰지 마세요.
- 부등호/꺾쇠 기호 <, >는 절대 사용하지 마세요.
- 순수한 일반 텍스트로만 작성하세요. 강조가 필요하면 기호 없이 줄바꿈이나 문장으로 구분하세요.
{order_rule}
- 문항 번호는 1번이 아니라 반드시 {batch_start}번부터 시작해서 {batch_end}번까지 순서대로 매기세요 (예: {batch_start}. ... {batch_start + 1}. ... 식으로). [정답 및 해설]과 [정답표]에서도 같은 번호를 그대로 사용하세요.
{exam_style_block}
{option_quality_block}
{example_block}
{build_difficulty_block(tiers)}{types_block}
{principle_block}{source_block}
{source["text"]}"""

    # 💡 자료를 '출제 원천' 단위로 나눈다.
    #    예전에는 여러 파일을 한 번에 통째로 붙여서 보냈는데, 그러면 AI가 그중
    #    한 파일만 붙잡고 전 문항을 뽑아버렸다. 이제는 자료 하나당 따로 요청을 보내고,
    #    그 자료에서 몇 문항을 낼지도 원장님이 정한 수를 그대로 따른다.
    # 붙여넣은 지문들 — 한 덩어리로 합치지 않고 지문마다 따로 출제한다.
    passages = []
    if q_texts.strip():
        try:
            parsed = json.loads(q_texts)
            if isinstance(parsed, list):
                passages = [str(t).strip() for t in parsed if str(t).strip()]
        except (ValueError, TypeError):
            passages = []
    if not passages and q_text.strip():
        passages = [q_text.strip()]

    sources = []
    for i, text in enumerate(passages):
        head = " ".join(text.split())[:24]
        label = f"지문 {i + 1}" + (f" — {head}…" if head else "")
        sources.append({"label": label, "text": text, "parts": []})
    if files:
        for f in files:
            if f.filename:
                file_bytes = await f.read()
                # 💡 글자 PDF는 텍스트만 뽑아 보낸다 (사용료 절약). 다만 수학은 도형·그래프가
                #    문제의 일부라 글자만 뽑으면 문제가 어긋나므로 원본을 그대로 보여준다.
                extracted = ""
                if subj_key != "math" and f.filename.lower().endswith(".pdf"):
                    try:
                        doc = fitz.open(stream=file_bytes, filetype="pdf")
                        extracted = "".join(page.get_text() for page in doc)
                        doc.close()
                    except Exception:
                        extracted = ""
                if len(extracted.strip()) >= PDF_TEXT_MIN_CHARS:
                    sources.append({"label": f.filename, "text": extracted.strip(), "parts": []})
                else:
                    # 스캔본이거나 이미지 파일이면 원본을 그대로 보여줘야 한다. 이 자료는
                    # 문항 수에 따라 여러 배치로 나뉠 때마다 매번 다시 통째로 보내지므로,
                    # 여기서 줄여두면 그만큼 여러 번 절약된다.
                    cdata, ctype = compress_image_for_ai(file_bytes, f.content_type or "application/octet-stream")
                    sources.append({
                        "label": f.filename,
                        "text": "",
                        "parts": [{"mime_type": ctype, "data": cdata}],
                    })
    if not sources:
        sources = [{"label": "", "text": q_text, "parts": []}]
    # 지문 하나 + 파일 없음 = 예전과 똑같은 상황이므로 자료 구분 문구를 붙이지 않는다
    if len(sources) == 1 and not sources[0]["parts"]:
        sources[0]["label"] = ""

    def split_evenly(amount: int, n: int) -> list:
        """20문항을 6개 자료에 나누면 4,4,3,3,3,3 처럼 최대한 고르게 쪼갠다."""
        if n <= 0:
            return []
        base, rem = divmod(max(0, amount), n)
        return [base + (1 if i < rem else 0) for i in range(n)]

    # 원장님이 자료별 문항 수를 정해 보냈으면 그대로 쓰고, 아니면 고르게 나눈다.
    counts = None
    if source_counts.strip():
        try:
            parsed = json.loads(source_counts)
            if (isinstance(parsed, list) and len(parsed) == len(sources)
                    and all(isinstance(x, int) and x >= 0 for x in parsed)
                    and sum(parsed) == total):
                counts = parsed
        except (ValueError, TypeError):
            counts = None
    if counts is None:
        counts = split_evenly(total, len(sources))
    for s, c in zip(sources, counts):
        s["count"] = c

    def split_sections(text: str):
        """AI 출력에서 (지문+문항) / [정답 및 해설] / [정답표] 세 부분을 분리한다."""
        body, expl, table = text, "", ""
        if "[정답표]" in body:
            body, table = body.rsplit("[정답표]", 1)
        if "[정답 및 해설]" in body:
            body, expl = body.split("[정답 및 해설]", 1)
        return body.strip(), expl.strip(), table.strip()

    # 💡 스캔본·사진 자료는 배치마다, 그리고 검수할 때마다 통째로 다시 보내진다.
    #    40문항에 검수까지 켜면 같은 사진을 네 번 보내는 셈이다. 그래서 처음 한 번만
    #    읽어 글로 옮겨두고, 그 뒤로는 옮긴 글로 출제·검수한다.
    #    옮겨 적기에 실패하거나 너무 짧으면 원본 사진을 그대로 쓴다 — 사용료를 아끼려다
    #    출제 자체를 망치는 쪽이 훨씬 나쁘기 때문.
    OCR_MIN_CHARS = 300

    async def transcribe_source(source: dict, model) -> bool:
        """자료를 한 번 읽어 글로 옮긴다. 성공하면 True (source가 글 기반으로 바뀐다)."""
        ocr_prompt = """첨부된 자료에 적힌 글을 하나도 빠뜨리지 말고 그대로 옮겨 적으세요.

[반드시 지킬 것]
- 요약하거나 다듬지 말고, 보이는 글자 그대로 옮기세요. 맞춤법도 고치지 마세요.
- 문단 나눔과 줄 바꿈, 시(詩)의 연 구분을 원본대로 살리세요.
- 작품 제목, 지은이, 출처가 적혀 있으면 그것도 함께 옮기세요.
- 표는 각 행을 한 줄씩, 칸은 | 로 구분해 옮기세요.
- 그림·사진·도표처럼 글로 옮길 수 없는 것은 그 자리에 [그림: 무엇을 나타내는 그림인지 한 줄 설명] 형태로 적으세요.
- 글자가 흐려 확실하지 않은 부분은 [?] 로 표시하고 넘어가세요. 지어내지 마세요.
- 옮긴 글 외에 인사말이나 설명을 덧붙이지 마세요."""
        try:
            resp = await asyncio.to_thread(model.generate_content, [ocr_prompt] + source["parts"])
            text = (resp.text or "").strip()
        except Exception:
            return False
        if len(text) < OCR_MIN_CHARS:
            return False
        source["text"] = text
        source["parts"] = []
        return True

    async def verify_and_refine(draft_text: str, source: dict, model) -> str:
        """💡 정답이 실제 지문과 어긋나거나(오채점), 정답 선지만 유독 티가 나서 지문을
        안 읽어도 맞힐 수 있는 문항을 한 번 더 걸러내기 위한 자체 검수 단계.
        초안을 그대로 다시 넣고 AI 스스로 지문과 대조해 고치게 한 뒤, 고친 결과로 교체한다.
        검수 중 오류가 나면(타임아웃 등) 검수 없이 초안을 그대로 쓴다 — 품질 저하보다
        실패로 전체 출제가 끊기는 쪽이 더 나쁘기 때문."""
        verify_prompt = f"""아래는 방금 만든 문제/정답 및 해설/정답표 세트입니다. 첨부된(또는 아래 제시된) 원본 지문과 문항 하나하나를 다시 대조해서 스스로 검수하고, 문제가 있으면 직접 고쳐 최종본을 만드세요.

[검수 기준 - 문제가 있으면 반드시 고칠 것]
1. 정답표·해설에 적힌 정답 번호가 실제 지문 내용과 정확히 일치하는지 다시 확인하세요. 어긋나 있으면(오채점) 정답 번호를 바로잡고, 해설과 정답표도 함께 고치세요.
2. 정답 선지만 유독 길거나 자세하거나 서술 방식이 달라서 지문을 읽지 않고도 정답이 한눈에 티가 나는 문항이 있으면, 선지들의 길이와 문장 구조를 서로 비슷하게 다시 쓰세요. (선지의 참·거짓, 정답 여부 자체는 절대 바꾸지 마세요.)
3. 오답 선지가 지문과 무관하거나 너무 뻔하게 틀려서 소거법만으로 쉽게 답이 나오는 문항이 있으면, 지문 내용을 살짝 비튼 더 그럴듯한 오답으로 다시 쓰세요.
4. 문항들의 정답 번호가 규칙적인 패턴(오름차순·반복 등)을 이루고 있으면, 문항 내용과 정답 자체는 바꾸지 말고 선지 순서만 재배치해 패턴을 깨세요. 그에 맞춰 해설·정답표도 갱신하세요.
5. 오탈자, 원문자(①②③④⑤) 형식 오류, 마크다운 기호(**, # 등) 사용 여부도 함께 점검해 고치세요.

문제가 없는 부분은 그대로 두세요. 최종 결과는 초안과 동일한 순서([지문]이 포함돼 있었다면 지문 그대로 → 문항 → [정답 및 해설] → [정답표])로, 다른 설명이나 안내문 없이 그 형식 그대로만 출력하세요.

[방금 만든 초안]
{draft_text}"""
        if not source["parts"]:
            verify_prompt += f"""

[원본 지문]
{source["text"]}"""
        try:
            vresp = await asyncio.to_thread(model.generate_content, [verify_prompt] + source["parts"])
            vtext = (vresp.text or "").strip()
            return vtext if vtext else draft_text
        except Exception:
            return draft_text

    async def iter_batches():
        try:
            model = get_best_model(prefer_quality=True)
        except Exception as e:
            yield f"❌ AI 생성 실패\n{friendly_ai_error(e)}"
            return

        # 💡 검수는 '초안을 지문과 대조해 고치는' 확인 작업이라 빠른 모델로도 충분하다.
        #    출제와 같은 고급 모델로 검수까지 하면 사용료가 그대로 두 배가 되므로,
        #    검수만 빠른 모델로 돌려 품질은 지키면서 비용을 크게 줄인다.
        verify_model = model
        if verify:
            try:
                verify_model = get_best_model(prefer_quality=False)
            except Exception:
                verify_model = model

        # 💡 '보이는 글자를 그대로 옮겨 적기'도 판단이 필요한 일이 아니라 빠른 모델로 충분하다.
        #    여기에 고급 모델을 쓰면 아끼려고 한 일에 도로 돈을 쓰게 된다.
        try:
            ocr_model = get_best_model(prefer_quality=False)
        except Exception:
            ocr_model = model

        explanations, answer_tables = [], []
        cursor = start_num
        tier_cursor = 0
        active = [s for s in sources if s["count"] > 0] or sources[:1]
        multi = len(active) > 1

        for src_idx, source in enumerate(active):
            n_src = source["count"] if source["count"] > 0 else total
            src_tiers = tier_pool[tier_cursor:tier_cursor + n_src]
            tier_cursor += n_src

            # 한 자료에서 20문항이 넘으면 그 자료 안에서 다시 나눠 요청한다
            sub_batches = [src_tiers[i:i + QUESTIONS_PER_BATCH]
                           for i in range(0, len(src_tiers), QUESTIONS_PER_BATCH)] or [[]]

            # 💡 사진·스캔본을 몇 번이나 다시 보내게 되는지 먼저 세어 본다.
            #    두 번 이상이면 한 번만 읽어 글로 옮겨두는 편이 싸다.
            #    수학은 도형·그래프 자체가 문제라 글로 옮기면 문제가 어긋나므로 그대로 둔다.
            sends = len(sub_batches) * (2 if verify else 1)
            if source["parts"] and subj_key != "math" and sends >= 2:
                if await transcribe_source(source, ocr_model):
                    yield f"\n[안내] '{source.get('label') or '올린 자료'}'를 한 번 읽어 글로 옮겼습니다. 이제 이 글로 출제합니다.\n\n"
                else:
                    yield f"\n[안내] '{source.get('label') or '올린 자료'}'는 글로 옮기지 못해 원본 그대로 출제합니다.\n\n"

            if multi:
                yield f"\n※ [{source['label']}] 자료에서 {n_src}문항\n\n"

            for b_idx, tiers in enumerate(sub_batches):
                prompt = build_prompt(tiers, cursor, include_passage=(b_idx == 0),
                                      source=source, multi=multi)
                try:
                    resp = await asyncio.to_thread(model.generate_content, [prompt] + source["parts"])
                    text = resp.text
                except Exception as e:
                    yield f"\n\n❌ {cursor}번부터 출제하는 중 오류가 발생했습니다.\n{friendly_ai_error(e)}"
                    return

                if verify:
                    text = await verify_and_refine(text, source, verify_model)
                body, expl, table = split_sections(text)
                if body:
                    yield body + "\n\n"
                if expl:
                    explanations.append(expl)
                if table:
                    answer_tables.append(table)
                cursor += len(tiers) if tiers else total

        if explanations:
            yield "[정답 및 해설]\n" + "\n\n".join(explanations) + "\n\n"
        if answer_tables:
            yield "[정답표]\n" + "\n".join(answer_tables) + "\n"

    return StreamingResponse(iter_batches(), media_type="text/plain")


@app.post("/api/admin/generate_explainer")
async def generate_explainer(
    q_text: str = Form(""),
    files: Optional[List[UploadFile]] = File(None),
    _: bool = Depends(verify_admin),
):
    """학생에게 그대로 배포할 수 있는 지문 해설 자료 생성.
    (원문 지문 / 쉬운 설명 / 꼭 알아야 할 내용 / 출제 포인트 / 헷갈리기 쉬운 내용)"""
    source_text = q_text.strip()
    file_parts = []
    if files:
        for f in files:
            if not f.filename:
                continue
            file_bytes = await f.read()
            extracted = ""
            if f.filename.lower().endswith(".pdf"):
                try:
                    doc = fitz.open(stream=file_bytes, filetype="pdf")
                    extracted = "".join(page.get_text() for page in doc)
                except Exception:
                    extracted = ""
            if extracted.strip():
                source_text = (source_text + "\n\n" + extracted).strip() if source_text else extracted.strip()
            else:
                # PDF 텍스트 추출이 안 됐거나(스캔본 등) 이미지 파일이면 원본을 그대로 AI에게 보여준다
                cdata, ctype = compress_image_for_ai(file_bytes, f.content_type or "application/octet-stream")
                file_parts.append({"mime_type": ctype, "data": cdata})

    if not source_text.strip() and not file_parts:
        def empty_response():
            yield "❌ 지문 내용을 입력하거나 자료 파일을 먼저 업로드해주세요."

        return StreamingResponse(empty_response(), media_type="text/plain")

    prompt = f"""아래 지문을 학생들에게 그대로 나눠줄 수 있는 해설 자료로 정리해줘.

[출력 형식 규칙 - 반드시 지켜야 함]
- 마크다운 문법을 절대 사용하지 마세요. 굵게 표시하는 ** 기호, 제목에 쓰는 # 또는 ## 기호를 쓰지 마세요.
- 부등호/꺾쇠 기호 <, >는 절대 사용하지 마세요.
- 순수한 일반 텍스트로만 작성하고, 아래 5개 섹션을 반드시 이 순서대로, 각 제목을 대괄호로 표시해서 작성하세요.

[원문 지문]
아래 [지문]에 주어진 내용을 한 글자도 바꾸거나 요약하지 말고 그대로 옮기세요. 파일에서 추출되어 줄바꿈이나 띄어쓰기가 어색한 부분이 있다면 문단 구분만 자연스럽게 정리하고, 문장 내용 자체는 절대 고치지 마세요.

[쉬운 설명]
지문의 핵심 내용과 전체 흐름을 학생 눈높이에 맞춰 쉬운 말로 풀어서 설명하세요. 어려운 개념이나 용어가 있으면 비유나 구체적인 예시를 들어 이해를 도와주세요.

[꼭 알아야 할 내용]
이 지문에서 학생이 반드시 이해하고 넘어가야 하는 핵심 포인트를 항목별로 정리하세요.

[출제 포인트]
이 지문으로 실제 시험(내신/모의고사)을 낸다면 주로 어떤 부분이, 어떤 방식으로 출제되는지 구체적으로 설명하세요.

[헷갈리기 쉬운 내용]
학생들이 이 지문에서 자주 착각하거나 헷갈려하는 지점을 짚어주고, 왜 헷갈리는지와 정확한 이해를 함께 제시하세요.

[지문]
{source_text}"""

    contents = [prompt] + file_parts
    try:
        # 💡 비용 절감: 해설자료는 빠른(저렴한) 모델 사용. 품질이 가장 중요한 '문제 출제'에만 pro 모델을 씀
        model = get_best_model()
        response = model.generate_content(contents, stream=True)

        def iter_response():
            try:
                for chunk in response:
                    if chunk.text:
                        yield chunk.text
            except Exception as stream_err:
                # 💡 스트리밍 도중(레이트리밋, 세이프티 차단 등) 실패도 화면에 실제 사유가 보이게 함
                yield f"\n\n❌ AI 생성 중 오류가 발생했습니다.\n{friendly_ai_error(stream_err)}"

        return StreamingResponse(iter_response(), media_type="text/plain")
    except Exception as e:
        # 💡 이전엔 무슨 오류든 똑같은 안내문만 보여줘서 원인 파악이 불가능했음.
        # 실제 예외 메시지(모델 이름 오류, 429 레이트리밋, 세이프티 차단 등)를 그대로 노출.
        err_msg = str(e)

        def err_response():
            yield f"❌ AI 생성 실패\n{friendly_ai_error(err_msg)}"

        return StreamingResponse(err_response(), media_type="text/plain")


# ─────────────────────────────────────────────────────────
# 관리자 - 해설 영상 자동 생성 (텍스트 → 세로형 쇼츠 영상)
#   해설 텍스트를 AI가 짧은 구어체 장면들로 나누면, 장면마다 자막 슬라이드 +
#   TTS 음성을 입힌 짧은 영상 클립을 만들어 이어붙인다. 원장님이 직접
#   촬영/편집하지 않아도, 방금 만든 해설 자료를 그대로 붙여넣기만 하면
#   학생에게 바로 배포할 수 있는 영상이 나온다.
# ─────────────────────────────────────────────────────────
VIDEO_MAX_SCENES = explain_video.MAX_LINES


_OPTION_MARKERS = ["①", "②", "③", "④", "⑤"]


def _split_question_options(problem_text: str):
    """문항 텍스트에서 발문(stem)과 ①~⑤ 선지 5개를 분리한다. 형식이 원문자 5개를
    순서대로 갖추지 못했으면(서술형 등) 선지 없이 (전체 텍스트, [])를 돌려준다."""
    positions = []
    for mk in _OPTION_MARKERS:
        idx = problem_text.find(mk)
        if idx == -1:
            return problem_text.strip(), []
        positions.append(idx)
    if positions != sorted(positions):
        return problem_text.strip(), []
    stem = problem_text[:positions[0]].strip()
    stem = PROBLEM_NUM_RE.sub("", stem, count=1)
    options = []
    for i in range(5):
        start = positions[i]
        end = positions[i + 1] if i + 1 < 5 else len(problem_text)
        options.append(problem_text[start:end].strip())
    return stem, options


def _extract_option_number(answer_text: str) -> int:
    """정답표의 '③' 또는 '3번' 같은 표기에서 1~5 사이 정답 번호를 뽑는다."""
    for i, ch in enumerate(_OPTION_MARKERS):
        if ch in (answer_text or ""):
            return i + 1
    m = re.search(r"[1-5]", answer_text or "")
    return int(m.group(0)) if m else 0


def _evidence_excerpt(passage: str, quote: str, radius: int = 60):
    """근거 문장이 지문 안에서 실제로 발견되면 그 앞뒤 맥락을 살짝 포함한 짧은 발췌문과,
    그 발췌문 안에서 근거 문장이 시작·끝나는 글자 위치를 돌려준다. 못 찾으면(AI가 지문에
    없는 문장을 만들어낸 경우 등) 지문 앞부분만 강조 없이 보여준다."""
    quote = (quote or "").strip()
    idx = passage.find(quote) if quote else -1
    if idx == -1:
        return passage[:200].strip(), None
    start = max(0, idx - radius)
    end = min(len(passage), idx + len(quote) + radius)
    excerpt = passage[start:end].strip()
    rel_idx = excerpt.find(quote)
    return excerpt, (rel_idx, rel_idx + len(quote)) if rel_idx != -1 else None


async def analyze_question_for_video(preamble: str, problem_text: str, explanation_text: str) -> dict:
    """문항 하나를 영상으로 만들기 위해, AI에게 (1) 지문에서 그대로 가져온 근거 문장,
    (2) 오답 선지별 짧은 이유, (3) 구어체 내레이션 대본을 뽑아달라고 요청한다.
    실패하면 빈 값을 돌려주고, 호출부에서 안전하게 대체한다."""
    prompt = f"""아래는 지문형 문제 하나와 그 해설입니다. 이 문제를 설명하는 영상 자료를 만들기 위한 정보를 추출해줘.

[규칙]
- evidence_quote: 정답의 근거가 되는 부분을 아래 [지문]에서 한 글자도 바꾸지 말고 문장부호까지 정확히 그대로 옮겨줘. 통째로 길게 옮기지 말고, 핵심 문장 하나(또는 이어지는 두 문장) 정도로 짧게.
- wrong_reasons: 정답이 아닌 선택지 번호(1~5 중 정답 제외)마다, 왜 틀렸는지 한 문장(15~35자)으로. 지문의 어떤 내용과 어긋나는지 짚어 줘. 정답 선택지 번호는 넣지 마세요.
- narration: 학생에게 소리 내어 설명하듯 자연스러운 구어체 문장 5~9개. 순서는 ① 지문 근거 설명 1~2문장 → ② 정답 설명 → ③ 매력적인 오답들 설명.
  선지를 말하는 문장은 반드시 "3번은", "1번 선지는"처럼 번호로 시작해 (화면에서 그 선지에 O/X가 찍힌다). 한 문장에 선지 하나만 말해. 한 문장은 20~50자 정도로.
  지문 근거를 말하는 문장에는 선지 번호나 '정답'이라는 말을 넣지 마.
- diagram: 지문 내용을 한눈에 정리해 주는 도표 장면 하나. 지문의 흐름 · 대비 · 관계 · 핵심 개념을 정리하면 문제 풀이에 도움이 될 때만 넣고, 아니면 null.
  아래 [화면 모양] 중 keyword · list · timeline · compare · relation 하나를 골라. 그 lines 는 narration 과 겹치지 않게 지문 정리만 2~4문장.
- 다른 설명 없이 아래 형식의 JSON 객체 하나만 출력해: {{"evidence_quote": "...", "wrong_reasons": {{"1": "...", "2": "..."}}, "narration": ["...", "..."], "diagram": {{...}} 또는 null}}

{video_diagrams.STORYBOARD_GUIDE}

[지문]
{preamble}

[문제와 선택지]
{problem_text}

[해설]
{explanation_text}"""
    try:
        model = get_best_model()
        resp = await asyncio.to_thread(model.generate_content, prompt)
        # 💡 답이 길어져(도표까지) 끝 쉼표 · 앞뒤 군말이 섞이기 쉽다 — 너그럽게 읽는다
        data = video_diagrams.parse_json_reply(resp.text or "")
        if not isinstance(data, dict):
            raise ValueError("JSON 아님")
        return {
            "evidence_quote": str(data.get("evidence_quote", "")).strip(),
            "wrong_reasons": {str(k): str(v).strip() for k, v in (data.get("wrong_reasons") or {}).items()},
            "narration": [str(s).strip() for s in (data.get("narration") or []) if str(s).strip()],
            "diagram": _clean_question_diagram(data.get("diagram")),
        }
    except Exception:
        return {"evidence_quote": "", "wrong_reasons": {}, "narration": []}


def render_question_video(question_no: int, preamble: str, problem_text: str,
                           explanation_text: str, answer_text: str, analysis: dict, mine: bool = True):
    """블로킹 작업이므로 asyncio.to_thread로 감싸서 호출한다. mine: 내 목소리(설정돼 있을 때)로 읽을지.
    인트로 → 지문 근거(형광펜) → 선택지 분석(O/X) → 끝 화면. 그리기는 explain_video.py."""
    stem, options = _split_question_options(problem_text)
    correct_idx = _extract_option_number(answer_text)
    # 💡 화면이 넓어져 근거 앞뒤 맥락을 예전보다 넉넉히 보여준다 (글자 크기는 알아서 맞춘다)
    excerpt, span = _evidence_excerpt(preamble, analysis.get("evidence_quote", ""), radius=150)
    narration = analysis.get("narration") or _fallback_split_scenes(explanation_text or problem_text)
    # 근거 설명은 지문 화면에, 선지를 말하는 문장부터는 선택지 화면에 (반씩 자르지 않는다)
    passage_lines, option_lines = explain_video.split_narration(narration)
    diagram = _clean_question_diagram(analysis.get("diagram"))
    extra = [video_diagrams.build_scene(diagram)] if diagram else []
    return explain_video.render_question_video(
        question_no, excerpt, span, stem, options, correct_idx, analysis.get("wrong_reasons", {}),
        passage_lines, option_lines, extra_scenes=extra, mine=mine,
    )


def _clean_question_diagram(diagram):
    """문항 영상에 끼울 지문 정리 도표. 제목 · 원문 장면은 이미 따로 있으므로 받지 않는다."""
    sc = video_diagrams.clean_scene(diagram) if diagram else None
    if not sc or sc["type"] not in ("keyword", "list", "timeline", "compare", "relation"):
        return None
    sc["lines"] = sc["lines"][:6]
    return sc


def render_explain_video(storyboard: list, title: str = "", mine: bool = True):
    """블로킹 작업(음성 만들기 + 영상 그리기)이므로 asyncio.to_thread로 감싸서 호출한다.
    storyboard: make_video_storyboard 가 만든 장면 설계도 (장면마다 내용에 맞는 도표)."""
    return video_diagrams.render_storyboard_video(storyboard, title=title, mine=mine)


def _fallback_split_scenes(text: str) -> list:
    """AI 장면 분리가 실패했을 때 쓰는 안전망 — 문장 부호 기준으로 기계적으로 쪼갠다."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?。])\s+", text) if s.strip()]
    scenes, cur = [], ""
    for s in sentences:
        if cur and len(cur) + len(s) > 70:
            scenes.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        scenes.append(cur)
    return scenes[:VIDEO_MAX_SCENES] or [text[:200]]


async def make_video_storyboard(text: str) -> list:
    """해설 글을 AI가 '장면 설계도'로 바꾼다 — 장면마다 내용에 맞는 화면(연표 · 비교표 ·
    관계도 · 핵심 개념 · 원문 형광펜 …)과 읽을 문장. 실패하면 문장만 크게 보여주는 장면 하나로."""
    try:
        model = get_best_model()
        resp = await asyncio.to_thread(model.generate_content,
                                       video_diagrams.storyboard_prompt(text, VIDEO_MAX_SCENES))
        storyboard = video_diagrams.parse_storyboard(resp.text or "", VIDEO_MAX_SCENES)
        if storyboard:
            return storyboard
    except Exception as e:
        print(f"[해설영상] 장면 설계 실패 → 문장 나누기로 대신합니다: {e}")
    return [{"type": "caption", "lines": _fallback_split_scenes(text)}]


@app.post("/api/admin/ai_status")
async def ai_status(name: str = Depends(current_admin_name)):
    """AI가 지금 쓸 수 있는 상태인지 아주 짧은 호출 한 번으로 확인한다.

    💡 크레딧이 떨어진 줄 모르고 30분짜리 출제를 맡겼다가 뒤늦게 실패를 보는 일이
       있었다. 시작하기 전에 1초 만에 확인할 수 있게 한다. 호출 비용이 들므로
       원장님 계정만 쓸 수 있고, 답도 한 글자만 받도록 최소로 요청한다."""
    me = await asyncio.to_thread(get_admin_doc, name)
    if not me or not me.get("is_owner"):
        return {"success": False, "detail": "이 기능은 원장님 계정만 사용할 수 있습니다."}

    try:
        model_name = get_best_model().model_name
    except Exception:
        model_name = ""

    try:
        resp = await asyncio.to_thread(safe_generate, "1+1은? 숫자만 답해.")
        reply = (getattr(resp, "text", "") or "").strip()
        return {
            "success": True,
            "ok": True,
            "model": model_name,
            "reply": reply[:40],
            "message": "AI가 정상 동작합니다. 출제·해설 영상·채점 모두 바로 쓰실 수 있습니다.",
        }
    except Exception as e:
        return {
            "success": True,
            "ok": False,
            "model": model_name,
            "message": friendly_ai_error(e),
        }


def parse_manual_script(script: str, question_no: int) -> dict:
    """원장님이 손수 고친 대본(JSON)을 읽어들인다.
    💡 이 길로 들어오면 AI를 한 번도 부르지 않으므로 사용료가 들지 않는다.
       형식이 어긋나면 빈 값을 돌려주고, 호출부에서 AI 쪽으로 넘긴다."""
    raw = (script or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}

    if question_no > 0:
        narration = [str(x).strip() for x in (data.get("narration") or []) if str(x).strip()]
        reasons = {}
        for k, v in (data.get("wrong_reasons") or {}).items():
            txt = str(v).strip()
            if txt:
                reasons[str(k)] = txt[:40]
        out = {
            "evidence_quote": str(data.get("evidence_quote", "")).strip(),
            "wrong_reasons": reasons,
            "narration": narration[:VIDEO_MAX_SCENES],
            "diagram": _clean_question_diagram(data.get("diagram")),
        }
        # 하나라도 채워져 있어야 손수 만든 대본으로 인정한다
        return out if (out["evidence_quote"] or out["wrong_reasons"] or out["narration"] or out["diagram"]) else {}

    # 💡 문장 목록(["...", ...])도, 장면 설계도([{"type": "list", ...}, ...])도 받는다
    storyboard = video_diagrams.parse_storyboard(data.get("scenes") or [], VIDEO_MAX_SCENES)
    return {"scenes": storyboard} if storyboard else {}


@app.post("/api/admin/video_draft")
async def video_draft(text: str = Form(...), question_no: int = Form(0),
                      name: str = Depends(current_admin_name)):
    """영상 대본 초안을 AI 없이 만들어 돌려준다.
    💡 원장님이 이 초안을 고쳐서 그대로 영상으로 만들면 AI 사용료가 한 푼도 들지 않는다.
       문장 부호를 기준으로 기계적으로 나누기만 하므로 공짜다."""
    me = await asyncio.to_thread(get_admin_doc, name)
    if not me or not me.get("is_owner"):
        return {"success": False, "detail": "이 기능은 원장님 계정만 사용할 수 있습니다."}
    source_text = (text or "").strip()
    if not source_text:
        return {"success": False, "detail": "영상으로 만들 설명 내용을 입력해주세요."}

    if question_no > 0:
        parsed = parse_question_bank_content(source_text)
        problem_text = parsed["problems"].get(question_no)
        if not problem_text:
            return {"success": False, "detail": f"{question_no}번 문항을 찾지 못했습니다. 문항 번호와 내용을 확인해주세요."}
        explanation_text = parsed["explanations"].get(question_no, "")
        answer_text = parsed["answers"].get(question_no, "")
        stem, options = _split_question_options(problem_text)
        correct = _extract_option_number(answer_text)
        return {
            "success": True,
            "question_no": question_no,
            "stem": stem,
            "options": options,
            "correct": correct,
            "preamble": parsed["preamble"][:4000],
            "evidence_quote": "",
            "wrong_reasons": {str(n): "" for n in range(1, len(options) + 1) if n != correct},
            "narration": _fallback_split_scenes(explanation_text or problem_text),
        }

    return {"success": True, "scenes": _fallback_split_scenes(source_text)}


@app.post("/api/admin/generate_video")
async def generate_video(text: str = Form(...), title: str = Form(""), question_no: int = Form(0),
                          script: str = Form(""), my_voice: str = Form("1"),
                          name: str = Depends(current_admin_name)):
    # 💡 해설 영상 자동 생성은 서버 비용(AI 호출 + TTS + 렌더링)이 크게 드는 기능이라,
    # 다른 관리자 계정이 아니라 원장님(is_owner)만 쓸 수 있도록 제한한다.
    me = get_admin_doc(name)
    if not me or not me.get("is_owner"):
        return {"success": False, "detail": "이 기능은 원장님 계정만 사용할 수 있습니다."}
    source_text = text.strip()
    if not source_text:
        return {"success": False, "detail": "영상으로 만들 설명 내용을 입력해주세요."}
    # 💡 내 목소리(ElevenLabs)는 글자 수만큼 크레딧이 든다. 화면에서 끄면("0") AI 음성으로 만든다.
    mine = str(my_voice).strip() != "0"

    if question_no > 0:
        # 💡 문항별 모드: 단순 자막이 아니라, 지문에서 근거가 되는 부분을 실제로
        # 강조해서 보여주고 선택지별로 정답/오답 이유까지 화면에 함께 띄운다.
        parsed = parse_question_bank_content(source_text)
        problem_text = parsed["problems"].get(question_no)
        if not problem_text:
            return {"success": False, "detail": f"{question_no}번 문항을 찾지 못했습니다. 문항 번호와 내용을 확인해주세요."}
        preamble = parsed["preamble"]
        explanation_text = parsed["explanations"].get(question_no, "")
        answer_text = parsed["answers"].get(question_no, "")
        # 💡 손수 고친 대본이 넘어왔으면 AI를 부르지 않는다 (사용료 0원).
        analysis = parse_manual_script(script, question_no)
        used_ai = not analysis
        if used_ai:
            analysis = await analyze_question_for_video(preamble, problem_text, explanation_text)
        try:
            rendered = await asyncio.to_thread(
                render_question_video, question_no, preamble, problem_text, explanation_text, answer_text, analysis,
                mine,
            )
        except Exception as e:
            return {"success": False, "detail": f"영상 생성에 실패했습니다: {e}"}
        scene_count = 5 if analysis.get("diagram") else 4
        safe_title = (title.strip() or f"{question_no}번 문항 해설영상")[:60]
    else:
        manual = parse_manual_script(script, 0)
        used_ai = not manual
        scenes = manual.get("scenes") if manual else await make_video_storyboard(source_text)
        if not scenes:
            return {"success": False, "detail": "장면을 나누지 못했습니다. 내용을 조금 더 자세히 입력해주세요."}
        try:
            rendered = await asyncio.to_thread(render_explain_video, scenes, title.strip(), mine)
        except Exception as e:
            return {"success": False, "detail": f"영상 생성에 실패했습니다: {e}"}
        scene_count = len(scenes)       # 장면(화면) 수
        safe_title = (title.strip() or "해설영상")[:60]

    url = save_bytes(rendered.video, f"{safe_title}.mp4", "explain_videos", "video/mp4")
    # 💡 voice: "mine"(원장님 목소리) / "gemini"(AI 음성) / "gtts"(Gemini 음성이 막혀 무료 기계 목소리로 대신함)
    voice, seconds = rendered.voice, round(rendered.seconds, 1)
    voice_note = getattr(rendered, "note", "") or ""     # 내 목소리로 못 만들었을 때 그 까닭

    doc_id = uuid.uuid4().hex
    if db is not None:
        await asyncio.to_thread(lambda: db.collection("explain_videos").document(doc_id).set({
            "title": safe_title, "url": url, "scene_count": scene_count, "question_no": question_no,
            "used_ai": used_ai, "voice": voice, "seconds": seconds,
            "source_text": source_text[:2000],
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }))
    return {"success": True, "id": doc_id, "title": safe_title, "url": url, "voice_note": voice_note,
            "scene_count": scene_count, "used_ai": used_ai, "voice": voice, "seconds": seconds}


VOICE_TEST_TEXT = "안녕하세요. 이 목소리로 해설 영상을 만들어 드릴게요."


@app.get("/api/admin/video_voice")
def video_voice_status(name: str = Depends(current_admin_name)):
    """해설 영상을 어떤 목소리로 만들 수 있는지. (키 값은 돌려주지 않는다 — 있다/없다만)"""
    return {"success": True, "mine": explain_video.my_voice_ready(), "ai": bool(explain_video._api_key())}


@app.post("/api/admin/video_voice_test")
async def video_voice_test(kind: str = Form("mine"), name: str = Depends(current_admin_name)):
    """목소리 미리 듣기 — 정해진 짧은 한 문장만 읽는다(사용량을 아끼려고 문장은 고정).
    kind: "mine"(내 목소리) / "ai"(AI 음성). 안 되면 왜 안 되는지 그대로 알려준다."""
    me = get_admin_doc(name)
    if not me or not me.get("is_owner"):
        return {"success": False, "detail": "이 기능은 원장님 계정만 사용할 수 있습니다."}
    try:
        if kind == "ai":
            pcm = await asyncio.to_thread(explain_video.gemini_tts, VOICE_TEST_TEXT)
            mime, raw = "audio/wav", explain_video.pcm_to_wav(explain_video.tidy_pcm(pcm))
        else:
            if not explain_video.my_voice_ready():
                return {"success": False, "detail": "내 목소리가 아직 설정되지 않았습니다. 서버 환경변수 "
                                                    "ELEVENLABS_API_KEY · ELEVENLABS_VOICE_ID 를 넣어주세요."}
            mime, raw = "audio/mpeg", await asyncio.to_thread(explain_video.eleven_mp3, VOICE_TEST_TEXT)
    except Exception as e:
        return {"success": False, "detail": str(e)[:300]}
    return {"success": True, "text": VOICE_TEST_TEXT,
            "audio": f"data:{mime};base64," + base64.b64encode(raw).decode()}


UNSURE_REPORT_MAX_ROWS = 400      # 한 번에 훑어볼 제출 기록 수


# ─────────────────────────────────────────────────────────
# 원장님이 학생 대신 채점하기
#   💡 학생이 직접 낸 것과 기록이 똑같아야 한다. 그래서 채점 로직을 새로 짜지 않고
#      학생용 제출 함수를 그대로 부른다. 점수·오답·모름·경험치·알림까지 전부 같은 길.
# ─────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────
# 푸시 알림 — 학생 휴대폰/브라우저로 보낸다
#   💡 VAPID 키는 서버가 처음 켜질 때 스스로 만들어 Firestore에 저장해두고
#      계속 그걸 쓴다. 원장님이 따로 키를 설정하실 필요가 없다.
# ─────────────────────────────────────────────────────────
_vapid_keys_cache = None


def get_vapid_keys() -> dict:
    """공개키·개인키·발신자 표시를 돌려준다. 없으면 새로 만들어 저장한다."""
    global _vapid_keys_cache
    if _vapid_keys_cache:
        return _vapid_keys_cache
    if db is None:
        return {}
    doc_ref = db.collection("settings").document("push_vapid")
    doc = doc_ref.get()
    if doc.exists:
        data = doc.to_dict() or {}
        if data.get("private_pem") and data.get("public_b64"):
            _vapid_keys_cache = data
            return data

    from cryptography.hazmat.primitives.asymmetric import ec  # noqa: F401 (형식 확인용)
    from cryptography.hazmat.primitives import serialization
    vapid = Vapid01()
    vapid.generate_keys()
    priv_pem = vapid.private_pem()
    if isinstance(priv_pem, bytes):
        priv_pem = priv_pem.decode()
    raw_pub = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    pub_b64 = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode()
    data = {"private_pem": priv_pem, "public_b64": pub_b64, "subject": "mailto:owner@logyedu.co.kr"}
    doc_ref.set(data)
    _vapid_keys_cache = data
    return data


def save_push_subscription(student_name: str, endpoint: str, p256dh: str, auth: str):
    """학생 기기 하나를 등록한다. 같은 기기가 다시 등록하면 갱신만 한다."""
    if db is None or not student_name or not endpoint:
        return
    doc_id = sanitize_doc_id(hashlib.sha1(endpoint.encode("utf-8")).hexdigest())
    db.collection("push_subs").document(doc_id).set({
        "student_name": student_name, "endpoint": endpoint,
        "p256dh": p256dh, "auth": auth,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })


def remove_push_subscription(endpoint: str):
    if db is None or not endpoint:
        return
    doc_id = sanitize_doc_id(hashlib.sha1(endpoint.encode("utf-8")).hexdigest())
    db.collection("push_subs").document(doc_id).delete()


_vapid_signer_cache = None
LAST_PUSH_ERROR = ""        # 원장님 '테스트' 단추가 실패 까닭을 보여줄 수 있게 남겨 둔다


def get_vapid_signer():
    """저장해 둔 개인키(PEM 글자)를 서명용 키 객체로 바꾼다.

    💡 예전에는 PEM 글자를 pywebpush 에 그대로 넘겼다. pywebpush 는 그 글자를 PEM으로
       읽지 못해('Could not deserialize key data') 보내기 전에 매번 실패했고, 그 실패를
       '보냄'으로 세고 있어서 알림이 한 번도 가지 않았는데도 아무도 몰랐다."""
    global _vapid_signer_cache
    if _vapid_signer_cache is None:
        keys = get_vapid_keys()
        pem = keys.get("private_pem", "") if keys else ""
        if not pem:
            return None
        _vapid_signer_cache = Vapid01.from_pem(pem.encode() if isinstance(pem, str) else pem)
    return _vapid_signer_cache


def _push_one(sub_doc, title: str, body: str, url: str, tag: str) -> str:
    """구독 하나에 실제로 쏜다.
    'sent' 보냄 / 'gone' 기기가 사라짐(410·404, 정리한다) / 'error' 그 밖의 실패(구독은 남긴다)."""
    global LAST_PUSH_ERROR
    keys = get_vapid_keys()
    signer = get_vapid_signer()
    if not keys or signer is None:
        LAST_PUSH_ERROR = "알림 키를 불러오지 못했습니다."
        return "error"
    payload = json.dumps({"title": title, "body": body, "url": url or "/", "tag": tag or "logyedu"})
    subscription_info = {
        "endpoint": sub_doc["endpoint"],
        "keys": {"p256dh": sub_doc["p256dh"], "auth": sub_doc["auth"]},
    }
    try:
        pywebpush.webpush(
            subscription_info=subscription_info, data=payload,
            vapid_private_key=signer,
            vapid_claims={"sub": keys.get("subject", "mailto:owner@logyedu.co.kr")},
            # 휴대폰이 꺼져 있어도 하루 동안은 기다렸다 켜지면 전한다
            ttl=86400,
            timeout=6,
        )
        return "sent"
    except pywebpush.WebPushException as e:
        status = getattr(e.response, "status_code", None)
        if status in (404, 410):
            return "gone"   # 기기에서 알림을 껐거나 앱을 지웠다 — 조용히 정리한다
        body_txt = e.response.text[:200] if getattr(e, "response", None) is not None else ""
        LAST_PUSH_ERROR = f"{status or ''} {body_txt or e}".strip()
        print("푸시 전송 실패:", LAST_PUSH_ERROR)
        return "error"
    except Exception as e:
        LAST_PUSH_ERROR = f"{type(e).__name__}: {e}"[:300]
        print("푸시 전송 실패:", LAST_PUSH_ERROR)
        return "error"


def _push_to_docs(docs, title: str, body: str, url: str, tag: str) -> int:
    sent = 0
    for d in docs:
        row = d.to_dict() or {}
        if not row.get("endpoint"):
            continue
        result = _push_one(row, title, body, url, tag)
        if result == "sent":
            sent += 1
        elif result == "gone":
            db.collection("push_subs").document(d.id).delete()
    return sent


def send_push_to_student(student_name: str, title: str, body: str, url: str = "", tag: str = "") -> int:
    """한 학생의 모든 기기로 보낸다."""
    if db is None or not student_name:
        return 0
    docs = list(db.collection("push_subs").where("student_name", "==", student_name).stream())
    return _push_to_docs(docs, title, body, url, tag)


def send_push_to_all(title: str, body: str, url: str = "", tag: str = "") -> int:
    """등록된 모든 학생 기기로 보낸다 (공지·전체 과제용)."""
    if db is None:
        return 0
    docs = list(db.collection("push_subs").stream())
    return _push_to_docs(docs, title, body, url, tag)


def send_push_to_audience(subject: str, target_class, title: str, body: str, url: str = "", tag: str = "") -> int:
    """대상으로 고른 학생에게만 보낸다.

    subject 를 비우면 과목은 따지지 않고 반만 본다 (과제·공지용).
    target_class 는 반 이름 하나여도 되고 여러 개의 목록이어도 된다.
    둘 다 비우면 결국 전원에게 간다 (task_visible_to_student 가 전부 통과시킨다)."""
    if db is None:
        return 0
    docs = list(db.collection("push_subs").stream())
    seen_students = {}
    for d in docs:
        row = d.to_dict() or {}
        name = row.get("student_name", "")
        if name and name not in seen_students:
            seen_students[name] = task_visible_to_student(subject, target_class, name)
    sent = 0
    for d in docs:
        row = d.to_dict() or {}
        name = row.get("student_name", "")
        if not seen_students.get(name):
            continue
        result = _push_one(row, title, body, url, tag)
        if result == "sent":
            sent += 1
        elif result == "gone":
            db.collection("push_subs").document(d.id).delete()
    return sent


def send_push_to_names(names, title: str, body: str, url: str = "", tag: str = "") -> int:
    """정해진 학생들에게만 앱 알림을 보낸다(학생을 고른 공지)."""
    wanted = set(names or [])
    if db is None or not wanted:
        return 0
    sent = 0
    for d in db.collection("push_subs").stream():
        row = d.to_dict() or {}
        if row.get("student_name", "") not in wanted:
            continue
        result = _push_one(row, title, body, url, tag)
        if result == "sent":
            sent += 1
        elif result == "gone":
            db.collection("push_subs").document(d.id).delete()
    return sent


# ─────────────────────────────────────────────────────────
# 새 글 → 학생 카카오 알림톡
#   학생 휴대폰 번호와 솔라피(알림톡) 키는 홈페이지 서버(logyedu.com)에 있다.
#   여기서는 '누구에게(이 글이 보이는 학생 이름)'만 골라 그 서버에 넘기고, 보내기는 그쪽이 한다.
#     LOGYEDU_SITE_URL  홈페이지 서버 주소 (비우면 https://logyedu.com)
#     NOTIFY_SECRET     두 서버가 같이 아는 비밀 글자. 비우면 카톡은 보내지 않는다(앱 알림은 그대로).
# ─────────────────────────────────────────────────────────
def audience_names(subject: str, target_class) -> list:
    """이 글이 보이는 학생 이름(퇴원생 · 다른 반 제외)."""
    if db is None:
        return []
    targets = normalize_target_classes(target_class)
    out = []
    for d in db.collection("students").stream():
        data = d.to_dict() or {}
        if task_visible_to_student(subject, targets, d.id, info=targeting_info_from(data)):
            out.append(d.id)
    return out


@app.post("/api/admin/site_token")
def admin_site_token(x_notify_secret: Optional[str] = Header(None)):
    """홈페이지(logyedu.com) 관리자 화면이 원장님 대신 관리자 토큰을 받아 간다.

    💡 2026-11-09: 상담 · 학생 공지 · 출제 · 영어 단어 시험 관리를 logyedu.com 관리자 화면(알림·소식)으로
       옮기면서, 그 화면 안에 이 앱을 틀(iframe)로 열어 쓴다. 원장님이 다시 로그인하지 않게
       두 서버가 같이 아는 NOTIFY_SECRET 이 맞을 때만 원장님 토큰을 내준다(홈페이지는 원장님 계정에만 건넨다)."""
    secret = os.environ.get("NOTIFY_SECRET", "").strip()
    if not secret or not x_notify_secret or not secrets.compare_digest(secret, x_notify_secret.strip()):
        raise HTTPException(status_code=403, detail="forbidden")
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    return {"success": True, "admin_token": issue_admin_token("원장님"), "admin_name": "원장님", "is_owner": True,
            "role": admin_roles.OWNER}


class TelegramRelayReq(BaseModel):
    text: str = ""


@app.post("/api/notify/telegram")
def notify_telegram(req: TelegramRelayReq, x_notify_secret: Optional[str] = Header(None)):
    """💡 2026-11-28 원장님: 홈페이지(logyedu.com) 서버의 알림(학부모 답장 · 상담 신청)을 원장님 텔레그램으로.
    텔레그램 봇 키(TELEGRAM_TOKEN · TELEGRAM_CHAT_ID)는 이 서버에만 있어서, 두 서버가 같이 아는
    NOTIFY_SECRET 이 맞을 때만 대신 보내 준다."""
    secret = os.environ.get("NOTIFY_SECRET", "").strip()
    if not secret or not x_notify_secret or not secrets.compare_digest(secret, x_notify_secret.strip()):
        raise HTTPException(status_code=403, detail="forbidden")
    text = str(req.text or "").strip()[:3500]
    if not text:
        return {"success": False, "detail": "보낼 글이 없습니다."}
    token = os.environ.get("TELEGRAM_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token or not os.environ.get("TELEGRAM_CHAT_ID"):
        return {"success": False, "detail": "학생 앱 서버에 TELEGRAM_TOKEN · TELEGRAM_CHAT_ID 가 없습니다."}
    send_telegram_message(text)
    return {"success": True}


@app.get("/api/notice/homework_status")
def notice_homework_status(date: str = "", x_notify_secret: Optional[str] = Header(None)):
    """홈페이지(logyedu.com) 알림장이 묻는다: 수업일 즈음 과제를 누가 냈고 누가 안 냈는지.

    두 서버가 같이 아는 NOTIFY_SECRET 이 맞아야 답한다(학생 이름 · 제출 여부라서).
    계산은 homework_status.py 에 있다."""
    secret = os.environ.get("NOTIFY_SECRET", "").strip()
    if not secret or not x_notify_secret or not secrets.compare_digest(secret, x_notify_secret.strip()):
        raise HTTPException(status_code=403, detail="forbidden")
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import homework_status as hs
    day = hs.parse_day(date) or now_kst().date()
    try:
        homeworks = [{"title": d.id, **(d.to_dict() or {})} for d in db.collection("homeworks").stream()]
        roster = [(d.id, targeting_info_from(d.to_dict() or {})) for d in db.collection("students").stream()]

        def audience(hw):
            targets = task_target_classes(hw)
            return [n for n, info in roster if task_visible_to_student("", targets, n, info=info)]

        def reports(title):
            rows = (db.collection("reports").where("task_name", "==", title)
                    .where("type", "==", "과제 제출").stream())
            return [r.to_dict() or {} for r in rows]

        return {"success": True, "date": day.isoformat(),
                "homeworks": hs.build(day, homeworks, reports, audience, deadline_passed)}
    except Exception as e:
        print("[알림장 과제 확인] 실패:", e)
        return {"success": False, "detail": "과제 기록을 불러오지 못했습니다."}


def board_audience_names(row: dict) -> list:
    """이 공지가 보이는 학생 이름(퇴원생 제외)."""
    if db is None:
        return []
    return [d.id for d in db.collection("students").stream()
            if board_visible_to_student(row, d.id, info=targeting_info_from(d.to_dict() or {}))]


def kakao_new_post_now(kind: str, title: str, deadline: str, names: list) -> dict:
    """새 글 카톡을 홈페이지 서버에 맡기고 결과를 돌려준다(관리자 화면에 보여 줄 수 있게).

    돌려주는 것: sent(맡긴 수) · no_phone(번호 없는 학생) · unknown(홈페이지 명단에 없는 이름) · error(설정 문제)."""
    out = {"sent": 0, "no_phone": [], "unknown": [], "error": ""}
    secret = os.environ.get("NOTIFY_SECRET", "").strip()
    if not secret:
        out["error"] = "카톡 연결 설정(NOTIFY_SECRET)이 학생 앱 서버(Render korean-ai-tutor)에 없습니다."
        return out
    if not names:
        out["error"] = "카톡을 받을 학생이 없습니다."
        return out
    base = (os.environ.get("LOGYEDU_SITE_URL", "").strip() or "https://logyedu.com").rstrip("/")
    try:
        r = requests.post(f"{base}/api/notify/new-post",
                          json={"kind": kind, "title": str(title or "")[:60],
                                "deadline": str(deadline or ""), "names": list(names)},
                          headers={"X-Notify-Secret": secret}, timeout=90)
    except Exception as e:
        print(f"[카톡 새 글 알림] 실패: {e}")
        out["error"] = "홈페이지 서버(logyedu.com)에 연결하지 못했습니다."
        return out
    print(f"[카톡 새 글 알림] {kind} '{title}' {len(names)}명 → {r.status_code} {r.text[:200]}")
    if r.status_code == 403:
        out["error"] = "두 서버의 NOTIFY_SECRET 값이 서로 다릅니다(Render 두 서비스의 값을 똑같이 맞춰 주세요)."
        return out
    try:
        data = r.json()
    except Exception:
        out["error"] = f"홈페이지 서버 응답 오류 ({r.status_code})"
        return out
    if not data.get("ok"):
        out["error"] = data.get("error") or "보내지 못했습니다."
        return out
    out["no_phone"] = data.get("noPhone") or []
    out["unknown"] = data.get("unknown") or []
    if not data.get("enabled"):
        out["error"] = "새 글 알림 템플릿이 연결되지 않았습니다. Render logyedu-site 에 SOLAPI_TEMPLATE_NEWPOST(솔라피 템플릿 ID)를 넣어 주세요."
        return out
    out["sent"] = int(data.get("queued") or 0)
    return out


def kakao_new_post(kind: str, title: str, deadline: str, subject: str, target_class, names=None) -> None:
    """새 공지 · 과제 · 퀴즈 · 모의고사를 학생 카톡으로 알린다. 게시는 기다리지 않게 따로 돌린다.
    names 를 주면(학생을 고른 공지) 반 대신 그 명단에게 보낸다."""
    if not os.environ.get("NOTIFY_SECRET", "").strip() or db is None:
        return

    def run():
        try:
            to_names = list(names) if names is not None else audience_names(subject, target_class)
            if to_names:
                kakao_new_post_now(kind, title, deadline, to_names)
        except Exception as e:
            print(f"[카톡 새 글 알림] 실패: {e}")

    threading.Thread(target=run, daemon=True).start()


# ── 관리자 화면에서 보내는 카톡(안내 · 상담 · 성적 · 미제출) ────────────────
#   번호와 솔라피 키는 홈페이지 서버(logyedu.com)에만 있다. 여기서는 '누구에게 · 무엇을'만 넘긴다.
#   종류마다 카카오 검수를 받은 템플릿이 홈페이지 서버에 등록되어 있어야 한다.
KAKAO_TO = {"parents", "student", "both"}
KAKAO_TASK_TYPES = {"모의고사": "exams", "타임어택 퀴즈": "quizzes", "과제 제출": "homeworks"}


def kakao_message(kind: str, to: str, items: list) -> dict:
    """홈페이지 서버에 카톡을 맡기고 결과(보낸 수 · 번호 없는 학생 등)를 돌려준다."""
    secret = os.environ.get("NOTIFY_SECRET", "").strip()
    if not secret:
        return {"success": False, "detail": "카톡 연결 설정(NOTIFY_SECRET)이 아직 없습니다. Render 두 서버에 같은 값을 넣어 주세요."}
    if not items:
        return {"success": False, "detail": "보낼 학생이 없습니다."}
    base = (os.environ.get("LOGYEDU_SITE_URL", "").strip() or "https://logyedu.com").rstrip("/")
    try:
        r = requests.post(f"{base}/api/notify/message", json={"kind": kind, "to": to, "items": items},
                          headers={"X-Notify-Secret": secret}, timeout=90)
    except Exception as e:
        return {"success": False, "detail": f"홈페이지 서버에 연결하지 못했습니다: {e}"}
    if r.status_code == 403:
        return {"success": False, "detail": "두 서버의 NOTIFY_SECRET 값이 서로 다릅니다."}
    try:
        data = r.json()
    except Exception:
        return {"success": False, "detail": f"홈페이지 서버 응답 오류 ({r.status_code})"}
    if not data.get("ok"):
        return {"success": False, "detail": data.get("error") or "보내지 못했습니다."}
    if not data.get("enabled"):
        return {"success": False, "detail": f"이 카톡의 템플릿이 아직 연결되지 않았습니다. 홈페이지 서버(Render)에 {data.get('missing') or '템플릿 ID'} 를 넣어 주세요."}
    print(f"[카톡 {kind}] {len(items)}명 → {data.get('queued')}건")
    return {"success": True, "queued": data.get("queued", 0),
            "no_phone": data.get("noPhone") or [], "unknown": data.get("unknown") or []}


def _kakao_to(v) -> str:
    """받는 사람. 학생 앱에서 보내는 카톡은 기본이 학생 본인이다."""
    v = str(v or "student").strip()
    return v if v in KAKAO_TO else "student"


class KakaoNoticeReq(BaseModel):
    names: list = []
    to: str = "student"
    message: str = ""


@app.post("/api/admin/kakao/notice", dependencies=[Depends(verify_admin)])
async def kakao_notice(req: KakaoNoticeReq):
    """고른 학생(또는 학부모)에게 학원 안내 카톡."""
    msg = str(req.message or "").strip()
    if not msg:
        return {"success": False, "detail": "보낼 내용을 적어 주세요."}
    if len(msg) > 600:
        return {"success": False, "detail": "내용은 600자까지 보낼 수 있어요."}
    names = [str(n).strip() for n in (req.names or []) if str(n).strip()][:500]
    items = [{"name": n, "vars": {"내용": msg}} for n in dict.fromkeys(names)]
    return await asyncio.to_thread(kakao_message, "안내", _kakao_to(req.to), items)


class KakaoCounselReq(BaseModel):
    student_name: str
    title: str = "상담 결과"
    to: str = "student"


@app.post("/api/admin/kakao/counsel", dependencies=[Depends(verify_admin)])
async def kakao_counsel(req: KakaoCounselReq):
    """상담 결과가 정리됐다고 학부모께 카톡 — 내용은 학생 앱 '나의 진학 상담'에서 본다."""
    name = str(req.student_name or "").strip()
    title = str(req.title or "상담 결과").strip()[:40]
    if not name:
        return {"success": False, "detail": "학생을 고르지 못했습니다."}
    return await asyncio.to_thread(kakao_message, "상담", _kakao_to(req.to), [{"name": name, "vars": {"상담": title}}])


REPORT_LINK_VAR: dict = {}   # assist_api.report_var_for — 성적 카톡에 리포트 주소 붙이기


class KakaoTaskReq(BaseModel):
    title: str
    kind: str = "모의고사"          # 모의고사 / 타임어택 퀴즈 / 과제 제출
    to: str = "student"
    dry_run: bool = False           # True 면 보내지 않고 누구에게 갈지만 알려 준다


def _latest_reports(title: str, kind: str) -> dict:
    """그 시험 · 과제를 낸 학생 → 가장 나중에 낸 기록."""
    latest = {}
    for d in db.collection("reports").where("task_name", "==", title).where("type", "==", kind).stream():
        r = d.to_dict() or {}
        who = str(r.get("student_name", "")).strip()
        when = str(r.get("submitted_at", ""))
        if who and (who not in latest or when >= latest[who][0]):
            latest[who] = (when, r)
    return {k: v[1] for k, v in latest.items()}


def _task_doc(title: str, kind: str) -> dict:
    col = KAKAO_TASK_TYPES.get(kind)
    if not col:
        return {}
    d = db.collection(col).document(sanitize_doc_id(title)).get()
    return (d.to_dict() or {}) if d.exists else {}


def _score_text(r: dict) -> str:
    got, total = _num(r.get("score")), _num(r.get("total_score"))
    fmt = lambda x: str(int(x)) if float(x).is_integer() else str(round(float(x), 1))
    if got is None:
        return str(r.get("score", "")).strip() or "-"
    return f"{fmt(got)}점 / {fmt(total)}점" if total else f"{fmt(got)}점"


@app.get("/api/admin/overview", dependencies=[Depends(verify_admin)])
async def admin_overview(weeks: int = 8, month: str = ""):
    """학생 한눈에 보기: 주마다 출결(홈페이지 키오스크) · 숙제(과제 제출) + 최근 성적.

    이번 주가 기본으로 보이고, 학생 줄을 누르면 지난 주들이 펼쳐진다(weeks 주 전까지).
    출결은 홈페이지 서버(logyedu.com)의 /api/notify/attendance 를 NOTIFY_SECRET 으로 불러 온다.
    그 서버에 못 닿아도 성적 · 숙제는 그대로 보여 주고, 이유를 attendance_error 로 알려 준다.
    (month 는 예전 화면이 보내던 값 — 이제 쓰지 않는다)"""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import overview as ov
    today = now_kst().date()
    n_weeks = max(1, min(int(weeks or 8), 12))
    first = ov.week_start(today) - timedelta(weeks=n_weeks - 1)
    start = first.isoformat()
    # 숙제는 기간 앞쪽에 낸 것도 있으니 제출 기록은 2주 더 앞에서부터 읽는다
    reports_from = (first - timedelta(days=14)).isoformat()

    def load():
        studs = [{"name": d.id, **(d.to_dict() or {})} for d in db.collection("students").stream()]
        reps = [r.to_dict() or {} for r in db.collection("reports").where("submitted_at", ">=", reports_from).stream()]
        hws = [{"title": d.id, **(d.to_dict() or {})} for d in db.collection("homeworks").stream()]
        return studs, reps, hws

    def kiosk():
        secret = os.environ.get("NOTIFY_SECRET", "").strip()
        if not secret:
            return None, "출결 연결 설정(NOTIFY_SECRET)이 학생 앱 서버에 없습니다."
        base = (os.environ.get("LOGYEDU_SITE_URL", "").strip() or "https://logyedu.com").rstrip("/")
        try:
            r = requests.get(f"{base}/api/notify/attendance", params={"from": start, "to": today.isoformat()},
                             headers={"X-Notify-Secret": secret}, timeout=40)
        except Exception:
            return None, "홈페이지 서버(logyedu.com)에 연결하지 못했습니다."
        if r.status_code == 403:
            return None, "두 서버의 NOTIFY_SECRET 값이 서로 다릅니다."
        if r.status_code == 404:
            return None, "홈페이지 서버가 아직 출결 연결을 지원하지 않습니다(배포 전)."
        try:
            data = r.json()
        except ValueError:
            return None, "홈페이지 서버의 대답을 읽지 못했습니다."
        if not data.get("ok"):
            return None, data.get("error") or "출결을 불러오지 못했습니다."
        return data.get("students") or [], ""

    try:
        (studs, reps, hws), (att, att_err) = await asyncio.gather(asyncio.to_thread(load), asyncio.to_thread(kiosk))
        infos = {s["name"]: targeting_info_from(s) for s in studs}
        names = [s["name"] for s in studs if not infos[s["name"]].get("withdrawn")]
        homework = ov.homework_items(
            today, hws, reps, names,
            lambda hw, n: homework_visible_to_student(hw, n, info=infos.get(n)),
            deadline_passed, first)
        built = ov.build(studs, [r for r in reps if str(r.get("submitted_at", "")) >= start], att,
                         today=today, n_weeks=n_weeks, homework=homework)
    except Exception as e:
        print("[한눈에 보기] 실패:", repr(e))
        return {"success": False, "detail": "기록을 불러오지 못했습니다."}
    return {"success": True, "today": today.isoformat(), "from": start, "weeks": n_weeks,
            "rows": built["rows"], "kiosk_only": built["kiosk_only"],
            "attendance_ok": att is not None, "attendance_error": att_err,
            "attendance_by_day": bool(att) and any("presentDates" in a for a in att)}


@app.get("/api/notify/student_homework")
def notify_student_homework(name: str = "", x_notify_secret: Optional[str] = Header(None)):
    """홈페이지(logyedu.com) 학부모 전용 화면이 묻는다: 한 학생의 최근 과제와 냈는지.

    두 서버가 같이 아는 NOTIFY_SECRET 이 맞아야 답한다. 과제 이름 · 마감 · 제출 여부만 넘긴다."""
    secret = os.environ.get("NOTIFY_SECRET", "").strip()
    if not secret or not x_notify_secret or not secrets.compare_digest(secret, x_notify_secret.strip()):
        raise HTTPException(status_code=403, detail="forbidden")
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import homework_status as hs
    who = (name or "").strip()
    if not who:
        return {"success": False, "detail": "이름이 없습니다."}
    try:
        doc = db.collection("students").document(who).get()
        if not doc.exists:
            return {"success": True, "homeworks": [], "known": False}
        info = targeting_info_from(doc.to_dict() or {})
        homeworks = [{"title": d.id, **(d.to_dict() or {})} for d in db.collection("homeworks").stream()]
        mine = [r.to_dict() or {} for r in db.collection("reports").where("student_name", "==", who)
                .where("type", "==", "과제 제출").stream()]
        rows = hs.for_student(now_kst().date(), homeworks, mine,
                              lambda hw: homework_visible_to_student(hw, who, info=info),
                              deadline_passed)
        return {"success": True, "homeworks": rows, "known": True}
    except Exception as e:
        print("[학부모 화면 과제] 실패:", repr(e))
        return {"success": False, "detail": "과제 기록을 불러오지 못했습니다."}


@app.get("/api/notify/student_scores")
def notify_student_scores(name: str = "", x_notify_secret: Optional[str] = Header(None)):
    """홈페이지(logyedu.com) 학부모 전용 화면이 묻는다: 한 학생의 최근 성적.

    두 서버가 같이 아는 NOTIFY_SECRET 이 맞아야 답한다. 시험 이름 · 점수만 넘긴다."""
    secret = os.environ.get("NOTIFY_SECRET", "").strip()
    if not secret or not x_notify_secret or not secrets.compare_digest(secret, x_notify_secret.strip()):
        raise HTTPException(status_code=403, detail="forbidden")
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    import overview as ov
    who = (name or "").strip()
    if not who:
        return {"success": False, "detail": "이름이 없습니다."}
    try:
        rows = [r.to_dict() or {} for r in db.collection("reports").where("student_name", "==", who).limit(1500).stream()]
    except Exception as e:
        print("[학부모 화면 성적] 실패:", repr(e))
        return {"success": False, "detail": "기록을 불러오지 못했습니다."}
    return {"success": True, **ov.recent_scores(rows, 10)}


@app.post("/api/admin/kakao/scores", dependencies=[Depends(verify_admin)])
async def kakao_scores(req: KakaoTaskReq):
    """시험 · 퀴즈 · 과제를 낸 학생마다 자기 점수를 카톡으로."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    title = urllib.parse.unquote(req.title or "").strip()
    if req.kind not in KAKAO_TASK_TYPES or not title:
        return {"success": False, "detail": "시험을 고르지 못했습니다."}
    rows = await asyncio.to_thread(_latest_reports, title, req.kind)
    items = [{"name": n, "vars": {"시험": title[:40], "점수": _score_text(r)}} for n, r in sorted(rows.items())]
    # 💡 2026-12-15: 원장님이 템플릿에 리포트 주소 변수를 넣었으면(수업 질문 설정) 학생마다 그날 리포트 주소를 붙인다
    if not req.dry_run and REPORT_LINK_VAR.get("fn"):
        for it in items:
            it["vars"].update(await asyncio.to_thread(REPORT_LINK_VAR["fn"], it["name"]))
    if req.dry_run:
        return {"success": True, "names": [i["name"] for i in items], "count": len(items)}
    return await asyncio.to_thread(kakao_message, "성적", _kakao_to(req.to), items)


@app.post("/api/admin/kakao/missing", dependencies=[Depends(verify_admin)])
async def kakao_missing(req: KakaoTaskReq):
    """대상 학생 중 아직 안 낸 학생에게 미제출 카톡."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    title = urllib.parse.unquote(req.title or "").strip()
    if req.kind not in KAKAO_TASK_TYPES or not title:
        return {"success": False, "detail": "과제를 고르지 못했습니다."}

    def work():
        doc = _task_doc(title, req.kind)
        if not doc:
            return None, None
        subject = "" if req.kind == "과제 제출" else str(doc.get("subject", "") or "")
        audience = audience_names(subject, task_target_classes(doc))
        done = set(_latest_reports(title, req.kind).keys())
        return [n for n in audience if n not in done], doc

    missing, doc = await asyncio.to_thread(work)
    if missing is None:
        return {"success": False, "detail": "그 과제 · 시험을 찾지 못했습니다."}
    due = deadline_label(doc.get("deadline")) if doc.get("deadline") else "없음"
    items = [{"name": n, "vars": {"과제": title[:40], "마감": due}} for n in sorted(missing)]
    if req.dry_run:
        return {"success": True, "names": [i["name"] for i in items], "count": len(items)}
    return await asyncio.to_thread(kakao_message, "미제출", _kakao_to(req.to), items)


class PushSubscribeReq(BaseModel):
    student_name: str
    endpoint: str
    p256dh: str
    auth: str


@app.get("/api/push/vapid_public_key")
def push_vapid_public_key():
    keys = get_vapid_keys()
    return {"success": bool(keys), "key": keys.get("public_b64", "")}


@app.post("/api/push/subscribe")
async def push_subscribe(req: PushSubscribeReq):
    if not req.student_name.strip():
        return {"success": False, "detail": "학생 이름이 없습니다."}
    await asyncio.to_thread(save_push_subscription, req.student_name.strip(), req.endpoint, req.p256dh, req.auth)
    return {"success": True}


class PushUnsubscribeReq(BaseModel):
    endpoint: str


@app.post("/api/push/unsubscribe")
async def push_unsubscribe(req: PushUnsubscribeReq):
    await asyncio.to_thread(remove_push_subscription, req.endpoint)
    return {"success": True}


@app.post("/api/admin/push_test", dependencies=[Depends(verify_admin)])
async def push_test(student_name: str = Form(...)):
    """원장님이 알림이 실제로 뜨는지 시험 삼아 한 번 보내본다."""
    global LAST_PUSH_ERROR
    LAST_PUSH_ERROR = ""
    n = await asyncio.to_thread(
        send_push_to_student, student_name.strip(), "로지에듀",
        "테스트 알림입니다. 이게 보이면 정상 동작 중이에요!", "/", "test")
    # 💡 보내다 실패한 것을 '보냄'으로 세지 않는다 — 실패하면 까닭을 그대로 알려준다
    if n == 0 and LAST_PUSH_ERROR:
        return {"success": False, "sent": 0, "detail": LAST_PUSH_ERROR}
    return {"success": True, "sent": n}


def push_status_by_student() -> dict:
    """학생마다 알림을 켠 기기가 몇 대인지, 마지막으로 켠 때가 언제인지 모은다."""
    out = {}
    if db is None:
        return out
    for d in db.collection("push_subs").stream():
        row = d.to_dict() or {}
        name = row.get("student_name", "")
        if not name:
            continue
        cur = out.setdefault(name, {"devices": 0, "updated_at": ""})
        cur["devices"] += 1
        cur["updated_at"] = max(cur["updated_at"], row.get("updated_at", ""))
    return out


@app.get("/api/admin/push_status", dependencies=[Depends(verify_admin)])
async def push_status():
    """원장님 학생 명단에 '알림 켬' 표시를 붙이려고, 알림을 켠 학생 목록을 준다."""
    return {"success": True, "students": await asyncio.to_thread(push_status_by_student)}


# ─────────────────────────────────────────────────────────
# 예전 기록의 시각 바로잡기 (한 번만 쓰는 작업)
#   2026-09-27 오전까지 서버 시계가 영국 표준시라, 그때까지 저장된 시각이 전부
#   9시간 이르다. 서버가 스스로 적은 시각 칸만 골라 9시간을 더한다.
#   · 원장님이 직접 적은 값(과제 마감 '2026-10-05T18:00', 시험 날짜 등)은 모양이 달라 건드리지 않는다
#   · 바꾸기 전 문서를 통째로 backup_tz_fix 에 남긴다. 백업이 있는 문서는 이미 고친 것이라
#     다시 돌려도 두 번 더해지지 않는다(백업과 수정을 한 묶음으로 저장한다).
# ─────────────────────────────────────────────────────────
TZ_FIX_KEYS = {"created_at", "updated_at", "submitted_at", "uploaded_at", "used_at",
               "requested_at", "decided_at", "last_at", "at", "record_eval_at"}
TZ_FIX_CUTOFF = "2026-09-27 06:00"      # 이보다 이른 값은 옛 서버(영국 표준시)가 적은 것
TZ_FIX_BACKUP = "backup_tz_fix"
TZ_FIX_SKIP = {TZ_FIX_BACKUP, "admin_sessions", "chat_logs"}
_TZ_FIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?$")


def _tz_shift(value, key=None):
    """(고친 값, 고친 칸 수). 사전·목록 안쪽(제출 파일 이력 등)까지 따라 들어간다."""
    if isinstance(value, dict):
        out, n = {}, 0
        for k, v in value.items():
            out[k], c = _tz_shift(v, k)
            n += c
        return out, n
    if isinstance(value, list):
        out, n = [], 0
        for v in value:
            nv, c = _tz_shift(v, None)
            out.append(nv)
            n += c
        return out, n
    if (key in TZ_FIX_KEYS and isinstance(value, str) and _TZ_FIX_RE.match(value)
            and value[:16] < TZ_FIX_CUTOFF):
        fmt = "%Y-%m-%d %H:%M:%S" if len(value) == 19 else "%Y-%m-%d %H:%M"
        return (datetime.strptime(value, fmt) + timedelta(hours=9)).strftime(fmt), 1
    return value, 0


def _tz_backup_id(coll: str, doc_id: str) -> str:
    return hashlib.sha1(f"{coll}/{doc_id}".encode("utf-8")).hexdigest()


def run_tz_fix(apply: bool) -> dict:
    done_ids = {d.id for d in db.collection(TZ_FIX_BACKUP).select(["collection"]).stream()}
    per_coll, samples = {}, []
    docs_changed = fields_changed = 0
    batch, pending = db.batch(), 0
    for coll_ref in db.collections():
        coll = coll_ref.id
        if coll in TZ_FIX_SKIP:
            continue
        for d in coll_ref.stream():
            bid = _tz_backup_id(coll, d.id)
            if bid in done_ids:
                continue
            data = d.to_dict() or {}
            changes, n = {}, 0
            for k, v in data.items():
                nv, c = _tz_shift(v, k)
                if c:
                    changes[k] = nv
                    n += c
            if not n:
                continue
            docs_changed += 1
            fields_changed += n
            per_coll[coll] = per_coll.get(coll, 0) + 1
            if len(samples) < 5:
                k0 = next(iter(changes))
                if isinstance(data[k0], str):
                    samples.append({"collection": coll, "field": k0, "before": data[k0], "after": changes[k0]})
            if apply:
                batch.set(db.collection(TZ_FIX_BACKUP).document(bid),
                          {"collection": coll, "doc_id": d.id, "data": data,
                           "fixed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
                batch.set(d.reference, changes, merge=True)
                pending += 1
                if pending >= 200:
                    batch.commit()
                    batch, pending = db.batch(), 0
    if apply and pending:
        batch.commit()
    if apply and docs_changed:
        db.collection("settings").document("tz_fix").set({
            "done": True, "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "docs": docs_changed, "fields": fields_changed})
    return {"success": True, "applied": apply, "docs": docs_changed, "fields": fields_changed,
            "collections": per_coll, "samples": samples}


@app.get("/api/admin/tz_fix/status", dependencies=[Depends(verify_admin)])
def tz_fix_status():
    """이미 바로잡았는지만 본다. 관리자 화면을 열 때마다 전체를 훑지 않으려고 따로 둔다."""
    if db is None:
        return {"success": False}
    doc = db.collection("settings").document("tz_fix").get()
    row = (doc.to_dict() or {}) if doc.exists else {}
    return {"success": True, "done": bool(row.get("done")),
            "at": row.get("at", ""), "docs": row.get("docs", 0), "fields": row.get("fields", 0)}


@app.get("/api/admin/tz_fix/preview", dependencies=[Depends(verify_admin)])
async def tz_fix_preview():
    """바꾸지 않고, 몇 건이 어떻게 바뀔지만 세어 본다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    return await asyncio.to_thread(run_tz_fix, False)


@app.post("/api/admin/tz_fix/apply", dependencies=[Depends(verify_admin)])
async def tz_fix_apply():
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    return await asyncio.to_thread(run_tz_fix, True)


GRADE_KINDS = {
    "homework": ("과제 제출", "과제"),
    "exam": ("모의고사", "모의고사"),
    "quiz": ("타임어택 퀴즈", "타임어택 퀴즈"),
    "vocab": ("영어 단어 시험", "영어 단어 시험"),
    "bank": ("출제 문제", "출제한 문제"),
}


def student_profile_for_grading(name: str) -> dict:
    """학생 명단에서 학교·학년을 가져온다. 제출 기록에 그대로 들어가는 값이라
    화면에서 입력받지 않고 명단을 그대로 따른다."""
    if db is None:
        return {}
    doc = db.collection("students").document(sanitize_doc_id(name)).get()
    if not doc.exists:
        doc = db.collection("students").document(name).get()
    return doc.to_dict() or {} if doc.exists else {}


def drop_previous_report(name: str, title: str, kind_label: str) -> int:
    """다시 채점할 수 있도록 예전 제출 기록을 지운다. 지운 개수를 돌려준다."""
    if db is None:
        return 0
    rows = list(db.collection("reports")
                .where("student_name", "==", name)
                .where("task_name", "==", title)
                .where("type", "==", kind_label)
                .limit(20).stream())
    for r in rows:
        db.collection("reports").document(r.id).delete()
    return len(rows)


def grade_question_bank(name: str, profile: dict, title: str, content: str, answers: list) -> dict:
    """출제한 문제(보관함)를 채점한다. 학생용 제출 경로가 따로 없는 유일한 종류라
    여기서 채점하되, 남기는 기록의 모양은 과제·시험과 똑같이 맞춘다."""
    parsed = parse_question_bank_content(content or "")
    nums = sorted(parsed["answers"].keys())
    if not nums:
        return {"success": False, "detail": "이 자료에서 정답표를 찾지 못했습니다."}

    key = []
    for i in range(1, max(nums) + 1):
        a = _extract_option_number(parsed["answers"].get(i, ""))
        key.append(str(a) if a else "")

    mine = parse_answer_slots(answers or [])
    wrongs, unsure, correct, scored = [], [], 0, 0
    for i, ans in enumerate(key):
        if not ans or is_skip_slot(ans):  # 못 읽었거나, 답을 안 내도 되는 문항은 뺀다
            continue
        scored += 1
        got = mine[i] if i < len(mine) else ""
        if got == UNSURE_MARK:
            unsure.append(i + 1)
            wrongs.append(i + 1)
        elif got and answer_matches(got, ans):
            correct += 1
        else:
            wrongs.append(i + 1)

    percent = round(correct / scored * 100) if scored else 0
    save_report({
        "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "student_name": name,
        "school": profile.get("school", ""),
        "grade": profile.get("grade", ""),
        "task_name": title,
        "type": "출제 문제",
        "score": f"{correct}/{scored}",
        "percent": percent,
        "wrongs": wrongs,
        "unsure": unsure,
        "question_count": scored,
        "correct_count": correct,
        "mine": [mine[i] if i < len(mine) else "" for i in range(len(key))],
    })
    return {"success": True, "correct": correct, "total": scored, "score": percent,
            "wrongs": wrongs, "unsure": unsure, "answers": key}


class GradeForStudentReq(BaseModel):
    kind: str                  # homework | exam | quiz | vocab | bank
    title: str
    student_name: str
    answers: list = []
    content: str = ""          # kind=bank 일 때 문제 자료 본문
    overwrite: bool = True     # 이미 낸 기록이 있으면 지우고 다시 채점


ACTIVITY_KINDS = {
    "homework": ["과제 제출"],
    "exam": ["모의고사"],
    "quiz": ["타임어택 퀴즈"],
    "vocab": ["영어 단어 시험"],
    "bank": ["출제 문제"],
    "essay": ["논술 첨삭"],
    "all": ["과제 제출", "모의고사", "타임어택 퀴즈", "영어 단어 시험", "출제 문제", "논술 첨삭"],
}


def activity_percent(r: dict):
    """기록마다 점수를 적는 방식이 달라서(2/4 · 90점 · percent) 한 가지로 맞춘다."""
    p = _num(r.get("percent"))
    if p is not None:
        return round(float(p))
    got, total = _num(r.get("score")), _num(r.get("total_score"))
    if got is not None and total:
        return round(float(got) / float(total) * 100)
    correct, qn = _num(r.get("correct_count")), _num(r.get("question_count"))
    if correct is not None and qn:
        return round(float(correct) / float(qn) * 100)
    # '2/4' 처럼 적힌 경우
    raw = str(r.get("score", ""))
    if "/" in raw:
        a, _, b = raw.partition("/")
        a, b = _num(a), _num(b)
        if a is not None and b:
            return round(float(a) / float(b) * 100)
    return None


# ─────────────────────────────────────────────────────────
# 오답 다시 풀기
#   💡 이미 본 시험을 다시 열어 틀린 문항만 고쳐 풀고 다시 채점한다.
#      원래 점수 기록은 그대로 두고 다시 푼 결과는 따로 쌓는다 —
#      원장님이 보는 성적 자료가 재도전으로 바뀌면 안 되기 때문.
# ─────────────────────────────────────────────────────────
RETRY_KINDS = {
    "과제 제출": "homeworks",
    "모의고사": "exams",
    "타임어택 퀴즈": "quizzes",
    "출제 문제": "questions",
}


def answer_key_for(kind: str, title: str) -> list:
    """그 과제·시험의 정답을 문항 순서대로 꺼낸다. 못 찾으면 빈 목록."""
    if db is None or not title:
        return []
    try:
        if kind == "과제 제출":
            d = db.collection("homeworks").document(sanitize_doc_id(title)).get()
            return parse_answer_list((d.to_dict() or {}).get("answers") or []) if d.exists else []
        if kind == "모의고사":
            d = db.collection("exams").document(sanitize_doc_id(title)).get()
            if not d.exists:
                return []
            data = json.loads((d.to_dict() or {}).get("exam_data") or "{}")
            return [str(q.get("ans", "")).strip() for q in (data.get("questions") or [])]
        if kind == "타임어택 퀴즈":
            d = db.collection("quizzes").document(sanitize_doc_id(title)).get()
            if not d.exists:
                return []
            return [str(q.get("answer", "")).strip() for q in ((d.to_dict() or {}).get("questions") or [])]
        if kind == "출제 문제":
            for doc in db.collection("questions").stream():
                row = doc.to_dict() or {}
                if str(row.get("title", "")).strip() != str(title).strip():
                    continue
                parsed = parse_question_bank_content(row.get("content", ""))
                nums = sorted(parsed["answers"].keys())
                if not nums:
                    return []
                out = []
                for i in range(1, max(nums) + 1):
                    a = _extract_option_number(parsed["answers"].get(i, ""))
                    out.append(str(a) if a else "")
                return out
    except Exception as e:
        print("정답표 불러오기 실패:", kind, title, e)
    return []


def find_report(student_name: str, title: str, kind: str):
    """그 학생의 그 시험 기록(가장 나중 것) 하나를 문서 id와 함께 찾는다."""
    if db is None:
        return None, {}
    try:
        rows = list(db.collection("reports")
                    .where("student_name", "==", student_name)
                    .where("task_name", "==", title)
                    .where("type", "==", kind)
                    .limit(20).stream())
    except Exception as e:
        print("기록 찾기 실패:", e)
        return None, {}
    best_id, best = None, {}
    for r in rows:
        d = r.to_dict() or {}
        if best_id is None or str(d.get("submitted_at", "")) >= str(best.get("submitted_at", "")):
            best_id, best = r.id, d
    return best_id, best


class RetryInfoReq(BaseModel):
    student_name: str
    title: str
    kind: str = "과제 제출"


@app.post("/api/student/retry_info")
async def retry_info(req: RetryInfoReq):
    """다시 풀 문항이 무엇인지 알려준다 (학생 화면에서 씀)."""
    name = (req.student_name or "").strip()
    title = (req.title or "").strip()
    kind = (req.kind or "").strip()
    if kind not in RETRY_KINDS:
        return {"success": False, "detail": "이 종류는 아직 다시 풀 수 없습니다."}

    rid, rep = await asyncio.to_thread(find_report, name, title, kind)
    if not rid:
        return {"success": False, "detail": "이 시험을 본 기록이 없습니다."}

    key = await asyncio.to_thread(answer_key_for, kind, title)
    if not key:
        return {"success": False, "detail": "정답표가 등록되어 있지 않아 다시 채점할 수 없습니다."}

    wrongs = sorted(int(w) for w in (rep.get("wrongs") or []) if _num(w) is not None)
    retry = rep.get("retry") or {}
    expl = await asyncio.to_thread(explanations_for, kind, title, True)
    # 💡 문항마다 1~5번 중 고르는지, 글자로 직접 쓰는지, 정해진 정답이 없는
    #    서술형인지가 달라 다시 풀기 화면도 그에 맞게 그려야 한다.
    qs = await asyncio.to_thread(task_source_questions, kind, title)
    qtypes = {n: (qs[n - 1].get("qtype", "choice") if n - 1 < len(qs) else slot_kind(key[n - 1] if n - 1 < len(key) else ""))
              for n in wrongs}

    return {
        "success": True,
        "title": title, "kind": kind,
        "question_count": len(key),
        "wrongs": wrongs,
        "qtypes": qtypes,
        "score": rep.get("score", ""),
        "submitted_at": rep.get("submitted_at", ""),
        "retry_count": int(retry.get("count", 0) or 0),
        "still_wrong": sorted(int(w) for w in (retry.get("wrongs") or []) if _num(w) is not None),
        "fixed": sorted(int(w) for w in (retry.get("fixed") or []) if _num(w) is not None),
        # 💡 해설에는 정답이 그대로 적혀 있다. 다시 풀기 전에 보내면 답을 보고 고치는
        #    꼴이라 아예 보내지 않는다. 해설은 제출한 뒤 마이페이지에서 본다.
        "has_explanation": any(expl.get(str(n), "") for n in wrongs),
        # 💡 한 문항은 2번까지만 고칠 수 있다(과제 OMR 다시 내기와 같은 횟수를 나눠 쓴다)
        "q_edits": edit_limits.dump_counts(edit_limits.load_counts(rep)),
        "max_edits": edit_limits.MAX_EDITS,
        "locked": [n for n in edit_limits.locked_list(edit_limits.load_counts(rep)) if n in wrongs],
    }


class RetrySubmitReq(BaseModel):
    student_name: str
    title: str
    kind: str = "과제 제출"
    answers: dict = {}        # {"3": "2", "7": "?"} — 문항 번호 -> 고친 답


@app.post("/api/student/retry_submit")
async def retry_submit(req: RetrySubmitReq):
    """다시 푼 답을 채점한다. 원래 점수 기록은 그대로 두고 재도전 결과만 쌓는다."""
    name = (req.student_name or "").strip()
    title = (req.title or "").strip()
    kind = (req.kind or "").strip()
    if kind not in RETRY_KINDS:
        return {"success": False, "detail": "이 종류는 아직 다시 풀 수 없습니다."}

    rid, rep = await asyncio.to_thread(find_report, name, title, kind)
    if not rid:
        return {"success": False, "detail": "이 시험을 본 기록이 없습니다."}

    key = await asyncio.to_thread(answer_key_for, kind, title)
    if not key:
        return {"success": False, "detail": "정답표가 등록되어 있지 않아 다시 채점할 수 없습니다."}

    was_wrong = {int(w) for w in (rep.get("wrongs") or []) if _num(w) is not None}
    prev = rep.get("retry") or {}
    # 💡 아직 못 맞힌 문항은 지난 재도전 결과를 이어받는다.
    #    빈 목록([])도 '다 고쳤다'는 뜻이라, or 로 기본값을 주면
    #    다 고친 뒤 다시 풀 때 오답이 처음으로 되돌아간다 — 그래서 명시적으로 나눈다.
    if prev:
        still = {int(w) for w in (prev.get("wrongs") or []) if _num(w) is not None}
        fixed = {int(w) for w in (prev.get("fixed") or []) if _num(w) is not None}
    else:
        still = set(was_wrong)
        fixed = set()

    # 💡 한 문항은 2번까지만 다시 낼 수 있다. 낸 문항마다 한 번씩 센다.
    tried = []
    for raw_no, raw_val in (req.answers or {}).items():
        n0 = _num(raw_no)
        if n0 is not None and int(n0) in was_wrong and 1 <= int(n0) <= len(key) and str(raw_val or "").strip():
            tried.append(int(n0))
    allowed, q_counts, blocked = edit_limits.take_retry(sorted(set(tried)), edit_limits.load_counts(rep))
    if tried and not allowed:
        return {"success": False, "locked": blocked, "detail": edit_limits.LOCKED_MESSAGE.replace("이 문항은", f"{', '.join(map(str, blocked))}번은")}

    graded, unsure = [], []
    for raw_no, raw_val in (req.answers or {}).items():
        no = _num(raw_no)
        if no is None:
            continue
        no = int(no)
        if no not in was_wrong or not (1 <= no <= len(key)):
            continue          # 원래 틀렸던 문항만 다시 풀 수 있다
        if no not in allowed:
            continue          # 이미 2번 고친 문항
        want = str(key[no - 1]).strip()
        got = str(raw_val or "").strip()
        for i, ch in enumerate("①②③④⑤"):
            got = got.replace(ch, str(i + 1))
        if got == UNSURE_MARK:
            unsure.append(no)
            still.add(no); fixed.discard(no)
        elif got and want and answer_matches(got, want):
            graded.append(no)
            fixed.add(no); still.discard(no)
        elif got:
            still.add(no); fixed.discard(no)

    retry_doc = {
        "count": int(prev.get("count", 0) or 0) + 1,
        "last_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "wrongs": sorted(still),
        "fixed": sorted(fixed),
        "unsure": sorted(set(unsure)),
        "rewarded": bool(prev.get("rewarded") or rep.get("retry_rewarded")),
    }

    # 💡 틀린 것을 하나도 남김없이 고쳤을 때 포인트를 준다. 시험 하나당 한 번만 —
    #    다시 내기만 반복해서 포인트를 쌓을 수 없게 한다.
    lvl_up, xp_gain = None, 0
    if was_wrong and not still and not retry_doc["rewarded"]:
        retry_doc["rewarded"] = True
        s_ref = db.collection("students").document(name)
        s_doc = await asyncio.to_thread(s_ref.get)
        old_xp = (s_doc.to_dict() or {}).get("xp", 0) if s_doc.exists else 0
        lvl_up = level_up_info(old_xp, XP_REWARD_RETRY_CLEAR)
        xp_gain = XP_REWARD_RETRY_CLEAR
        await asyncio.to_thread(
            lambda: add_xp(name, XP_REWARD_RETRY_CLEAR))

    await asyncio.to_thread(
        lambda: db.collection("reports").document(rid).set({"retry": retry_doc, "q_edits": edit_limits.dump_counts(q_counts)}, merge=True))

    return {
        "success": True,
        "checked": sorted(int(_num(k)) for k in (req.answers or {}) if _num(k) is not None),
        "newly_fixed": sorted(graded),
        "still_wrong": sorted(still),
        "fixed_total": len(fixed),
        "wrong_total": len(was_wrong),
        "retry_count": retry_doc["count"],
        "all_fixed": bool(was_wrong) and not still,
        "q_edits": edit_limits.dump_counts(q_counts), "max_edits": edit_limits.MAX_EDITS,
        "locked": [n for n in edit_limits.locked_list(q_counts) if n in was_wrong], "blocked": blocked,
        "xp_gain": xp_gain,
        "level_up": lvl_up,
        # 과제는 정답을 보여주지 않는다 (해설만)
        "answers": {} if kind == "과제 제출" else {str(n): str(key[n - 1]) for n in sorted(was_wrong) if 1 <= n <= len(key)},
    }


EXPL_TARGETS = {"과제 제출": "homeworks", "모의고사": "exams", "타임어택 퀴즈": "quizzes"}


def task_question_count(kind: str, title: str) -> int:
    """그 과제·시험의 문항 수. 해설 칸을 몇 개 그릴지 정하는 데 쓴다."""
    key = answer_key_for(kind, title)
    if key:
        return len(key)
    if db is None:
        return 0
    try:
        if kind == "과제 제출":
            d = db.collection("homeworks").document(sanitize_doc_id(title)).get()
            return int((d.to_dict() or {}).get("question_count", 0) or 0) if d.exists else 0
    except Exception:
        pass
    return 0


@app.get("/api/admin/explanations", dependencies=[Depends(verify_admin)])
def get_explanations(title: str, kind: str = "모의고사"):
    """지금 등록돼 있는 문항별 해설을 꺼내 준다 (고쳐 쓰기 위해)."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    task = urllib.parse.unquote(title or "").strip()
    if not task:
        return {"success": False, "detail": "항목을 고르지 못했습니다."}
    if kind not in EXPL_TARGETS:
        return {"success": False, "detail": "이 종류에는 해설을 넣을 수 없습니다."}
    return {
        "success": True, "title": task, "kind": kind,
        "question_count": task_question_count(kind, task),
        "answers": answer_key_for(kind, task),
        "explanations": explanations_for(kind, task),
        # 문항별 유형 · 요약 해설 · 해설 영상, 그리고 유형 칸에 띄울 보기
        "meta": qmeta_for(kind, task),
        "tag_suggestions": study_extras.TAG_SUGGESTIONS.get(task_subject(kind, task), []),
        "known_tags": known_tags(task_subject(kind, task)),
    }


class SetExplanationsReq(BaseModel):
    title: str
    kind: str = "모의고사"
    explanations: dict = {}
    replace: bool = False      # True 면 통째로 갈아끼운다 (기본은 있는 것에 얹기)
    # 문항별 유형 · 요약 해설 · 해설 영상 {"1": {"tag": "...", "summary": "...", "video": "..."}}
    # 보낸 칸만 바뀐다(빈 글자면 지움). 안 보내면(None) 그대로 둔다.
    meta: Optional[dict] = None


@app.post("/api/admin/explanations", dependencies=[Depends(verify_admin)])
async def set_explanations(req: SetExplanationsReq):
    """이미 배포된 시험·과제·퀴즈에 문항별 해설을 나중에 붙인다.

    💡 시험을 만들 때 해설을 못 넣었으면 학생은 틀린 문항 번호만 보게 된다.
       번호만으로는 복습이 안 되므로, 나중에라도 붙일 수 있어야 한다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    task = (req.title or "").strip()
    kind = (req.kind or "").strip()
    if not task:
        return {"success": False, "detail": "항목을 고르지 못했습니다."}
    if kind not in EXPL_TARGETS:
        return {"success": False, "detail": "이 종류에는 해설을 넣을 수 없습니다."}

    incoming = parse_explanation_map(req.explanations)
    merged = dict({} if req.replace else await asyncio.to_thread(explanations_for, kind, task))
    for k, v in incoming.items():
        merged[k] = v
    # 빈 값으로 보낸 문항은 지운다
    for k, v in (req.explanations or {}).items():
        if not str(v or "").strip():
            merged.pop(str(k).strip(), None)

    doc_id = sanitize_doc_id(task)
    if kind == "타임어택 퀴즈":
        # 퀴즈는 문항 안에 해설이 들어간다
        ref = db.collection("quizzes").document(doc_id)
        snap = await asyncio.to_thread(ref.get)
        if not snap.exists:
            return {"success": False, "detail": "퀴즈를 찾지 못했습니다."}
        qs = list((snap.to_dict() or {}).get("questions") or [])
        old_meta = {str(i + 1): study_extras.quiz_question_meta(q or {}) for i, q in enumerate(qs)}
        new_meta = study_extras.merge_meta({k: v for k, v in old_meta.items() if v}, req.meta, req.replace) \
            if req.meta is not None else None
        for i, q in enumerate(qs):
            txt = merged.get(str(i + 1), "")
            if txt:
                q["explanation"] = txt
            else:
                q.pop("explanation", None)
            if new_meta is not None:
                m = new_meta.get(str(i + 1), {})
                for f in ("tag", "summary", "video"):
                    if m.get(f):
                        q[f] = m[f]
                    else:
                        q.pop(f, None)
        await asyncio.to_thread(lambda: ref.set({"questions": qs}, merge=True))
        if new_meta is not None:
            invalidate_practice_pool()
    else:
        coll = EXPL_TARGETS[kind]
        ref = db.collection(coll).document(doc_id)
        snap = await asyncio.to_thread(ref.get)
        if not snap.exists:
            return {"success": False, "detail": "항목을 찾지 못했습니다."}
        update = {"explanations": merged}
        if req.meta is not None:
            update["qmeta"] = study_extras.merge_meta(
                study_extras.parse_meta_map((snap.to_dict() or {}).get("qmeta")), req.meta, req.replace)
        await asyncio.to_thread(lambda: ref.set(update, merge=True))
        if req.meta is not None:
            invalidate_practice_pool()

    return {"success": True, "title": task, "kind": kind,
            "count": len(merged), "explanations": merged,
            "meta": await asyncio.to_thread(qmeta_for, kind, task)}


# ─────────────────────────────────────────────────────────
# 오답 원인 점검 · 매일 유형 문제 (계산은 study_extras.py)
# ─────────────────────────────────────────────────────────
XP_REWARD_PRACTICE = 30          # 오늘의 유형 문제를 다 풀면(하루 한 번)
PRACTICE_REPORT_TYPE = "오늘의 유형 문제"
REASON_KINDS = {"과제 제출", "타임어택 퀴즈", "모의고사", "출제 문제"}
_PRACTICE_CACHE = {"at": 0.0, "pool": None, "tags": None}
_PRACTICE_TTL = 300


def invalidate_practice_pool():
    _PRACTICE_CACHE.update({"at": 0.0, "pool": None, "tags": None})


def stored_file_bytes(url: str) -> bytes:
    """save_bytes 로 저장한 파일(/uploads/폴더/이름)을 다시 읽는다. 못 읽으면 빈 바이트."""
    m = re.match(r"^/?uploads/([^/]+)/([^/?#]+)", str(url or "").strip())
    if not m:
        return b""
    path = f"uploads/{get_safe_filename(m.group(1))}/{get_safe_filename(m.group(2))}"
    if bucket:
        try:
            return bucket.blob(path).download_as_bytes()
        except Exception as e:
            print("저장 파일 읽기 실패(저장소):", path, e)
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read()
    return b""


def file_parts_for_ai(url: str, max_pages: int = 10) -> list:
    """해설지 · 문제지 파일(PDF · 그림)을 AI에게 보낼 그림 조각으로."""
    raw = stored_file_bytes(url)
    if not raw:
        return []
    parts = []
    if str(url).lower().split("?")[0].endswith(".pdf") or raw[:4] == b"%PDF":
        try:
            doc = fitz.open(stream=raw, filetype="pdf")
            for page in doc[:max_pages]:
                parts.append({"mime_type": "image/png", "data": page.get_pixmap(dpi=130).tobytes("png")})
            doc.close()
        except Exception as e:
            print("해설지 PDF 읽기 실패:", e)
        return parts
    mt, _ = mimetypes.guess_type(str(url))
    if (mt or "").startswith("image/"):
        data, ctype = compress_image_for_ai(raw, mt)
        parts.append({"mime_type": ctype, "data": data})
    return parts


class AutoTagReq(BaseModel):
    title: str
    kind: str = "타임어택 퀴즈"
    # 해설 창에서 아직 저장하지 않은 해설도 같이 읽도록(사진으로 막 채운 해설 등)
    explanations: dict = {}


@app.post("/api/admin/auto_tags", dependencies=[Depends(verify_admin)])
async def auto_tags(req: AutoTagReq):
    """문항마다 유형을 AI가 골라 '보기'로 돌려준다. 저장은 하지 않는다(원장님이 확인 후 저장).

    읽는 것: 퀴즈는 문제 · 보기 · 정답, 모든 자료는 해설, 과제는 올려 둔 해설지 파일.
    고를 수 있는 이름은 그 과목의 유형 목록 + 원장님이 지금까지 붙인 유형뿐이다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    kind, task = (req.kind or "").strip(), (req.title or "").strip()
    if kind not in EXPL_TARGETS or not task:
        return {"success": False, "detail": "이 자료에는 유형을 붙일 수 없습니다."}
    subject = await asyncio.to_thread(task_subject, kind, task)
    allowed = list(dict.fromkeys(study_extras.TAG_SUGGESTIONS.get(subject, []) + known_tags(subject)))
    if not allowed:
        return {"success": False, "detail": "이 과목의 유형 목록이 없습니다."}
    count = await asyncio.to_thread(task_question_count, kind, task)
    src = await asyncio.to_thread(task_source_questions, kind, task)
    saved = await asyncio.to_thread(explanations_for, kind, task)
    expl = {**saved, **{str(k): str(v) for k, v in (req.explanations or {}).items() if str(v or "").strip()}}
    n = max(count, len(src))
    if not n:
        return {"success": False, "detail": "정답표가 없어 문항 수를 알 수 없습니다."}
    items, used = [], set()
    for i in range(min(n, study_extras.AUTO_TAG_MAX_ITEMS)):
        q = src[i] if i < len(src) else {}
        it = {"no": i + 1, "text": q.get("text", ""), "options": q.get("options") or [],
              "answer": q.get("answer_text") or q.get("answer", ""), "explanation": expl.get(str(i + 1), "")}
        if it["text"]:
            used.add("문제 글")
        if it["explanation"]:
            used.add("해설")
        items.append(it)
    parts = []
    if kind == "과제 제출":
        hw = await asyncio.to_thread(homework_doc, task)
        if hw.get("answer_file"):
            parts = await asyncio.to_thread(file_parts_for_ai, hw["answer_file"])
            if parts:
                used.add("해설지 파일")
    if not used:
        return {"success": False, "detail": "문제 글 · 해설 · 해설지 파일이 하나도 없어 유형을 짐작할 수 없습니다. "
                                            "먼저 해설을 넣거나(해설지 사진·캡처로 채우기) 과제에 해설지 파일을 올려 주세요."}
    prompt = study_extras.tag_prompt(SUBJECTS[subject]["label"], allowed, items, bool(parts))
    try:
        resp = await asyncio.to_thread(safe_generate, [prompt] + parts, False, True)
        text = resp.text
    except Exception as e:
        return {"success": False, "detail": friendly_ai_error(e)}
    tags = study_extras.parse_tag_reply(text, allowed, range(1, len(items) + 1))
    return {"success": True, "tags": tags, "count": len(items), "used": sorted(used)}


def task_subject(kind: str, title: str) -> str:
    """그 퀴즈 · 과제의 과목(유형 보기를 고를 때). 과제는 과목 칸이 없어 제목으로 짐작한다."""
    if db is None or not title:
        return "korean"
    try:
        if kind in ("타임어택 퀴즈", "quiz"):
            d = db.collection("quizzes").document(sanitize_doc_id(title)).get()
            if d.exists:
                return normalize_subject((d.to_dict() or {}).get("subject"))
        if kind in ("모의고사", "exam"):
            d = db.collection("exams").document(sanitize_doc_id(title)).get()
            if d.exists:
                return normalize_subject((d.to_dict() or {}).get("subject"))
    except Exception:
        pass
    return guess_class_subject(title)


def practice_pool() -> list:
    """매일 유형 문제로 낼 수 있는 문항들(5분 기억).

    유형이 붙은 퀴즈 문항 가운데
      - '유형 연습 문제로만 쓰기' 묶음이거나
      - 마감이 지난 퀴즈(아직 안 푼 학생에게 답이 새지 않게)
    인 객관식 · 단답형만. 서술형은 바로 채점할 수 없어 뺀다."""
    now = time.time()
    if _PRACTICE_CACHE["pool"] is not None and now - _PRACTICE_CACHE["at"] < _PRACTICE_TTL:
        return _PRACTICE_CACHE["pool"]
    pool, tags = [], {}
    if db is not None:
        for d in db.collection("quizzes").stream():
            qz = d.to_dict() or {}
            subj = normalize_subject(qz.get("subject"))
            usable = bool(qz.get("practice_only")) or (deadline_passed(qz.get("deadline")) and not quiz_not_open(qz.get("open_at")))
            for i, q in enumerate(qz.get("questions") or []):
                tag = study_extras.clean_tag((q or {}).get("tag"))
                if not tag:
                    continue
                tags.setdefault(subj, set()).add(tag)
                qt = str(q.get("qtype", "choice") or "choice")
                if not usable or qt == "essay" or not str(q.get("answer", "")).strip():
                    continue
                pool.append({"qid": f"{d.id}#{i}", "doc": d.id, "idx": i, "tag": tag, "subject": subj,
                             "title": qz.get("title", ""), "target_classes": task_target_classes(qz), "q": q})
        for d in db.collection("homeworks").stream():
            hw = d.to_dict() or {}
            subj = guess_class_subject(hw.get("title", ""))
            for m in study_extras.parse_meta_map(hw.get("qmeta")).values():
                if m.get("tag"):
                    tags.setdefault(subj, set()).add(m["tag"])
    _PRACTICE_CACHE.update({"at": now, "pool": pool, "tags": {k: sorted(v) for k, v in tags.items()}})
    return pool


def known_tags(subject: str) -> list:
    """원장님이 지금까지 붙인 유형 이름(같은 이름을 다시 고르기 쉽게)."""
    practice_pool()
    return (_PRACTICE_CACHE["tags"] or {}).get(subject or "korean", [])


def practice_settings() -> dict:
    out = {"on": True, "count": study_extras.DAILY_DEFAULT}
    if db is not None:
        try:
            d = db.collection("settings").document("practice").get()
            if d.exists:
                v = d.to_dict() or {}
                out["on"] = bool(v.get("on", True))
                out["count"] = max(1, min(study_extras.DAILY_MAX, int(v.get("count", out["count"]) or out["count"])))
        except Exception:
            pass
    return out


def student_misses(name: str) -> tuple:
    """학생의 틀린 문항 기록 → (유형 붙은 오답 목록, 원래 틀렸던 퀴즈 문항 id, 원인 집계, 유형 없는 오답 수)."""
    misses, avoid, reasons_total, untagged = [], set(), {}, 0
    if db is None:
        return misses, avoid, reasons_total, untagged
    try:
        rows = [r.to_dict() for r in db.collection("reports").where("student_name", "==", name).limit(1200).stream()]
    except Exception as e:
        print("오답 기록 읽기 실패:", name, e)
        return misses, avoid, reasons_total, untagged
    rows = [r for r in rows if str(r.get("type", "")) in REASON_KINDS]
    rows.sort(key=lambda r: str(r.get("submitted_at", "")), reverse=True)
    meta_cache = {}
    for r in rows[:300]:
        kind, title = r.get("type", ""), r.get("task_name", "")
        reasons = r.get("reasons") or {}
        for v in reasons.values():
            if v in study_extras.REASONS:
                reasons_total[v] = reasons_total.get(v, 0) + 1
        still = r.get("retry", {}).get("wrongs") if isinstance(r.get("retry"), dict) and r.get("retry", {}).get("count") else None
        wrongs = [int(w) for w in (r.get("wrongs") or []) if _num(w) is not None]
        if still is not None:      # 다시 풀어 고친 문항은 빼고(그래도 원인을 '찍음'으로 고른 건 남긴다)
            keep = {int(w) for w in still if _num(w) is not None}
            wrongs = [w for w in wrongs if w in keep or reasons.get(str(w)) == "guess"]
        if not wrongs:
            continue
        unsure = {int(u) for u in (r.get("unsure") or []) if _num(u) is not None}
        key = (kind, title)
        if key not in meta_cache:
            meta_cache[key] = qmeta_for(kind, title)
        meta = meta_cache[key]
        for no in wrongs:
            tag = (meta.get(str(no)) or {}).get("tag", "")
            if kind == "타임어택 퀴즈":
                avoid.add(f"{sanitize_doc_id(title)}#{no - 1}")
            if tag:
                misses.append({"tag": tag, "reason": reasons.get(str(no), ""), "unsure": no in unsure,
                               "at": str(r.get("submitted_at", ""))[:10]})
            else:
                untagged += 1
    return misses, avoid, reasons_total, untagged


def practice_choice_text(q: dict, ans: str) -> str:
    opts = q.get("options") or []
    if str(q.get("qtype", "choice") or "choice") != "choice":
        return str(ans)
    groups = []
    for slot in answer_slots(ans):
        texts = []
        for n in answer_picks(slot):
            ni = _num(n)
            if ni and 1 <= int(ni) <= len(opts) and opts[int(ni) - 1]:
                texts.append(f"{int(ni)}번 {opts[int(ni) - 1]}")
        if texts:
            groups.append(" 와 ".join(texts))
    return " 또는 ".join(groups) if groups else str(ans)


def practice_item_for_student(it: dict) -> dict:
    q = it["q"]
    return {"qid": it["qid"], "tag": it["tag"], "subject": it["subject"],
            "subject_label": SUBJECTS[it["subject"]]["label"],
            "qtype": str(q.get("qtype", "choice") or "choice"),
            "q_text": str(q.get("q_text", "")), "bogi": str(q.get("bogi", "") or ""),
            "image": str(q.get("image", "") or ""), "options": q.get("options") or [],
            "pick": slot_pick_count(q.get("answer", ""))}


def practice_day_id(name: str, day: str) -> str:
    return sanitize_doc_id(f"{name}__{day}")


class WrongReasonReq(BaseModel):
    student_name: str
    kind: str
    title: str
    no: int
    reason: str = ""          # guess · two · misread (빈 글자면 지운다)


@app.post("/api/student/wrong_reason")
async def set_wrong_reason(req: WrongReasonReq):
    """틀린 문항마다 '왜 틀렸는지' 학생이 고른다 → 원인에 맞는 피드백을 돌려준다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name, kind, title = (req.student_name or "").strip(), (req.kind or "").strip(), (req.title or "").strip()
    reason = (req.reason or "").strip()
    if kind not in REASON_KINDS or not name or not title or req.no < 1:
        return {"success": False, "detail": "어느 문항인지 알 수 없습니다."}
    if reason and reason not in study_extras.REASONS:
        return {"success": False, "detail": "고를 수 없는 이유입니다."}
    meta = await asyncio.to_thread(qmeta_for, kind, title, True)
    tag = (meta.get(str(req.no)) or {}).get("tag", "")
    subject = await asyncio.to_thread(task_subject, kind, title)
    fb = study_extras.reason_feedback(reason, tag, subject) if reason else {}
    if is_preview(name):           # 원장님 체험: 저장 없이 피드백만 보여 준다
        return {"success": True, "reason": reason, "feedback": fb, "tag": tag}
    rid, rep = await asyncio.to_thread(find_report, name, title, kind)
    if not rid:
        return {"success": False, "detail": "이 항목을 제출한 기록이 없습니다."}
    wrongs = {int(w) for w in (rep.get("wrongs") or []) if _num(w) is not None}
    if req.no not in wrongs:
        return {"success": False, "detail": "틀린 문항에만 이유를 고를 수 있어요."}
    reasons = dict(rep.get("reasons") or {})
    if reason:
        reasons[str(req.no)] = reason
    else:
        reasons.pop(str(req.no), None)
    await asyncio.to_thread(lambda: db.collection("reports").document(rid).update({"reasons": reasons}))
    return {"success": True, "reason": reason, "feedback": fb, "tag": tag}


class UnderstoodReq(BaseModel):
    student_name: str
    kind: str
    title: str
    no: int
    understood: Optional[int] = None   # 1 = 해설 보고 이해함 · 0 = 그래도 모르겠음 · None = 지움


def understood_map(rep: dict) -> dict:
    """reports 의 understood 칸 → {"3": 1, "5": 0}."""
    out = {}
    for k, v in (rep.get("understood") or {}).items():
        if _num(k) is not None and v in (0, 1):
            out[str(int(_num(k)))] = int(v)
    return out


@app.post("/api/student/understood")
async def set_understood(req: UnderstoodReq):
    """틀리거나 '모름'으로 낸 문항의 해설을 보고 이해했는지(1/0) 학생이 표시한다.
    💡 2026-11-13: 해설만 띄워 두면 학생이 정말 이해했는지 알 수 없다는 이야기.
       0(아직 모르겠어요)을 고르면 화면에서 '선생님께 질문하기'로 이어지고,
       원장님은 학생 답안지에서 '해설 보고도 모름' 문항을 따로 볼 수 있다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name, kind, title = (req.student_name or "").strip(), (req.kind or "").strip(), (req.title or "").strip()
    if kind not in REASON_KINDS or not name or not title or req.no < 1:
        return {"success": False, "detail": "어느 문항인지 알 수 없습니다."}
    if req.understood not in (None, 0, 1):
        return {"success": False, "detail": "이해했어요(1) 또는 아직 모르겠어요(0)만 고를 수 있어요."}
    if is_preview(name):           # 원장님 체험: 저장하지 않는다
        return {"success": True, "understood": req.understood}
    rid, rep = await asyncio.to_thread(find_report, name, title, kind)
    if not rid:
        return {"success": False, "detail": "이 항목을 제출한 기록이 없습니다."}
    targets = {int(w) for w in list(rep.get("wrongs") or []) + list(rep.get("unsure") or []) if _num(w) is not None}
    if req.no not in targets:
        return {"success": False, "detail": "틀렸거나 '모름'으로 낸 문항에만 표시할 수 있어요."}
    marks = understood_map(rep)
    if req.understood is None:
        marks.pop(str(req.no), None)
    else:
        marks[str(req.no)] = int(req.understood)
    await asyncio.to_thread(lambda: db.collection("reports").document(rid).update({"understood": marks}))
    if req.understood == 0:
        send_telegram_message(f"🙋 [해설 보고도 모름]\n{name} 학생 · '{title}' {req.no}번")
    return {"success": True, "understood": req.understood, "marks": marks}


# ─────────────────────────────────────────────────────────
# 오답 쌍둥이 클리닉 (화면: rosyedu-web/twin-clinic) — 결과 저장 · 선생님 화면
# ─────────────────────────────────────────────────────────
import twin_clinic


@app.post("/api/twin-clinic/results")
async def save_twin_result(request: Request):
    """학생이 쌍둥이 클리닉을 끝내면 결과 문서를 통째로 저장한다."""
    if db is None:
        raise HTTPException(status_code=503, detail="DB 연결 오류")
    try:
        doc = twin_clinic.clean_result(await request.json())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        raise HTTPException(status_code=400, detail="결과 형식이 올바르지 않습니다.")
    if is_preview(doc["student"]):
        return {"success": True, "preview": True}
    doc["savedAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    await asyncio.to_thread(lambda: db.collection("twin_results").add(doc))
    if doc["ask"]:
        send_telegram_message(f"👯 [쌍둥이 클리닉] {doc['student']} · {doc['setTitle'] or doc['setId']}\n"
                              f"{doc['right']}/{doc['total']} · 선생님께 질문할 문항: {', '.join(map(str, doc['ask']))}번")
    return {"success": True}


@app.get("/api/admin/twin-clinic/results", dependencies=[Depends(verify_admin)])
def list_twin_results(limit: int = 300):
    """선생님 화면: 최근 결과(최신순)."""
    if db is None:
        return []
    rows = [d.to_dict() for d in db.collection("twin_results").limit(2000).stream()]
    rows.sort(key=lambda r: str(r.get("createdAt") or r.get("savedAt") or ""), reverse=True)
    return rows[:max(1, min(1000, limit))]


@app.get("/api/twin-clinic/sets")
def list_twin_sets():
    """학생 화면의 세트 목록(원장님이 올린 세트). 미리 넣어 둔 세트는 화면 파일에 들어 있다."""
    if db is None:
        return []
    out = []
    for d in db.collection("twin_sets").stream():
        r = d.to_dict() or {}
        if r.get("hidden"):
            continue
        out.append({"id": d.id, "title": r.get("title", ""), "count": len(r.get("items") or []),
                    "school": r.get("school", ""), "note": r.get("note", ""), "createdAt": r.get("createdAt", ""),
                    # 유사 문제만 있는 세트(원래 문제는 종이로) — 클리닉 과제에서만 쓴다
                    "twin_only": bool(r.get("twinOnly"))})
    out.sort(key=lambda r: str(r["createdAt"]), reverse=True)
    return out


@app.get("/api/twin-clinic/sets/{set_id}")
def get_twin_set(set_id: str):
    if db is None:
        raise HTTPException(status_code=503, detail="DB 연결 오류")
    d = db.collection("twin_sets").document(sanitize_doc_id(set_id)).get()
    if not d.exists:
        raise HTTPException(status_code=404, detail="세트를 찾지 못했습니다.")
    r = d.to_dict() or {}
    return {**r, "set_id": d.id}


@app.post("/api/admin/twin-clinic/sets", dependencies=[Depends(verify_admin)])
async def save_twin_set(request: Request):
    """원장님이 만든 세트(원래 문제 + 유사 문제)를 올린다. 같은 제목이면 바꿔 쓴다."""
    if db is None:
        raise HTTPException(status_code=503, detail="DB 연결 오류")
    try:
        bank = twin_clinic.clean_set(await request.json())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        raise HTTPException(status_code=400, detail="세트 형식이 올바르지 않습니다.")
    sid = sanitize_doc_id("set-" + bank["title"])
    bank["createdAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    await asyncio.to_thread(lambda: db.collection("twin_sets").document(sid).set(bank))
    return {"success": True, "id": sid, "count": len(bank["items"]),
            "variants": sum(len(i["variants"]) for i in bank["items"])}


@app.delete("/api/admin/twin-clinic/sets/{set_id}", dependencies=[Depends(verify_admin)])
def delete_twin_set(set_id: str):
    if db is None:
        raise HTTPException(status_code=503, detail="DB 연결 오류")
    db.collection("twin_sets").document(sanitize_doc_id(set_id)).delete()
    return {"success": True}


@app.get("/api/student/reason_options")
def reason_options():
    return {"success": True, "reasons": study_extras.REASONS}


def _grade_practice(day: dict, answers: dict) -> tuple:
    """오늘의 문제 채점 → (결과 목록, 맞힌 수)."""
    pool = {it["qid"]: it for it in practice_pool()}
    details, correct = [], 0
    for qid in day.get("items") or []:
        it = pool.get(qid)
        if not it:
            # 그사이 원장님이 문항을 지웠거나 유형을 뺐다 — 원래 문서에서 다시 찾는다
            doc_id, _, idx = qid.partition("#")
            try:
                snap = db.collection("quizzes").document(doc_id).get()
                q = ((snap.to_dict() or {}).get("questions") or [])[int(idx)] if snap.exists else None
            except Exception:
                q = None
            if not q:
                continue
            it = {"qid": qid, "q": q, "tag": study_extras.clean_tag(q.get("tag")),
                  "subject": normalize_subject((snap.to_dict() or {}).get("subject"))}
        q = it["q"]
        mine = str((answers or {}).get(qid, "") or "").strip()
        unsure = mine in ("?", "모름")
        key = str(q.get("answer", ""))
        ok = bool(mine) and not unsure and answer_matches(mine, key)
        correct += 1 if ok else 0
        m = study_extras.quiz_question_meta(q)
        details.append({**practice_item_for_student(it), "ok": ok, "mine": mine, "unsure": unsure,
                        "answer": key, "answer_text": practice_choice_text(q, key),
                        "my_text": practice_choice_text(q, mine) if mine and not unsure else "",
                        "explanation": str(q.get("explanation", "") or "")[:EXPLANATION_MAX_CHARS],
                        "summary": m.get("summary", ""), "video": m.get("video", "")})
    return details, correct


@app.get("/api/practice/today")
def practice_today(student_name: str):
    """오늘의 유형 문제: 그동안 틀린 유형에서 하루 몇 문제만."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = urllib.parse.unquote(student_name or "").strip()
    if not name:
        return {"success": False, "detail": "학생 정보가 없습니다."}
    st = practice_settings()
    day = now_kst().strftime("%Y-%m-%d")
    misses, avoid, reasons_total, untagged = student_misses(name)
    stats_doc = db.collection("practice_stats").document(sanitize_doc_id(name)).get()
    stats = (stats_doc.to_dict() or {}) if stats_doc.exists else {}
    weak = study_extras.weak_tags(misses, stats.get("tags") or {}, now_kst().date())
    base = {"success": True, "date": day, "on": st["on"], "count": st["count"],
            "weak": weak[:6], "reasons": reasons_total,
            "streak": int(stats.get("streak", 0) or 0)}
    if not st["on"]:
        return {**base, "items": [], "empty": "off"}

    ref = db.collection("practice_days").document(practice_day_id(name, day))
    snap = ref.get()
    if snap.exists:
        d = snap.to_dict() or {}
        if d.get("done"):
            details, correct = d.get("details") or [], int(d.get("correct", 0) or 0)
            return {**base, "done": True, "items": [], "details": details, "correct": correct,
                    "total": len(details)}
        pool = {it["qid"]: it for it in practice_pool()}
        items = [practice_item_for_student(pool[q]) for q in (d.get("items") or []) if q in pool]
        if items:
            return {**base, "done": False, "items": items}

    if not misses:
        return {**base, "items": [], "empty": "no_tag" if untagged else "no_wrong"}
    info = student_targeting_info(name)
    subs = set((info or {}).get("subjects") or ["korean", "math", "english"])
    pool = [it for it in practice_pool()
            if it["subject"] in subs and task_visible_to_student(it["subject"], it["target_classes"], name, info)]
    picked = study_extras.pick_daily(weak, pool, st["count"], seed=f"{name}|{day}",
                                     solved_right=stats.get("right_qids") or [], avoid=avoid)
    if not picked:
        return {**base, "items": [], "empty": "no_pool"}
    if not is_preview(name):
        ref.set({"student_name": name, "date": day, "items": [it["qid"] for it in picked],
                 "tags": [it["tag"] for it in picked], "done": False,
                 "created_at": now_kst().strftime("%Y-%m-%d %H:%M:%S")})
    return {**base, "done": False, "items": [practice_item_for_student(it) for it in picked]}


class PracticeSubmitReq(BaseModel):
    student_name: str
    answers: dict = {}         # {qid: "3" | "답" | "?"}
    qids: list = []            # 원장님 체험처럼 저장된 오늘 묶음이 없을 때 화면이 보낸 문항


@app.post("/api/practice/submit")
async def practice_submit(req: PracticeSubmitReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = (req.student_name or "").strip()
    day = now_kst().strftime("%Y-%m-%d")
    ref = db.collection("practice_days").document(practice_day_id(name, day))
    snap = await asyncio.to_thread(ref.get)
    d = (snap.to_dict() or {}) if snap.exists else {}
    if d.get("done"):
        return {"success": True, "already": True, "details": d.get("details") or [],
                "correct": d.get("correct", 0), "total": len(d.get("details") or []), "xp_gain": 0}
    if not d:
        if not is_preview(name):
            return {"success": False, "detail": "오늘의 문제를 다시 불러와 주세요."}
        d = {"items": [str(q) for q in (req.qids or [])][:study_extras.DAILY_MAX]}
    details, correct = await asyncio.to_thread(_grade_practice, d, req.answers or {})
    if not details:
        return {"success": False, "detail": "채점할 문제를 찾지 못했습니다."}
    xp_gain, lvl_up = 0, None
    if not is_preview(name):
        sref = db.collection("practice_stats").document(sanitize_doc_id(name))
        ssnap = await asyncio.to_thread(sref.get)
        stats = (ssnap.to_dict() or {}) if ssnap.exists else {}
        tags = stats.get("tags") or {}
        right_qids = list(stats.get("right_qids") or [])
        for x in details:
            t = tags.setdefault(x["tag"] or "기타", {"right": 0, "wrong": 0})
            t["right" if x["ok"] else "wrong"] = int(t.get("right" if x["ok"] else "wrong", 0) or 0) + 1
            if x["ok"] and x["qid"] not in right_qids:
                right_qids.append(x["qid"])
        yesterday = (now_kst() - timedelta(days=1)).strftime("%Y-%m-%d")
        streak = int(stats.get("streak", 0) or 0) + 1 if stats.get("last_day") == yesterday else 1
        await asyncio.to_thread(lambda: sref.set({"student_name": name, "tags": tags, "right_qids": right_qids[-500:],
                                                  "last_day": day, "streak": streak}, merge=True))
        await asyncio.to_thread(lambda: ref.set({"done": True, "details": details, "correct": correct,
                                                 "answers": req.answers or {},
                                                 "done_at": now_kst().strftime("%Y-%m-%d %H:%M:%S")}, merge=True))
        stu = await asyncio.to_thread(lambda: db.collection("students").document(name).get())
        old_xp = ((stu.to_dict() or {}).get("xp", 0)) if stu.exists else 0
        xp_gain = XP_REWARD_PRACTICE
        await asyncio.to_thread(add_xp, name, xp_gain)
        lvl_up = level_up_info(old_xp, xp_gain)
        await asyncio.to_thread(save_report, {
            "student_name": name, "type": PRACTICE_REPORT_TYPE, "task_name": f"{day} 유형 문제",
            "score": f"{correct}/{len(details)}", "submitted_at": now_kst().strftime("%Y-%m-%d %H:%M:%S"),
            "tags": [x["tag"] for x in details],
            "wrongs": [i + 1 for i, x in enumerate(details) if not x["ok"]]})
    return {"success": True, "details": details, "correct": correct, "total": len(details),
            "xp_gain": xp_gain, "level_up": lvl_up}


class PracticeSettingsReq(BaseModel):
    on: bool = True
    count: int = study_extras.DAILY_DEFAULT


@app.get("/api/admin/practice/settings", dependencies=[Depends(verify_admin)])
def get_practice_settings():
    pool = practice_pool()
    by_subject = {}
    for it in pool:
        by_subject.setdefault(it["subject"], {}).setdefault(it["tag"], 0)
        by_subject[it["subject"]][it["tag"]] += 1
    return {"success": True, **practice_settings(), "pool_size": len(pool), "pool_by_subject": by_subject,
            "tag_suggestions": study_extras.TAG_SUGGESTIONS}


@app.post("/api/admin/practice/settings", dependencies=[Depends(verify_admin)])
def set_practice_settings(req: PracticeSettingsReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    count = max(1, min(study_extras.DAILY_MAX, int(req.count or study_extras.DAILY_DEFAULT)))
    db.collection("settings").document("practice").set({"on": bool(req.on), "count": count}, merge=True)
    return {"success": True, "on": bool(req.on), "count": count}


@app.get("/api/admin/practice/student", dependencies=[Depends(verify_admin)])
def admin_practice_student(student_name: str):
    """한 학생의 약한 유형 · 오답 원인 · 최근 매일 문제 기록."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = urllib.parse.unquote(student_name or "").strip()
    misses, _, reasons_total, untagged = student_misses(name)
    stats_doc = db.collection("practice_stats").document(sanitize_doc_id(name)).get()
    stats = (stats_doc.to_dict() or {}) if stats_doc.exists else {}
    weak = study_extras.weak_tags(misses, stats.get("tags") or {}, now_kst().date())
    days = []
    for i in range(14):
        day = (now_kst() - timedelta(days=i)).strftime("%Y-%m-%d")
        s = db.collection("practice_days").document(practice_day_id(name, day)).get()
        if s.exists:
            v = s.to_dict() or {}
            days.append({"date": day, "done": bool(v.get("done")), "correct": v.get("correct", 0),
                         "total": len(v.get("items") or []), "tags": v.get("tags") or []})
    return {"success": True, "student": name, "weak": weak[:10], "reasons": reasons_total,
            "untagged_wrongs": untagged, "streak": int(stats.get("streak", 0) or 0),
            "practice_tags": stats.get("tags") or {}, "days": days}


@app.get("/api/admin/practice/reasons", dependencies=[Depends(verify_admin)])
def admin_reason_overview():
    """학생별 오답 원인 집계(최근 기록 400건)."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    rows = [r.to_dict() for r in db.collection("reports").order_by("submitted_at", direction=firestore.Query.DESCENDING).limit(400).stream()]
    per = {}
    for r in rows:
        rs = r.get("reasons") or {}
        if not rs:
            continue
        p = per.setdefault(r.get("student_name", ""), {"guess": 0, "two": 0, "misread": 0})
        for v in rs.values():
            if v in p:
                p[v] += 1
    students = sorted(({"student": k, **v, "total": sum(v.values())} for k, v in per.items() if k),
                      key=lambda x: -x["total"])
    return {"success": True, "students": students, "labels": study_extras.REASONS}


@app.get("/api/admin/activity", dependencies=[Depends(verify_admin)])
def activity_feed(kind: str = "all", limit: int = 120, student_name: str = "", title: str = "", hw_kind: str = ""):
    """누가 무엇을 하고 몇 점을 받았는지 최근 순으로 모아 준다.

    💡 탭마다 '내가 만든 것'만 보이고 '학생들이 그걸 해서 몇 점을 받았는지'는
       따로 찾아다녀야 했다. 한 화면에서 바로 보이게 한다.
    """
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}

    want = (kind or "all").strip()

    # ── 상담은 제출 기록이 아니라 학생별 상담 자료다 ──────
    if want == "counsel":
        rows = []
        try:
            for d in db.collection("counsel").stream():
                c = d.to_dict() or {}
                who = str(c.get("student_name", "") or d.id).strip()
                if student_name and who != student_name.strip():
                    continue
                prof = c.get("profile") or {}
                bits = []
                if prof.get("target_univ"):
                    bits.append(str(prof.get("target_univ")))
                if prof.get("target_major"):
                    bits.append(str(prof.get("target_major")))
                rows.append({
                    "student_name": who,
                    "title": " ".join(bits) or "상담 자료",
                    "type": "상담",
                    "score": "",
                    "percent": None,
                    "submitted_at": str(c.get("updated_at", "") or ""),
                })
        except Exception as e:
            print("상담 현황 실패:", e)
            return {"success": False, "detail": "상담 기록을 불러오지 못했습니다."}
        rows.sort(key=lambda x: x["submitted_at"], reverse=True)
        return {"success": True, "kind": want, "rows": rows[:max(1, min(500, limit))],
                "count": len(rows)}

    types_wanted = ACTIVITY_KINDS.get(want)
    if types_wanted is None:
        return {"success": False, "detail": "알 수 없는 종류입니다."}

    try:
        docs = list(db.collection("reports")
                    .order_by("submitted_at", direction=firestore.Query.DESCENDING)
                    .limit(600).stream())
    except Exception as e:
        print("현황 불러오기 실패:", e)
        return {"success": False, "detail": "기록을 불러오지 못했습니다."}

    # 💡 과제 제출은 수업 과제 · 클리닉 과제로 나눠 본다(hw_kind). 옛 기록은 과제 목록의 종류로 채운다.
    want_hw = normalize_homework_kind(hw_kind) if str(hw_kind or "").strip() else ""
    hw_kinds = {}
    if want == "homework":
        try:
            hw_kinds = {h.id: normalize_homework_kind((h.to_dict() or {}).get("kind"))
                        for h in db.collection("homeworks").stream()}
        except Exception as e:
            print("과제 종류 불러오기 실패:", e)

    rows = []
    for d in docs:
        r = d.to_dict() or {}
        t = str(r.get("type", ""))
        if t not in types_wanted:
            continue
        rk = ""
        if t == "과제 제출":
            tn = str(r.get("task_name", ""))
            rk = hw_kinds.get(tn) or normalize_homework_kind(r.get("homework_kind"))
            if want_hw and rk != want_hw:
                continue
        who = str(r.get("student_name", "")).strip()
        if student_name and who != student_name.strip():
            continue
        task = str(r.get("task_name", ""))
        if title and task != title.strip():
            continue
        wrongs = [int(w) for w in (r.get("wrongs") or []) if _num(w) is not None]
        unsure = [int(u) for u in (r.get("unsure") or []) if _num(u) is not None]
        rows.append({
            "student_name": who,
            "title": task,
            "type": t,
            "score": str(r.get("score", "")),
            "total_score": str(r.get("total_score", "")),
            "percent": activity_percent(r),
            "submitted_at": str(r.get("submitted_at", "")),
            "wrong_count": len(wrongs),
            "unsure_count": len(unsure),
            "hw_kind": rk,
        })
        if len(rows) >= max(1, min(500, limit)):
            break

    scored = [x["percent"] for x in rows if x["percent"] is not None]
    return {
        "success": True, "kind": want, "rows": rows, "count": len(rows),
        "summary": {
            "count": len(rows),
            "students": len({x["student_name"] for x in rows}),
            "avg": round(sum(scored) / len(scored), 1) if scored else None,
        },
    }


@app.get("/api/admin/task_results", dependencies=[Depends(verify_admin)])
def task_results(title: str, kind: str = "모의고사"):
    """한 시험(또는 과제·퀴즈)을 치른 학생들의 점수와 틀린 문항을 모아 준다.

    💡 지금까지는 학생이 자기 결과만 볼 수 있었다. 시험을 보고 나면 원장님이
       '누가 몇 점인지, 어느 문항을 누가 틀렸는지'를 한 화면에서 봐야 한다.
    """
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}

    task = urllib.parse.unquote(title or "").strip()
    if not task:
        return {"success": False, "detail": "시험을 고르지 못했습니다."}

    try:
        docs = list(db.collection("reports")
                    .where("task_name", "==", task)
                    .where("type", "==", kind)
                    .stream())
    except Exception as e:
        print("성적 모아보기 실패:", e)
        return {"success": False, "detail": "기록을 불러오지 못했습니다."}

    # 한 학생이 여러 번 냈으면 가장 나중 것만 본다 (문항별 통계와 같은 기준)
    latest = {}
    for d in docs:
        r = d.to_dict() or {}
        who = str(r.get("student_name", "")).strip()
        if not who:
            continue
        when = str(r.get("submitted_at", ""))
        if who not in latest or when >= latest[who][0]:
            latest[who] = (when, r)

    expl = explanations_for(kind, task)

    rows = []
    for who, (when, r) in latest.items():
        wrongs = sorted(int(w) for w in (r.get("wrongs") or []) if _num(w) is not None)
        unsure = sorted(int(u) for u in (r.get("unsure") or []) if _num(u) is not None)
        got = _num(r.get("score"))
        total = _num(r.get("total_score"))
        percent = _num(r.get("percent"))
        if percent is None and got is not None and total:
            percent = round(float(got) / float(total) * 100)
        rows.append({
            "student_name": who,
            "school": r.get("school", ""),
            "grade": r.get("grade", ""),
            "submitted_at": when,
            "score": r.get("score", ""),
            "total_score": r.get("total_score", ""),
            "percent": percent,
            "correct_count": r.get("correct_count", ""),
            "question_count": r.get("question_count", ""),
            "wrongs": wrongs,
            "unsure": unsure,
        })

    # 점수 높은 순 — 점수를 못 읽는 예전 기록은 뒤로 보낸다
    def sort_key(x):
        p = x["percent"]
        return (0 if p is None else 1, p if p is not None else 0)
    rows.sort(key=sort_key, reverse=True)

    scored = [x["percent"] for x in rows if x["percent"] is not None]
    summary = {
        "count": len(rows),
        "avg": round(sum(scored) / len(scored), 1) if scored else None,
        "highest": max(scored) if scored else None,
        "lowest": min(scored) if scored else None,
        "unsure_total": sum(len(x["unsure"]) for x in rows),
    }

    stats = compute_question_stats(task, kind, with_names=True)
    # 💡 번호와 정답률만 있으면 '5번을 다들 틀렸다'는 것까지만 알 수 있다.
    #    어떤 문제였는지 함께 보내야 무엇을 다시 가르칠지 판단할 수 있다.
    src = task_source_questions(kind, task)
    for q in stats.get("questions", []):
        q["explanation"] = expl.get(str(q["no"]), "")
        s = src[q["no"] - 1] if 0 < q["no"] <= len(src) else {}
        q["text"] = s.get("text", "")
        q["bogi"] = s.get("bogi", "")
        q["image"] = s.get("image", "")
        q["options"] = s.get("options", [])
        q["answer"] = s.get("answer", "")
        q["answer_text"] = s.get("answer_text", "")
        q["qtype"] = s.get("qtype", "choice")

    return {"success": True, "title": task, "kind": kind,
            "students": rows, "summary": summary,
            "questions": stats.get("questions", []),
            "submitted": stats.get("submitted", 0)}


@app.post("/api/admin/grade_for_student", dependencies=[Depends(verify_admin)])
async def grade_for_student(req: GradeForStudentReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}

    kind = (req.kind or "").strip()
    if kind not in GRADE_KINDS:
        return {"success": False, "detail": "채점할 종류를 고르지 못했습니다."}
    name = (req.student_name or "").strip()
    title = (req.title or "").strip()
    if not name or not title:
        return {"success": False, "detail": "학생과 채점할 항목을 골라주세요."}

    profile = await asyncio.to_thread(student_profile_for_grading, name)
    if not profile:
        return {"success": False, "detail": f"'{name}' 학생을 명단에서 찾지 못했습니다."}

    kind_label = GRADE_KINDS[kind][0]
    replaced = 0
    if req.overwrite:
        replaced = await asyncio.to_thread(drop_previous_report, name, title, kind_label)

    payload = {
        "school": profile.get("school", ""),
        "grade": profile.get("grade", ""),
        "student_name": name,
        "title": title,
        "answers": list(req.answers or []),
    }

    # 💡 학생용 제출 함수를 그대로 부른다 — 기록·경험치·알림이 전부 같은 길로 간다.
    if kind == "homework":
        res = await submit_homework_omr(HomeworkOmrReq(**payload))
    elif kind == "exam":
        res = await submit_exam(ExamSubmitRequest(**payload))
    elif kind == "quiz":
        res = await submit_quiz(QuizSubmitReq(**payload))
    elif kind == "vocab":
        res = await submit_vocab_test(VocabTestSubmitReq(**payload))
    else:
        res = await asyncio.to_thread(
            grade_question_bank, name, profile, title, req.content, list(req.answers or []))

    if isinstance(res, dict):
        res = dict(res)
        res["graded_by_admin"] = True
        res["replaced"] = replaced
        res["kind_label"] = kind_label
        if res.get("success", True):
            score_txt = res.get("score", "")
            if res.get("correct") is not None and res.get("total") is not None:
                score_txt = f"{res['correct']}/{res['total']}"
            await asyncio.to_thread(
                send_push_to_student, name, f"{kind_label} 채점 완료",
                f"'{title}' 채점 결과가 나왔어요" + (f" ({score_txt})" if score_txt else "") + ".",
                "/#prog-mypage", "grade_result")
    return res


# ── 학생별 약점 분석 (2026-11-26) ── 채점 기록 + 문항 유형 → 약한 유형 · 정답률 · 틀린 이유 · 흐름 (계산은 weakness.py)
@app.get("/api/admin/weakness/students", dependencies=[Depends(verify_admin)])
def weakness_students():
    """약점 분석에서 고를 학생 목록(반별)."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    by_class = {}
    for d in db.collection("students").stream():
        v = d.to_dict() or {}
        if is_withdrawn(v) or is_preview(d.id):
            continue
        for c in (targeting_info_from(v).get("all_classes") or ["반 없음"]):
            by_class.setdefault(c, []).append(d.id)
    order = sorted(by_class, key=lambda c: (c == "반 없음", c))
    return {"success": True, "classes": [{"name": c, "students": sorted(by_class[c])} for c in order]}


def _weakness_of(name: str, rows=None):
    """그 학생의 채점 기록 전체로 약점 분석(weakness.analyze) — 원장님 화면 · 학생 채점 결과가 함께 쓴다.
    rows: 이미 읽어 둔 그 학생의 기록(성적 리포트가 같은 기록을 두 번 읽지 않게)."""
    import weakness
    import clinic_weak
    if rows is None:
        rows = [r.to_dict() or {} for r in db.collection("reports").where("student_name", "==", name).limit(1500).stream()]
    cache = {}

    # 💡 2026-12-20 원장님: 클리닉 결과도 약점 분석에. 클리닉 기록에는 틀린 문항이 없어서
    #    진행 기록(clinic_runs)의 1단계 처음 풀이에서 꺼내고, 유형은 프로그램 문항에 붙인 것을 쓴다.
    def load_run(rid):
        d = db.collection("clinic_runs").document(rid).get()
        return (d.to_dict() or {}) if d.exists else {}

    try:
        rows = clinic_weak.enrich(rows, load_run)
    except Exception as e:
        print("[약점 분석] 클리닉 기록 읽기 실패:", e)
        rows = [r for r in rows if r.get("type") != clinic_weak.KIND]
    clinic_pid = {}
    for r in sorted((r for r in rows if r.get("type") == clinic_weak.KIND), key=lambda r: str(r.get("submitted_at", ""))):
        clinic_pid[str(r.get("task_name", ""))] = r.get("clinic_program", "")

    def meta_for(kind, title):
        if (kind, title) not in cache:
            if kind == clinic_weak.KIND:
                cache[(kind, title)] = _clinic_program_meta(clinic_pid.get(title, ""))
            else:
                cache[(kind, title)] = qmeta_for(kind, title)
        return cache[(kind, title)]

    return weakness.analyze(rows, meta_for, now_kst().date())


def _clinic_program_meta(pid: str) -> dict:
    """클리닉 프로그램 1단계 문항의 유형. 아직 없으면 AI가 한 번 붙여 프로그램에 저장한다."""
    import clinic_weak
    if not pid:
        return {}
    ref = db.collection("clinic_programs").document(pid)
    snap = ref.get()
    prog = (snap.to_dict() or {}) if snap.exists else {}
    if not clinic_weak.need_tags(prog):
        return clinic_weak.meta_of(prog)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    items = clinic_weak.tag_items(prog)
    subject = guess_class_subject(prog.get("title", ""))
    allowed = list(dict.fromkeys(study_extras.TAG_SUGGESTIONS.get(subject, []) + known_tags(subject)))
    tags = {}
    if items and allowed:
        try:
            prompt = study_extras.tag_prompt(SUBJECTS[subject]["label"], allowed, items)
            resp = safe_generate([prompt], False, True, 60)
            tags = study_extras.parse_tag_reply(resp.text, allowed, [i["no"] for i in items])
        except Exception as e:
            print("[약점 분석] 클리닉 유형 붙이기 실패:", pid, e)
    upd = {"tags_tried_at": now}
    if tags:
        upd["sets"] = clinic_weak.apply_tags(prog, tags)
        prog = {**prog, "sets": upd["sets"]}
    try:
        ref.update(upd)
    except Exception as e:
        print("[약점 분석] 클리닉 유형 저장 실패:", pid, e)
    return clinic_weak.meta_of(prog)


@app.get("/api/admin/weakness/student", dependencies=[Depends(verify_admin)])
def weakness_student(student_name: str = ""):
    import weakness
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = urllib.parse.unquote(student_name or "").strip()
    if not name:
        return {"success": False, "detail": "학생을 골라 주세요."}
    try:
        res = _weakness_of(name)
    except Exception as e:
        return {"success": False, "detail": f"기록을 읽지 못했습니다: {e}"}
    return {"success": True, "student": name, **res, "summary": weakness.summary_line(res, name)}


# 💡 2026-11-26: 학생도 채점 결과 화면에서 '요즘 내가 자주 틀리는 부분'을 본다(유형 · 정답률 · 흐름만)
@app.get("/api/student/weakness")
def student_weakness(student_name: str = ""):
    import weakness
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = urllib.parse.unquote(student_name or "").strip()
    if not name:
        return {"success": False, "detail": "학생 정보가 없습니다."}
    try:
        res = _weakness_of(name)
    except Exception as e:
        return {"success": False, "detail": f"기록을 읽지 못했습니다: {e}"}
    return {"success": True, **weakness.student_view(res)}


@app.get("/api/admin/unsure_report", dependencies=[Depends(verify_admin)])
def unsure_report(student_name: str = "", subject: str = "", limit: int = 60):
    """학생들이 '모르겠다'고 눌러둔 문항을 모아 준다.

    💡 찍어서 맞힌 문항은 점수에 묻혀 보이지 않는다. 학생이 스스로 모른다고 표시한
       것만 따로 모으면, 무엇을 다시 가르쳐야 할지가 그대로 드러난다.
       · 학생 이름을 주면 그 학생이 모른다고 한 문항을 과제·시험별로 묶어 준다.
       · 이름을 주지 않으면 여러 학생이 함께 모른 문항(다시 다뤄야 할 것)을 추려 준다.
    """
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}

    name = (student_name or "").strip()
    want_subject = normalize_subject(subject) if subject else ""

    try:
        rows = [r.to_dict() for r in db.collection("reports")
                .order_by("submitted_at", direction=firestore.Query.DESCENDING)
                .limit(UNSURE_REPORT_MAX_ROWS).stream()]
    except Exception as e:
        print("모름 모아보기 실패:", e)
        return {"success": False, "detail": "기록을 불러오지 못했습니다."}

    expl_cache = {}

    def expl_of(kind, title):
        key = (kind, title)
        if key not in expl_cache:
            expl_cache[key] = explanations_for(kind, title)
        return expl_cache[key]

    # ── 한 학생만 보는 경우 ──────────────────────────────
    if name:
        tasks, total = [], 0
        for r in rows:
            if str(r.get("student_name", "")).strip() != name:
                continue
            unsure = [int(u) for u in (r.get("unsure") or []) if _num(u) is not None]
            if not unsure:
                continue
            kind = r.get("type", "")
            title = r.get("task_name", "")
            expl = expl_of(kind, title)
            items = [{"no": no, "explanation": expl.get(str(no), "")} for no in sorted(unsure)]
            total += len(items)
            tasks.append({
                "title": title, "type": kind,
                "submitted_at": r.get("submitted_at", ""),
                "score": r.get("score", ""),
                "count": len(items), "items": items,
            })
            if len(tasks) >= max(1, min(100, limit)):
                break
        return {"success": True, "mode": "student", "student": name,
                "tasks": tasks, "task_count": len(tasks), "total": total}

    # ── 전체를 보는 경우: 누가 몇 개인지 + 함께 모른 문항 ──
    per_student, spots = {}, {}
    for r in rows:
        unsure = [int(u) for u in (r.get("unsure") or []) if _num(u) is not None]
        if not unsure:
            continue
        who = str(r.get("student_name", "")).strip() or "(이름 없음)"
        kind = r.get("type", "")
        title = r.get("task_name", "")
        if want_subject and normalize_subject(r.get("subject", "korean")) != want_subject:
            continue
        per_student[who] = per_student.get(who, 0) + len(unsure)
        for no in unsure:
            key = (kind, title, no)
            spot = spots.setdefault(key, {"type": kind, "title": title, "no": no, "students": []})
            if who not in spot["students"]:
                spot["students"].append(who)

    students = [{"name": k, "count": v} for k, v in per_student.items()]
    students.sort(key=lambda x: (-x["count"], x["name"]))

    hot = []
    for (kind, title, no), spot in spots.items():
        if len(spot["students"]) < 2:      # 여러 학생이 함께 모른 것만 추린다
            continue
        hot.append({
            "type": kind, "title": title, "no": no,
            "count": len(spot["students"]),
            "students": sorted(spot["students"])[:12],
            "explanation": expl_of(kind, title).get(str(no), ""),
        })
    hot.sort(key=lambda x: (-x["count"], x["title"], x["no"]))

    return {"success": True, "mode": "all",
            "students": students[:max(1, min(200, limit))],
            "hotspots": hot[:40],
            "student_count": len(students), "hotspot_count": len(hot)}


@app.get("/api/admin/explain_videos")
def get_explain_videos(name: str = Depends(current_admin_name)):
    me = get_admin_doc(name)
    if not me or not me.get("is_owner"):
        return {"success": False, "detail": "이 기능은 원장님 계정만 사용할 수 있습니다.", "videos": []}
    if db is None:
        return {"success": False, "videos": []}
    docs = db.collection("explain_videos").order_by("created_at", direction=firestore.Query.DESCENDING).stream()
    return {"success": True, "videos": [{"id": d.id, **d.to_dict()} for d in docs]}


@app.delete("/api/admin/explain_video/{video_id}")
async def delete_explain_video(video_id: str, name: str = Depends(current_admin_name)):
    me = get_admin_doc(name)
    if not me or not me.get("is_owner"):
        return {"success": False, "detail": "이 기능은 원장님 계정만 사용할 수 있습니다."}
    if db is None:
        return {"success": False}
    await asyncio.to_thread(lambda: db.collection("explain_videos").document(video_id).delete())
    return {"success": True}


# ─────────────────────────────────────────────────────────
# 관리자 - 숙제 및 기타
# ─────────────────────────────────────────────────────────
def strip_homework_answers(hw: dict) -> dict:
    """학생에게 보내기 전에 정답표(answers)·해설을 지우고, 문항별로 객관식인지
    단답형인지만 남긴다(OMR 화면에 알맞은 입력칸을 그리는 용도)."""
    out = dict(hw)
    answers = out.get("answers") or []
    out["omr_kinds"] = [slot_kind(a) for a in answers]
    out.pop("answers", None)
    out.pop("explanations", None)
    return out


@app.get("/api/homeworks")
def get_homeworks(student_name: str = "", x_admin_token: Optional[str] = Header(None)):
    if db is None:
        return {"success": False, "homeworks": []}
    rows = [{"id": d.id, **d.to_dict()} for d in db.collection("homeworks").order_by("created_at", direction=firestore.Query.DESCENDING).stream()]
    if not is_admin_request(x_admin_token) or student_name:
        # 💡 원장님이 숨긴 과제(지난 과제 등)는 학생 화면에 보이지 않는다. 원장님 관리 화면만 본다.
        rows = [h for h in rows if not h.get("hidden")]
    if student_name:
        # 💡 대상 반을 고른 과제는 그 반 학생에게만 보인다. 대상을 안 고른
        #    과제(예전에 올린 것 포함)는 지금까지처럼 모두에게 보인다.
        rows = [h for h in rows if homework_visible_to_student(h, student_name)]
        # 💡 정답표가 그대로 응답에 실려 있어, 화면 대신 API를 직접 열어봐도
        #    정답이 보이던 문제를 막는다 — 문항이 객관식/단답형인지만 남긴다.
        import expl_early
        full = {h.get("title"): h for h in rows}          # 해설이 있는지는 지우기 전 것으로 본다
        rows = [strip_homework_answers(h) for h in rows]
        # 💡 해답지 파일도 정답이다. 주소가 응답에 실려 있으면 화면에서 가려도 열어볼 수
        #    있으므로, 낸 과제에만 — 기한이 있으면 마감이 지난 뒤에만 — 실어 보낸다.
        name = student_name.strip()
        submitted = {}
        if not is_preview(name):
            for r in (db.collection("reports").where("student_name", "==", name)
                      .where("type", "==", "과제 제출").stream()):
                row = r.to_dict() or {}
                if expl_early.opened(row) or row.get("task_name", "") not in submitted:
                    submitted[row.get("task_name", "")] = row      # 같은 과제 기록이 여럿이면 해설을 연 기록을 본다
        for h in rows:
            # 💡 2026-12-29 원장님: 워크북을 미리 낸 학생은 '해설 지금 보기'로 마감 전에 해설을 열 수 있다(expl_early.py)
            dl_locked = homework_expl_locked(h)
            mine, src = submitted.get(h.get("title")), full.get(h.get("title")) or h
            locked = expl_early.locked_for(src, mine, dl_locked)
            h["expl_locked"] = locked
            h["expl_can_open"] = expl_early.can_open(src, mine, dl_locked)
            h["expl_opened"] = expl_early.edit_blocked(src, mine, dl_locked)
            h["expl_open_at"] = h.get("deadline", "") if locked else ""
            h["anytime"] = homework_anytime(h)     # 워크북 — 날짜 · 마감과 상관없이 낸다(화면에서 늦음 경고를 띄우지 않는다)
            hold = locked or (h.get("title") not in submitted and not is_preview(name))
            if hold:
                # 파일이 있다는 것만 알려준다 — 낸 뒤(기한이 있으면 마감 뒤) 열린다
                h["answer_file_waiting"] = bool(h.get("answer_file"))
                h["answer_file"] = ""
                h["answer_text"] = ""
    elif not is_admin_request(x_admin_token):
        # 💡 이름 없이 주소만 열어도 정답표가 통째로 보이던 구멍을 막는다.
        #    정답은 관리자 토큰이 있을 때(원장님 과제 관리 화면)만 보낸다.
        rows = [{**strip_homework_answers(h), "answer_file": "", "answer_text": ""} for h in rows]
    return {"success": True, "homeworks": rows}


# 과제는 수업에서 내주는 것과 클리닉(보충)에서 내주는 것이 쓰임이 다르다.
HOMEWORK_KINDS = {"class": "수업 과제", "clinic": "클리닉 과제"}


def normalize_homework_kind(v) -> str:
    t = str(v or "").strip().lower()
    if t in ("clinic", "클리닉", "클리닉 과제"):
        return "clinic"
    return "class"


# 💡 시험지에는 답을 내지 않아도 되는 자리가 있다 — 손으로 써서 내는 서술형,
#    수업에서 같이 푸는 문항, 아직 안 나간 범위 등. 정답표에 '-'를 적어두면
#    그 문항은 채점에서 통째로 빠진다(총점에도 안 들어가고 오답으로도 안 센다).
SKIP_MARKS = {"-", "--", "x", "X", "없음", "패스", "제외", "생략"}


def is_skip_slot(key_slot) -> bool:
    """이 자리가 '답을 안 내도 되는 문항'인지."""
    return str(key_slot or "").strip() in SKIP_MARKS


def now_kst() -> datetime:
    """한국 시각. 원장님이 적는 마감 시각은 한국 시각인데, 서버 컴퓨터의 시계는
    나라가 다를 수 있다(클라우드 서버는 보통 영국 표준시). 마감을 따질 때는 이걸 쓴다."""
    return datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)


def deadline_passed(deadline) -> bool:
    """마감 시한이 지났는지. 시한을 안 정했으면(빈 값) 늘 열려 있다.

    💡 마감 시각을 저장만 해두고 어디서도 확인하지 않아, 마감이 한참 지난 퀴즈도
       계속 풀 수 있었다. 화면에서 가려도 주소를 직접 부르면 그만이라 서버에서 막는다.
       '2026-10-05T18:00' / '2026-10-05 18:00' / '2026-10-05' 를 모두 읽는다."""
    t = str(deadline or "").strip().replace("T", " ")
    if not t:
        return False
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            when = datetime.strptime(t, fmt)
            # 날짜만 적었으면 그날 끝까지 열어 둔다
            if fmt == "%Y-%m-%d":
                when = when.replace(hour=23, minute=59, second=59)
            return now_kst() > when
        except ValueError:
            continue
    return False            # 읽지 못한 값 때문에 못 풀게 막지는 않는다


def parse_kst_time(value, end_of_day: bool = False):
    """원장님이 적은 '2026-10-05T18:00' / '2026-10-05 18:00' / '2026-10-05' 를 읽는다 (한국 시각).
    날짜만 적었으면 오픈은 그날 0시, 마감(end_of_day)은 그날 끝으로 본다. 못 읽으면 None."""
    t = str(value or "").strip().replace("T", " ")
    if not t:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            when = datetime.strptime(t, fmt)
        except ValueError:
            continue
        if fmt == "%Y-%m-%d" and end_of_day:
            when = when.replace(hour=23, minute=59, second=59)
        return when
    return None


def quiz_not_open(open_at) -> bool:
    """오픈 일시가 아직 안 됐는지. 비워 두었거나 읽지 못하면 이미 열린 것으로 본다."""
    when = parse_kst_time(open_at)
    return bool(when) and now_kst() < when


def deadline_label(deadline) -> str:
    """'2026-10-05T18:00' → '10/5(일) 18:00' — 알림 글에 넣기 좋게 짧게."""
    t = str(deadline or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            d = datetime.strptime(t[:16] if fmt.endswith("%M") else t[:10], fmt)
        except ValueError:
            continue
        day = f"{d.month}/{d.day}({'월화수목금토일'[d.weekday()]})"
        return day if fmt == "%Y-%m-%d" else f"{day} {d.strftime('%H:%M')}"
    return t


def homework_anytime(hw: dict) -> bool:
    """날짜 · 마감과 상관없이 그냥 내는 과제인가 — 워크북.

    💡 2026-12-30 원장님: "워크북 하나하나를 날짜와 마감과 상관없이 그냥 제출할 수 있도록. 아직 날짜가 되지
       않았어도 미리 제출할 수 있게." 워크북(답지 배포 칸으로 냈거나 이름 · 묶음에 '워크북'이 들어간 과제)은
       날마다 마감이 잡혀 있어도 늦게 냈다고 기록하지 않는다. 날짜는 '이날 하는 분량'이라는 안내와 해설이 열리는 때로만 쓴다."""
    hw = hw or {}
    return bool(hw.get("workbook")) or "워크북" in f"{hw.get('title') or ''} {hw.get('group') or ''}"


def homework_late_fields(hw: dict, prev: Optional[dict]) -> dict:
    """과제는 마감이 지나도 낼 수 있다. 대신 늦게 냈다는 사실을 기록에 남긴다.

    · 처음 낸 것이 마감 뒤면 late=True ('기한 후 제출')
    · 마감 안에 냈다가 마감 뒤에 고쳐 낸 것은 late_edit=True ('기한 후 수정') —
      처음 제출은 제때였으니 '기한 후 제출'로 바꾸지는 않는다.
    · 워크북은 날짜와 상관없이 내는 과제라 늦음을 남기지 않는다(homework_anytime)."""
    dl = str((hw or {}).get("deadline") or "").strip()
    if not dl or homework_anytime(hw):
        return {}
    passed = deadline_passed(dl)
    if prev is None:
        return {"deadline": dl, "late": passed}
    if passed and not prev.get("late"):
        return {"late_edit": True}
    return {}


def is_choice_combo(key_slot) -> bool:
    """'3/5' · '2+4' · '1+2|3+4' 처럼 '/' '+' '|'로 이은 것이 전부 보기 번호(1~5)인지.

    💡 2026-11-08: 복수 정답(3/5 · 3+5)은 "둘 다 골라야 맞음"이다. 둘 중 아무거나 인정(이의 제기)은 '3|5'.

    💡 수학 정답 '3/4'(분수)나 '2x+1'(식)에도 '/'와 '+'가 들어간다. 예전에는 그것도
       '3번 또는 4번'으로 읽어 분수 답이 전부 틀리게 채점됐다. 보기 번호로만 이뤄졌을 때만
       복수 정답으로 보고, 그 밖에는 글자 그대로의 단답형 정답이다."""
    raw = str(key_slot or "").strip()
    # 💡 '=3/4' 처럼 앞에 '='를 붙이면 "글자 그대로의 답(분수 3/4)"이다. 1/2 · 3/4 같은 분수는
    #    보기 번호와 구별이 안 되므로 이 표시로 가른다(사진으로 읽은 단답형에는 서버가 자동으로 붙인다).
    if not raw or raw.startswith("=") or not any(ch in raw for ch in "/+|"):
        return False
    parts = [p.strip() for p in re.split(r"[/+|]", raw)]
    return all(p in ("1", "2", "3", "4", "5") for p in parts)


def literal_answer(key_slot) -> str:
    """'=3/4' 의 '=' 표시를 뗀, 사람에게 보여 줄 정답 글자."""
    raw = str(key_slot or "").strip()
    return raw[1:].strip() if raw.startswith("=") else raw


def answer_slots(key_slot) -> list:
    """정답 한 자리에 세로줄(|)로 여러 답이 적혀 있으면 '인정하는 답' 목록으로 나눈다.
    문항에 결함이 있어 둘 중 아무거나 맞다고 인정해야 할 때 쓴다('3|5'). 없으면 목록 하나짜리.
    분수 '3/4'처럼 보기 번호가 아닌 것은 나누지 않는다(is_choice_combo)."""
    raw = str(key_slot or "").strip()
    if not raw:
        return []
    if not is_choice_combo(raw):
        return [raw]
    return [p.strip() for p in raw.split("|") if p.strip()]


def answer_picks(one_slot) -> list:
    """한 가지 정답 안에서 '둘 다 골라야 하는' 보기들을 나눈다.

    두 가지를 구분해서 적는다.
      3/5 · 3+5 — 답이 둘인 문항(복수 정답). 3과 5를 모두 골라야 맞다 (여기)
      3|5       — 문항에 결함이 있어 둘 중 아무거나 맞다고 인정 (answer_slots)
    섞어서도 쓴다. 1+2|3+4 = {1,2} 이거나 {3,4}.
    'x+2' 같은 식은 보기 번호가 아니므로 나누지 않는다.
    """
    raw = str(one_slot or "").strip()
    if not raw:
        return []
    if not is_choice_combo(raw):
        return [raw]
    return [p.strip() for p in re.split(r"[/+]", raw) if p.strip()]


def _answer_key_sets(key_slot) -> list:
    """정답표 한 자리를 '인정되는 답 묶음' 목록으로 편다. 각 묶음은 정렬된 튜플."""
    return [tuple(sorted(_norm_answer_text(x) for x in answer_picks(p)))
            for p in answer_slots(key_slot)]


def _norm_answer_text(s) -> str:
    """단답형 비교용 — 대소문자·띄어쓰기 차이는 봐준다. 숫자 답에는 영향이 없다.
    수학 기호는 한 가지로 맞춘다: '−'(긴 빼기) → '-', '⁄' → '/', '×' → '*', '÷' → '/'."""
    t = literal_answer(s)
    for a, b in (("−", "-"), ("–", "-"), ("⁄", "/"), ("∕", "/"), ("×", "*"), ("·", "*"), ("÷", "/"),
                 ("²", "^2"), ("³", "^3"), ("루트", "√"), ("sqrt", "√"), ("root", "√"), ("파이", "π"), ("pi", "π")):
        t = t.replace(a, b)
    t = re.sub(r"\s+", "", t).casefold()
    t = re.sub(r"√\((\d+)\)", r"√\1", t)          # √(3) → √3
    t = re.sub(r"(?<=\d)\*(?=√|π|[a-z])", "", t)     # 2*√3 → 2√3, 2*x → 2x
    return t


def _as_number(s):
    """'3/4' · '0.75' · '-2' · '1 1/2'(대분수) 를 수로. 수가 아니면 None."""
    t = _norm_answer_text(s)
    if not t:
        return None
    try:
        from fractions import Fraction
        m = re.fullmatch(r"([-+]?)(\d+)[_ ]?(\d+)/(\d+)", str(s or "").strip().replace("−", "-"))
        if m:   # 대분수 '1 1/2' · '1_1/2'
            whole, num, den = int(m.group(2)), int(m.group(3)), int(m.group(4))
            v = Fraction(whole) + Fraction(num, den)
            return -v if m.group(1) == "-" else v
        if re.fullmatch(r"[-+]?(\d+(\.\d+)?|\.\d+)(/\d+(\.\d+)?)?", t):
            if "/" in t:
                a, b = t.split("/")
                return Fraction(a) / Fraction(b)
            return Fraction(t)
    except (ValueError, ZeroDivisionError):
        return None
    return None


def answer_matches(mine, key_slot) -> bool:
    """학생이 낸 답이 정답으로 인정되는지.

    답이 둘인 문항(3/5 · 3+5)은 학생도 '3+5' 처럼 두 개를 내고, 순서는 상관없이
    묶음이 똑같아야 맞다. 하나만 내면 틀린다. '3|5'는 둘 중 하나만 내도 맞다.
    띄어쓰기·대소문자는 무시한다(단답형을 너그럽게 채점하려고)."""
    mine = str(mine or "").strip()
    if not mine:
        return False
    if not is_choice_combo(key_slot):
        # 단답형(분수 · 식 · 글자): 학생 답은 글자 그대로 본다 — '3/4'를 보기 번호로 쪼개지 않는다
        if _norm_answer_text(mine) == _norm_answer_text(key_slot):
            return True
        # 💡 수학 단답형: 정답이 '3/4'이면 학생이 '0.75'나 '6/8'로 써도 같은 수이므로 맞다.
        a, b = _as_number(mine), _as_number(key_slot)
        return a is not None and b is not None and a == b
    mine_set = tuple(sorted(_norm_answer_text(x) for x in answer_picks(mine)))
    return bool(mine_set) and mine_set in _answer_key_sets(key_slot)


def answer_label(key_slot) -> str:
    """정답을 사람이 읽기 좋은 문구로.
    3/5 · 3+5 → '3번과 5번',  3|5 → '3번 또는 5번',  1+2|3+4 → '1번과 2번 또는 3번과 4번'."""
    parts = answer_slots(key_slot)
    if not parts or not is_choice_combo(key_slot):
        return literal_answer(key_slot)
    return " 또는 ".join("과 ".join(f"{x}번" for x in answer_picks(p)) for p in parts)


def slot_kind(key_slot) -> str:
    """정답 한 자리를 학생 화면이 어떻게 그려야 하는지.

      none    답을 안 내도 되는 문항
      choice  1~5번 중 하나 고르기
      multi2  1~5번 중 두 개 고르기 (multi3, multi4 … 도 같은 규칙)
      short   글자로 직접 쓰기

    정답이 무엇인지는 드러내지 않는다. 다만 '몇 개를 골라야 하는지'는 알려준다 —
    문항에도 '두 개를 고르시오' 라고 적혀 있고, 모르면 학생이 답을 낼 수가 없다."""
    if is_skip_slot(key_slot):
        return "none"
    parts = answer_slots(key_slot)
    if not parts:
        return "short"
    picks = [answer_picks(p) for p in parts]
    if not all(all(x in "12345" for x in g) for g in picks):
        return "short"
    n = max(len(g) for g in picks)
    return "choice" if n <= 1 else f"multi{n}"


def slot_pick_count(key_slot) -> int:
    """그 문항에서 골라야 하는 보기 개수. 객관식이 아니면 0."""
    kind = slot_kind(key_slot)
    if kind == "choice":
        return 1
    return int(kind[5:]) if kind.startswith("multi") else 0


UNSURE_MARK = "?"      # 학생이 '모름'을 고른 문항


def parse_answer_slots(raw) -> list:
    """학생이 낸 답안을 '문항 순서 그대로' 읽는다.

    💡 정답표를 읽는 parse_answer_list 는 빈 칸을 버린다("1,,3" -> ["1","3"]).
       정답표에는 그게 맞지만 학생 답안에 쓰면 큰일 난다 — 한 문항만 비워도
       그 뒤 답이 전부 한 칸씩 밀려 엉뚱하게 채점된다. 그래서 자리를 지키는
       해석기를 따로 둔다. 빈 칸은 빈 칸으로, '모름'은 '?'로 남긴다."""
    if isinstance(raw, list):
        items = list(raw)
    else:
        text = str(raw or "").strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            items = parsed if isinstance(parsed, list) else re.split(r"[\n,]", text)
        except (ValueError, TypeError):
            items = re.split(r"[\n,]", text)

    circled = "①②③④⑤"
    out = []
    for it in items:
        v = str(it if it is not None else "").strip()
        if v in ("?", "모름", "몰라요", "잘 모르겠음", "잘모르겠음"):
            out.append(UNSURE_MARK)
            continue
        for i, ch in enumerate(circled):      # ③ -> 3
            v = v.replace(ch, str(i + 1))
        out.append(v[:20])                    # 빈 칸은 빈 칸 그대로 둔다
    return out


# 단답형 정답 한 칸의 최대 길이. 짧으면 정답이 잘려 채점이 어긋나고,
# 너무 길면 실수로 붙여 넣은 글 전체가 정답으로 들어간다.
ANSWER_MAX_CHARS = 60


_CIRCLED = "①②③④⑤"


def multi_choice_slot(text: str) -> str:
    """'③⑤' · '3,5' · '3 5' · '3·5' 처럼 보기 번호가 여럿 적힌 한 칸 → '3/5'(둘 다 골라야 맞음).
    '/' · '+'(둘 다) · '|'(둘 중 아무거나) 를 직접 적은 것과 단답형 글자는 그대로 둔다."""
    t = str(text or "").strip()
    if "/" in t or "+" in t or "|" in t:
        return t
    for i, ch in enumerate(_CIRCLED):
        t = t.replace(ch, f" {i + 1} ")
    parts = [p for p in re.split(r"[\s,·]+", t) if p]
    if len(parts) > 1 and all(p in "12345" and len(p) == 1 for p in parts):
        return "/".join(dict.fromkeys(parts))
    return str(text or "").strip()


def parse_answer_list(raw) -> list:
    """정답표를 목록으로 만든다. '①②③' / '1,2,3' / 줄바꿈 — 어떻게 적어도 받는다.

    객관식(1~5)뿐 아니라 단답형 정답도 그대로 담는다. 줄을 나눠 적으면
    쉼표가 들어간 단답형 정답도 안전하다."""
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw]
    else:
        text = str(raw or "").strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                items = [str(x).strip() for x in parsed]
            else:
                raise ValueError
        except (ValueError, TypeError):
            # 💡 주관식 정답에는 쉼표가 들어갈 수 있다("가난하고 외롭고, 높고 쓸쓸하니").
            #    쉼표로 무조건 쪼개면 한 문항이 두 칸이 되고, 그 뒤 답이 전부 한 칸씩
            #    밀려 시험 전체가 엉뚱하게 채점된다. 그래서 줄을 나눠 적었으면
            #    줄바꿈만 믿는다 — 쉼표는 정답 글자의 일부로 본다.
            #    한 줄로 죽 적었을 때만 예전처럼 쉼표로 나눈다.
            sep = r"[\n]" if "\n" in text else r"[\n,]"
            # 줄바꿈/쉼표로 나누되, '1번 ③' 처럼 번호가 앞에 붙어 있으면 뒷부분만 쓴다
            items = []
            for line in re.split(sep, text):
                line = line.strip()
                if not line:
                    continue
                m = re.match(r"^\s*\d{1,3}\s*(?:번|[.)])\s*(.+)$", line)
                if m:
                    # 💡 번호를 붙여 적은 줄에 보기가 여럿이면('3번 ③⑤', '3번 3,5') 그 문항의 복수 정답이다.
                    #    예전에는 두 문항으로 쪼개져 그 뒤 정답이 전부 한 칸씩 밀렸다. → '3/5'(둘 중 아무거나)
                    items.append(multi_choice_slot(m.group(1).strip()))
                else:
                    items.append(line)
    circled = "①②③④⑤"
    out = []
    for it in items:
        it = (it or "").strip()
        if not it:
            continue
        # 💡 '①②③'처럼 한 줄에 원문자만 죽 붙여 적는 경우가 많다 — 한 글자씩 갈라 받는다.
        if len(it) > 1 and all(ch in circled for ch in it.replace(" ", "")):
            out += [str(circled.index(ch) + 1) for ch in it if ch in circled]
            continue
        # '3 1 5'처럼 한 자리 숫자만 띄어 적은 경우도 갈라 받는다
        parts = it.split()
        if len(parts) > 1 and all(p in "12345" and len(p) == 1 for p in parts):
            out += parts
            continue
        for i, ch in enumerate(circled):      # ③ → 3
            it = it.replace(ch, str(i + 1))
        # 💡 20자로 자르면 단답형 정답이 잘려 나가 채점이 어긋난다("가난하고 외롭고 높고…").
        out.append(it.strip()[:ANSWER_MAX_CHARS])
    return out


@app.post("/api/admin/extract_from_bank")
async def extract_from_bank(content: str = Form(...), _: bool = Depends(verify_admin)):
    """출제 탭에서 만든 문제 자료에서 문항별 정답과 해설을 그대로 꺼낸다.

    💡 출제본에는 이미 [정답 및 해설]과 [정답표]가 들어 있다. AI를 다시 부를 이유가
       없으므로 글을 읽어 가르기만 한다 — 사용료 0원."""
    text = (content or "").strip()
    if not text:
        return {"success": False, "detail": "문제 내용을 넣어주세요."}

    parsed = parse_question_bank_content(text)
    nums = sorted(set(list(parsed["problems"].keys()) + list(parsed["answers"].keys())))
    if not nums:
        return {"success": False, "detail": "문항을 찾지 못했습니다. 출제 탭에서 만든 자료인지 확인해주세요."}

    answers, explanations = {}, {}
    for n in nums:
        a = _extract_option_number(parsed["answers"].get(n, ""))
        if a:
            answers[str(n)] = int(a)
        expl = str(parsed["explanations"].get(n, "") or "").strip()
        if expl:
            explanations[str(n)] = expl[:EXPLANATION_MAX_CHARS]

    # OMR 채점에 쓰는 순서대로 늘어놓은 목록도 함께 준다 (빈 칸은 그대로 비워 둠)
    last = max(nums)
    answer_list = [answers.get(str(i), "") for i in range(1, last + 1)]

    # 💡 2026-11-22: 붙여 넣은 문제 글을 문제 보관함에 '과제 연결 대기'로 남긴다.
    #    과제를 올리면(create_homework) 정답 · 해설이 맞는 이 자료에 과제 이름이 붙는다.
    #    저장에 실패해도 정답 꺼내기는 그대로 돌려준다.
    bank_id = ""
    try:
        bank_id = await asyncio.to_thread(stash_pasted_problems, text, answer_list, explanations)
    except Exception as e:
        print("과제 문제 보관함 저장 실패:", e)

    return {
        "success": True,
        "bank_id": bank_id,
        "question_count": len(nums),
        "answers": answers,
        "answer_list": answer_list,
        "explanations": explanations,
        "explanation_count": len(explanations),
    }


def stash_pasted_problems(content: str, answer_list: list, explanations: dict) -> str:
    """붙여 넣은 문제 글을 보관함에 '과제 연결 대기'로 넣는다. 같은 글이 이미 있으면 그 자료를 다시 대기로.

    💡 AI 학습 자료(knowledge)에는 싣지 않는다 — 학생이 풀고 있는 과제의 정답을
       AI 국최가 알게 되기 때문. 보관함 화면에서 고쳐 저장하면 그때 예전처럼 실린다."""
    if db is None or not (content or "").strip():
        return ""
    now = datetime.now()
    now_s = now.strftime("%Y-%m-%d %H:%M:%S")
    key = homework_bank.content_key(content)
    pending = {"pending_link": True, "pending_at": now_s,
               "fp": homework_bank.fingerprint(answer_list, explanations)}
    for d in db.collection("questions").where("content_key", "==", key).limit(1).stream():
        d.reference.set(pending, merge=True)
        return d.id
    _, ref = db.collection("questions").add({
        "title": homework_bank.guess_title(content, now), "content": content, "subject": "korean",
        "origin": homework_bank.ORIGIN, "content_key": key, "created_at": now_s, **pending})
    return ref.id


def link_homework_to_bank(bank_id: str, title: str, kind_norm: str, target_classes, answer_list, explanations,
                          qmeta, old_title: str = "", prev_bank_id: str = "") -> str:
    """과제를 보관함 자료에 잇는다. 이은 보관함 id(없으면 '')를 돌려준다."""
    if db is None:
        return ""
    now = datetime.now()
    bid = (bank_id or "").strip() or (prev_bank_id or "").strip()
    if not bid:
        rows = [{"id": d.id, **(d.to_dict() or {})}
                for d in db.collection("questions").where("pending_link", "==", True).stream()]
        bid = homework_bank.pick_pending(rows, answer_list, explanations, now)
    if not bid:
        return ""
    ref = db.collection("questions").document(bid)
    doc = ref.get()
    if not doc.exists:
        return ""
    ref.set(homework_bank.link_fields(
        doc.to_dict() or {}, title, HOMEWORK_KINDS.get(kind_norm, "과제"), target_classes,
        guess_class_subject(title), homework_bank.tags_from_qmeta(qmeta), now, old_title), merge=True)
    return bid


def _pdf_text(data: bytes) -> str:
    with fitz.open(stream=data, filetype="pdf") as doc:
        return "\n".join(page.get_text() for page in doc)


def save_homework_file_to_bank(linked_id: str, title: str, kind_norm: str, target_classes, file_name: str,
                               file_bytes: bytes, file_url: str, answer_list, explanations, qmeta) -> str:
    """💡 2026-11-28 원장님: 과제를 올릴 때 붙인 파일에서 읽은 글 · 정답 · 해설을 문제 보관함에 자동으로 넣는다.
    - 붙여 넣은 문제 · 출제 화면 자료와 이미 이어졌으면 그 자료는 건드리지 않는다.
    - 예전에 이 방법으로 만든 보관함 자료면 새 파일 · 정답 · 해설로 고쳐 쓴다.
    AI 학습 자료에는 싣지 않는다(학생이 푸는 과제의 정답을 AI 국최가 알게 되므로)."""
    if db is None:
        return ""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = homework_file_bank.file_text(file_bytes, file_name, pdf_reader=_pdf_text) if file_bytes else None
    if linked_id:
        ref = db.collection("questions").document(linked_id)
        doc = ref.get()
        if not doc.exists:
            linked_id = ""
        else:
            old = doc.to_dict() or {}
            if old.get("origin") != homework_file_bank.ORIGIN:
                return linked_id
            if text is None:
                text, file_name, file_url = old.get("file_text", ""), old.get("file_name", ""), old.get("file_url", "")
            ref.set({"content": homework_file_bank.build_content(file_name, text, answer_list, explanations),
                     "file_text": text, "file_name": file_name, "file_url": file_url, "updated_at": now}, merge=True)
            return linked_id
    text = text or ""
    if not homework_file_bank.worth_saving(file_name, text, explanations):
        return ""
    fields = homework_bank.link_fields({}, title, HOMEWORK_KINDS.get(kind_norm, "과제"), target_classes,
                                       guess_class_subject(title), homework_bank.tags_from_qmeta(qmeta),
                                       datetime.now())
    _, ref = db.collection("questions").add({
        **fields, "content": homework_file_bank.build_content(file_name, text, answer_list, explanations),
        "origin": homework_file_bank.ORIGIN, "file_text": text, "file_name": file_name, "file_url": file_url,
        "created_at": now})
    return ref.id


def homework_qmeta_with(old, raw: str) -> dict:
    """과제를 배포 · 고칠 때 보낸 요약 해설 · 유형을 있던 것에 얹는다(안 보내면 그대로)."""
    old_map = study_extras.parse_meta_map(old or {})
    try:
        incoming = json.loads(raw) if (raw or "").strip() else None
    except ValueError:
        incoming = None
    if not isinstance(incoming, dict) or not incoming:
        return old_map
    return study_extras.merge_meta(old_map, incoming, False)


def _clean_minutes(v) -> int:
    """분(1~600). 숫자가 아니면 0."""
    import clinic_report
    return clinic_report.clean_minutes(v)


@app.post("/api/admin/homework")
async def create_homework(
    title: str = Form(...),
    desc: str = Form(""),
    answer_text: str = Form(""),
    kind: str = Form("class"),
    answers: str = Form(""),
    explanations: str = Form(""),
    old_title: str = Form(""),
    # 💡 여러 반을 고를 수 있다. 쉼표로 이어 보낸다. 비우면 전체 대상.
    target_classes: str = Form(""),
    # 💡 학생을 골라 그 학생에게만 내는 과제. 쉼표로 이어 보낸다. 반과 같이 고르면 그 반 학생에게도 보인다.
    target_students: str = Form(""),
    # 💡 제출 기한 ('2026-10-05T18:00'). 비우면 기한 없음. 지나도 낼 수는 있고 '기한 후 제출'로 남는다.
    deadline: str = Form(""),
    # 💡 묶음 이름 ('10월 4일 과제'). 같은 날 낸 과제 여러 개를 학생 화면에서 게시물 하나로 모은다.
    #    비우면 지금처럼 과제 하나가 게시물 하나.
    group: str = Form(""),
    # 💡 2026-11-13: 해설지 PDF를 넣으면 AI가 읽은 요약 해설 · 유형도 같이 온다 {"1": {"summary": "...", "tag": "..."}}
    qmeta: str = Form(""),
    # 💡 2026-11-18: 원장님이 만든 유사 문제 세트(쌍둥이 클리닉 twin_sets id). 채점 뒤 틀린 문항의 유사 문제가 나온다.
    #    비우면 있던 것을 그대로 두고, '-'이면 뗀다.
    twin_set: str = Form(""),
    # 💡 2026-11-22: 정답 꺼내기(extract_from_bank)가 돌려준 보관함 id. 안 보내도 정답 · 해설로 찾아 잇는다.
    bank_id: str = Form(""),
    # 💡 2026-11-28: '0'이면 과제 파일 · 해설을 문제 보관함에 넣지 않는다(문제 공장처럼 문제가 따로 있는 곳에서 낼 때)
    bank_save: str = Form("1"),
    # 💡 2026-12-22 원장님: 클리닉 교재처럼 1차(제한 시간) · 2차(시간 제한 없이) 답을 함께 내는 과제.
    #    '1' 켬 · '0' 끔 · 비우면 있던 값 그대로.
    two_pass: str = Form(""),
    workbook: str = Form(""),   # 워크북 답지 배포 칸으로 낸 과제('수업 시간에 다뤄주세요' 단추가 붙는다)
    # 💡 2026-12-24 원장님: 영역마다 번호가 1번부터인 문제지(독서 1~10 · 문학 1~10 …)를 과제 하나로 낼 때의 이름표 묶음.
    #    [{"name": "문학", "first": 11, "count": 10, "start": 1}] — 비우면 있던 것 그대로, '-'이면 뗀다.
    sections: str = Form(""),
    # 💡 2026-12-26 원장님: 1차 제한 시간(분) — 학부모 안내문에서 푸는 속도를 견주는 기준. 비우면 있던 값 그대로, '0'이면 지운다
    #    (안 정하면 3문항 10분으로 셈한다).
    time_limit: str = Form(""),
    answer_file: Optional[UploadFile] = File(None),
    _: bool = Depends(verify_admin),
):
    if db is None:
        return {"success": False}

    # 💡 2026-11-27 원장님 요청: 반이나 학생을 하나도 고르지 않으면 과제(수업 · 클리닉)를 만들지 않는다
    #    (비우면 전체 학생에게 나가 버려서 엉뚱한 학생 화면에 과제가 떴다)
    if not normalize_target_classes(target_classes) and not normalize_target_students(target_students):
        return {"success": False, "detail": "과제를 받을 반이나 학생을 하나 이상 골라 주세요."}

    answer_list = parse_answer_list(answers)
    group = normalize_homework_group(group)
    kind_norm = normalize_homework_kind(kind)
    deadline_str = str(deadline or "").strip().replace(" ", "T")[:16]
    old_title = (old_title or "").strip()

    # 💡 2026-12-01 원장님: 같은 숙제를 반마다 마감을 달리해 따로 냈더니 하나가 지워졌다(제목이 문서 이름이라 덮어씀).
    #    새로 올릴 때 같은 제목이 다른 반 · 학생 대상으로 이미 있으면 '제목 (반 이름)'으로 따로 저장한다.
    #    같은 반에 다시 올리거나 '고치기'(old_title)로 저장하면 지금처럼 그 과제를 고친다.
    title = str(title or "").strip()
    renamed_from = ""
    if not old_title:
        def _lookup(t):
            d = db.collection("homeworks").document(sanitize_doc_id(t)).get()
            return (d.to_dict() or {}) if d.exists else None
        picked = await asyncio.to_thread(
            homework_titles.pick_title, title, normalize_target_classes(target_classes),
            normalize_target_students(target_students), _lookup)
        if picked != title:
            renamed_from, title = title, picked
    safe_title = sanitize_doc_id(title)

    # 💡 같은 제목이면 그 문서에서, 제목을 바꿔 고친 경우엔 '예전 제목' 문서에서
    #    만든 날짜·해답 파일 같은 값을 이어받아야 한다 — 새 제목 문서는 존재한 적이
    #    없어 그냥 보면 늘 비어 있다. 이어받은 뒤에는 예전 제목 문서를 지운다.
    if old_title and sanitize_doc_id(old_title) != safe_title:
        old_doc = await asyncio.to_thread(lambda: db.collection("homeworks").document(sanitize_doc_id(old_title)).get())
        prev_data = old_doc.to_dict() if old_doc.exists else {}
        prev_existed = old_doc.exists
        await asyncio.to_thread(lambda: db.collection("homeworks").document(sanitize_doc_id(old_title)).delete())
    else:
        prev = await asyncio.to_thread(lambda: db.collection("homeworks").document(safe_title).get())
        prev_data = prev.to_dict() if prev.exists else {}
        prev_existed = prev.exists

    # 고치기(제목을 바꿨든 안 바꿨든)에는 알림을 울리지 않는다
    is_new = prev_existed is False and not old_title
    created_at = prev_data.get("created_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 새 해답 파일을 안 올리면(고치는 중 굳이 다시 첨부하지 않으면) 기존 파일을 그대로 둔다
    ans_url = prev_data.get("answer_file", "")
    file_bytes, file_name = b"", ""
    if answer_file and answer_file.filename:
        file_bytes, file_name = await answer_file.read(), answer_file.filename
        ans_url = await asyncio.to_thread(save_bytes, file_bytes, file_name, "homeworks", answer_file.content_type)

    await asyncio.to_thread(
        lambda: db.collection("homeworks").document(safe_title).set(
            {
                "title": title,
                "desc": desc,
                "kind": kind_norm,
                "target_classes": normalize_target_classes(target_classes),
                "target_students": normalize_target_students(target_students),
                "answer_text": answer_text,
                "answer_file": ans_url,
                # 정답을 넣어두면 학생이 OMR로 답만 마킹해도 그 자리에서 채점된다
                "answers": answer_list,
                # 문항별 해설 — 학생이 채점 결과에서 번호를 눌러 바로 볼 수 있다
                "explanations": parse_explanation_map(explanations),
                # 문항별 유형 · 요약 해설 · 영상(해설 칸에서 따로 넣는다) — 과제를 고쳐도 남긴다
                "qmeta": homework_qmeta_with(prev_data.get("qmeta"), qmeta),
                "question_count": len(answer_list),
                "deadline": deadline_str,
                "group": group,
                # 고치기로 저장해도 숨겨 둔 과제는 계속 숨긴다
                "hidden": bool(prev_data.get("hidden", False)),
                # 문제 공장에서 낸 과제의 문제지(homework_papers) — 고쳐도 이어진다
                "has_paper": bool(prev_data.get("has_paper", False)),
                "twin_set": "" if twin_set.strip() == "-" else (twin_set.strip()[:200] or prev_data.get("twin_set", "")),
                "bank_id": prev_data.get("bank_id", ""),
                "two_pass": (two_pass == "1") if two_pass in ("0", "1") else bool(prev_data.get("two_pass")),
                "workbook": True if workbook == "1" else bool(prev_data.get("workbook")),
                # 문항 이름표 묶음 — 문항 수가 바뀌어 범위를 벗어난 묶음은 버린다
                "sections": study_extras.clean_sections(
                    [] if sections.strip() == "-" else (sections if sections.strip() else prev_data.get("sections")),
                    len(answer_list)),
                "time_limit": _clean_minutes(time_limit) if time_limit.strip() else int(prev_data.get("time_limit") or 0),
                "created_at": created_at,
            }
        )
    )
    # 💡 2026-11-22: 이 과제의 문제 글을 문제 보관함에 잇는다(실패해도 과제 올리기는 그대로).
    try:
        expl_map = parse_explanation_map(explanations)
        linked = await asyncio.to_thread(
            link_homework_to_bank, bank_id, title, kind_norm, normalize_target_classes(target_classes),
            answer_list, expl_map, homework_qmeta_with(prev_data.get("qmeta"), qmeta),
            old_title, prev_data.get("bank_id", ""))
        # 💡 2026-11-28: 과제 파일 글 · 정답 · 해설도 보관함에 (붙여 넣은 자료와 이어졌으면 그대로 둔다)
        if str(bank_save).strip() != "0":
            try:
                linked = await asyncio.to_thread(
                    save_homework_file_to_bank, linked, title, kind_norm, normalize_target_classes(target_classes),
                    file_name, file_bytes, ans_url if file_bytes else "", answer_list, expl_map,
                    homework_qmeta_with(prev_data.get("qmeta"), qmeta)) or linked
            except Exception as e:
                print("과제 파일 → 문제 보관함 저장 실패:", e)
        if linked and linked != prev_data.get("bank_id"):
            await asyncio.to_thread(
                lambda: db.collection("homeworks").document(safe_title).set({"bank_id": linked}, merge=True))
    except Exception as e:
        print("과제 ↔ 문제 보관함 잇기 실패:", e)
    if prev_data.get("has_paper") and old_title and sanitize_doc_id(old_title) != safe_title:
        def _move_paper():
            src = db.collection("homework_papers").document(sanitize_doc_id(old_title))
            d = src.get()
            if d.exists:
                db.collection("homework_papers").document(safe_title).set(d.to_dict() or {})
                src.delete()
        await asyncio.to_thread(_move_paper)
    # 💡 2026-11-28 원장님: 과제를 올렸다고 앱 알림 · 카톡을 자동으로 보내지 않는다.
    #    과제를 다 올린 뒤 홈페이지(logyedu.com) [재촉 · 클리닉 카톡 → 📚 숙제 카톡]에서
    #    과제와 학생을 골라 직접 보낸다(학생마다 안 낸 과제만 모아 한 통).
    return {"success": True, "question_count": len(answer_list),
            "explanation_count": len(parse_explanation_map(explanations)), "is_new": is_new,
            "title": title, "renamed_from": renamed_from}


def normalize_homework_group(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:60]


def homework_group_siblings(group: str, safe_title: str) -> list:
    """같은 묶음에 든 다른 과제들 (숨긴 것은 뺀다)."""
    if not group:
        return []
    return [d.to_dict() or {} for d in db.collection("homeworks").where("group", "==", group).stream()
            if d.id != safe_title and not (d.to_dict() or {}).get("hidden")]


def homework_created_within(hw: dict, minutes: int) -> bool:
    try:
        made = datetime.strptime(str(hw.get("created_at") or "")[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return datetime.now() - made < timedelta(minutes=minutes)


class HomeworkFileDeleteReq(BaseModel):
    title: str


@app.post("/api/admin/homework/file/delete", dependencies=[Depends(verify_admin)])
def delete_homework_file(req: HomeworkFileDeleteReq):
    """과제에 붙여둔 해답 파일만 떼어낸다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    ref = db.collection("homeworks").document(sanitize_doc_id(req.title))
    doc = ref.get()
    if not doc.exists:
        return {"success": False, "detail": "그런 과제가 없습니다."}
    if not (doc.to_dict() or {}).get("answer_file"):
        return {"success": False, "detail": "붙어 있는 파일이 없습니다."}
    ref.set({"answer_file": ""}, merge=True)
    return {"success": True}


class HomeworkOmrReq(BaseModel):
    school: str = ""
    grade: str = ""
    student_name: str
    title: str
    answers: list = []
    # 💡 2026-12-22: '1차 · 2차 답 함께 입력' 과제를 처음 낼 때의 2차 답(시간 제한 없이 다시 푼 답)
    answers2: list = []
    # 💡 2026-12-26 원장님: 1차를 푸는 데 걸린 시간(분) — 학부모 안내문의 '푸는 속도'에 쓴다
    first_minutes: float = 0


def _grade_feedback(name: str, title: str, key: list, wrongs: list, prev: Optional[dict]) -> dict:
    """채점 직후 피드백(grade_feedback.py). 다시 낸 경우에도 비교는 '처음 낸 점수'로 한다."""
    import grade_feedback as gf
    try:
        rows = (db.collection("reports").where("task_name", "==", title)
                .where("type", "==", "과제 제출").stream())
        peers = gf.peer_rows((r.to_dict() or {} for r in rows), name, is_preview)
        scored = [i + 1 for i, a in enumerate(key) if not is_skip_slot(a)]
        first = list(prev["first_wrongs"]) if prev and "first_wrongs" in prev else (
            list(prev.get("wrongs") or []) if prev else list(wrongs))
        out = gf.build(scored, first, peers)
        out["first"] = bool(prev)            # 다시 낸 것이면 '처음 낸 점수' 기준이라고 화면에 알린다
        return out
    except Exception as e:
        print("[채점 피드백] 실패:", repr(e))
        return {}


_hint_log: dict = {}
HINT_PER_HOUR = 15


class HomeworkHintReq(BaseModel):
    student_name: str
    title: str
    n: int
    photo: str = ""


@app.post("/api/homework/hint")
async def homework_hint(req: HomeworkHintReq):
    """틀린 문제 🤖 힌트 — 해설이 없는 문항에서 정답은 말하지 않고 어디를 다시 볼지만 짚어 준다."""
    import grade_feedback as gf
    import qna_problem
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    if not name or not req.title.strip():
        return {"success": False, "detail": "학생 · 과제 정보가 없습니다."}
    hw = await asyncio.to_thread(homework_doc, req.title)
    if not hw:
        return {"success": False, "detail": "그런 과제가 없습니다."}
    import expl_early
    rep = None
    if not is_preview(name):
        _pid, rep = await asyncio.to_thread(find_report, name, req.title, "과제 제출")
    if expl_early.locked_for(hw, rep, homework_expl_locked(hw)):
        return {"success": False, "detail": "힌트는 마감 뒤에 열려요. 그 전에는 수업 시간에 물어봐요."}
    if not is_preview(name) and not rep:
        return {"success": False, "detail": "먼저 과제를 내야 힌트를 볼 수 있어요."}
    now = time.time()
    log = [t for t in _hint_log.get(name, []) if now - t < 3600]
    if len(log) >= HINT_PER_HOUR:
        return {"success": False, "detail": "힌트를 많이 봤어요. 조금 있다가 다시 하거나 선생님께 물어봐요."}
    paper = None
    if hw.get("has_paper"):
        d = await asyncio.to_thread(lambda: db.collection("homework_papers").document(sanitize_doc_id(req.title)).get())
        paper = (d.to_dict() or {}) if d.exists else None
    info = qna_problem.lookup(hw, [req.n], paper, None, None, with_answers=False)
    it = (info.get("items") or [{}])[0]
    text = "\n".join(x for x in (it.get("intro"), it.get("passage"), it.get("problem")) if str(x or "").strip())
    photo = None
    if req.photo:
        m = re.match(r"^data:image/(jpeg|png|webp);base64,(.+)$", req.photo or "", re.S)
        if not m or len(req.photo) > 2_000_000:
            return {"success": False, "detail": "사진을 읽지 못했어요. 다시 찍어 줘."}
        try:
            photo = (base64.b64decode(m.group(2), validate=True), "image/" + m.group(1))
        except Exception:
            return {"success": False, "detail": "사진을 읽지 못했어요. 다시 찍어 줘."}
    if not text.strip() and not photo:
        return {"success": True, "need_photo": True,
                "detail": f"{req.n}번 문제 글이 앱에 없어요. 문제를 사진으로 찍어 보내 주면 힌트를 줄게요."}
    log.append(now)
    _hint_log[name] = log
    prompt = gf.hint_prompt(f"{req.n}번\n{text}" if text.strip() else f"{req.n}번(사진 참고)", get_ai_guidelines("korean"))
    try:
        reply = await asyncio.to_thread(_lesson_ask_ai, prompt, photo)
    except Exception as e:
        print("[틀린 문제 힌트] AI 실패:", repr(e))
        reply = ""
    if not str(reply or "").strip():
        return {"success": False, "detail": "지금은 힌트를 만들지 못했어요. 수업 시간에 선생님께 물어봐요."}
    return {"success": True, "hint": str(reply).strip()[:1500]}


@app.post("/api/homework/omr_submit")
async def submit_homework_omr(req: HomeworkOmrReq):
    """수업·클리닉 과제를 OMR로 제출하면 그 자리에서 채점한다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    if not name:
        return {"success": False, "detail": "학생 정보가 없습니다."}

    doc = await asyncio.to_thread(lambda: db.collection("homeworks").document(sanitize_doc_id(req.title)).get())
    if not doc.exists:
        return {"success": False, "detail": "그런 과제가 없습니다."}
    data = doc.to_dict() or {}
    key = parse_answer_list(data.get("answers") or [])
    if not key:
        return {"success": False, "detail": "이 과제에는 정답이 등록되어 있지 않아 자동 채점을 할 수 없습니다. 선생님께 알려주세요."}

    # 💡 과제는 한 번 내고 끝이 아니라 답을 고쳐 다시 낼 수 있다. 채점 결과에
    #    정답은 보여주지 않으므로(해설만 보인다) 다시 내도 답을 베껴 고치는 꼴이
    #    되지 않는다. 다시 내면 가장 나중 기록을 새 채점으로 바꾸고, 처음 점수는
    #    first_* 로 남겨 원장님이 처음 실력과 고친 결과를 함께 볼 수 있게 한다.
    prev_id, prev = await asyncio.to_thread(find_report, name, req.title, "과제 제출")
    # 💡 2026-12-29: 해설을 미리 연 학생은 마감 전까지 답을 고쳐 낼 수 없다 — 해설에 정답이 적혀 있다(expl_early.py)
    import expl_early
    if prev_id and not is_preview(name) and expl_early.edit_blocked(data, prev, homework_expl_locked(data)):
        return {"success": False, "detail": expl_early.NO_EDIT}

    # 💡 학생 답안은 자리(문항 번호)가 생명이라 parse_answer_slots 로 읽는다.
    #    예전에는 parse_answer_list 를 써서, 한 문항만 비워도 그 뒤가 전부 밀려
    #    엉뚱하게 채점됐다.
    mine = parse_answer_slots(req.answers or [])
    # 💡 2026-12-22 원장님: '1차 · 2차 답 함께 입력' 과제는 처음 낼 때 두 답을 함께 받는다(hw_two.py).
    #    1차는 '처음 점수'(first_*)로, 2차는 지금 점수로 남긴다 — 그 뒤 답을 고쳐 내는 것은 예전과 같다.
    import hw_two
    two = bool(data.get("two_pass")) and not prev_id
    if two and not hw_two.has_any(req.answers2):
        # 예전 화면(2차 칸이 없는)이 남아 있으면 한 번 푼 것으로 채점돼 버리니 막는다
        return {"success": False, "detail": hw_two.STALE_APP}
    mine1 = mine
    if two:
        mine = parse_answer_slots(req.answers2 or [])
    # 💡 2026-11-10: 다시 낼 때 한 문항은 2번까지만 고칠 수 있다(edit_limits). 그 뒤로 바꾼 답은
    #    받지 않고 앞의 답 그대로 채점한다 — 수업이나 질문 게시판에서 해결하게 한다.
    import edit_limits as el
    q_counts = el.load_counts(prev) if prev_id else {}
    blocked = []
    if prev_id and not is_preview(name) and "mine" in prev:
        mine, q_counts, _changed, blocked = el.apply_resubmit(list(prev.get("mine") or []), list(mine), q_counts)
    def _grade(sheet):
        wrongs, unsure, correct, scored = [], [], 0, 0
        for i, ans in enumerate(key):
            if is_skip_slot(ans):            # 답을 안 내도 되는 문항은 통째로 건너뛴다
                continue
            scored += 1
            got = sheet[i] if i < len(sheet) else ""
            if got == UNSURE_MARK:
                unsure.append(i + 1)
                wrongs.append(i + 1)
            elif got and answer_matches(got, ans):
                correct += 1
            else:
                wrongs.append(i + 1)
        return {"correct": correct, "total": scored, "percent": round(correct / scored * 100) if scored else 0,
                "wrongs": wrongs, "unsure": unsure, "mine": sheet}

    g = _grade(mine)
    wrongs, unsure, correct, total, score = g["wrongs"], g["unsure"], g["correct"], g["total"], g["percent"]
    g1 = _grade(mine1) if two else None
    kind_label = HOMEWORK_KINDS.get(normalize_homework_kind(data.get("kind")), "수업 과제")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    result = {
        "score": f"{correct}/{total}",
        "percent": score, "wrongs": wrongs,
        # 찍어서 맞힌 것과 진짜 아는 것을 구분하려면 '모름'을 따로 남겨야 한다
        "unsure": unsure,
        # 나중에 결과를 다시 볼 수 있으려면 실제로 고른 답도 남아 있어야 한다
        "mine": mine,
    }
    if two:
        result = hw_two.record(g1, g)
        if _clean_minutes(req.first_minutes):
            result["first_minutes"] = _clean_minutes(req.first_minutes)
    edited = bool(prev_id) and not is_preview(name)
    late_info = homework_late_fields(data, prev if edited else None)
    if edited:
        upd = dict(result)
        upd.update(late_info)
        upd["updated_at"] = now
        upd["edit_count"] = int(prev.get("edit_count") or 0) + 1
        upd["q_edits"] = el.dump_counts(q_counts)
        if "first_score" not in prev:
            upd["first_score"] = prev.get("score", "")
            upd["first_percent"] = prev.get("percent", "")
            upd["first_wrongs"] = prev.get("wrongs") or []
        # 틀린 문항이 바뀌었으니 '틀린 문항 다시 풀기' 기록은 새로 시작한다.
        # 다 고쳐서 받은 포인트는 다시 받지 못하게 표시만 남긴다.
        old_retry = prev.get("retry") or {}
        upd["retry"] = firestore.DELETE_FIELD
        if old_retry.get("rewarded") or prev.get("retry_rewarded"):
            upd["retry_rewarded"] = True
        await asyncio.to_thread(lambda: db.collection("reports").document(prev_id).update(upd))
        first = prev.get("first_score") or prev.get("score", "")
        send_telegram_message(f"✏️ [{kind_label} 수정 제출]\n{name} 학생이 '{req.title}' 답을 고쳐 다시 냈습니다. ({correct}/{total}, 처음 {first})")
    else:
        await asyncio.to_thread(
            lambda: save_report({
                "submitted_at": now,
                "student_name": name, "school": req.school, "grade": req.grade,
                "task_name": req.title, "type": "과제 제출",
                "homework_kind": data.get("kind", "class"),
                **result,
                **late_info,
            })
        )
        late_tag = " ⏰기한 후 제출" if late_info.get("late") else ""
        send_telegram_message(f"📘 [{kind_label}]{late_tag}\n{name} 학생이 '{req.title}'을(를) 제출했습니다. "
                              f"({hw_two.line(result) if two else f'{correct}/{total}'})")
    # 💡 채점 직후가 가장 잘 기억나는 때다. 번호를 눌러 바로 해설을 볼 수 있게 함께 보낸다.
    #    정답(answers)은 보내지 않는다 — 과제는 정답 없이 해설만 보여주고,
    #    틀린 문항은 학생이 답을 고쳐 다시 내게 한다.
    #    기한이 있는 과제는 해설에 적힌 답을 보고 고쳐 내지 못하게, 마감 전에는 점수와
    #    틀린 번호만 주고 해설은 마감 뒤에 연다.
    # 💡 2026-12-19: 채점 직후 피드백 — "이 점수면 상위 약 ○%" · "이 문제를 맞혔다면". 같은 과제를 낸
    #    다른 학생들의 '처음 낸 기록'으로 센다. 실패해도 채점 결과는 그대로 돌려준다.
    #    두 답을 함께 낸 과제는 1차(제한 시간 안에 푼 답)로 견준다 — 다른 학생도 1차가 '처음 낸 기록'이다.
    feedback = await asyncio.to_thread(_grade_feedback, name, req.title, key, g1["wrongs"] if two else wrongs,
                                       prev if edited else None)
    if two and feedback:
        feedback["first"] = True
    return {"success": True, "correct": correct, "total": total, "score": score,
            "feedback": feedback,
            # 1차 → 2차 점수와 세 갈래(시간이 모자랐던 · 시간을 줘도 틀린 · 고쳐서 틀린). 아니면 {}
            "two_pass": hw_two.view(result if two else (prev if edited else {})),
            "wrongs": wrongs, "unsure": unsure, "mine": mine, "edited": edited,
            "understood": understood_map(prev) if edited else {},
            # 문항마다 고친 횟수 · 더 못 고치는 문항 · 이번에 바꾸려다 막힌 문항
            "q_edits": el.dump_counts(q_counts), "max_edits": el.MAX_EDITS,
            "locked": el.locked_list(q_counts), "blocked": blocked,
            "locked_message": el.LOCKED_MESSAGE if blocked else "",
            "late": bool(late_info.get("late") or late_info.get("late_edit")),
            "omr_kinds": [slot_kind(a) for a in key], "kind": data.get("kind", "class"),
            "twin_set": data.get("twin_set", ""),
            # 문항 이름표 묶음(영역마다 번호가 1번부터인 문제지) — 화면이 11번을 '문학 1'로 보여 준다
            "sections": study_extras.clean_sections(data.get("sections"), len(key)),
            # 💡 2026-11-24: 쌍둥이(유사) 문제는 '처음 냈을 때 틀린 문항' 기준 — 답을 고쳐 다시 내도 사라지지 않게
            "twin_wrongs": (prev["first_wrongs"] if "first_wrongs" in prev else (prev.get("wrongs") or [])) if edited
                           else (g1["wrongs"] if two else wrongs),
            "explanations": {} if homework_expl_locked(data) else parse_explanation_map(data.get("explanations")),
            # 문항별 유형 · 요약 해설 · 해설 영상(마감 전이면 유형만)
            "meta": {k: ({"tag": v["tag"]} if homework_expl_locked(data) else v)
                     for k, v in study_extras.parse_meta_map(data.get("qmeta")).items()
                     if not homework_expl_locked(data) or v.get("tag")},
            "expl_locked": homework_expl_locked(data), "expl_open_at": data.get("deadline", "") if homework_expl_locked(data) else "",
            # 워크북을 마감 전에 냈으면 '해설 지금 보기'를 누를 수 있다(누르면 답을 더 못 고친다)
            "expl_can_open": not is_preview(name) and expl_early.can_open(data, prev if prev_id else {}, homework_expl_locked(data))}


# ─────────────────────────────────────────────────────────
# 종이 OMR 답안지
#   화면 OMR 대신 종이에 칠하게 하고 싶을 때. 원장님이 학생 이름이 인쇄된 답안지를
#   뽑아 나눠 주고, 칠한 답안지를 폰으로 찍거나 복합기로 스캔해 올리면 읽어서
#   학생이 화면에서 낸 것과 똑같이 채점 · 기록한다(omr_sheet.py 참고).
#   읽은 답은 바로 저장하지 않고 원장님이 확인 화면에서 보고 고친 뒤 저장한다.
# ─────────────────────────────────────────────────────────
OMR_KINDS = {"exam": "모의고사", "homework": "과제"}


def omr_task(kind: str, title: str):
    """(제목, 정답표 목록) — 없거나 정답표가 비었으면 (제목, [])."""
    if kind == "exam":
        d = db.collection("exams").document(sanitize_doc_id(title)).get()
        if not d.exists:
            return title, []
        data = d.to_dict() or {}
        try:
            qs = json.loads(data.get("exam_data") or "{}").get("questions") or []
        except (ValueError, TypeError, AttributeError):
            qs = []
        return data.get("title") or title, [str(q.get("ans", "")).strip() for q in qs]
    if kind == "homework":
        d = db.collection("homeworks").document(sanitize_doc_id(title)).get()
        if not d.exists:
            return title, []
        return title, parse_answer_list((d.to_dict() or {}).get("answers") or [])
    return title, []


def omr_task_meta(kind: str, title: str) -> dict:
    coll = "exams" if kind == "exam" else "homeworks"
    d = db.collection(coll).document(sanitize_doc_id(title)).get()
    return (d.to_dict() or {}) if d.exists else {}


def omr_preview(key: list, answers: list) -> dict:
    """확인 화면에 보여 줄 미리 채점(저장은 하지 않는다)."""
    correct, total, wrongs = 0, 0, []
    for i, k in enumerate(key):
        if is_skip_slot(k):
            continue
        total += 1
        got = answers[i] if i < len(answers) else ""
        if got and answer_matches(got, k):
            correct += 1
        else:
            wrongs.append(i + 1)
    return {"correct": correct, "total": total, "wrongs": wrongs}


@app.get("/api/admin/omr/roster", dependencies=[Depends(verify_admin)])
def omr_roster(kind: str, title: str):
    """답안지를 뽑을 학생 — 이 시험 · 과제가 보이는 학생만, 이미 낸 학생 표시와 함께."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    if kind not in OMR_KINDS:
        return {"success": False, "detail": "모의고사나 과제만 됩니다."}
    title, key = omr_task(kind, title)
    if not key:
        return {"success": False, "detail": "정답표가 등록되어 있지 않아 OMR 채점을 할 수 없습니다."}
    meta = omr_task_meta(kind, title)
    subject = meta.get("subject", "korean") if kind == "exam" else ""
    targets = task_target_classes(meta)
    report_type = "모의고사" if kind == "exam" else "과제 제출"
    done = {(r.to_dict() or {}).get("student_name") for r in
            db.collection("reports").where("task_name", "==", title).where("type", "==", report_type).stream()}
    rows = []
    for d in db.collection("students").stream():
        data = d.to_dict() or {}
        info = targeting_info_from(data)
        visible = (homework_visible_to_student(meta, d.id, info=info) if kind != "exam"
                   else task_visible_to_student(subject, targets, d.id, info=info))
        if not visible:
            continue
        rows.append({"name": d.id, "school": data.get("school", ""), "grade": data.get("grade", ""),
                     "done": d.id in done})
    rows.sort(key=lambda r: (r["school"], str(r["grade"]), r["name"]))
    return {"success": True, "title": title, "students": rows,
            "kinds": [slot_kind(k) for k in key]}


class OmrSheetsReq(BaseModel):
    kind: str
    title: str
    students: list = []
    blank: int = 0


def _new_omr_code(kind: str, title: str, name: str) -> int:
    """답안지 번호를 하나 새로 받는다. 번호 → (시험, 학생)은 omr_sheets 에 적어 둔다."""
    for _ in range(8):
        code = secrets.randbelow((1 << 20) - 1) + 1
        ref = db.collection("omr_sheets").document(str(code))
        if not ref.get().exists:
            ref.set({"kind": kind, "title": title, "student_name": name,
                     "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
            return code
    raise HTTPException(status_code=500, detail="답안지 번호를 만들지 못했습니다. 다시 눌러 주세요.")


@app.post("/api/admin/omr/sheets", dependencies=[Depends(verify_admin)])
async def omr_sheets(req: OmrSheetsReq):
    """학생마다 이름이 인쇄된 답안지(PDF). blank 장수만큼 이름 없는 답안지도 붙인다."""
    if db is None:
        raise HTTPException(status_code=503, detail="DB 연결 오류")
    if req.kind not in OMR_KINDS:
        raise HTTPException(status_code=400, detail="모의고사나 과제만 됩니다.")
    title, key = await asyncio.to_thread(omr_task, req.kind, req.title)
    if not key:
        raise HTTPException(status_code=400, detail="정답표가 등록되어 있지 않습니다.")
    if len(key) > omr_sheet.MAX_Q:
        raise HTTPException(status_code=400, detail=f"답안지 한 장에는 {omr_sheet.MAX_Q}문항까지만 들어갑니다.")
    names = [str(n).strip() for n in (req.students or []) if str(n).strip()][:200]
    blank = max(0, min(int(req.blank or 0), 100))
    if not names and not blank:
        raise HTTPException(status_code=400, detail="학생을 고르거나 빈 답안지 장수를 적어 주세요.")

    def build():
        sheets = []
        for name in names:
            d = db.collection("students").document(sanitize_doc_id(name)).get()
            data = (d.to_dict() or {}) if d.exists else {}
            info = " ".join(str(x) for x in (data.get("school", ""), data.get("grade", "")) if x)
            sheets.append({"code": _new_omr_code(req.kind, title, name), "name": name, "info": info})
        sheets += [{"code": 0} for _ in range(blank)]
        return omr_sheet.render_sheets_pdf(sheets, [slot_kind(k) for k in key], title)

    pdf = await asyncio.to_thread(build)
    fname = urllib.parse.quote(f"OMR_{title}.pdf")
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"})


OMR_MAX_PAGES = 80


@app.post("/api/admin/omr/read", dependencies=[Depends(verify_admin)])
async def omr_read(kind: str = Form(...), title: str = Form(...), files: List[UploadFile] = File(...)):
    """찍은 사진 · 스캔한 PDF 를 읽어 학생별 답을 돌려준다. 저장은 하지 않는다(/api/admin/omr/save)."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    if kind not in OMR_KINDS:
        return {"success": False, "detail": "모의고사나 과제만 됩니다."}
    title, key = await asyncio.to_thread(omr_task, kind, title)
    if not key:
        return {"success": False, "detail": "정답표가 등록되어 있지 않아 OMR 채점을 할 수 없습니다."}
    kinds = [slot_kind(k) for k in key]
    blobs = []
    for f in files[:OMR_MAX_PAGES]:
        data = await f.read()
        if len(data) > 30 * 1024 * 1024:
            blobs.append((f.filename or "", None, "파일이 너무 큽니다(30MB까지)."))
        else:
            blobs.append((f.filename or "", data, ""))

    def run():
        out, seen, pages = [], {}, 0
        for fname, data, err in blobs:
            if err:
                out.append({"file": fname, "page": 1, "ok": False, "detail": err})
                continue
            try:
                images = omr_sheet.load_images(data, fname)
            except omr_sheet.OmrError as e:
                out.append({"file": fname, "page": 1, "ok": False, "detail": str(e)})
                continue
            except Exception:
                out.append({"file": fname, "page": 1, "ok": False, "detail": "파일을 열지 못했습니다."})
                continue
            for p, img in enumerate(images, start=1):
                pages += 1
                if pages > OMR_MAX_PAGES:
                    out.append({"file": fname, "page": p, "ok": False,
                                "detail": f"한 번에 {OMR_MAX_PAGES}장까지만 읽습니다. 나머지는 따로 올려 주세요."})
                    break
                row = {"file": fname, "page": p}
                try:
                    r = omr_sheet.read_sheet(img, kinds)
                except omr_sheet.OmrError as e:
                    row.update(ok=False, detail=str(e))
                    out.append(row)
                    continue
                except Exception:
                    row.update(ok=False, detail="이 사진을 읽다가 문제가 생겼습니다. 다시 찍어 올려 주세요.")
                    out.append(row)
                    continue
                answers = r["answers"]
                row.update(ok=True, answers=answers, flags=r["flags"], student_name="", note="")
                if r["code"] is None:
                    row["note"] = "답안지 번호를 읽지 못했습니다. 학생을 골라 주세요."
                elif r["code"] == 0:
                    row["note"] = "이름 없는 답안지입니다. 학생을 골라 주세요."
                else:
                    d = db.collection("omr_sheets").document(str(r["code"])).get()
                    info = (d.to_dict() or {}) if d.exists else {}
                    if not info:
                        row["note"] = "등록되지 않은 답안지 번호입니다. 학생을 골라 주세요."
                    elif info.get("kind") != kind or info.get("title") != title:
                        row["note"] = f"다른 시험의 답안지입니다({info.get('title', '')}). 맞는 시험에서 올려 주세요."
                        row["ok"] = False
                    else:
                        row["student_name"] = info.get("student_name", "")
                name = row["student_name"]
                if name:
                    if name in seen:
                        row["note"] = f"{name} 학생 답안지가 두 장입니다({seen[name]}). 하나만 저장하세요."
                    seen[name] = f"{fname} {p}쪽" if len(images) > 1 else fname
                row["preview"] = omr_preview(key, answers)
                out.append(row)
        return out

    rows = await asyncio.to_thread(run)
    return {"success": True, "title": title, "kinds": kinds, "rows": rows,
            "count": sum(1 for r in rows if r.get("ok"))}


@app.post("/api/homework/omr_read")
async def student_omr_read(student_name: str = Form(...), title: str = Form(...), file: UploadFile = File(...)):
    """학생이 자기 종이 OMR 을 찍어 올리면 읽은 답만 돌려준다.
    💡 2026-12-17 원장님: 학생 화면에도 사진으로 찍는 단추를. 읽은 답은 학생 화면 OMR 에 칠해 주기만 하고,
       학생이 눈으로 확인한 뒤 평소처럼 제출(/api/homework/omr_submit)해야 들어간다. 그래서 여기서는 저장도,
       채점(맞은 수)도 하지 않는다 — 정답이 새지 않게. 사진도 남기지 않는다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = (student_name or "").strip()
    if not name:
        return {"success": False, "detail": "학생 정보가 없습니다. 다시 로그인해 주세요."}
    meta = await asyncio.to_thread(omr_task_meta, "homework", title)
    if not meta or meta.get("hidden") or not homework_visible_to_student(meta, name):
        return {"success": False, "detail": "이 과제를 찾을 수 없어요."}
    key = parse_answer_list(meta.get("answers") or [])
    if not key:
        return {"success": False, "detail": "이 과제에는 정답표가 없어 종이 OMR 을 읽을 수 없어요. 선생님께 알려 주세요."}
    if len(key) > omr_sheet.MAX_Q:
        return {"success": False, "detail": f"종이 OMR 은 {omr_sheet.MAX_Q}문항까지만 돼요. 화면에서 눌러 내 주세요."}
    data = await file.read(15 * 1024 * 1024 + 1)
    if len(data) > 15 * 1024 * 1024:
        return {"success": False, "detail": "사진이 너무 커요(15MB까지)."}
    kinds = [slot_kind(k) for k in key]

    def run():
        try:
            images = omr_sheet.load_images(data, file.filename or "")
        except omr_sheet.OmrError as e:
            return {"success": False, "detail": str(e)}
        except Exception:
            return {"success": False, "detail": "사진을 열지 못했어요. 다시 찍어 주세요."}
        if not images:
            return {"success": False, "detail": "사진을 열지 못했어요. 다시 찍어 주세요."}
        try:
            r = omr_sheet.read_sheet(images[0], kinds)
        except omr_sheet.OmrError as e:
            return {"success": False, "detail": str(e)}
        except Exception:
            return {"success": False, "detail": "사진을 읽다가 문제가 생겼어요. 다시 찍어 주세요."}
        code = r.get("code")
        if code:   # 선생님이 이름을 찍어 나눠 준 답안지면 내 것 · 이 과제 것인지 본다
            d = db.collection("omr_sheets").document(str(code)).get()
            info = (d.to_dict() or {}) if d.exists else {}
            if info and (info.get("kind") != "homework" or info.get("title") != title):
                return {"success": False, "detail": f"다른 시험·과제의 답안지예요({info.get('title', '')})."}
            if info and info.get("student_name") and info.get("student_name") != name:
                return {"success": False, "detail": "다른 학생 이름이 찍힌 답안지예요. 내 답안지를 찍어 주세요."}
        flags = {str(k): v for k, v in (r.get("flags") or {}).items()}
        return {"success": True, "answers": r["answers"], "flags": flags, "kinds": kinds}

    return await asyncio.to_thread(run)


class OmrSaveReq(BaseModel):
    kind: str
    title: str
    items: list = []


@app.post("/api/admin/omr/save", dependencies=[Depends(verify_admin)])
async def omr_save(req: OmrSaveReq):
    """확인을 마친 답을 학생이 직접 낸 것과 똑같이 채점 · 기록한다(점수 · 경험치 · 알림 모두 같다)."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    if req.kind not in OMR_KINDS:
        return {"success": False, "detail": "모의고사나 과제만 됩니다."}
    title, key = await asyncio.to_thread(omr_task, req.kind, req.title)
    if not key:
        return {"success": False, "detail": "정답표가 등록되어 있지 않습니다."}
    results = []
    for item in (req.items or [])[:200]:
        name = str((item or {}).get("student_name") or "").strip()
        answers = [str(a or "").strip() for a in ((item or {}).get("answers") or [])][:len(key)]
        answers += [""] * (len(key) - len(answers))
        if not name:
            results.append({"student_name": "", "ok": False, "detail": "학생을 고르지 않았습니다."})
            continue
        s_doc = await asyncio.to_thread(lambda: db.collection("students").document(sanitize_doc_id(name)).get())
        if not s_doc.exists:
            results.append({"student_name": name, "ok": False, "detail": "학생 명단에 없는 이름입니다."})
            continue
        sd = s_doc.to_dict() or {}
        school, grade = str(sd.get("school", "")), str(sd.get("grade", ""))
        try:
            if req.kind == "exam":
                r = await submit_exam(ExamSubmitRequest(school=school, grade=grade, student_name=name,
                                                         title=title, answers=answers))
                score = f"{r.get('score', 0)}/{r.get('total_score', 0)}점" if r.get("success") else ""
            else:
                r = await submit_homework_omr(HomeworkOmrReq(school=school, grade=grade, student_name=name,
                                                             title=title, answers=answers))
                score = f"{r.get('correct', 0)}/{r.get('total', 0)}" if r.get("success") else ""
        except Exception as e:
            print(f"[OMR 저장] {name}: {e}")
            r, score = {"success": False, "detail": "저장하다가 문제가 생겼습니다."}, ""
        results.append({"student_name": name, "ok": bool(r.get("success")),
                        "detail": r.get("detail", "") if not r.get("success") else
                                  ("고쳐 낸 답으로 바꿨습니다" if r.get("edited") else ""),
                        "score": score})
    return {"success": True, "saved": sum(1 for x in results if x["ok"]), "results": results}


@app.delete("/api/admin/homework/{title}")
def delete_homework(title: str, _: bool = Depends(verify_admin)):
    if db:
        db.collection("homeworks").document(title).delete()
    return {"success": True}


class HomeworkHideReq(BaseModel):
    titles: list = []
    hidden: bool = True


@app.post("/api/admin/homework/hide", dependencies=[Depends(verify_admin)])
def hide_homeworks(req: HomeworkHideReq):
    """지난 과제를 학생 화면에서 숨기거나 다시 보이게 한다. 지우는 게 아니라 제출 기록 · 채점은 그대로 남는다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    n = 0
    for t in [str(x) for x in (req.titles or [])][:500]:
        ref = db.collection("homeworks").document(sanitize_doc_id(t))
        if ref.get().exists:
            ref.set({"hidden": bool(req.hidden)}, merge=True)
            n += 1
    return {"success": True, "count": n}


class HomeworkDeleteReq(BaseModel):
    titles: list = []


@app.post("/api/admin/homework/delete", dependencies=[Depends(verify_admin)])
def delete_homeworks(req: HomeworkDeleteReq):
    """과제 여러 개를 한 번에 지운다(2026-11-27 원장님 요청: 지난 과제 · 클리닉 과제 정리).
    하나씩 지우기와 같이 과제만 지우고, 학생 제출 기록 · 성적은 남는다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    n = 0
    for t in dict.fromkeys(str(x or "").strip() for x in (req.titles or [])[:500]):
        if not t:
            continue
        ref = db.collection("homeworks").document(sanitize_doc_id(t))
        if ref.get().exists:
            ref.delete()
            n += 1
    return {"success": True, "count": n}


@app.post("/api/homework/submit")
async def submit_homework(
    school: str = Form(...),
    grade: str = Form(...),
    student_name: str = Form(...),
    title: str = Form(...),
    files: List[UploadFile] = File(...),
):
    if db is None:
        return {"success": False}

    existing = await asyncio.to_thread(
        lambda: list(
            db.collection("reports")
            .where("student_name", "==", student_name)
            .where("task_name", "==", title)
            .where("type", "==", "과제 제출")
            .limit(1)
            .stream()
        )
    )

    # 💡 2026-12-02 원장님: 답(사진)을 올리면 너무 오래 걸린다 — 파일을 한 장씩 차례로 저장소에 올리던 것을
    #    한꺼번에 올린다(순서는 그대로). 화면에서도 사진을 줄여 보낸다.
    picked = []
    for f in files:
        if f.filename:
            picked.append((await f.read(), f.filename, f.content_type))
    file_urls = list(await asyncio.gather(*[
        asyncio.to_thread(save_bytes, data, fname, "homeworks", ctype) for data, fname, ctype in picked]))

    if not file_urls:
        return {"success": False, "detail": "제출할 파일을 하나 이상 첨부해주세요."}

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    hw_doc = await asyncio.to_thread(lambda: db.collection("homeworks").document(sanitize_doc_id(title)).get())
    hw_data = (hw_doc.to_dict() or {}) if hw_doc.exists else {}
    late_info = {}
    if existing and not is_preview(student_name):
        old = existing[0].to_dict() or {}
        # OMR로 채점된 과제는 정답을 이미 봤으므로 여기서 덮어쓰지 않는다
        # (다시 내려면 지금처럼 원장님 재응시 허락을 받는다)
        if "percent" in old:
            return {"success": False, "detail": "OMR로 채점된 과제는 다시 낼 수 없습니다. 원장님께 재응시를 부탁하세요."}
        late_info = homework_late_fields(hw_data, old)
        # 💡 파일 과제는 한 번 내고 끝이 아니라 고쳐서 다시 낼 수 있다.
        #    기록을 하나 더 쌓으면 원장님 화면에 같은 과제가 여러 줄 뜨므로,
        #    처음 기록을 새 파일로 바꾸고 예전 파일은 이력으로만 남긴다.
        #    처음 낸 시각(submitted_at)은 그대로 두어 제출 순서가 뒤바뀌지 않게 한다.
        history = list(old.get("file_history") or [])
        if old.get("file_url"):
            history.append({"file_url": old.get("file_url"),
                            "submitted_at": old.get("updated_at") or old.get("submitted_at", "")})
        await asyncio.to_thread(
            lambda: existing[0].reference.update({
                "file_url": ",".join(file_urls),
                "updated_at": now,
                "edit_count": int(old.get("edit_count") or 0) + 1,
                "file_history": history[-10:],
                **late_info,
            })
        )
        send_telegram_message(f"✏️ [과제 수정 제출]\n{student_name} 학생이 '{title}' 과제를 고쳐서 다시 냈습니다. (파일 {len(file_urls)}개)")
    else:
        late_info = homework_late_fields(hw_data, None)
        if late_info.get("late"):
            send_telegram_message(f"⏰ [기한 후 제출]\n{student_name} 학생이 '{title}' 과제를 마감({deadline_label(late_info.get('deadline'))}) 뒤에 냈습니다.")
        await asyncio.to_thread(
            lambda: save_report(
                {
                    "submitted_at": now,
                    "student_name": student_name,
                    "school": school,
                    "grade": grade,
                    "task_name": title,
                    "type": "과제 제출",
                    "score": "제출완료",
                    "file_url": ",".join(file_urls),
                    **late_info,
                }
            )
        )

    lvl_up = None
    if not existing:
        s_ref = db.collection("students").document(student_name)
        s_doc = await asyncio.to_thread(s_ref.get)
        old_xp = s_doc.to_dict().get("xp", 0) if s_doc.exists else 0
        lvl_up = level_up_info(old_xp, XP_REWARD_HOMEWORK)
        await asyncio.to_thread(
            lambda: add_xp(student_name, XP_REWARD_HOMEWORK)
        )

    return {"success": True, "answer_file": "" if homework_expl_locked(hw_data) else hw_data.get("answer_file", ""),
            "level_up": lvl_up,
            "late": bool(late_info.get("late") or late_info.get("late_edit"))}

@app.get("/api/board")
def get_board(student_name: str = ""):
    if db is None: return {"success": False, "posts": []}
    rows = [{"id": d.id, **d.to_dict()} for d in db.collection("board").order_by("created_at", direction=firestore.Query.DESCENDING).stream()]
    if student_name:
        # 💡 대상 반을 고른 공지는 그 반 학생에게만 보인다. 대상을 안 고른
        #    공지(예전에 올린 것 포함)는 지금까지처럼 모두에게 보인다.
        rows = [r for r in rows if board_visible_to_student(r, student_name)]
        # 💡 누가 읽었는지(read_by)는 학생에게 보낼 필요가 없다 — 나만 읽었는지 알려준다.
        name = student_name.strip()
        for r in rows:
            r["is_read"] = name in (r.pop("read_by", None) or [])
    else:
        for r in rows:
            r["read_count"] = len(r.pop("read_by", None) or [])
    return {"success": True, "posts": rows}


class BoardReadReq(BaseModel):
    student_name: str
    post_ids: list = []


@app.post("/api/board/read")
def mark_board_read(req: BoardReadReq):
    """학생이 공지 목록을 열어 본 공지를 '읽음'으로 남긴다. 로그인할 때 '확인 안 한 공지'를
    알려주고, 원장님은 공지마다 몇 명이 읽었는지 볼 수 있다."""
    name = (req.student_name or "").strip()
    if db is None or not name or is_preview(name):
        return {"success": True}
    for pid in [str(p) for p in (req.post_ids or [])][:100]:
        try:
            db.collection("board").document(pid).update({"read_by": firestore.ArrayUnion([name])})
        except Exception:
            pass            # 그사이 지워진 공지는 건너뛴다
    return {"success": True}


# 로그인했을 때 알려줄 '아직 안 한 것'. 너무 오래된 것까지 쌓이면 알림이 소음이 되므로
# 기한이 없는 과제·모의고사는 최근 것만, 공지는 더 짧게 본다.
TODO_RECENT_DAYS = 30
TODO_NOTICE_DAYS = 14
TODO_OVERDUE_DAYS = 14      # 기한이 지난 과제도 이만큼은 '아직 안 냄'으로 알려준다


def _created_within(row: dict, days: int) -> bool:
    try:
        return datetime.strptime(str(row.get("created_at", ""))[:19], "%Y-%m-%d %H:%M:%S") >= datetime.now() - timedelta(days=days)
    except ValueError:
        return False


def _deadline_dt(deadline):
    t = str(deadline or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            d = datetime.strptime(t[:16] if "%M" in fmt else t[:10], fmt)
            return d.replace(hour=23, minute=59) if fmt == "%Y-%m-%d" else d
        except ValueError:
            continue
    return None


@app.get("/api/student/todo")
def student_todo(student_name: str):
    """학생이 들어왔을 때 알려줄 할 일 — 안 낸 과제, 안 본 공지, 안 푼 퀴즈, 안 본 모의고사."""
    name = (student_name or "").strip()
    empty = {"success": True, "homeworks": [], "notices": [], "quizzes": [], "exams": []}
    if db is None or not name:
        return empty

    done = defaultdict(set)
    for r in db.collection("reports").where("student_name", "==", name).limit(1500).stream():
        d = r.to_dict() or {}
        done[d.get("type", "")].add(d.get("task_name", ""))

    now = now_kst()
    info = student_targeting_info(name)

    homeworks = []
    for d in db.collection("homeworks").stream():
        h = d.to_dict() or {}
        title = h.get("title", "")
        if not title or title in done["과제 제출"] or h.get("hidden"):
            continue
        if not homework_visible_to_student(h, name, info):
            continue
        due = _deadline_dt(h.get("deadline"))
        if due is not None:
            if now - due > timedelta(days=TODO_OVERDUE_DAYS):
                continue
        elif not _created_within(h, TODO_RECENT_DAYS):
            continue
        homeworks.append({"title": title, "deadline": h.get("deadline", ""),
                          "overdue": bool(due and now > due), "kind": h.get("kind", "class")})
    # 마감이 급한 것부터, 기한 없는 것은 뒤로
    homeworks.sort(key=lambda x: (_deadline_dt(x["deadline"]) is None, _deadline_dt(x["deadline"]) or datetime.max))

    quizzes = []
    for d in db.collection("quizzes").stream():
        q = d.to_dict() or {}
        title = q.get("title", "")
        if (not title or title in done["타임어택 퀴즈"] or deadline_passed(q.get("deadline"))
                or quiz_not_open(q.get("open_at")) or q.get("practice_only")):
            continue
        if not q.get("deadline") and not _created_within(q, TODO_RECENT_DAYS):
            continue
        if not task_visible_to_student(q.get("subject", "korean"), task_target_classes(q), name, info):
            continue
        quizzes.append({"title": title, "deadline": q.get("deadline", ""), "time_limit": q.get("time_limit", "")})

    exams = []
    for d in db.collection("exams").stream():
        e = d.to_dict() or {}
        title = e.get("title", "")
        if not title or title in done["모의고사"] or not _created_within(e, TODO_RECENT_DAYS):
            continue
        if not task_visible_to_student(e.get("subject", "korean"), task_target_classes(e), name, info):
            continue
        exams.append({"title": title})

    notices = []
    for d in db.collection("board").stream():
        p = d.to_dict() or {}
        if name in (p.get("read_by") or []) or not _created_within(p, TODO_NOTICE_DAYS):
            continue
        if not board_visible_to_student(p, name, info):
            continue
        notices.append({"id": d.id, "title": p.get("title", ""), "created_at": p.get("created_at", "")})
    notices.sort(key=lambda x: x["created_at"], reverse=True)

    return {"success": True, "homeworks": homeworks, "notices": notices, "quizzes": quizzes, "exams": exams}


# ─────────────────────────────────────────────────────────
# 스터디룸 — 온라인 표시 · 학습 시간 재기
#   · 앱이 열려 있는 동안 학생 화면이 1분마다 '여기 있어요'(beat)를 보낸다.
#   · 학습 시간은 서버가 beat 사이 간격으로 센다. 휴대폰 시계를 바꿔도 늘지 않는다.
#   · 앱을 벗어나도 5분까지는 계속 센다. 그보다 오래 비우면 벗어난 순간에 멈춘 것으로 한다.
#   · '온라인'은 서버 메모리에만 둔다(저장소 쓰기를 줄이려고). 학습 시간은 학생마다
#     문서 하나(study_state)에 날짜별로 쌓는다 — 공부 중일 때만 1분에 한 번 쓴다.
#   · 30분마다 포인트, 하루 최대 8번(4시간).
# ─────────────────────────────────────────────────────────
STUDY_BEAT_SEC = 60
STUDY_GRACE_SEC = 300            # 앱을 벗어나도 봐주는 시간
STUDY_ONLINE_SEC = 150           # beat 가 이 안에 왔으면 '온라인'
STUDY_XP_BLOCK_SEC = 1800
STUDY_XP_PER_BLOCK = 20
STUDY_XP_MAX_BLOCKS = 8
STUDY_DAY_MAX_SEC = 16 * 3600
STUDY_COLL = "study_state"

_study_lock = threading.Lock()
_study_mem = {}                  # 학생 이름 → 상태 (Firestore study_state 와 같은 모양 + last_seen, info)
_study_all_cache = {"at": 0.0, "rows": {}}


def _study_today() -> str:
    return now_kst().strftime("%Y-%m-%d")


def _study_load(name: str) -> dict:
    """메모리에 없으면(서버가 다시 켜진 뒤 등) 저장소에서 읽어 온다. _study_lock 안에서 부른다."""
    st = _study_mem.get(name)
    if st is not None:
        return st
    st = {"active": False, "session_start": 0.0, "last_beat": 0.0, "days": {}, "xp_days": {},
          "last_seen": 0.0, "info": {}}
    if db is not None:
        d = db.collection(STUDY_COLL).document(sanitize_doc_id(name)).get()
        if d.exists:
            row = d.to_dict() or {}
            for k in ("active", "session_start", "last_beat", "days", "xp_days"):
                if k in row:
                    st[k] = row[k]
        s = db.collection("students").document(name).get()
        if s.exists:
            sd = s.to_dict() or {}
            st["info"] = {"school": sd.get("school", ""), "grade": sd.get("grade", ""),
                          "class_name": sd.get("class_name", "")}
    _study_mem[name] = st
    return st


def _study_credit(name: str, st: dict, now: float) -> dict:
    """마지막 beat 이후 시간을 오늘 학습 시간에 더한다. 너무 오래 비웠으면 멈춘다.
    저장소에 쓸 내용과 알려줄 것을 돌려준다. _study_lock 안에서 부른다."""
    out = {"stopped_away": False, "xp": 0}
    if not st.get("active"):
        return out
    gap = now - float(st.get("last_beat") or now)
    if gap > STUDY_GRACE_SEC + STUDY_BEAT_SEC:
        # 오래 비웠다 — 떠난 순간(마지막 beat)에 멈춘 것으로 친다
        st["active"] = False
        out["stopped_away"] = True
        return out
    today = _study_today()
    days = st.setdefault("days", {})
    before = int(days.get(today, 0))
    after = min(STUDY_DAY_MAX_SEC, before + max(0, int(round(gap))))
    days[today] = after
    st["last_beat"] = now
    xp_days = st.setdefault("xp_days", {})
    earned = min(STUDY_XP_MAX_BLOCKS, after // STUDY_XP_BLOCK_SEC)
    new_blocks = earned - int(xp_days.get(today, 0))
    if new_blocks > 0:
        xp_days[today] = earned
        out["xp"] = new_blocks * STUDY_XP_PER_BLOCK
    return out


def _study_save(name: str, st: dict):
    if db is None or is_preview(name):
        return
    db.collection(STUDY_COLL).document(sanitize_doc_id(name)).set({
        "student_name": name, "active": bool(st.get("active")),
        "session_start": st.get("session_start", 0.0), "last_beat": st.get("last_beat", 0.0),
        "days": st.get("days", {}), "xp_days": st.get("xp_days", {}),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }, merge=True)
    _study_all_cache["at"] = 0.0          # 순위표를 다음에 새로 읽게 한다


def _study_me(name: str, st: dict, now: float) -> dict:
    return {"active": bool(st.get("active")), "today_seconds": int((st.get("days") or {}).get(_study_today(), 0)),
            "session_start": st.get("session_start", 0.0), "last_beat": st.get("last_beat", 0.0),
            "server_now": now, "beat_sec": STUDY_BEAT_SEC, "grace_sec": STUDY_GRACE_SEC}


class StudyReq(BaseModel):
    student_name: str


def _study_action(name: str, action: str) -> dict:
    name = (name or "").strip()
    if not name:
        return {"success": False, "detail": "학생 정보가 없습니다."}
    now = time.time()
    xp = 0
    with _study_lock:
        st = _study_load(name)
        st["last_seen"] = now
        was_active = bool(st.get("active"))
        res = _study_credit(name, st, now)
        xp = res["xp"]
        if action == "start" and not st.get("active"):
            st["active"] = True
            st["session_start"] = now
            st["last_beat"] = now
        elif action == "stop" and st.get("active"):
            st["active"] = False
        changed = was_active or bool(st.get("active"))
        me = _study_me(name, st, now)
        snapshot = {k: (dict(v) if isinstance(v, dict) else v) for k, v in st.items() if k not in ("info",)}
    if changed:
        _study_save(name, snapshot)
    if xp:
        add_xp(name, xp)
    return {"success": True, "me": me, "stopped_away": res["stopped_away"], "xp": xp}


@app.post("/api/study/beat")
def study_beat(req: StudyReq):
    return _study_action(req.student_name, "beat")


@app.post("/api/study/start")
def study_start(req: StudyReq):
    return _study_action(req.student_name, "start")


@app.post("/api/study/stop")
def study_stop(req: StudyReq):
    return _study_action(req.student_name, "stop")


def _study_all_rows() -> dict:
    """모든 학생의 학습 기록(저장소). 1분 동안은 읽어 둔 것을 쓴다."""
    now = time.time()
    if now - _study_all_cache["at"] < 60 and _study_all_cache["rows"]:
        return _study_all_cache["rows"]
    rows = {}
    if db is not None:
        for d in db.collection(STUDY_COLL).stream():
            r = d.to_dict() or {}
            if r.get("student_name"):
                rows[r["student_name"]] = r
    _study_all_cache.update({"at": now, "rows": rows})
    return rows


def _study_status(st: dict, now: float) -> str:
    seen = now - float(st.get("last_seen") or 0)
    if st.get("active"):
        if seen <= STUDY_ONLINE_SEC:
            return "studying"
        if now - float(st.get("last_beat") or 0) <= STUDY_GRACE_SEC + STUDY_BEAT_SEC:
            return "away"                  # 공부 중이다가 잠깐 자리를 비움
    return "online" if seen <= STUDY_ONLINE_SEC else "offline"


@app.get("/api/study/room")
def study_room(student_name: str = ""):
    """스터디룸 화면: 지금 공부 중 · 온라인 학생과 오늘 학습 시간 순위. 학원 학생 전체가 본다."""
    now = time.time()
    today = _study_today()
    stored = _study_all_rows()
    with _study_lock:
        mem = {n: {k: (dict(v) if isinstance(v, dict) else v) for k, v in st.items()} for n, st in _study_mem.items()}
    people = {}
    for n, r in stored.items():
        people[n] = {"name": n, "today": int((r.get("days") or {}).get(today, 0)), "status": "offline", "info": {}}
    for n, st in mem.items():
        if is_preview(n):
            continue
        p = people.setdefault(n, {"name": n, "today": 0, "status": "offline", "info": {}})
        p["today"] = int((st.get("days") or {}).get(today, 0))
        p["status"] = _study_status(st, now)
        p["info"] = st.get("info") or {}
        if st.get("active"):
            p["session_start"] = st.get("session_start", 0.0)
    listed = [p for p in people.values() if p["status"] != "offline"]
    order = {"studying": 0, "away": 1, "online": 2}
    listed.sort(key=lambda p: (order.get(p["status"], 3), -p["today"]))
    ranking = sorted([p for p in people.values() if p["today"] > 0], key=lambda p: -p["today"])[:50]
    me = None
    name = (student_name or "").strip()
    if name:
        with _study_lock:
            st = _study_mem.get(name)
            if st is not None:
                me = _study_me(name, st, now)
    return {"success": True, "server_now": now, "live": listed, "ranking": ranking, "me": me,
            "counts": {"studying": sum(1 for p in listed if p["status"] == "studying"),
                       "online": len(listed)}}


@app.get("/api/admin/study/report", dependencies=[Depends(verify_admin)])
def study_report(days: int = 7):
    """원장님: 학생마다 오늘 · 최근 N일 · 전체 학습 시간과 지금 상태."""
    days = max(1, min(int(days or 7), 90))
    now = time.time()
    today = now_kst().date()
    keys = {(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)}
    _study_all_cache["at"] = 0.0
    stored = _study_all_rows()
    with _study_lock:
        mem = {n: {k: (dict(v) if isinstance(v, dict) else v) for k, v in st.items()} for n, st in _study_mem.items()}
    rows = []
    for n in set(stored) | set(mem):
        if is_preview(n):
            continue
        src = mem.get(n) or stored.get(n) or {}
        d = src.get("days") or {}
        rows.append({
            "name": n,
            "today": int(d.get(today.strftime("%Y-%m-%d"), 0)),
            "recent": sum(int(v) for k, v in d.items() if k in keys),
            "total": sum(int(v) for v in d.values()),
            "status": _study_status(mem[n], now) if n in mem else "offline",
            "last_day": max(d) if d else "",
        })
    rows.sort(key=lambda r: -r["recent"])
    return {"success": True, "days": days, "rows": rows}


# ─────────────────────────────────────────────────────────
# 질문 게시판 — 학생끼리 묻고 답한다
#   · 사진(카메라·캡처)을 붙여 올릴 수 있고, 학원 학생 전체와 원장님이 본다.
#   · 답은 누구나 달 수 있다. 원장님 답은 따로 표시한다.
#   · 질문한 학생은 '해결됨'으로 바꿀 수 있고, 답이 달리면 알림이 간다.
#   · 글은 쓴 사람과 원장님만 지운다.
# ─────────────────────────────────────────────────────────
QNA_COLL = "qna_posts"
QNA_MAX_IMAGES = 4
QNA_TEXT_MAX = 2000
QNA_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif"}
# 💡 2026-11-08: 과제 · 클리닉 질문 — 어느 과제 몇 번인지 달고, '선생님께만'으로 올리면
#    질문한 학생과 원장님만 본다. 원장님은 글 · 사진 · 영상 링크로 답하고,
#    그 답을 과제 해설에도 넣어 다른 학생도 보게 할 수 있다.
QNA_TOPICS = {"homework": "과제", "clinic": "클리닉", "quiz": "퀴즈", "exam": "모의고사"}
# 💡 2026-11-28 원장님: 과제 · 클리닉 질문은 '왜 질문하는지'를 골라서 낸다(여러 개 가능).
#    문항도 여러 개 골라 한 번에 질문할 수 있다(qnums). qnum 은 예전 화면 · 해설 넣기용으로 첫 번호를 둔다.
QNA_REASONS = {
    "expl": "해설을 봐도 이해가 안 돼요",
    "why_answer": "정답이 왜 정답인지 모르겠어요",
    "why_wrong": "내 답이 왜 틀렸는지 모르겠어요",
    "passage": "지문(글) 내용이 이해가 안 돼요",
    "choice": "선택지 뜻이 헷갈려요",
    "concept": "개념 · 어휘를 모르겠어요",
    "answer_error": "정답이 잘못된 것 같아요",
    "etc": "기타 (직접 적을게요)",
}
QNA_MAX_QNUMS = 40
# 텔레그램 알림에 붙이는 '홈페이지 → 학생 질문' 주소(원장님이 바로 눌러 답한다)
QNA_ADMIN_URL = (os.environ.get("LOGYEDU_SITE_URL", "").strip() or "https://logyedu.com").rstrip("/") + "/admin/study/qna"


def _qna_qnums(qnum="", qnums="") -> list:
    """'3, 5,7' 같은 번호 목록 → ['3', '5', '7'] (겹침 · 0 · 이상한 글자 빼고, 작은 번호부터)."""
    nums = set()
    for part in re.split(r"[^0-9]+", f"{qnums or ''},{qnum or ''}"):
        if part and 0 < int(part) <= 999:
            nums.add(int(part))
    return [str(n) for n in sorted(nums)][:QNA_MAX_QNUMS]


def _qna_reasons(raw) -> list:
    """고른 이유 열쇠만 남긴다(모르는 열쇠는 버림)."""
    items = raw if isinstance(raw, (list, tuple)) else re.split(r"[,\s]+", str(raw or ""))
    return [k for k in dict.fromkeys(str(x).strip() for x in items) if k in QNA_REASONS]


def _qna_nums_label(p: dict) -> str:
    nums = p.get("qnums") or ([p["qnum"]] if p.get("qnum") else [])
    return ("·".join(str(n) for n in nums) + "번") if nums else ""


def _qna_video(v) -> str:
    v = str(v or "").strip()[:300]
    return v if re.match(r"^https?://", v) else ""


def _qna_can_see(p: dict, student_name: str, is_admin: bool) -> bool:
    """'선생님께만' 질문은 질문한 학생 · 원장님 · 원장님이 공유한 학생(shared_with)만 본다.
    원장님이 '모두에게 공개'(shared_all)로 바꾸면 모두가 본다."""
    if is_admin or not p.get("private") or p.get("shared_all"):
        return True
    me = (student_name or "").strip()
    return bool(me) and (p.get("author") == me or me in (p.get("shared_with") or []))


async def _qna_save_images(files) -> list:
    urls = []
    for f in (files or [])[:QNA_MAX_IMAGES]:
        if not f or not f.filename:
            continue
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in QNA_IMAGE_EXT:
            raise HTTPException(status_code=400, detail="사진(jpg·png)만 올릴 수 있습니다.")
        data = await f.read()
        if data:
            urls.append(await asyncio.to_thread(save_bytes, data, f.filename, "qna", f.content_type or "image/jpeg"))
    return urls


def _qna_author(name: str, x_admin_token: Optional[str]) -> dict:
    admin_name = _resolve_admin_token(x_admin_token) if x_admin_token else None
    if admin_name:
        return {"author": admin_name if admin_name != "원장님" else "원장님", "is_admin": True}
    return {"author": (name or "").strip(), "is_admin": False}


def _qna_public(p: dict, pid: str) -> dict:
    answers = sorted(p.get("answers") or [], key=lambda a: a.get("created_at", ""))
    return {"id": pid, "author": p.get("author", ""), "is_admin": bool(p.get("is_admin")),
            "school": p.get("school", ""), "grade": p.get("grade", ""),
            "subject": p.get("subject", ""), "text": p.get("text", ""), "images": p.get("images") or [],
            "solved": bool(p.get("solved")), "created_at": p.get("created_at", ""),
            "topic": p.get("topic", ""), "task_title": p.get("task_title", ""), "qnum": p.get("qnum", ""),
            "qnums": p.get("qnums") or ([p["qnum"]] if p.get("qnum") else []),
            "reasons": [QNA_REASONS[k] for k in _qna_reasons(p.get("reasons") or [])],
            "private": bool(p.get("private")),
            "shared_with": p.get("shared_with") or [], "shared_all": bool(p.get("shared_all")),
            "teacher_answered": any(a.get("is_admin") for a in answers),
            "answers": answers, "answer_count": len(answers)}


@app.get("/api/qna")
def qna_list(limit: int = 60, student_name: str = "", x_admin_token: Optional[str] = Header(None)):
    """질문 목록. '선생님께만' 질문은 질문한 학생(student_name)과 원장님에게만 보인다."""
    if db is None:
        return {"success": False, "posts": []}
    is_admin = bool(x_admin_token and _resolve_admin_token(x_admin_token))
    rows = [_qna_public(d.to_dict() or {}, d.id) for d in
            db.collection(QNA_COLL).order_by("created_at", direction=firestore.Query.DESCENDING)
            .limit(max(1, min(int(limit or 60), 200) * 2)).stream()
            if _qna_can_see(d.to_dict() or {}, student_name, is_admin)]
    return {"success": True, "posts": rows[:max(1, min(int(limit or 60), 200))]}


@app.post("/api/qna")
async def qna_create(student_name: str = Form(""), school: str = Form(""), grade: str = Form(""),
                     subject: str = Form(""), text: str = Form(""),
                     # 과제 · 클리닉 질문: 무엇에 대한 질문인지와 '선생님께만' 여부
                     topic: str = Form(""), task_title: str = Form(""), qnum: str = Form(""),
                     private: str = Form(""),
                     # 2026-11-28: 여러 문항(qnums "3,5,7")과 질문 이유(reasons "expl,why_wrong")
                     qnums: str = Form(""), reasons: str = Form(""),
                     # 2026-12-15 수업 질문: 질문 종류, 내가 고른 답 · 그렇게 생각한 이유 · 해설에서 막힌 문장
                     kind: str = Form(""), student_answer: str = Form(""), student_reason: str = Form(""),
                     blocked_line: str = Form(""),
                     images: List[UploadFile] = File(None),
                     x_admin_token: Optional[str] = Header(None)):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    who = _qna_author(student_name, x_admin_token)
    flow = QNA_HOOKS.get("check")({"topic": topic, "kind": kind, "qnum": qnum, "qnums": qnums,
                                   "student_answer": student_answer, "student_reason": student_reason,
                                   "blocked_line": blocked_line}) if QNA_HOOKS.get("check") and not who["is_admin"] else {}
    if flow.get("error"):
        return {"success": False, "detail": flow["error"]}
    text = (text or "").strip()[:QNA_TEXT_MAX]
    if not who["author"]:
        return {"success": False, "detail": "로그인 정보가 없습니다."}
    topic = topic if topic in QNA_TOPICS else ""
    reason_keys = _qna_reasons(reasons) if topic else []
    if flow.get("fields") and not text:
        text = flow.get("text", "")[:QNA_TEXT_MAX]   # 목록에 보일 글: 내 답 · 이유 · 막힌 문장
    if "etc" in reason_keys and not text:
        return {"success": False, "detail": "'기타'를 골랐다면 무엇이 궁금한지 적어 주세요."}
    urls = await _qna_save_images(images)
    if not text and not urls and not reason_keys and not flow.get("fields"):
        return {"success": False, "detail": "질문 이유를 고르거나, 질문 내용 · 사진을 넣어주세요."}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ref = db.collection(QNA_COLL).document()
    nums = _qna_qnums(qnum, qnums)
    row = {**who, "school": school, "grade": grade, "subject": (subject or "").strip()[:20],
           "text": text, "images": urls, "solved": False, "answers": [], "created_at": now,
           "topic": topic, "task_title": (task_title or "").strip()[:80],
           "qnum": nums[0] if nums else "", "qnums": nums, "reasons": reason_keys,
           "private": str(private).strip().lower() in ("1", "true", "yes", "on"),
           **(flow.get("fields") or {})}
    await asyncio.to_thread(ref.set, row)
    if flow.get("fields") and QNA_HOOKS.get("created"):
        await asyncio.to_thread(QNA_HOOKS["created"], row, ref.id)
    if not who["is_admin"]:
        about = ""
        if topic:
            nl = _qna_nums_label(row)
            about = f"[{QNA_TOPICS[topic]}{(' ' + row['task_title']) if row['task_title'] else ''}{(' ' + nl) if nl else ''}] "
        to = "선생님께 " if row["private"] else ""
        why = (" / 이유: " + ", ".join(QNA_REASONS[k] for k in reason_keys)) if reason_keys else ""
        send_telegram_message(f"❓ [질문 게시판] {about}\n{who['author']} 학생이 {to}질문을 올렸습니다.{why}\n{text[:80]}"
                              f"{'' if text else ('(사진 ' + str(len(urls)) + '장)' if urls else '')}\n👉 답하기: {QNA_ADMIN_URL}")
    return {"success": True, "post": _qna_public(row, ref.id)}


@app.post("/api/qna/{post_id}/answer")
async def qna_answer(post_id: str, student_name: str = Form(""), text: str = Form(""),
                     # 원장님 답: 해설 영상 링크(유튜브 등), 그리고 이 답을 과제 해설에도 넣을지
                     video_url: str = Form(""), also_explain: str = Form(""),
                     images: List[UploadFile] = File(None),
                     x_admin_token: Optional[str] = Header(None)):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    who = _qna_author(student_name, x_admin_token)
    text = (text or "").strip()[:QNA_TEXT_MAX]
    if not who["author"]:
        return {"success": False, "detail": "로그인 정보가 없습니다."}
    if who["is_admin"] and admin_is_assistant(x_admin_token):
        return {"success": False, "detail": "조교는 답을 달지 않습니다. 수업 질문 화면에서 원장님께 넘겨 주세요."}
    ref = db.collection(QNA_COLL).document(sanitize_doc_id(post_id))
    doc = await asyncio.to_thread(ref.get)
    if not doc.exists:
        return {"success": False, "detail": "지워진 질문입니다."}
    post = doc.to_dict() or {}
    if not _qna_can_see(post, who["author"], who["is_admin"]):
        return {"success": False, "detail": "선생님께 보낸 질문이라 답할 수 없습니다."}
    video = _qna_video(video_url) if who["is_admin"] else ""
    urls = await _qna_save_images(images)
    if not text and not urls and not video:
        return {"success": False, "detail": "답 내용이나 사진, 영상 링크를 넣어주세요."}
    ans = {**who, "id": uuid.uuid4().hex[:12], "text": text, "images": urls, "video_url": video,
           "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    await asyncio.to_thread(ref.update, {"answers": firestore.ArrayUnion([ans])})
    saved_to = ""
    if who["is_admin"] and str(also_explain).strip().lower() in ("1", "true", "yes", "on"):
        saved_to = await asyncio.to_thread(_qna_answer_to_homework, post, text, video)
    asker = post.get("author", "")
    if who["is_admin"] and post.get("flow") and QNA_HOOKS.get("principal_answered"):
        await asyncio.to_thread(QNA_HOOKS["principal_answered"], post, post_id, text or ("해설 영상" if video else "사진"),
                                who["author"])
    # 💡 2026-11-30 원장님: 질문에 답이 달리면(원장님이 직접 쓴 답 말고) 텔레그램으로 알린다
    if who["author"] != "원장님":
        nl = _qna_nums_label(post)
        about = f"{post.get('task_title') or ''}{(' ' + nl) if nl else ''}".strip()
        send_telegram_message(f"💬 [질문 게시판] {who['author']}{' 선생님' if who['is_admin'] else ' 학생'}이 "
                              f"{asker or '?'} 학생의 질문{(' (' + about + ')') if about else ''}에 답을 달았습니다.\n"
                              f"{(text or ('해설 영상' if video else '사진'))[:120]}\n👉 확인: {QNA_ADMIN_URL}")
    if asker and asker != who["author"]:
        label = "원장님" if who["is_admin"] else who["author"]
        await asyncio.to_thread(send_push_to_student, asker, "내 질문에 답이 달렸어요",
                                f"{label}: {(text or ('해설 영상' if video else '사진'))[:80]}", "/#prog-qna", "qna")
    return {"success": True, "answer": ans, "saved_to": saved_to}


def _qna_answer_to_homework(post: dict, text: str, video: str) -> str:
    """원장님 답을 그 과제의 문항 해설(글)과 해설 영상에 넣는다. 넣은 곳을 '과제명 n번'으로 돌려준다.
    이미 해설이 있으면 그 아래에 '질문 답변'으로 덧붙인다(지우지 않는다)."""
    title, no = str(post.get("task_title") or "").strip(), str(post.get("qnum") or "").strip()
    if len(post.get("qnums") or []) > 1:      # 여러 문항을 한꺼번에 물은 질문의 답은 한 문항 해설에 넣지 않는다
        return ""
    if db is None or not title or not no or (not text and not video):
        return ""
    ref = db.collection("homeworks").document(sanitize_doc_id(title))
    doc = ref.get()
    if not doc.exists:
        return ""
    data = doc.to_dict() or {}
    upd = {}
    if text:
        expl = dict(data.get("explanations") or {})
        old = str(expl.get(no) or "").strip()
        expl[no] = (old + "\n\n[질문 답변] " + text) if old and text not in old else (old or text)
        upd["explanations"] = expl
    if video:
        upd["qmeta"] = study_extras.merge_meta(study_extras.parse_meta_map(data.get("qmeta")), {no: {"video": video}})
    if upd:
        ref.set(upd, merge=True)
    return f"{title} {no}번"


class QnaShareReq(BaseModel):
    students: list = []          # 함께 볼 학생 이름
    all: bool = False            # 모두에게 공개
    task_audience: bool = False  # 이 과제를 받은 학생 모두에게


@app.post("/api/qna/{post_id}/share", dependencies=[Depends(verify_admin)])
def qna_share(post_id: str, req: QnaShareReq):
    """원장님이 '선생님께만' 질문(과 그 해설)을 고른 학생에게도 보이게 한다.
    새로 공유된 학생에게는 앱 알림을 보낸다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    ref = db.collection(QNA_COLL).document(sanitize_doc_id(post_id))
    doc = ref.get()
    if not doc.exists:
        return {"success": False, "detail": "지워진 질문입니다."}
    post = doc.to_dict() or {}
    names = normalize_target_students(req.students)
    if req.task_audience and post.get("task_title"):
        hw = homework_doc(post["task_title"])
        if hw:
            names += [d.id for d in db.collection("students").stream()
                      if homework_visible_to_student(hw, d.id, info=targeting_info_from(d.to_dict() or {}))]
    author = post.get("author", "")
    names = [n for n in dict.fromkeys(names) if n and n != author][:500]
    before = set(post.get("shared_with") or [])
    ref.update({"shared_with": names, "shared_all": bool(req.all)})
    new = [n for n in names if n not in before]
    if new:
        nl = _qna_nums_label(post)
        about = (post.get("task_title") or "") + (f" {nl}" if nl else "")
        send_push_to_names(new, "선생님 해설이 공유됐어요", (about or "질문 게시판") + " — 선생님이 해설을 보여 주셨어요.",
                           "/#prog-qna", "qna")
    return {"success": True, "shared_with": names, "shared_all": bool(req.all), "notified": len(new)}


class QnaOwnerReq(BaseModel):
    student_name: str = ""
    solved: bool = True


@app.post("/api/qna/{post_id}/solved")
def qna_solved(post_id: str, req: QnaOwnerReq, x_admin_token: Optional[str] = Header(None)):
    if db is None:
        return {"success": False}
    ref = db.collection(QNA_COLL).document(sanitize_doc_id(post_id))
    doc = ref.get()
    if not doc.exists:
        return {"success": False, "detail": "지워진 질문입니다."}
    who = _qna_author(req.student_name, x_admin_token)
    if not who["is_admin"] and (doc.to_dict() or {}).get("author") != who["author"]:
        return {"success": False, "detail": "질문한 학생만 바꿀 수 있습니다."}
    ref.update({"solved": bool(req.solved)})
    return {"success": True}


@app.post("/api/qna/{post_id}/delete")
def qna_delete(post_id: str, req: QnaOwnerReq, answer_id: str = "",
               x_admin_token: Optional[str] = Header(None)):
    """글(또는 답 하나)을 지운다. 쓴 사람과 원장님만."""
    if db is None:
        return {"success": False}
    ref = db.collection(QNA_COLL).document(sanitize_doc_id(post_id))
    doc = ref.get()
    if not doc.exists:
        return {"success": True}
    who = _qna_author(req.student_name, x_admin_token)
    row = doc.to_dict() or {}
    if answer_id:
        answers = row.get("answers") or []
        target = next((a for a in answers if a.get("id") == answer_id), None)
        if target is None:
            return {"success": True}
        if not who["is_admin"] and target.get("author") != who["author"]:
            return {"success": False, "detail": "쓴 사람만 지울 수 있습니다."}
        ref.update({"answers": [a for a in answers if a.get("id") != answer_id]})
        return {"success": True}
    if not who["is_admin"] and row.get("author") != who["author"]:
        return {"success": False, "detail": "쓴 사람만 지울 수 있습니다."}
    ref.delete()
    return {"success": True}


def _qna_my_answers(student: str, title: str):
    """그 학생이 이 과제에 낸 답(문항 순서대로). 못 찾으면 None."""
    if db is None or not student or not title:
        return None
    rows = [r.to_dict() or {} for r in db.collection("reports").where("student_name", "==", student)
            .where("task_name", "==", title).where("type", "==", "과제 제출").stream()]
    if not rows:
        return None
    last = max(rows, key=lambda r: str(r.get("updated_at") or r.get("submitted_at") or ""))
    return list(last.get("mine") or [])


@app.get("/api/qna/{post_id}/problem")
def qna_problem_view(post_id: str, student_name: str = "", x_admin_token: Optional[str] = Header(None)):
    """💡 2026-12-02 원장님: 학생이 고른 '과제 몇 번' 문제를 지문과 함께 질문 옆에 보여 준다(내려받기 아님).
    원장님에게는 정답 · 해설 · 학생이 고른 답도 함께, 학생에게는 문제와 지문만."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    is_admin = bool(x_admin_token and _resolve_admin_token(x_admin_token))
    doc = db.collection(QNA_COLL).document(sanitize_doc_id(post_id)).get()
    if not doc.exists:
        return {"success": False, "detail": "지워진 질문입니다."}
    post = doc.to_dict() or {}
    if not _qna_can_see(post, student_name, is_admin):
        return {"success": False, "detail": "볼 수 없는 질문입니다."}
    title = str(post.get("task_title") or "").strip()
    nums = post.get("qnums") or ([post["qnum"]] if post.get("qnum") else [])
    if not title or not nums:
        return {"success": True, "found": False, "items": [], "detail": "과제 · 문항을 고르지 않은 질문입니다."}
    hw = homework_doc(title)
    paper = bank = mine = None
    if hw.get("has_paper"):
        d = db.collection("homework_papers").document(sanitize_doc_id(title)).get()
        paper = (d.to_dict() or {}) if d.exists else None
    if str(hw.get("bank_id") or "").strip():
        d = db.collection("questions").document(str(hw["bank_id"]).strip()).get()
        bank = (d.to_dict() or {}) if d.exists else None
    if is_admin and hw:
        try:
            mine = _qna_my_answers(post.get("author", ""), title)
        except Exception as e:
            print("[질문 문제 보기] 학생 답 못 읽음:", repr(e))
    return {"success": True, "title": title,
            **qna_problem.lookup(hw, nums, paper, bank, mine, with_answers=is_admin)}


# ─────────────────────────────────────────────────────────
# 원장님 톡 — 원장님과 학생 한 명의 1:1 대화
#   · 학생마다 대화방 문서 하나(dm_threads). 최근 200개 말만 남긴다.
#   · 화면은 10초마다 '새 말 있어요?'를 묻는다(poll). 답은 서버 메모리의 번호표만 보고
#     하므로 저장소를 읽지 않는다. 번호가 바뀌었을 때만 대화를 읽어 간다.
#   · 원장님이 말을 걸면 학생 휴대폰으로도 알림이 가고, 학생이 답하면 텔레그램으로 알린다.
# ─────────────────────────────────────────────────────────
DM_COLL = "dm_threads"
DM_KEEP = 200
DM_TEXT_MAX = 1000
_dm_lock = threading.Lock()
_dm_ver = {}                     # 학생 이름 → 번호표 (대화가 바뀔 때마다 오른다)
_dm_admin_ver = [0]              # 원장님 쪽 번호표 (어느 학생이든 새 말이 오면 오른다)
_DM_BOOT = int(time.time())      # 서버가 다시 켜지면 번호표가 새로 시작하므로 화면이 알아채게 한다


def _dm_bump(name: str, admin_too: bool = False):
    with _dm_lock:
        _dm_ver[name] = _dm_ver.get(name, 0) + 1
        if admin_too:
            _dm_admin_ver[0] += 1


def _dm_version(name: str = "") -> str:
    with _dm_lock:
        n = _dm_ver.get(name, 0) if name else _dm_admin_ver[0]
    return f"{_DM_BOOT}.{n}"


def _dm_append(name: str, msg: dict, unread_field: str):
    ref = db.collection(DM_COLL).document(sanitize_doc_id(name))
    doc = ref.get()
    row = (doc.to_dict() or {}) if doc.exists else {}
    msgs = (row.get("messages") or []) + [msg]
    ref.set({"student_name": name, "messages": msgs[-DM_KEEP:], "last_at": msg["at"],
             "last_text": msg["text"][:80], "last_from": msg["from"],
             unread_field: int(row.get(unread_field) or 0) + 1}, merge=True)


class DmSendReq(BaseModel):
    student_name: str
    text: str


@app.post("/api/admin/dm/send")
def dm_admin_send(req: DmSendReq, admin_name: str = Depends(current_admin_name)):
    name, text = (req.student_name or "").strip(), (req.text or "").strip()[:DM_TEXT_MAX]
    if db is None or not name or not text:
        return {"success": False, "detail": "받는 학생과 말을 넣어주세요."}
    msg = {"id": uuid.uuid4().hex[:12], "from": "admin", "admin_name": admin_name, "text": text,
           "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    _dm_append(name, msg, "unread_student")
    _dm_bump(name, admin_too=True)
    # 앱을 보고 있지 않아도 알 수 있게 휴대폰 알림도 보낸다
    send_push_to_student(name, f"{admin_name if admin_name != '원장님' else '원장님'}의 메시지",
                         text[:120], "/#dm", "dm")
    return {"success": True, "message": msg}


@app.post("/api/dm/send")
def dm_student_send(req: DmSendReq):
    name, text = (req.student_name or "").strip(), (req.text or "").strip()[:DM_TEXT_MAX]
    if db is None or not name or not text:
        return {"success": False, "detail": "보낼 말을 넣어주세요."}
    msg = {"id": uuid.uuid4().hex[:12], "from": "student", "text": text,
           "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    _dm_append(name, msg, "unread_admin")
    _dm_bump(name, admin_too=True)
    if not is_preview(name):
        send_telegram_message(f"💬 [원장님 톡]\n{name}: {text[:200]}")
    return {"success": True, "message": msg}


@app.get("/api/dm/poll")
def dm_poll(student_name: str = ""):
    """번호표만 돌려준다. 화면은 번호가 바뀌었을 때만 대화를 새로 읽는다 (저장소를 안 읽는다)."""
    return {"success": True, "v": _dm_version((student_name or "").strip())}


@app.get("/api/admin/dm/poll", dependencies=[Depends(verify_admin)])
def dm_admin_poll():
    return {"success": True, "v": _dm_version("")}


def _dm_thread(name: str) -> dict:
    d = db.collection(DM_COLL).document(sanitize_doc_id(name)).get()
    return (d.to_dict() or {}) if d.exists else {}


@app.get("/api/dm/thread")
def dm_thread(student_name: str, mark_read: bool = False):
    """학생 화면: 내 대화. mark_read 면 원장님 말을 읽은 것으로 한다."""
    name = (student_name or "").strip()
    if db is None or not name:
        return {"success": False, "messages": []}
    row = _dm_thread(name)
    unread = int(row.get("unread_student") or 0)
    if mark_read and unread:
        db.collection(DM_COLL).document(sanitize_doc_id(name)).set({"unread_student": 0}, merge=True)
        _dm_bump(name, admin_too=True)      # 원장님 화면에 '읽음'이 보이게
    return {"success": True, "messages": row.get("messages") or [], "unread": unread,
            "admin_unread": int(row.get("unread_admin") or 0), "v": _dm_version(name)}


@app.get("/api/admin/dm/thread", dependencies=[Depends(verify_admin)])
def dm_admin_thread(student_name: str, mark_read: bool = True):
    name = (student_name or "").strip()
    if db is None or not name:
        return {"success": False, "messages": []}
    row = _dm_thread(name)
    if mark_read and int(row.get("unread_admin") or 0):
        db.collection(DM_COLL).document(sanitize_doc_id(name)).set({"unread_admin": 0}, merge=True)
        _dm_bump(name, admin_too=True)
    return {"success": True, "messages": row.get("messages") or [],
            "student_unread": int(row.get("unread_student") or 0), "v": _dm_version(name)}


@app.get("/api/admin/dm/threads", dependencies=[Depends(verify_admin)])
def dm_admin_threads():
    """원장님: 대화방 목록 (최근 말 순, 안 읽은 수)."""
    if db is None:
        return {"success": False, "threads": []}
    rows = []
    for d in db.collection(DM_COLL).stream():
        r = d.to_dict() or {}
        rows.append({"student_name": r.get("student_name", ""), "last_at": r.get("last_at", ""),
                     "last_text": r.get("last_text", ""), "last_from": r.get("last_from", ""),
                     "unread": int(r.get("unread_admin") or 0)})
    rows.sort(key=lambda x: x["last_at"], reverse=True)
    return {"success": True, "threads": rows, "unread_total": sum(r["unread"] for r in rows),
            "v": _dm_version("")}


# ─────────────────────────────────────────────────────────
# 자습 감독 — 교실 태블릿 카메라가 딴짓(휴대폰 · 엎드림 · 자리 비움)을 보면 원장님께 알린다
#   · 영상 판단은 태블릿 안에서 한다. 서버는 경고 순간의 사진 한 장을 텔레그램으로
#     원장님께 넘겨주기만 하고 저장하지 않는다.
#   · 교실 태블릿에 관리자 로그인을 해 두면 학생이 관리자 화면을 열 수 있으므로,
#     원장님이 6자리 '감독 코드'를 만들어 태블릿에 넣는다. 코드는 12시간 뒤 끝난다.
# ─────────────────────────────────────────────────────────
PROCTOR_COLL = "proctor_codes"
PROCTOR_HOURS = 12
PROCTOR_MIN_GAP_SEC = 20          # 알림이 쏟아지지 않게 한 코드당 20초에 한 번
_proctor_last = {}


def send_telegram_photo(image: bytes, caption: str) -> bool:
    token = os.environ.get("TELEGRAM_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Telegram 사진 건너뜀: TELEGRAM_TOKEN 또는 TELEGRAM_CHAT_ID 가 없습니다.")
        return False
    try:
        res = requests.post(f"https://api.telegram.org/bot{token}/sendPhoto",
                            data={"chat_id": chat_id, "caption": caption[:1000]},
                            files={"photo": ("alert.jpg", image, "image/jpeg")}, timeout=15)
        if not res.ok:
            print(f"Telegram 사진 전송 실패: [{res.status_code}] {res.text[:200]}")
        return res.ok
    except Exception as e:
        print(f"Telegram 사진 전송 오류: {e}")
        return False


def _proctor_valid(code: str) -> dict:
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if db is None or len(code) != 6:
        return {}
    d = db.collection(PROCTOR_COLL).document(code).get()
    row = (d.to_dict() or {}) if d.exists else {}
    if not row or float(row.get("expires", 0)) < time.time():
        return {}
    return {**row, "code": code}


@app.post("/api/admin/proctor/code")
def proctor_new_code(admin_name: str = Depends(current_admin_name)):
    """교실 태블릿에 넣을 6자리 감독 코드를 만든다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    for _ in range(10):
        code = f"{secrets.randbelow(1000000):06d}"
        ref = db.collection(PROCTOR_COLL).document(code)
        if not ref.get().exists or not _proctor_valid(code):
            expires = time.time() + PROCTOR_HOURS * 3600
            ref.set({"admin_name": admin_name, "expires": expires,
                     "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
            return {"success": True, "code": code, "hours": PROCTOR_HOURS}
    return {"success": False, "detail": "코드를 만들지 못했습니다. 다시 눌러 주세요."}


@app.get("/api/proctor/check")
def proctor_check(code: str):
    row = _proctor_valid(code)
    if not row:
        return {"success": False, "detail": "코드가 맞지 않거나 시간이 지났습니다. 원장님께 새 코드를 받아 주세요."}
    left_h = max(0, int((float(row["expires"]) - time.time()) // 3600))
    return {"success": True, "hours_left": left_h}


@app.post("/api/proctor/alert")
async def proctor_alert(code: str = Form(...), message: str = Form(...),
                        room: str = Form(""), photo: Optional[UploadFile] = File(None)):
    """태블릿이 딴짓을 봤을 때. 사진은 저장하지 않고 원장님 텔레그램으로만 보낸다."""
    row = await asyncio.to_thread(_proctor_valid, code)
    if not row:
        return {"success": False, "detail": "감독 코드가 끝났습니다."}
    now = time.time()
    if now - _proctor_last.get(row["code"], 0) < PROCTOR_MIN_GAP_SEC:
        return {"success": True, "skipped": True}
    _proctor_last[row["code"]] = now
    caption = f"🚨 [자습 감독{(' · ' + room.strip()[:20]) if room.strip() else ''}] {message.strip()[:200]}\n{datetime.now().strftime('%H:%M:%S')}"
    data = await photo.read() if photo and photo.filename else b""
    if data and len(data) <= 5 * 1024 * 1024:
        ok = await asyncio.to_thread(send_telegram_photo, data, caption)
    else:
        send_telegram_message(caption)
        ok = True
    return {"success": True, "sent": ok}

BOARD_MAX_FILES = 10


async def _board_save_files(uploads) -> list:
    """공지 첨부파일을 저장하고 주소 목록을 돌려준다 (올린 순서 그대로)."""
    urls = []
    for f in [u for u in (uploads or []) if u and u.filename][:BOARD_MAX_FILES]:
        urls.append(await asyncio.to_thread(save_bytes, await f.read(), f.filename, "board", f.content_type))
    return urls


def board_file_fields(urls: list) -> dict:
    """💡 예전에는 첨부를 file_url 하나만 저장해 파일을 두 개 올려도 하나만 보였다.
    이제 file_urls 에 모두 담고, 예전 화면을 위해 file_url 에는 첫 파일을 둔다."""
    urls = [u for u in (urls or []) if u][:BOARD_MAX_FILES]
    return {"file_urls": urls, "file_url": urls[0] if urls else ""}


def board_post_files(row: dict) -> list:
    return list(row.get("file_urls") or ([row["file_url"]] if row.get("file_url") else []))


@app.post("/api/admin/board", dependencies=[Depends(verify_admin)])
async def create_board_post_admin(title: str = Form(...), desc: str = Form(""),
                                  # 💡 여러 반을 고를 수 있다. 쉼표로 이어 보낸다. 비우면 전체 공지.
                                  target_classes: str = Form(""),
                                  # 💡 학생을 골라 그 학생에게만 보내는 공지. 쉼표로 이어 보낸다.
                                  target_students: str = Form(""),
                                  file: Optional[UploadFile] = File(None),
                                  files: List[UploadFile] = File(None)):
    if db is None: return {"success": False}
    urls = await _board_save_files(([file] if file else []) + list(files or []))
    tclasses = normalize_target_classes(target_classes)
    tstudents = normalize_target_students(target_students)
    row = {"title": title, "desc": desc, "target_classes": tclasses, "target_students": tstudents,
           **board_file_fields(urls), "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    await asyncio.to_thread(lambda: db.collection("board").add(row))
    if tstudents:
        # 고른 학생(+ 함께 고른 반 학생)에게만 알린다
        names = await asyncio.to_thread(board_audience_names, row)
        await asyncio.to_thread(send_push_to_names, names, "새 공지사항", title[:120], "/#prog-classroom", "board")
    else:
        # 과목은 따지지 않고 반만 본다 — 공지는 수강 과목과 무관하다
        names = await asyncio.to_thread(audience_names, "", tclasses)
        await asyncio.to_thread(send_push_to_audience, "", tclasses, "새 공지사항", title[:120], "/#prog-classroom", "board")
    # 💡 카톡 결과(보낸 수 · 번호 없는 학생 · 설정 문제)를 원장님 화면에 바로 보여 준다
    try:
        kakao = await asyncio.to_thread(kakao_new_post_now, "공지", title, "", names)
    except Exception as e:
        print(f"[카톡 새 글 알림] 실패: {e}")
        kakao = {"sent": 0, "no_phone": [], "unknown": [], "error": "카톡을 보내는 중 오류가 났습니다."}
    return {"success": True, "kakao": kakao}

@app.delete("/api/admin/board/{post_id}", dependencies=[Depends(verify_admin)])
def delete_board_post_admin(post_id: str):
    if db: db.collection("board").document(post_id).delete()
    return {"success": True}


@app.post("/api/admin/board/{post_id}/update", dependencies=[Depends(verify_admin)])
async def update_board_post_admin(post_id: str, title: str = Form(...), desc: str = Form(""),
                                  target_classes: str = Form(""),
                                  target_students: str = Form(""),
                                  remove_file: bool = Form(False),
                                  # 남겨 둘 기존 첨부 주소들 (JSON 목록). 보내지 않으면 기존 첨부를 모두 남긴다.
                                  keep_files: Optional[str] = Form(None),
                                  file: Optional[UploadFile] = File(None),
                                  files: List[UploadFile] = File(None)):
    """올려 둔 공지를 고친다. 남길 첨부(keep_files)에 새로 올린 파일을 뒤에 붙인다.
    💡 고치기에는 알림을 다시 보내지 않는다(과제 고치기와 같다). 읽은 기록도 그대로 둔다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    title = (title or "").strip()
    if not title:
        return {"success": False, "detail": "공지 제목을 넣어주세요."}
    ref = db.collection("board").document(post_id)
    doc = await asyncio.to_thread(ref.get)
    if not doc.exists:
        return {"success": False, "detail": "지워진 공지입니다."}
    upd = {"title": title, "desc": desc, "target_classes": normalize_target_classes(target_classes),
           "target_students": normalize_target_students(target_students),
           "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    current = board_post_files(doc.to_dict() or {})
    if keep_files is not None:
        try:
            wanted = json.loads(keep_files) or []
        except ValueError:
            wanted = current
        kept = [u for u in current if u in wanted]        # 원래 붙어 있던 것만 남길 수 있다
    else:
        kept = [] if remove_file else current
    new_urls = await _board_save_files(([file] if file else []) + list(files or []))
    upd.update(board_file_fields(kept + new_urls))
    await asyncio.to_thread(ref.set, upd, True)
    return {"success": True}

# 💡 2026-12-28: 수업 영상(/api/lectures · /api/admin/lecture)은 lecture_room.py 로 옮겼다 — 묶음 · 받는 반 · 짧은 영상

@app.get("/api/knowledge")
def get_knowledge(subject: str = "korean"):
    if db is None: return {"success": False, "knowledge": []}
    subject = normalize_subject(subject)
    rows = [{"id": d.id, **d.to_dict()} for d in db.collection("knowledge").stream()]
    rows = [r for r in rows if normalize_subject(r.get("subject")) == subject]
    rows.sort(key=lambda r: str(r.get("created_at", "")), reverse=True)
    return {"success": True, "knowledge": rows}


@app.get("/api/subjects")
def get_subjects():
    """국어/수학/영어 등 지금 운영 중인 과목 목록 — 화면에서 탭을 만들 때 쓴다."""
    return {"success": True, "subjects": [{"key": k, **v} for k, v in SUBJECTS.items()]}


@app.get("/api/admin/ai_guidelines", dependencies=[Depends(verify_admin)])
def get_ai_guidelines_admin(subject: str = "korean"):
    return {"success": True, "text": get_ai_guidelines(subject)}


class AIGuidelinesRequest(BaseModel):
    text: str
    subject: str = "korean"


@app.post("/api/admin/ai_guidelines", dependencies=[Depends(verify_admin)])
async def save_ai_guidelines(req: AIGuidelinesRequest):
    if db is None:
        return {"success": False}
    subject = normalize_subject(req.subject)
    await asyncio.to_thread(lambda: db.collection("settings").document(f"ai_guidelines_{subject}").set({"text": req.text.strip()}))
    invalidate_knowledge_cache()
    return {"success": True}

@app.post("/api/admin/knowledge", dependencies=[Depends(verify_admin)])
async def add_knowledge_admin(title: str = Form(...), content: str = Form(""), subject: str = Form("korean"), files: Optional[List[UploadFile]] = File(None)):
    if db is None: return {"success": False}
    subject = normalize_subject(subject)
    final_content = content
    if files:
        for file in files:
            if file.filename:
                try:
                    res = await asyncio.to_thread(safe_generate, ["이 문서의 핵심 지식을 요약해줘.", {"mime_type": file.content_type, "data": await file.read()}], False)
                    final_content += f"\n\n[{file.filename} 분석]\n{res.text}"
                except: pass
    await asyncio.to_thread(lambda: db.collection("knowledge").add({"title": title, "content": final_content, "subject": subject, "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}))
    invalidate_knowledge_cache()
    return {"success": True}

@app.post("/api/admin/knowledge/bulk", dependencies=[Depends(verify_admin)])
async def add_knowledge_bulk_admin(files: List[UploadFile] = File(...), subject: str = Form("korean")):
    if db is None: return {"success": False}
    subject = normalize_subject(subject)
    processed = 0
    for file in files:
        if file.filename:
            try:
                file_bytes = await file.read()
                title = file.filename.rsplit('.', 1)[0]
                extracted_text = ""
                if file.filename.lower().endswith(".pdf"):
                    doc = fitz.open(stream=file_bytes, filetype="pdf")
                    for page in doc: extracted_text += page.get_text()
                else: extracted_text = file_bytes.decode('utf-8', errors='ignore')
                res = await asyncio.to_thread(safe_generate, [f"다음 문서의 핵심을 요약해줘.\n{extracted_text[:100000]}"], False)
                await asyncio.to_thread(lambda: db.collection("knowledge").add({"title": title, "content": f"[{title} 요약]\n{res.text}", "subject": subject, "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}))
                invalidate_knowledge_cache()
                processed += 1
            except: pass
    return {"success": True, "count": processed}

class KnowledgeUpdateReq(BaseModel):
    id: str
    title: str
    content: str


@app.post("/api/admin/knowledge/update", dependencies=[Depends(verify_admin)])
def update_knowledge_admin(req: KnowledgeUpdateReq):
    """이미 올려둔 자료의 제목·내용을 고친다.
    예전에는 수정이 없어서 지우고 다시 올려야 했고, 그때마다 등록일이 바뀌어
    목록 순서가 뒤엉켰다. 여기서는 등록일을 건드리지 않고 내용만 갈아끼운다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    title = req.title.strip()
    content = req.content.strip()
    if not title:
        return {"success": False, "detail": "자료 제목을 입력해주세요."}
    if not content:
        return {"success": False, "detail": "자료 내용이 비어 있습니다."}

    ref = db.collection("knowledge").document(req.id)
    if not ref.get().exists:
        return {"success": False, "detail": "이미 삭제된 자료입니다."}

    ref.set({
        "title": title,
        "content": content,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }, merge=True)
    invalidate_knowledge_cache()
    return {"success": True}


@app.delete("/api/admin/knowledge/{k_id}", dependencies=[Depends(verify_admin)])
def delete_knowledge_admin(k_id: str):
    if db: db.collection("knowledge").document(k_id).delete()
    invalidate_knowledge_cache()
    return {"success": True}

@app.get("/api/inquiries")
def get_inquiries():
    if db is None: return {"success": False, "inquiries": []}
    return {"success": True, "inquiries": [{"id": d.id, **d.to_dict()} for d in db.collection("inquiries").order_by("created_at", direction=firestore.Query.DESCENDING).stream()]}

@app.post("/api/inquiry")
def create_inquiry(content: str = Form(...), school: str = Form(""), grade: str = Form(""), student_name: str = Form("")):
    if db: db.collection("inquiries").add({"content": content, "school": school, "grade": grade, "student_name": student_name, "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    return {"success": True}

@app.delete("/api/admin/inquiry/{i_id}", dependencies=[Depends(verify_admin)])
def delete_inquiry_admin(i_id: str):
    if db: db.collection("inquiries").document(i_id).delete()
    return {"success": True}

class QuestionSaveReq(BaseModel):
    title: str
    content: str
    subject: str = "korean"
    id: str = ""          # 있으면 그 출제본을 고친다


def sync_knowledge_from_source(doc_id: str, title: str, content: str, subject: str, source: str):
    """💡 원장님이 출제한 모의고사/퀴즈/문제 보관함 자료를 AI 채팅(학원 누적 자료)에
    자동으로 반영한다 — 학생이 'AI 국최'에게 그 시험 문제에 대해 물어볼 수 있으려면
    AI가 그 내용을 알고 있어야 하기 때문. 정답을 직접 알려주지 말라는 지시는
    시스템 프롬프트에 이미 있으므로(chat_with_ai), 내용 자체는 그대로 싣는다."""
    if db is None or not content.strip():
        return
    db.collection("knowledge").document(doc_id).set({
        "title": title, "content": content, "subject": normalize_subject(subject),
        "source": source, "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }, merge=True)
    invalidate_knowledge_cache()


def delete_synced_knowledge(doc_id: str):
    if db is not None:
        db.collection("knowledge").document(doc_id).delete()
        invalidate_knowledge_cache()


PROBLEM_NUM_RE = re.compile(r"^(\d{1,2})\.\s+", re.M)


def parse_question_bank_content(content: str) -> dict:
    """'출제' 탭에서 만든 자료 한 편(지문+문항+해설+정답표가 한 텍스트에 뒤섞여 있음)을
    문항 번호 기준으로 갈라서, 나중에 원하는 번호만 골라 재조합할 수 있게 만든다."""
    body = content or ""
    table_text = ""
    if "[정답표]" in body:
        body, table_text = body.rsplit("[정답표]", 1)
    expl_text = ""
    if "[정답 및 해설]" in body:
        body, expl_text = body.split("[정답 및 해설]", 1)

    matches = list(PROBLEM_NUM_RE.finditer(body))
    preamble = body[:matches[0].start()].strip() if matches else body.strip()
    problems = {}
    for i, m in enumerate(matches):
        no = int(m.group(1))
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        problems[no] = body[m.start():end].strip()

    expl_matches = list(PROBLEM_NUM_RE.finditer(expl_text))
    explanations = {}
    for i, m in enumerate(expl_matches):
        no = int(m.group(1))
        end = expl_matches[i + 1].start() if i + 1 < len(expl_matches) else len(expl_text)
        explanations[no] = expl_text[m.start():end].strip()

    answers = {}
    for line in table_text.splitlines():
        # 💡 실제 출제 프롬프트가 정답표에 요구하는 형식은 "1번 ⑤"인데(문제 출제
        # 예시 블록 참고), 이 정규식은 "1." / "1)" 형식만 받아들이고 있었다.
        # 그래서 이 앱이 직접 만든 정답표는 한 번도 여기 안 걸리고 늘 비어 있었다
        # — 재조합 기능의 정답표와 (아래) 문항별 영상의 정답 표시가 조용히 비던 원인.
        am = re.match(r"\s*(\d{1,2})\s*(?:번|[.\)])\s*(.+)", line)
        if am:
            answers[int(am.group(1))] = am.group(2).strip()

    return {"preamble": preamble, "problems": problems, "explanations": explanations, "answers": answers}


@app.post("/api/admin/questions", dependencies=[Depends(verify_admin)])
def save_question_admin(req: QuestionSaveReq):
    """출제본을 저장한다. id가 오면 새로 만들지 않고 그 출제본을 고친다.
    (자동 저장이 돌 때마다 사본이 쌓이지 않도록)"""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    title = req.title.strip() or "제목 없음"
    subject = normalize_subject(req.subject)

    if req.id.strip():
        ref = db.collection("questions").document(req.id.strip())
        if ref.get().exists:
            ref.set({"title": title, "content": req.content, "subject": subject, "updated_at": now}, merge=True)
            sync_knowledge_from_source(f"qbank_{req.id.strip()}", f"[출제] {title}", req.content, subject, "question_bank")
            return {"success": True, "id": req.id.strip(), "updated": True}

    return {"success": True, "id": store_question_bank(title, req.content, subject), "updated": False}


def store_question_bank(title: str, content: str, subject: str) -> str:
    """출제본을 문제 보관함에 새로 넣고, AI 학습 자료에도 반영한다.
    화면에서 저장할 때와 작업(백그라운드 출제)이 끝났을 때 같은 길을 쓴다."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    subject = normalize_subject(subject)
    title = (title or "").strip() or "제목 없음"
    _, ref = db.collection("questions").add(
        {"title": title, "content": content, "subject": subject, "created_at": now}
    )
    sync_knowledge_from_source(f"qbank_{ref.id}", f"[출제] {title}", content, subject, "question_bank")
    return ref.id

@app.get("/api/admin/questions", dependencies=[Depends(verify_admin)])
def get_questions_admin(subject: str = ""):
    if db is None: return {"success": False, "questions": []}
    rows = [{"id": d.id, **d.to_dict()} for d in db.collection("questions").order_by("created_at", direction=firestore.Query.DESCENDING).stream()]
    if subject:
        subj = normalize_subject(subject)
        rows = [r for r in rows if normalize_subject(r.get("subject", "korean")) == subj]
    return {"success": True, "questions": rows}

@app.delete("/api/admin/questions/{q_id}", dependencies=[Depends(verify_admin)])
def delete_question_admin(q_id: str):
    if db:
        db.collection("questions").document(q_id).delete()
        delete_synced_knowledge(f"qbank_{q_id}")
    return {"success": True}


@app.get("/api/admin/questions/{q_id}/parsed", dependencies=[Depends(verify_admin)])
def get_parsed_question_bank(q_id: str):
    """이 출제본 안에 문항이 몇 번까지 있는지, 각 문항이 무슨 내용인지 보여준다 —
    재조합할 때 몇 번 문항을 가져올지 고르는 화면에서 쓴다."""
    if db is None:
        return {"success": False}
    doc = db.collection("questions").document(q_id).get()
    if not doc.exists:
        return {"success": False, "detail": "존재하지 않는 자료입니다."}
    data = doc.to_dict()
    parsed = parse_question_bank_content(data.get("content", ""))
    problems = [{"no": no, "text": text} for no, text in sorted(parsed["problems"].items())]
    return {"success": True, "title": data.get("title", ""), "subject": data.get("subject", "korean"),
            "preamble": parsed["preamble"], "problems": problems}


class RecombineSource(BaseModel):
    id: str
    numbers: list = []


class RecombineReq(BaseModel):
    sources: list  # [{"id": "...", "numbers": [1,3,5]}]


@app.post("/api/admin/questions/recombine", dependencies=[Depends(verify_admin)])
async def recombine_questions(req: RecombineReq):
    """무작위로 새로 뽑는 게 아니라, 원장님이 이미 저장해둔 여러 출제본에서
    원하는 문항 번호만 골라 한 편으로 다시 엮는다."""
    if db is None:
        return {"success": False, "detail": "DB 오류"}
    if not req.sources:
        return {"success": False, "detail": "재조합할 자료를 선택하세요."}

    parts_body, parts_expl, parts_table = [], [], []
    cursor = 1

    for src in req.sources:
        sid = str((src or {}).get("id", "")).strip()
        try:
            numbers = sorted(set(int(n) for n in (src or {}).get("numbers") or []))
        except (TypeError, ValueError):
            numbers = []
        if not sid or not numbers:
            continue
        doc = await asyncio.to_thread(lambda sid=sid: db.collection("questions").document(sid).get())
        if not doc.exists:
            continue
        data = doc.to_dict()
        parsed = parse_question_bank_content(data.get("content", ""))
        src_title = data.get("title", "제목 없음")

        picked_here = [n for n in numbers if n in parsed["problems"]]
        if not picked_here:
            continue

        if parsed["preamble"]:
            parts_body.append(f"[{src_title}에서 가져온 지문]\n{parsed['preamble']}")

        for n in picked_here:
            parts_body.append(re.sub(r"^\d{1,2}\.", f"{cursor}.", parsed["problems"][n], count=1))
            if n in parsed["explanations"]:
                parts_expl.append(re.sub(r"^\d{1,2}\.", f"{cursor}.", parsed["explanations"][n], count=1))
            if n in parsed["answers"]:
                parts_table.append(f"{cursor}. {parsed['answers'][n]}")
            cursor += 1

    total_picked = cursor - 1
    if not total_picked:
        return {"success": False, "detail": "선택한 문항을 찾지 못했습니다."}

    content = "\n\n".join(parts_body)
    if parts_expl:
        content += "\n\n[정답 및 해설]\n" + "\n\n".join(parts_expl)
    if parts_table:
        content += "\n\n[정답표]\n" + "\n".join(parts_table)

    return {"success": True, "content": content, "count": total_picked}


# ═════════════════════════════════════════════════════════
# 상담 프로그램 (통합)
#   1) 성적 분석  → 수시/정시 비중 + 가능 대학 라인 + 맞춤 학습 프로그램
#   2) 학습 성향 검사 → 문제점 / 발전 가능성 / 개선점
#   3) 학생부 정성 평가
#   4) 개인별 학습 기록·점수 누적
#   네 가지가 학생 한 명의 '상담 카드' 하나에 모두 쌓인다.
# ═════════════════════════════════════════════════════════

# ── 학습 성향 검사 ─────────────────────────────────────
#   과목마다 공부하는 방식이 달라서 한 벌로는 잡히지 않는다.
#   국어·수학·영어 검사지는 그 과목을 '어떻게 읽고·풀고·익히는지'만 묻고,
#   동기·계획·집중·시험 불안처럼 과목과 무관한 것은 모두 학습 태도 점검으로 모았다.
#   과목 검사지끼리는 마지막 두 축(실전 운용·복습 방식)만 이름을 맞춰 견줄 수 있게 했다.
#   모두 7축 × 4문항 = 28문항, 5점 척도. reverse는 뒤집어 채점한다.
#   💡 version — 문항을 바꾸면 올린다. 예전 판으로 낸 답안을 새 문항 글에
#      잘못 짝지어 분석하지 않도록 제출 때 함께 저장한다.
TENDENCY_VERSION = 2


def _axes(items):
    return [{"key": k, "name": n, "desc": d} for k, n, d in items]


def _q(items):
    """(축, 문항, 역채점여부) 목록에 번호를 매긴다."""
    out = []
    for i, it in enumerate(items):
        axis, text = it[0], it[1]
        rev = len(it) > 2 and it[2]
        d = {"id": i + 1, "axis": axis, "text": text}
        if rev:
            d["reverse"] = True
        out.append(d)
    return out


TENDENCY_SETS = {
    "korean": {
        "key": "korean", "name": "국어 학습 성향", "icon": "📖", "version": TENDENCY_VERSION,
        "desc": "비문학·문학·어휘·문법을 어떻게 읽고 푸는지 봅니다",
        "axes": _axes([
            ("nonfiction", "비문학 독해",    "글의 구조와 핵심 정보를 잡으며 읽는가"),
            ("literature", "문학 감상",      "작품의 정서·시점·표현을 근거로 읽는가"),
            ("vocab",      "어휘·개념어",    "낱말과 개념어의 뜻을 정확히 아는가"),
            ("grammar",    "문법 이해",      "말의 규칙을 원리로 이해하는가"),
            ("choice",     "발문·선지 판단", "묻는 것을 정확히 읽고 근거로 고르는가"),
            ("exam",       "국어 실전 운용", "시간과 푸는 순서를 스스로 운용하는가"),
            ("study",      "국어 복습 방식", "지문과 오답을 근거 중심으로 되짚는가"),
        ]),
        "analysis_hint": "비문학 독해, 문학 감상, 어휘, 문법, 선지 판단, 시간 운용, 지문 복습처럼 "
                         "국어 공부의 구체적 장면과 연결지어 쓰세요. 예: '지문 읽기 전 발문 먼저 읽기'.",
        "questions": _q([
            ("nonfiction", "비문학 지문을 읽으며 문단마다 핵심 내용을 한두 마디로 정리한다."),
            ("nonfiction", "글이 대조·인과·분류·문제-해결 중 어떤 구조인지 의식하며 읽는다."),
            ("nonfiction", "과학·기술 지문처럼 낯선 분야가 나오면 읽기도 전에 겁부터 난다.", True),
            ("nonfiction", "지문에 나온 개념이나 수치 사이의 관계를 그림이나 표로 정리할 수 있다."),
            ("literature", "시를 읽으면 화자의 처지와 정서를 시어와 표현을 근거로 짚을 수 있다."),
            ("literature", "소설을 읽을 때 서술자의 시점과 인물 간의 갈등 구조를 파악한다."),
            ("literature", "문학 문제는 근거보다 '느낌'으로 고르는 편이다.", True),
            ("literature", "처음 보는 고전 시가나 고전 소설도 내용을 대략 따라갈 수 있다."),
            ("vocab", "지문 속 한자어나 개념어의 뜻을 정확히 몰라 흐름이 끊길 때가 많다.", True),
            ("vocab", "모르는 어휘가 나오면 문맥으로 짐작한 뒤 사전으로 확인한다."),
            ("vocab", "'반면에·요컨대·이를테면' 같은 접속 표현이 글 흐름에서 하는 역할을 안다."),
            ("vocab", "문학 개념어(반어, 역설, 감정이입 등)를 예와 함께 설명할 수 있다."),
            ("grammar", "음운 변동이나 품사 같은 문법 개념을 외우기보다 원리로 이해한다."),
            ("grammar", "문법 문제가 나오면 일단 찍거나 맨 뒤로 미룬다.", True),
            ("grammar", "문장 성분이나 겹문장(안은문장·이어진문장)을 분석할 수 있다."),
            ("grammar", "문법 문제의 <보기> 설명을 실제 예시에 적용해 판단할 수 있다."),
            ("choice", "지문을 읽기 전에 발문을 먼저 보고 무엇을 찾아야 할지 확인한다."),
            ("choice", "'적절한 것'과 '적절하지 않은 것'을 헷갈려 틀린 적이 많다.", True),
            ("choice", "선지를 지울 때 지문의 어느 문장이 근거인지 짚어 가며 지운다."),
            ("choice", "<보기>가 있는 문제는 <보기>의 관점을 지문에 대입해 판단한다."),
            ("exam", "국어 시험에서 영역별로 쓸 시간을 정해 두고 그대로 지킨다."),
            ("exam", "한 지문에 시간을 너무 써서 마지막 지문을 못 푼 적이 있다.", True),
            ("exam", "나에게 맞는 영역 풀이 순서(예: 문법→문학→비문학)를 정해 두었다."),
            ("exam", "어려운 지문은 표시해 두고 넘겼다가 돌아와 푼다."),
            ("study", "틀린 문제는 정답의 근거 문장을 지문에서 직접 찾아 확인한다."),
            ("study", "해설을 읽고 '아, 그렇구나' 하고 넘어가는 편이다.", True),
            ("study", "푼 지문을 다시 읽으며 글의 구조와 요지를 복기한다."),
            ("study", "기출문제를 풀고 자주 나오는 문제 유형과 함정을 정리해 둔다."),
        ]),
    },

    "math": {
        "key": "math", "name": "수학 학습 성향", "icon": "🔢", "version": TENDENCY_VERSION,
        "desc": "개념·계산·문제 해석·풀이 전략을 어떻게 다루는지 봅니다",
        "axes": _axes([
            ("concept",  "개념 이해",       "정의와 원리를 이해하고 설명할 수 있는가"),
            ("calc",     "계산 정확성",     "계산을 빠르고 정확하게 처리하는가"),
            ("interpret", "문제 해석",      "조건을 빠짐없이 읽고 수식으로 옮기는가"),
            ("strategy", "풀이 전략",       "막혔을 때 접근법을 찾아내는가"),
            ("writing",  "풀이 서술",       "풀이를 논리적으로 적어 내는가"),
            ("exam",     "수학 실전 운용",  "시간·검산·문항 선택을 운용하는가"),
            ("study",    "수학 복습 방식",  "틀린 문제를 스스로 다시 풀어 내 것으로 만드는가"),
        ]),
        "analysis_hint": "개념 이해, 계산 실수, 조건 해석, 풀이 발상, 서술형 풀이, 시간 배분과 검산, "
                         "오답 재풀이처럼 수학 공부의 구체적 장면과 연결지어 쓰세요. "
                         "예: '오답은 해설을 덮고 다음 날 백지에 다시 풀기'.",
        "questions": _q([
            ("concept", "공식을 외우기 전에 그 공식이 왜 성립하는지 따져 본다."),
            ("concept", "교과서의 정의(예: 함수, 극한)를 내 말로 설명할 수 있다."),
            ("concept", "개념 설명은 건너뛰고 바로 문제부터 푸는 편이다.", True),
            ("concept", "새 단원을 배우면 이전 단원 개념과 어떻게 이어지는지 생각해 본다."),
            ("calc", "부호, 괄호, 옮겨 적기에서 실수가 잦다.", True),
            ("calc", "분수·지수·근호가 섞인 계산도 막힘없이 처리한다."),
            ("calc", "계산을 마치면 대입하거나 다른 방법으로 답을 확인한다."),
            ("calc", "계산이 길어지면 줄을 맞춰 정리하며 쓴다."),
            ("interpret", "문제를 읽고 주어진 조건과 구하는 것을 먼저 표시한다."),
            ("interpret", "문장으로 된 조건을 식이나 그래프로 옮길 수 있다."),
            ("interpret", "조건 하나를 빠뜨리고 풀어서 틀리는 경우가 많다.", True),
            ("interpret", "그림·표·그래프를 직접 그려 조건을 정리해 본다."),
            ("strategy", "처음 보는 유형도 아는 개념을 떠올려 접근 방법을 찾는다."),
            ("strategy", "막히면 5분도 안 돼 해설을 펴 본다.", True),
            ("strategy", "한 문제를 여러 방법(대수·그래프·도형)으로 풀어 본다."),
            ("strategy", "어려운 문제를 작은 단계로 쪼개거나 특수한 경우부터 따져 본다."),
            ("writing", "풀이 과정을 한 줄씩 논리 순서대로 적는다."),
            ("writing", "답만 맞으면 풀이는 대충 써도 된다고 생각한다.", True),
            ("writing", "서술형에서 어떤 개념·공식을 썼는지 근거를 밝혀 적는다."),
            ("writing", "내 풀이를 다른 사람이 읽어도 따라올 수 있게 쓴다."),
            ("exam", "수학 시험에서 문항별 시간 배분 기준을 정해 두었다."),
            ("exam", "앞쪽 어려운 문제에 매달리다 쉬운 문제를 놓친 적이 있다.", True),
            ("exam", "검산할 시간을 남겨 두고 푼다."),
            ("exam", "시험지를 받으면 풀 문제와 나중에 볼 문제를 빠르게 가른다."),
            ("study", "틀린 문제는 해설을 덮고 며칠 뒤 다시 처음부터 풀어 본다."),
            ("study", "틀린 이유를 개념 부족·조건 누락·계산 실수로 나눠 기록한다."),
            ("study", "같은 문제집을 한 번 풀고 나면 다시 보지 않는다.", True),
            ("study", "자주 틀리는 유형을 모아 비슷한 문제로 다시 연습한다."),
        ]),
    },

    "english": {
        "key": "english", "name": "영어 학습 성향", "icon": "🔤", "version": TENDENCY_VERSION,
        "desc": "어휘·구문·독해·듣기·쓰기를 어떻게 익히고 푸는지 봅니다",
        "axes": _axes([
            ("vocab",     "어휘 학습",       "단어를 뜻·쓰임·다의어까지 익히는가"),
            ("syntax",    "문법·구문 해석",  "긴 문장의 구조를 분석해 정확히 해석하는가"),
            ("reading",   "독해 전략",       "주제·흐름·유형별 단서를 잡으며 읽는가"),
            ("listening", "듣기",            "끝까지 듣고 핵심 정보를 잡는가"),
            ("writing",   "영작·서술형",     "문법에 맞게 문장을 직접 써내는가"),
            ("exam",      "영어 실전 운용",  "시간과 유형별 풀이 순서를 운용하는가"),
            ("study",     "영어 복습 방식",  "지문과 오답을 해석·근거 중심으로 되짚는가"),
        ]),
        "analysis_hint": "단어 암기법, 구문 분석, 주제·빈칸·순서·삽입 같은 독해 유형, 듣기, 영작·서술형, "
                         "시간 배분, 지문 복습처럼 영어 공부의 구체적 장면과 연결지어 쓰세요. "
                         "예: '틀린 지문은 끊어 읽기 표시 후 직독직해 다시 하기'.",
        "questions": _q([
            ("vocab", "단어를 외울 때 예문이나 쓰임과 함께 익힌다."),
            ("vocab", "단어장의 첫 번째 뜻만 외우고 넘어간다.", True),
            ("vocab", "외운 단어를 며칠 간격을 두고 반복해서 다시 확인한다."),
            ("vocab", "지문에서 모르는 단어를 만나도 앞뒤 문맥으로 뜻을 짐작해 본다."),
            ("syntax", "긴 문장은 주어와 동사를 먼저 찾아 문장 구조를 파악한다."),
            ("syntax", "관계사절·분사구문이 나오면 어디까지가 한 덩어리인지 구분할 수 있다."),
            ("syntax", "단어 뜻을 이어 붙여 대충 해석하는 편이다.", True),
            ("syntax", "문법 규칙을 외우는 데서 그치지 않고 독해 문장에 적용해 본다."),
            ("reading", "지문을 읽으며 글의 주제나 요지가 드러나는 문장을 찾는다."),
            ("reading", "However·Therefore 같은 연결어를 보고 글의 흐름이 바뀌는 지점을 잡는다."),
            ("reading", "빈칸·순서·문장 삽입 문제는 근거 없이 감으로 고르는 편이다.", True),
            ("reading", "선택지를 고를 때 지문 속 근거 문장과 대조해 확인한다."),
            ("listening", "듣기 문제를 풀기 전에 지시문과 선택지를 먼저 훑어본다."),
            ("listening", "한 단어를 놓치면 당황해서 뒷부분까지 놓친다.", True),
            ("listening", "들으면서 숫자·장소·이유 같은 핵심 정보를 메모한다."),
            ("listening", "평소에 영어 음성(영상·팟캐스트 등)을 꾸준히 듣는다."),
            ("writing", "배운 문법과 표현을 써서 내 문장을 직접 만들어 본다."),
            ("writing", "영작을 하면 시제·수 일치 같은 기본 문법을 자주 틀린다.", True),
            ("writing", "서술형 문제에서 조건(단어 수, 주어진 단어 활용 등)을 꼼꼼히 지킨다."),
            ("writing", "쓴 문장을 다시 읽으며 문법 오류를 스스로 고친다."),
            ("exam", "영어 시험에서 유형별로 쓸 시간과 푸는 순서를 정해 두었다."),
            ("exam", "고난도 지문에 매달리다 시간이 부족해진 적이 많다.", True),
            ("exam", "어려운 문항은 표시해 두고 넘겼다가 돌아와 푼다."),
            ("exam", "시험 전에 본문·교과서 지문의 핵심 문장을 따로 정리해 둔다."),
            ("study", "틀린 지문은 한 문장씩 다시 해석하며 어디서 오해했는지 찾는다."),
            ("study", "정답 해설만 확인하고 지문은 다시 읽지 않는다.", True),
            ("study", "틀린 이유를 어휘·구문·논리 흐름 중 무엇이 문제였는지 나눠 본다."),
            ("study", "복습한 지문에서 새로 알게 된 단어와 구문을 따로 모아 둔다."),
        ]),
    },

    "attitude": {
        "key": "attitude", "name": "학습 태도 점검", "icon": "🧭", "version": TENDENCY_VERSION,
        "desc": "과목과 무관하게 공부하는 마음가짐과 습관 전반을 봅니다",
        "axes": _axes([
            ("motive",     "학습 동기",       "공부할 이유가 스스로 분명한가"),
            ("plan",       "계획·시간관리",   "계획을 세우고 지켜내는가"),
            ("focus",      "집중·환경 관리",  "방해를 끊고 몰입할 여건을 만드는가"),
            ("diligence",  "수업·과제 성실성", "수업과 과제를 제때 제대로 해내는가"),
            ("selfdrive",  "자기주도성",      "스스로 정하고 모르는 것을 해결하는가"),
            ("meta",       "메타인지·자기점검", "아는 것과 모르는 것을 정직하게 가려내는가"),
            ("resilience", "정서·회복력",     "긴장과 실패를 다스리고 다시 일어서는가"),
        ]),
        "analysis_hint": "",
        "questions": _q([
            ("motive", "공부를 '왜' 하는지 스스로 납득이 되어 있다."),
            ("motive", "목표하는 진로나 대학이 있어서 공부할 이유가 분명하다."),
            ("motive", "누가 시키지 않으면 공부를 시작하지 않는다.", True),
            ("motive", "성적과 별개로 새로 알게 되는 것 자체에서 재미를 느낀다."),
            ("plan", "하루 또는 일주일 단위로 공부 계획을 세우고 기록한다."),
            ("plan", "미루다가 마감이나 시험 직전에 몰아서 하는 편이다.", True),
            ("plan", "시험 2~3주 전부터 과목별 일정을 나눠 준비한다."),
            ("plan", "계획이 어긋나면 그날 안에 다시 조정한다."),
            ("focus", "한번 앉으면 50분 이상 흐름이 끊기지 않고 공부한다."),
            ("focus", "공부 중 휴대폰 알림이 오면 바로 확인하게 된다.", True),
            ("focus", "공부를 시작하기 전에 책상과 주변을 정리한다."),
            ("focus", "내가 집중이 잘 되는 시간대와 장소를 알고 활용한다."),
            ("diligence", "수업에 늦지 않고 준비물과 교재를 빠뜨리지 않는다."),
            ("diligence", "수업 중 딴생각을 하거나 조는 때가 있다.", True),
            ("diligence", "과제를 기한 안에, 대충이 아니라 성의 있게 해낸다."),
            ("diligence", "돌려받은 과제나 선생님의 지적을 다음에 반영한다."),
            ("selfdrive", "오늘 무엇을 공부할지 스스로 정한다."),
            ("selfdrive", "모르는 것이 생기면 그날 안에 찾아보거나 질문해서 해결한다."),
            ("selfdrive", "수업 시간에 이해가 안 돼도 질문하지 않고 넘어간다.", True),
            ("selfdrive", "공부 방법이 안 맞는다 싶으면 스스로 바꿔 본다."),
            ("meta", "공부를 마치면 오늘 무엇을 알게 됐고 무엇을 아직 모르는지 정리한다."),
            ("meta", "모르면서도 아는 척하고 넘어갈 때가 있다.", True),
            ("meta", "시험 결과가 나오면 원인을 구체적으로 짚어 낼 수 있다."),
            ("meta", "공부한 시간을 부풀리지 않고 실제로 한 만큼 센다."),
            ("resilience", "시험 때 긴장해서 아는 문제도 틀린 적이 많다.", True),
            ("resilience", "성적이 기대보다 낮아도 며칠 안에 마음을 추스르고 다시 시작한다."),
            ("resilience", "어렵다 싶으면 금방 포기하는 편이다.", True),
            ("resilience", "오래 걸리는 목표도 꾸준히 밀고 나간다."),
        ]),
    },
}

DEFAULT_TENDENCY_SET = "korean"

# 💡 기존 4종(과목별 성향)은 '공통'으로 두고, 원장님이 주신 학교급·영역별 진단
#    설문지 16종(초등·중등·고등·재수N수 × 국어·수학·영어·학습태도, 각 27문항)을 함께 싣는다.
#    학년이 다르면 물어볼 것도 달라서, 화면에서는 학교급으로 묶어 고르게 한다.
for _k, _s in TENDENCY_SETS.items():
    _s.setdefault("stage", "common")
    _s.setdefault("stage_name", "공통")
    _s.setdefault("subject", _k)

try:
    from diagnostic_sets import DIAGNOSTIC_SETS
    TENDENCY_SETS.update(DIAGNOSTIC_SETS)
except Exception as _e:   # 진단 설문지 파일이 없어도 나머지 기능은 그대로 돌아가야 한다
    print("진단 설문지를 불러오지 못했습니다:", _e)

STAGE_ORDER = ["common", "elem", "mid", "high", "repeat"]


def get_tendency_set(key: str) -> dict:
    return TENDENCY_SETS.get(str(key or "").strip(), TENDENCY_SETS[DEFAULT_TENDENCY_SET])


def tendency_weak_items(set_key: str, answers: dict, limit: int = 6) -> list:
    """가장 낮게 답한 문항들 — 축 점수만으로는 안 보이는 '무엇이 약한지'를 짚어준다."""
    tset = get_tendency_set(set_key)
    axis_names = {a["key"]: a["name"] for a in tset["axes"]}
    rows = []
    for q in tset["questions"]:
        raw = (answers or {}).get(str(q["id"]), (answers or {}).get(q["id"]))
        try:
            v = int(raw)
        except (TypeError, ValueError):
            continue
        v = max(1, min(5, v))
        if q.get("reverse"):
            v = 6 - v
        rows.append({"id": q["id"], "text": q["text"], "score": v,
                     "axis": q["axis"], "axis_name": axis_names.get(q["axis"], "")})
    rows.sort(key=lambda r: (r["score"], r["id"]))
    return [r for r in rows if r["score"] <= 3][:limit]


# 예전 코드가 쓰던 이름 — 국어 검사지를 가리킨다
TENDENCY_AXES = TENDENCY_SETS["korean"]["axes"]
TENDENCY_QUESTIONS = TENDENCY_SETS["korean"]["questions"]


def score_tendency(answers: dict, set_key: str = DEFAULT_TENDENCY_SET) -> list:
    """문항 응답(1~5)을 축별 0~100점으로 환산."""
    tset = get_tendency_set(set_key)
    axes, questions = tset["axes"], tset["questions"]
    buckets = {a["key"]: [] for a in axes}
    for q in questions:
        raw = answers.get(str(q["id"]), answers.get(q["id"]))
        try:
            v = int(raw)
        except (TypeError, ValueError):
            continue
        v = max(1, min(5, v))
        if q.get("reverse"):
            v = 6 - v
        buckets[q["axis"]].append(v)

    out = []
    for axis in axes:
        vals = buckets[axis["key"]]
        pct = round((sum(vals) / len(vals) - 1) / 4 * 100) if vals else 0
        out.append({**axis, "score": pct, "answered": len(vals)})
    return out


# ── 대학 라인 기준표 ────────────────────────────────────
# 실제 입결은 해마다 바뀌므로 AI에게 지어내게 하지 않고, 원장님이 직접
# 고치는 기준표를 근거로 삼는다. 아래는 초기값일 뿐이며 관리자 화면에서 수정 가능.
DEFAULT_ADMISSION_TABLE = {
    "susi": [
        {"upto": 1.3, "tier": "최상위권", "examples": "서울대 · 연세대 · 고려대"},
        {"upto": 1.8, "tier": "상위권",   "examples": "서강대 · 성균관대 · 한양대 · 중앙대 · 경희대"},
        {"upto": 2.4, "tier": "중상위권", "examples": "한국외대 · 서울시립대 · 건국대 · 동국대 · 홍익대"},
        {"upto": 3.0, "tier": "중위권",   "examples": "숙명여대 · 국민대 · 숭실대 · 세종대 · 인하대 · 아주대"},
        {"upto": 4.0, "tier": "중하위권", "examples": "광운대 · 명지대 · 가천대 · 단국대 · 경기권 대학"},
        {"upto": 5.0, "tier": "하위권",   "examples": "경기·인천권 대학 · 지방 거점 국립대"},
        {"upto": 9.0, "tier": "기초 재정비 구간", "examples": "지방 사립대 · 전문대 (성적 향상이 최우선)"},
    ],
    "jeongsi": [
        {"from_pct": 96, "tier": "최상위권", "examples": "서울대 · 연세대 · 고려대"},
        {"from_pct": 92, "tier": "상위권",   "examples": "서강대 · 성균관대 · 한양대 · 중앙대 · 경희대"},
        {"from_pct": 86, "tier": "중상위권", "examples": "한국외대 · 서울시립대 · 건국대 · 동국대 · 홍익대"},
        {"from_pct": 78, "tier": "중위권",   "examples": "숭실대 · 국민대 · 세종대 · 인하대 · 아주대"},
        {"from_pct": 65, "tier": "중하위권", "examples": "광운대 · 명지대 · 가천대 · 단국대 · 경기권 대학"},
        {"from_pct": 50, "tier": "하위권",   "examples": "경기·인천권 대학 · 지방 거점 국립대"},
        {"from_pct": 0,  "tier": "기초 재정비 구간", "examples": "지방 사립대 · 전문대 (성적 향상이 최우선)"},
    ],
    "scale": "9",
    "note": "학원 자체 기준표입니다. 실제 입시 결과에 맞게 원장님이 직접 수정해 사용하세요.",
}


def load_admission_table() -> dict:
    if db is None:
        return DEFAULT_ADMISSION_TABLE
    try:
        doc = db.collection("settings").document("admission_table").get()
        if doc.exists:
            data = doc.to_dict() or {}
            if data.get("susi") and data.get("jeongsi"):
                data["scale"] = normalize_scale(data.get("scale") or "9")
                return data
    except Exception:
        pass
    return DEFAULT_ADMISSION_TABLE


# ── 내신 9등급제 ↔ 5등급제 환산 ───────────────────────
# 2025학년도 고1부터 내신이 5등급제로 바뀌어, 학년마다 등급 체계가 다르다.
# 두 체계는 '누적 비율'이 달라서 등급 숫자를 그대로 비교할 수 없다.
#   9등급제 누적: 4 / 11 / 23 / 40 / 60 / 77 / 89 / 96 / 100 (%)
#   5등급제 누적: 10 / 34 / 66 / 90 / 100 (%)
# 그래서 등급을 '그 등급 구간의 한가운데 백분율'로 바꾼 뒤,
# 상대 체계에서 같은 백분율이 몇 등급인지 되짚는 방식으로 환산한다.
GRADE_CUTS = {
    "9": [4, 11, 23, 40, 60, 77, 89, 96, 100],
    "5": [10, 34, 66, 90, 100],
}


def _band_midpoints(cuts):
    mids, prev = [], 0
    for c in cuts:
        mids.append((prev + c) / 2)
        prev = c
    return mids


GRADE_MIDS = {k: _band_midpoints(v) for k, v in GRADE_CUTS.items()}


def normalize_scale(value) -> str:
    """'9', 9, '9등급제' 무엇이 와도 '9' 또는 '5'로 정리한다. 기본은 9등급제."""
    s = str(value or "").strip()
    return "5" if s.startswith("5") else "9"


def _grade_to_pct(grade: float, scale: str) -> float:
    """등급(소수 가능) → 누적 백분율. 등급 사이는 직선으로 잇는다."""
    mids = GRADE_MIDS[scale]
    g = max(1.0, min(float(len(mids)), float(grade)))
    lo = int(g) - 1
    if lo >= len(mids) - 1:
        return mids[-1]
    frac = g - int(g)
    return mids[lo] + frac * (mids[lo + 1] - mids[lo])


def _pct_to_grade(pct: float, scale: str) -> float:
    """누적 백분율 → 등급(소수). _grade_to_pct의 역방향."""
    mids = GRADE_MIDS[scale]
    if pct <= mids[0]:
        return 1.0
    if pct >= mids[-1]:
        return float(len(mids))
    for i in range(len(mids) - 1):
        if mids[i] <= pct <= mids[i + 1]:
            span = mids[i + 1] - mids[i]
            frac = 0 if span == 0 else (pct - mids[i]) / span
            return round((i + 1) + frac, 2)
    return float(len(mids))


def pct_to_band(pct, scale: str):
    """석차백분율(상위 몇 %)을 등급으로. 등급 구간이 누적 비율로 정해져 있어
    이 변환은 근사가 아니라 정확하다.
    예) 상위 7.2% → 9등급제 2등급(4~11%), 5등급제 1등급(0~10%)"""
    v = _num(pct)
    if v is None:
        return None
    scale = normalize_scale(scale)
    v = max(0.0, min(100.0, v))
    for i, c in enumerate(GRADE_CUTS[scale]):
        if v <= c:
            return i + 1
    return len(GRADE_CUTS[scale])


def pct_to_grade_exact(pct, scale: str):
    """평균 석차백분율을 등급으로 바꾼다. 소수 등급이 나오도록 구간 안에서 비례 배분."""
    v = _num(pct)
    if v is None:
        return None
    scale = normalize_scale(scale)
    cuts = GRADE_CUTS[scale]
    v = max(0.0, min(100.0, v))
    # 등급 한가운데를 그 등급의 대표값으로 보고, 구간 안에서는 직선으로 잇는다.
    # 그래야 평균 백분율 4%가 1등급, 11%가 2등급처럼 자연스럽게 이어진다.
    mids = GRADE_MIDS[scale]
    if v <= mids[0]:
        return 1.0
    if v >= mids[-1]:
        return float(len(mids))
    for i in range(len(mids) - 1):
        if mids[i] <= v <= mids[i + 1]:
            span = mids[i + 1] - mids[i]
            frac = 0.0 if span <= 0 else (v - mids[i]) / span
            return round((i + 1) + frac, 2)
    return float(len(mids))


def convert_grade_scale(grade, frm, to):
    """등급 하나를 다른 체계로 환산한다. 같은 체계면 그대로 돌려준다."""
    g = _num(grade)
    if g is None:
        return None
    frm, to = normalize_scale(frm), normalize_scale(to)
    if frm == to:
        return round(g, 2)
    return round(_pct_to_grade(_grade_to_pct(g, frm), to), 2)


def convert_grade_band(grade, frm, to):
    """과목 하나의 정수 등급은 '몇~몇 등급'처럼 폭으로 보는 것이 정확하다.
    예) 9등급제 2등급(상위 4~11%)은 5등급제로 1~2등급에 걸친다."""
    g = _num(grade)
    if g is None:
        return None
    frm, to = normalize_scale(frm), normalize_scale(to)
    if frm == to:
        return {"low": int(g), "high": int(g), "text": f"{int(g)}등급"}

    idx = max(1, min(len(GRADE_CUTS[frm]), int(round(g))))
    lo_pct = 0 if idx == 1 else GRADE_CUTS[frm][idx - 2]
    hi_pct = GRADE_CUTS[frm][idx - 1]

    def band_of(pct):
        for i, c in enumerate(GRADE_CUTS[to]):
            if pct <= c:
                return i + 1
        return len(GRADE_CUTS[to])

    low = band_of(lo_pct + 0.01)
    high = band_of(max(lo_pct + 0.01, hi_pct - 0.01))
    text = f"{low}등급" if low == high else f"{low}~{high}등급"
    return {"low": low, "high": high, "text": text}


MAIN_SUBJECT_KEYWORDS = ("국어", "영어", "수학", "사회", "과학", "한국사", "문학", "독서", "화법", "언어", "미적분", "확률", "기하", "물리", "화학", "생명", "지구", "통합")


def _num(v, default=None):
    try:
        if v is None or v == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def summarize_naesin(rows: list, scale: str = "9") -> dict:
    """단위수 가중 평균 등급을 낸다. 단위수가 없으면 1로 본다."""
    scale = normalize_scale(scale)
    other = "5" if scale == "9" else "9"
    tot_w = tot_wg = 0.0
    main_w = main_wg = 0.0
    pct_w = pct_wp = 0.0
    pct_count = 0
    by_term = {}
    for r in rows or []:
        # 💡 석차백분율이 적혀 있으면 그것으로 등급을 구한다.
        #    백분율은 두 등급 체계의 누적 비율에 그대로 대응하므로
        #    9등급제↔5등급제 환산이 근사가 아니라 정확해진다.
        p = _num(r.get("pct"))
        g = pct_to_band(p, scale) if p is not None else _num(r.get("grade"))
        if g is None:
            continue
        w = _num(r.get("unit"), 1) or 1
        if p is not None:
            pct_w += w
            pct_wp += p * w
            pct_count += 1
        tot_w += w; tot_wg += g * w
        name = str(r.get("subject", ""))
        if any(k in name for k in MAIN_SUBJECT_KEYWORDS):
            main_w += w; main_wg += g * w
        term = str(r.get("term", "")).strip() or "기타"
        t = by_term.setdefault(term, {"w": 0.0, "wg": 0.0})
        t["w"] += w; t["wg"] += g * w

    terms = []
    for k, v in sorted(by_term.items()):
        if not v["w"]:
            continue
        a = round(v["wg"] / v["w"], 2)
        terms.append({"term": k, "avg": a, "avg_other": convert_grade_scale(a, scale, other)})

    avg = round(tot_wg / tot_w, 2) if tot_w else None
    main_avg = round(main_wg / main_w, 2) if main_w else None

    # 백분율이 적힌 과목이 있으면 가중 평균 백분율을 내고,
    # 그 백분율로 두 체계의 등급을 각각 정확히 산출한다.
    pct_avg = round(pct_wp / pct_w, 2) if pct_w else None
    avg9 = pct_to_grade_exact(pct_avg, "9") if pct_avg is not None else None
    avg5 = pct_to_grade_exact(pct_avg, "5") if pct_avg is not None else None
    all_by_pct = pct_count > 0 and pct_count == len([r for r in (rows or [])
                                                     if _num(r.get("pct")) is not None or _num(r.get("grade")) is not None])

    return {
        "avg": avg,
        "main_avg": main_avg,
        "pct_avg": pct_avg,
        "pct_count": pct_count,
        "avg_by_pct_9": avg9,
        "avg_by_pct_5": avg5,
        "exact": bool(all_by_pct),
        # 💡 2025학년도부터 내신이 5등급제로 바뀌어 학년마다 체계가 다르다.
        #    입력한 체계와 반대쪽 체계의 환산값을 항상 함께 내놓는다.
        "scale": scale,
        "other_scale": other,
        "avg_other": (avg5 if other == "5" else avg9) if all_by_pct else convert_grade_scale(avg, scale, other),
        "main_avg_other": convert_grade_scale(main_avg, scale, other),
        "total_units": round(tot_w, 1),
        "count": len([r for r in (rows or []) if _num(r.get("grade")) is not None]),
        "by_term": terms,
    }


# 수능·모의고사에서 절대평가로 치르는 과목 — 백분위가 나오지 않고 등급만 나온다.
ABSOLUTE_SUBJECTS = ("영어", "한국사", "제2외국어", "한문", "아랍어", "일본어", "중국어",
                     "독일어", "프랑스어", "스페인어", "러시아어", "베트남어")


def is_absolute_subject(name: str) -> bool:
    n = str(name or "").strip()
    return any(k in n for k in ABSOLUTE_SUBJECTS)


# ── 시험별 등급컷 ──────────────────────────────────────
#   모의고사는 회차마다 난이도가 달라 같은 원점수라도 등급이 다르다.
#   그래서 원장님이 회차별로 등급컷을 직접 넣고, 원점수를 그 컷에 비춰
#   등급을 뽑는다. 영어·한국사는 절대평가라 컷이 고정이다.
ABSOLUTE_DEFAULT_CUTS = [90, 80, 70, 60, 50, 40, 30, 20]   # 1~8등급컷, 나머지 9등급

# 탐구 과목 목록 — 2028 대입 개편으로 탐구가 통합사회·통합과학으로 바뀌므로
# 그 둘을 맨 앞에 두고, 현행 선택과목도 함께 남겨 둔다(재수생·기존 학년 대비).
EXAM_SUBJECTS = {
    "공통": ["국어", "수학", "영어", "한국사"],
    "사회탐구": ["통합사회", "생활과 윤리", "윤리와 사상", "한국지리", "세계지리",
                "동아시아사", "세계사", "경제", "정치와 법", "사회·문화"],
    "과학탐구": ["통합과학", "물리학I", "물리학II", "화학I", "화학II",
                "생명과학I", "생명과학II", "지구과학I", "지구과학II"],
    "기타": ["제2외국어/한문", "직업탐구"],
}

# 학생 계열 — 예체능 포함
TRACK_OPTIONS = ["미정", "인문", "자연", "예체능"]


@app.get("/api/admin/exam_subjects", dependencies=[Depends(verify_admin)])
def get_exam_subjects():
    return {"success": True, "groups": EXAM_SUBJECTS, "tracks": TRACK_OPTIONS,
            "absolute_default": ABSOLUTE_DEFAULT_CUTS}




def raw_to_grade(raw, cuts):
    """원점수를 등급컷에 비춰 등급으로 바꾼다. cuts는 1등급컷부터 내림차순."""
    v = _num(raw)
    if v is None or not cuts:
        return None
    clean = [c for c in (_num(x) for x in cuts) if c is not None]
    if not clean:
        return None
    for i, c in enumerate(clean):
        if v >= c:
            return i + 1
    return len(clean) + 1


def load_grade_cuts() -> list:
    if db is None:
        return []
    out = []
    for d in db.collection("grade_cuts").stream():
        out.append({"id": d.id, **(d.to_dict() or {})})
    out.sort(key=lambda x: str(x.get("date", "")), reverse=True)
    return out


def find_cut_set(exam_date: str):
    """모의고사 시행월(예 '2026-09')에 해당하는 등급컷 묶음을 찾는다."""
    key = str(exam_date or "").strip()
    if not key:
        return None
    for s in load_grade_cuts():
        if str(s.get("date", "")).strip() == key:
            return s
    return None


@app.get("/api/admin/grade_cuts", dependencies=[Depends(verify_admin)])
def get_grade_cuts():
    return {"success": True, "sets": load_grade_cuts(),
            "absolute_default": ABSOLUTE_DEFAULT_CUTS}


class GradeCutReq(BaseModel):
    id: str = ""
    name: str
    date: str
    subjects: list = None


@app.post("/api/admin/grade_cuts", dependencies=[Depends(verify_admin)])
def save_grade_cuts(req: GradeCutReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.name.strip()
    date = req.date.strip()
    if not name or not date:
        return {"success": False, "detail": "시험 이름과 시행월을 모두 입력해주세요."}

    subjects = []
    for s in (req.subjects or []):
        subj = str(s.get("subject", "")).strip()
        if not subj:
            continue
        cuts = [c for c in (_num(x) for x in (s.get("cuts") or [])) if c is not None]
        subjects.append({"subject": subj[:20], "cuts": cuts[:8],
                         "absolute": bool(is_absolute_subject(subj))})
    if not subjects:
        return {"success": False, "detail": "과목을 하나 이상 넣어주세요."}

    doc_id = sanitize_doc_id(req.id.strip() or date + "_" + name)
    db.collection("grade_cuts").document(doc_id).set({
        "name": name[:60], "date": date[:20], "subjects": subjects,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    return {"success": True, "id": doc_id, "sets": load_grade_cuts()}


class GradeCutDeleteReq(BaseModel):
    id: str


@app.post("/api/admin/grade_cuts/delete", dependencies=[Depends(verify_admin)])
def delete_grade_cuts(req: GradeCutDeleteReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    db.collection("grade_cuts").document(req.id).delete()
    return {"success": True, "sets": load_grade_cuts()}


def gst_percentile_sum(rel_rows) -> float:
    """국어+수학 백분위에 탐구(과목이 둘이면 평균) 백분위를 더한 값 — 정시
    배치표에서 흔히 '국수탐(평균) 백분위 합'으로 쓰는 기준. 국어·수학 중
    하나라도 없거나 탐구가 하나도 없으면 계산할 수 없어 None을 돌려준다.
    💡 성적표에서 뽑을 때 "국어(언어와매체)"처럼 선택과목을 괄호로 붙이므로
    정확히 "국어"/"수학"과 같은지가 아니라 그 글자로 시작하는지를 본다."""
    value, _missing = gst_percentile_sum_detail(rel_rows)
    return value


def subject_percentiles(rel_rows) -> dict:
    """상대평가 과목 백분위를 국어·수학·탐구(둘이면 평균) 셋으로 모은다.
    💡 대학마다 반영 과목 수가 달라(2과목·3과목) 합계를 미리 하나로 굳힐 수 없다.
       과목별 값을 그대로 들고 있다가, 대학이 정한 방식대로 그때그때 더한다."""
    def is_kor(name): return str(name or "").strip().startswith("국어")
    def is_math(name): return str(name or "").strip().startswith("수학")

    kor = next((_num(x.get("percentile")) for x in rel_rows if is_kor(x.get("subject"))), None)
    math = next((_num(x.get("percentile")) for x in rel_rows if is_math(x.get("subject"))), None)
    tamgu_rows = [x for x in rel_rows
                  if not is_kor(x.get("subject")) and not is_math(x.get("subject"))]
    tamgu_ps = [p for p in (_num(x.get("percentile")) for x in tamgu_rows) if p is not None]
    tamgu = round(sum(tamgu_ps) / len(tamgu_ps), 2) if tamgu_ps else None

    missing = []
    if kor is None:
        missing.append("국어 백분위" if any(is_kor(x.get("subject")) for x in rel_rows) else "국어")
    if math is None:
        missing.append("수학 백분위" if any(is_math(x.get("subject")) for x in rel_rows) else "수학")
    if tamgu is None:
        missing.append("탐구 백분위" if tamgu_rows else "탐구")
    return {"국어": kor, "수학": math, "탐구": tamgu, "missing": missing,
            "탐구_과목수": len(tamgu_ps)}


# 반영 과목을 적어둔 칸에서 읽어내는 말들
_REFLECT_WORDS = {"국어": ("국어", "국"), "수학": ("수학", "수"), "탐구": ("탐구", "탐", "사탐", "과탐")}


def parse_reflect_rule(text) -> dict:
    """대학이 어떤 과목을 몇 개 반영하는지 읽어낸다.

    '국어,수학'        → 그 두 과목만 더한다
    '국수탐'           → 셋 다 더한다
    '국수탐 중 상위 2' → 학생에게 유리한 두 과목을 골라 더한다
    비어 있으면        → 국수탐 셋 (지금까지 쓰던 기본값)
    """
    t = re.sub(r"\s+", "", str(text or ""))
    if not t:
        return {"mode": "fixed", "subjects": ["국어", "수학", "탐구"], "label": "국수탐"}

    top = re.search(r"상위\s*(\d)|택\s*(\d)|중\s*(\d)", t)
    named = [s for s, words in _REFLECT_WORDS.items() if any(w in t for w in words)]
    # '국수탐'처럼 붙여 적은 경우도 위에서 모두 잡힌다
    if top:
        n = int(next(g for g in top.groups() if g))
        pool = named or ["국어", "수학", "탐구"]
        n = max(1, min(n, len(pool)))
        return {"mode": "top", "count": n, "subjects": pool, "label": f"{'·'.join(pool)} 중 상위 {n}"}
    if named:
        return {"mode": "fixed", "subjects": named, "label": "+".join(named)}
    return {"mode": "fixed", "subjects": ["국어", "수학", "탐구"], "label": "국수탐"}


def reflected_percentile_sum(pcts: dict, rule: dict):
    """그 대학의 반영 방식대로 학생 백분위를 더한다. 못 구하면 (None, 빠진 과목)."""
    rule = rule or {"mode": "fixed", "subjects": ["국어", "수학", "탐구"]}
    pool = [s for s in rule.get("subjects") or [] if s in ("국어", "수학", "탐구")] or ["국어", "수학", "탐구"]
    have = {s: pcts.get(s) for s in pool}
    if rule.get("mode") == "top":
        n = max(1, min(int(rule.get("count") or len(pool)), len(pool)))
        vals = sorted((v for v in have.values() if v is not None), reverse=True)
        if len(vals) < n:
            return None, [f"{s} 백분위" for s, v in have.items() if v is None]
        return round(sum(vals[:n]), 2), []
    missing = [f"{s} 백분위" for s, v in have.items() if v is None]
    if missing:
        return None, missing
    return round(sum(have.values()), 2), []


def gst_percentile_sum_detail(rel_rows):
    """국수탐 셋을 더한 기본 합계 — 대학별 반영 방식을 모를 때 쓰는 기준값."""
    p = subject_percentiles(rel_rows)
    if p["missing"]:
        return None, p["missing"]
    return round(p["국어"] + p["수학"] + p["탐구"], 2), []


def summarize_mock(rows: list) -> dict:
    """가장 최근 시행월의 성적을 정리한다.
    💡 영어·한국사는 절대평가라 백분위가 없고 등급만 나온다. 이 과목들을
       상대평가 과목(국어·수학·탐구)과 섞어 평균을 내면 정시 판단이 어긋나므로,
       평균은 상대평가 과목만으로 내고 절대평가 과목은 등급을 따로 보여준다."""
    valid = [r for r in (rows or [])
             if _num(r.get("grade")) is not None or _num(r.get("percentile")) is not None
             or _num(r.get("raw")) is not None]
    if not valid:
        return {"avg": None, "pct_avg": None, "pct_sum_gst": None, "pct_sum_missing": ["모의고사 성적"],
                "pct_sum_date": None, "subject_pcts": {}, "latest": None, "count": 0,
                "by_date": [], "absolute": [], "abs_text": "", "raw_sum": None, "raw_text": ""}

    by_date = {}
    for r in valid:
        d = str(r.get("date", "")).strip() or "미상"
        by_date.setdefault(d, []).append(r)

    def block(rows_):
        rel = [x for x in rows_ if not is_absolute_subject(x.get("subject"))]
        absolute = [x for x in rows_ if is_absolute_subject(x.get("subject"))]
        gs = [_num(x.get("grade")) for x in rel if _num(x.get("grade")) is not None]
        ps = [_num(x.get("percentile")) for x in rel if _num(x.get("percentile")) is not None]
        # 💡 비상교육 자료처럼 '국수탐 원점수 합'으로 지원 가능선을 주는 자료가 있어
        #    상대평가 과목의 원점수 합계도 함께 낸다.
        raws = [_num(x.get("raw")) for x in rel if _num(x.get("raw")) is not None]
        abs_list = [{"subject": str(x.get("subject", "")).strip(),
                     "grade": _num(x.get("grade")), "raw": _num(x.get("raw"))}
                    for x in absolute if _num(x.get("grade")) is not None or _num(x.get("raw")) is not None]
        pct_sum, pct_sum_missing = gst_percentile_sum_detail(rel)
        subj_pcts = subject_percentiles(rel)
        return {
            "subject_pcts": {k: subj_pcts[k] for k in ("국어", "수학", "탐구")},
            "avg": round(sum(gs) / len(gs), 2) if gs else None,
            "pct_avg": round(sum(ps) / len(ps), 1) if ps else None,
            "pct_sum_gst": pct_sum,
            "pct_sum_missing": pct_sum_missing,
            "raw_sum": round(sum(raws), 1) if raws else None,
            "raw_count": len(raws),
            "rel_count": len(rel),
            "absolute": abs_list,
        }

    # 💡 '2026-9'와 '2026-10'을 글자 그대로 줄 세우면 '2026-10'이 앞에 와서
    #    9월이 최근으로 잡힌다(10·11·12월이 늘 밀려남). 월을 두 자리로 맞춰 센다.
    def date_key(d):
        m = re.match(r"^(\d{4})\D+(\d{1,2})", str(d or ""))
        return f"{m.group(1)}-{int(m.group(2)):02d}" if m else str(d or "")

    dates = sorted(by_date.keys(), key=date_key)
    trend = [{"date": d, **block(by_date[d])} for d in dates]
    latest = trend[-1] if trend else None
    absolute = latest["absolute"] if latest else []
    abs_text = " · ".join(f"{a['subject']} {int(a['grade']) if float(a['grade']).is_integer() else a['grade']}등급"
                          for a in absolute)
    raw_sum = latest["raw_sum"] if latest else None
    raw_text = (f"국·수·탐 원점수 합 {raw_sum}점 ({latest['raw_count']}과목)"
                if latest and raw_sum is not None else "")

    # 💡 가장 최근 회차에 국어·수학·탐구 중 하나라도 빠져 있으면 백분위 합을 못 구해
    #    정시 지원 가능 대학이 통째로 안 나온다. 그럴 땐 국수탐이 모두 갖춰진 가장
    #    최근 회차로 대신 계산하고, 어느 회차를 썼는지 함께 알려준다.
    pct_sum = latest["pct_sum_gst"] if latest else None
    pct_sum_missing = (latest.get("pct_sum_missing") or []) if latest else ["모의고사 성적"]
    pct_sum_date = latest["date"] if (latest and pct_sum is not None) else None
    subject_pcts_used = (latest.get("subject_pcts") or {}) if latest else {}
    if pct_sum is None:
        for older in reversed(trend[:-1]):
            if older.get("pct_sum_gst") is not None:
                pct_sum = older["pct_sum_gst"]
                pct_sum_date = older["date"]
                pct_sum_missing = []
                subject_pcts_used = older.get("subject_pcts") or {}
                break

    return {
        "avg": latest["avg"] if latest else None,
        "pct_avg": latest["pct_avg"] if latest else None,
        "pct_sum_gst": pct_sum,
        "pct_sum_missing": pct_sum_missing,
        "pct_sum_date": pct_sum_date,
        "subject_pcts": subject_pcts_used,
        "raw_sum": raw_sum,
        "raw_text": raw_text,
        "latest": latest["date"] if latest else None,
        "count": len(valid),
        "by_date": trend,
        "absolute": absolute,
        "abs_text": abs_text,
    }


def pick_tier(table: dict, naesin_avg, pct_avg, naesin_scale: str = "9") -> dict:
    """기준표는 9등급제나 5등급제 중 하나로 적혀 있다. 학생 내신이 다른 체계로
    입력되어 있으면 기준표 쪽 체계로 바꿔서 대본다.
    (그러지 않으면 5등급제 2.0등급이 9등급제 2.0등급 자리에 걸려 라인이 부풀려진다)"""
    out = {"susi": None, "jeongsi": None, "converted": None}
    table_scale = normalize_scale(table.get("scale") or "9")
    mine = naesin_avg
    if mine is not None and normalize_scale(naesin_scale) != table_scale:
        mine = convert_grade_scale(mine, naesin_scale, table_scale)
        out["converted"] = {"from": normalize_scale(naesin_scale), "to": table_scale, "value": mine}
    out["table_scale"] = table_scale
    if mine is not None:
        for row in table.get("susi", []):
            if mine <= _num(row.get("upto"), 99):
                out["susi"] = row
                break
    if pct_avg is not None:
        for row in table.get("jeongsi", []):
            if pct_avg >= _num(row.get("from_pct"), 0):
                out["jeongsi"] = row
                break
    return out


def judge_track(naesin_avg, mock_avg) -> dict:
    """내신과 모의고사 중 어느 쪽이 유리한지 숫자로 먼저 가른다."""
    if naesin_avg is None and mock_avg is None:
        return {"verdict": "판단 보류", "gap": None, "susi_weight": 50, "jeongsi_weight": 50,
                "reason": "내신과 모의고사 성적이 아직 입력되지 않았습니다."}
    if mock_avg is None:
        return {"verdict": "수시 우선(모의고사 미입력)", "gap": None, "susi_weight": 70, "jeongsi_weight": 30,
                "reason": "모의고사 성적이 없어 내신만으로 판단했습니다. 정시 판단을 위해 모의고사 성적을 입력해주세요."}
    if naesin_avg is None:
        return {"verdict": "정시 우선(내신 미입력)", "gap": None, "susi_weight": 30, "jeongsi_weight": 70,
                "reason": "내신 성적이 없어 모의고사만으로 판단했습니다. 수시 판단을 위해 내신 성적을 입력해주세요."}

    gap = round(naesin_avg - mock_avg, 2)   # 음수면 내신이 더 좋다(등급은 낮을수록 우수)
    if gap <= -1.0:
        v, sw = "수시 중심", 75
        reason = f"내신 평균({naesin_avg})이 모의고사 평균({mock_avg})보다 {abs(gap)}등급 앞섭니다. 학생부 기반 수시가 뚜렷하게 유리합니다."
    elif gap <= -0.4:
        v, sw = "수시 우세", 65
        reason = f"내신({naesin_avg})이 모의고사({mock_avg})보다 {abs(gap)}등급 좋습니다. 수시를 주력으로 두되 정시도 함께 준비해야 합니다."
    elif gap < 0.4:
        v, sw = "수시·정시 병행", 50
        reason = f"내신({naesin_avg})과 모의고사({mock_avg})의 차이가 {abs(gap)}등급으로 크지 않습니다. 어느 쪽도 버릴 수 없는 구간입니다."
    elif gap < 1.0:
        v, sw = "정시 우세", 35
        reason = f"모의고사({mock_avg})가 내신({naesin_avg})보다 {gap}등급 좋습니다. 정시를 주력으로 두되 수시 카드도 확보해야 합니다."
    else:
        v, sw = "정시 중심", 25
        reason = f"모의고사({mock_avg})가 내신({naesin_avg})보다 {gap}등급 앞섭니다. 수능 위주 정시가 뚜렷하게 유리합니다."
    return {"verdict": v, "gap": gap, "susi_weight": sw, "jeongsi_weight": 100 - sw, "reason": reason}


def judge_track_scaled(naesin_avg, mock_avg, naesin_scale: str = "9") -> dict:
    """모의고사는 늘 9등급이다. 내신이 5등급제면 9등급제 환산값으로 바꿔서 견준다.
    (5등급제 2등급을 9등급 2등급처럼 대면 '수시가 유리하다'는 판단이 부풀려진다)
    돌려주는 naesin_as9 는 견줄 때 쓴 내신 값이다."""
    scale = normalize_scale(naesin_scale)
    naesin9 = naesin_avg if scale == "9" else convert_grade_scale(naesin_avg, scale, "9")
    track = judge_track(naesin9, mock_avg)
    if scale != "9" and naesin_avg is not None and mock_avg is not None:
        track["reason"] = f"(내신 {naesin_avg}등급은 5등급제 → 9등급제 환산 {naesin9}등급으로 견줌) " + track["reason"]
    track["naesin_as9"] = naesin9
    return track


def counsel_ref(student_name: str):
    return db.collection("counsel").document(sanitize_doc_id(student_name))


def load_counsel(student_name: str) -> dict:
    if db is None:
        return {}
    doc = counsel_ref(student_name).get()
    return doc.to_dict() if doc.exists else {}


def _collect_tendencies(data: dict) -> dict:
    """검사지별 결과를 모은다. 예전에 저장된 국어 검사도 끌어온다."""
    out = dict(data.get("tendencies") or {})
    legacy = data.get("tendency")
    if legacy and "korean" not in out:
        legacy = dict(legacy)
        legacy.setdefault("set", "korean")
        legacy.setdefault("set_name", TENDENCY_SETS["korean"]["name"])
        out["korean"] = legacy
    return out


def build_counsel_view(student_name: str) -> dict:
    """상담 카드 한 장에 필요한 모든 계산을 끝낸 형태로 돌려준다."""
    data = load_counsel(student_name)
    scale = normalize_scale(data.get("naesin_scale"))
    naesin = summarize_naesin(data.get("naesin", []), scale)
    mock = summarize_mock(data.get("mock", []))
    table = load_admission_table()
    # 💡 2026-12-21: 5등급제 내신을 9등급 모의고사와 그대로 견주던 것을 환산해서 견주게 고쳤다
    track = judge_track_scaled(naesin["avg"], mock["avg"], scale)
    tiers = pick_tier(table, naesin["avg"], mock["pct_avg"], scale)

    logs = data.get("logs", [])
    scored = [l for l in logs if _num(l.get("score")) is not None and _num(l.get("max_score")) not in (None, 0)]
    log_avg = round(sum(_num(l["score"]) / _num(l["max_score"]) * 100 for l in scored) / len(scored), 1) if scored else None

    # 과목 하나하나에도 반대 체계 환산을 달아준다
    other = "5" if scale == "9" else "9"
    naesin_rows = []
    for r in data.get("naesin", []):
        row = dict(r)
        p = _num(r.get("pct"))
        if p is not None:
            # 백분율이 있으면 두 체계 모두 정확한 정수 등급이 나온다
            row["grade_from_pct"] = pct_to_band(p, scale)
            row["grade_other"] = f"{pct_to_band(p, other)}등급"
            row["exact"] = True
        else:
            band = convert_grade_band(r.get("grade"), scale, other)
            row["grade_other"] = band["text"] if band else ""
            row["exact"] = False
        naesin_rows.append(row)

    result = {
        "student_name": student_name,
        "profile": data.get("profile", {}),
        "naesin_scale": scale,
        "naesin_rows": naesin_rows,
        "mock_rows": data.get("mock", []),
        "naesin": naesin,
        "mock": mock,
        "track": track,
        "tiers": tiers,
        "table_note": table.get("note", ""),
        "tendency": data.get("tendency"),
        "tendencies": _collect_tendencies(data),
        "record_text": data.get("record_text", ""),
        "record_eval": data.get("record_eval", ""),
        "record_eval_at": data.get("record_eval_at", ""),
        "record_facts": data.get("record_facts") or None,
        "analysis": data.get("analysis"),
        "summary": data.get("summary"),
        "logs": logs,
        "log_avg": log_avg,
        "memos": data.get("memos", []),
        "updated_at": data.get("updated_at", ""),
    }
    result["target_gap"] = build_target_gap(result)
    return result


def fmt_grade_block(view: dict) -> str:
    n, m, t = view["naesin"], view["mock"], view["track"]
    scale_txt = f"{n.get('scale', '9')}등급제"
    other_txt = f"{n.get('other_scale', '5')}등급제"
    conv = ""
    if n.get("avg") is not None and n.get("avg_other") is not None:
        how = "석차백분율로 정확히 환산" if n.get("exact") else "등급 구간의 중앙값으로 환산(근사)"
        conv = f" / {other_txt} 환산 {n['avg_other']}등급 ({how})"
    if n.get("pct_avg") is not None:
        conv += f" / 평균 석차백분율 상위 {n['pct_avg']}%"
    lines = [
        f"- 내신 등급 체계: {scale_txt} (2025학년도 고1부터 5등급제로 바뀌어 학년마다 체계가 다름)",
        f"- 내신 평균 등급: {n['avg'] if n['avg'] is not None else '미입력'}{conv} (주요과목 {n['main_avg'] if n['main_avg'] is not None else '-'}, 반영 {n['count']}과목)",
        f"- 학기별 내신: " + (", ".join(f"{x['term']} {x['avg']}등급" for x in n["by_term"]) or "미입력"),
        f"- 모의고사 최근({m['latest'] or '-'}) 상대평가 과목(국어·수학·탐구) 평균 등급: {m['avg'] if m['avg'] is not None else '미입력'}, 평균 백분위: {m['pct_avg'] if m['pct_avg'] is not None else '-'}",
        f"- 절대평가 과목(영어·한국사 등): {m.get('abs_text') or '미입력'} (백분위가 없고 등급만 나오는 과목이므로 위 평균에는 넣지 않았음)",
        f"- 원점수: {m.get('raw_text') or '미입력'}",
        f"- 모의고사 추이: " + (", ".join(f"{x['date']} {x['avg']}등급" for x in m["by_date"] if x["avg"] is not None) or "미입력"),
        f"- 내신·모의 격차 판정: {t['verdict']} ({t['reason']})",
    ]
    susi, jeongsi = view["tiers"]["susi"], view["tiers"]["jeongsi"]
    conv = view["tiers"].get("converted")
    if susi:
        base = f" (기준표는 {view['tiers'].get('table_scale', '9')}등급제 기준"
        base += f", 학생 내신을 {conv['value']}등급으로 환산해 대조)" if conv else ")"
        lines.append(f"- 학원 기준표상 수시 라인: {susi['tier']} / {susi['examples']}{base}")
    if jeongsi:
        lines.append(f"- 학원 기준표상 정시 라인: {jeongsi['tier']} / {jeongsi['examples']}")
    return "\n".join(lines)


def fmt_profile_block(view: dict) -> str:
    p = view.get("profile") or {}
    labels = [
        ("target_univ", "희망 대학"), ("target_major", "희망 학과"), ("track", "계열"),
        ("enrolled_at", "학원 등록일"), ("prev_academy", "이전 학습 이력"),
        ("strength", "강점"), ("weakness", "약점"), ("note", "특이사항"),
    ]
    lines = [f"- {label}: {p[key]}" for key, label in labels if p.get(key)]
    return "\n".join(lines) if lines else "- 인적사항 미입력"


def fmt_memo_block(view: dict) -> str:
    memos = view.get("memos") or []
    if not memos:
        return "- 상담 메모 없음"
    return "\n".join(f"- ({m.get('at', '')}) {m.get('text', '')}" for m in memos[:25])


def fmt_tendency_block(view: dict) -> str:
    sets = view.get("tendencies") or {}
    if not sets:
        return "- 학습 성향 검사 미실시"
    out = []
    for key, t in sets.items():
        axes = t.get("axes") or []
        if not axes:
            continue
        name = t.get("set_name") or get_tendency_set(key)["name"]
        out.append(f"[{name}] ({t.get('submitted_at', '')})")
        out += [f"  - {a['name']}: {a['score']}점 / 100 ({a['desc']})" for a in axes]
        weak = t.get("weak_items") or []
        if weak:
            out.append("  낮게 답한 문항:")
            out += [f"    · ({w.get('axis_name', '')}) {w.get('text', '')}" for w in weak[:6]]
        if t.get("analysis"):
            out.append(f"  해석: {t['analysis'][:600]}")
    return "\n".join(out) if out else "- 학습 성향 검사 미실시"


def fmt_log_block(view: dict) -> str:
    logs = view.get("logs", [])[:15]
    if not logs:
        return "- 원내 학습 기록 없음"
    out = []
    for l in logs:
        s = ""
        if _num(l.get("score")) is not None:
            s = f" — {l.get('score')}/{l.get('max_score', '?')}점"
        out.append(f"- {l.get('date', '')} {l.get('title', '')}{s} {l.get('memo', '')}".rstrip())
    return "\n".join(out)


# ── 신규 학생 첫 상담 (홈페이지 관리자 화면) ────────────────
#   💡 2026-12-21 원장님: 아직 등록하지 않은 학생의 첫 상담에서도 성적 분석과 진학 방향을 보여 주고 싶다.
#      홈페이지(logyedu.com) 서버가 성적 숫자만 보내면, 재원생 상담 카드와 똑같은 계산(가중 평균 ·
#      수시/정시 판단 · 원장님 기준표의 대학 라인)을 돌려준다. 이름 · 연락처는 받지 않고, 아무것도 저장하지 않는다.
QUICK_COUNSEL_MAX_ROWS = 80


class QuickCounselReq(BaseModel):
    naesin_scale: str = "9"
    naesin: list = []        # [{term, subject, grade, unit?}]
    mock: list = []          # [{date, subject, grade?, percentile?}]


def _quick_rows(rows, keys) -> list:
    out = []
    for r in (rows or [])[:QUICK_COUNSEL_MAX_ROWS]:
        if isinstance(r, dict):
            out.append({k: (str(r[k])[:20] if isinstance(r[k], str) else r[k]) for k in keys
                        if k in r and isinstance(r[k], (str, int, float)) and not isinstance(r[k], bool)})
    return out


def quick_counsel(naesin_rows: list, mock_rows: list, scale: str, table: dict) -> dict:
    scale = normalize_scale(scale)
    naesin = summarize_naesin(naesin_rows, scale)
    mock = summarize_mock(mock_rows)
    track = judge_track_scaled(naesin["avg"], mock["avg"], scale)   # 5등급제 내신은 9등급제로 환산해 견준다
    return {
        "naesin": {k: naesin.get(k) for k in ("avg", "main_avg", "scale", "other_scale", "avg_other", "by_term", "count")},
        "naesin_as9": track["naesin_as9"],
        "mock": {k: mock.get(k) for k in ("avg", "pct_avg", "latest", "count", "abs_text")}
                | {"by_date": [{"date": b.get("date"), "avg": b.get("avg"), "pct_avg": b.get("pct_avg")}
                               for b in (mock.get("by_date") or [])]},
        "track": track,
        "tiers": pick_tier(table, naesin["avg"], mock["pct_avg"], scale),
        "table_note": table.get("note", ""),
    }


@app.post("/api/counsel/quick")
def counsel_quick(req: QuickCounselReq, x_notify_secret: Optional[str] = Header(None)):
    secret = os.environ.get("NOTIFY_SECRET", "").strip()
    if not secret or not x_notify_secret or not secrets.compare_digest(secret.encode(), x_notify_secret.strip().encode()):
        raise HTTPException(status_code=403, detail="forbidden")
    naesin_rows = _quick_rows(req.naesin, ("term", "subject", "grade", "unit", "pct"))
    mock_rows = _quick_rows(req.mock, ("date", "subject", "grade", "percentile"))
    return {"success": True, **quick_counsel(naesin_rows, mock_rows, req.naesin_scale, load_admission_table())}


# ── 조회 ────────────────────────────────────────────────
@app.get("/api/counsel/tendency_sets")
def get_tendency_sets():
    """어떤 검사지가 있는지 목록만 (문항은 빼고)."""
    sets = [
        {"key": s["key"], "name": s["name"], "icon": s["icon"], "desc": s["desc"],
         "stage": s.get("stage", "common"), "stage_name": s.get("stage_name", "공통"),
         "subject": s.get("subject", ""),
         "count": len(s["questions"]), "axes": [a["name"] for a in s["axes"]]}
        for s in TENDENCY_SETS.values()
    ]
    sets.sort(key=lambda s: (STAGE_ORDER.index(s["stage"]) if s["stage"] in STAGE_ORDER else 9, s["key"]))
    stages = []
    for s in sets:
        if not any(g["key"] == s["stage"] for g in stages):
            stages.append({"key": s["stage"], "name": s["stage_name"]})
    return {"success": True, "sets": sets, "stages": stages}


@app.get("/api/counsel/tendency_questions")
def get_tendency_questions(set: str = DEFAULT_TENDENCY_SET):
    """학습 성향 검사 문항 — 학생이 직접 응시하므로 로그인 없이도 문항만은 볼 수 있다."""
    t = get_tendency_set(set)
    return {"success": True, "key": t["key"], "name": t["name"], "icon": t["icon"],
            "desc": t["desc"], "axes": t["axes"], "questions": t["questions"]}


class TendencySubmitReq(BaseModel):
    student_name: str
    answers: dict
    set: str = DEFAULT_TENDENCY_SET


class TendencyAllowReq(BaseModel):
    student_name: str
    allow: bool


@app.post("/api/admin/student/tendency_allow", dependencies=[Depends(verify_admin)])
async def set_tendency_allow(req: TendencyAllowReq):
    """💡 학생이 마음대로(원장님 승인 없이) 학습 성향 검사를 시작·재검사하지 못하도록,
    원장님이 미리 허락해준 경우에만 제출을 받는다. 여기서 그 허락을 켜고 끈다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    if not name:
        return {"success": False, "detail": "학생을 먼저 선택해주세요."}
    ref = db.collection("students").document(sanitize_doc_id(name))
    doc = await asyncio.to_thread(ref.get)
    if not doc.exists:
        return {"success": False, "detail": "등록된 학생이 아닙니다."}
    await asyncio.to_thread(lambda: ref.set({"tendency_allowed": bool(req.allow)}, merge=True))
    return {"success": True, "allowed": bool(req.allow)}


@app.post("/api/counsel/tendency_submit")
async def submit_tendency(req: TendencySubmitReq):
    """학생 본인이 검사를 제출한다. 채점은 서버에서만 한다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    if not name:
        return {"success": False, "detail": "학생 정보가 없습니다."}

    s_ref = db.collection("students").document(sanitize_doc_id(name))
    s_doc = await asyncio.to_thread(s_ref.get)
    if not s_doc.exists:
        return {"success": False, "detail": "등록된 학생이 아닙니다."}

    # 💡 원장님이 미리 허락해준 경우에만 제출을 받는다 — 학생이 마음대로 응시하지
    # 못하게 해달라는 요청. 제출이 끝나면 허락을 그 자리에서 소모(reset)해서,
    # 다음에 또 하려면 다시 허락을 받아야 한다.
    if not bool(s_doc.to_dict().get("tendency_allowed")):
        return {"success": False, "detail": "원장님의 승인이 필요합니다. 선생님께 검사 허락을 요청해주세요."}

    tset = get_tendency_set(req.set)
    axes = score_tendency(req.answers or {}, tset["key"])
    if sum(a["answered"] for a in axes) < len(tset["questions"]):
        return {"success": False, "detail": "모든 문항에 답해주세요."}

    payload = {
        "set": tset["key"], "set_name": tset["name"], "version": tset.get("version", 1),
        "answers": {str(k): v for k, v in (req.answers or {}).items()},
        "axes": axes,
        # 축 점수만으로는 '무엇이' 약한지 안 보여서, 낮게 답한 문항도 함께 남긴다
        "weak_items": tendency_weak_items(tset["key"], req.answers or {}),
        "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "analysis": "",
    }
    data = load_counsel(name)
    tendencies = data.get("tendencies") or {}
    # 예전에 국어 검사만 있던 시절 자료를 이어받는다
    if not tendencies and data.get("tendency"):
        legacy = dict(data["tendency"])
        legacy.setdefault("set", "korean")
        legacy.setdefault("set_name", TENDENCY_SETS["korean"]["name"])
        tendencies["korean"] = legacy
    tendencies[tset["key"]] = payload

    update = {"student_name": name, "tendencies": tendencies,
              "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
    if tset["key"] == "korean":
        update["tendency"] = payload          # 예전 화면과의 호환
    await asyncio.to_thread(lambda: counsel_ref(name).set(update, merge=True))
    await asyncio.to_thread(lambda: s_ref.set({"tendency_allowed": False}, merge=True))
    send_telegram_message(f"🧭 [{tset['name']}]\n{name} 학생이 검사를 마쳤습니다.")
    return {"success": True, "axes": axes, "set": tset["key"], "set_name": tset["name"]}


@app.get("/api/counsel/me/{student_name}")
def get_my_counsel(student_name: str):
    """학생 본인이 보는 상담 카드 — 원장님만 보는 항목(학생부 원문 등)은 빼고 준다."""
    if db is None:
        return {"success": False}
    name = urllib.parse.unquote(student_name)
    v = build_counsel_view(name)
    tendency_allowed = False
    if db is not None:
        s_doc = db.collection("students").document(sanitize_doc_id(name)).get()
        if s_doc.exists:
            tendency_allowed = bool(s_doc.to_dict().get("tendency_allowed"))
    return {"success": True, "counsel": {
        "naesin": v["naesin"], "mock": v["mock"], "track": v["track"], "tiers": v["tiers"],
        "table_note": v["table_note"],
        "tendency": v["tendency"], "tendencies": v["tendencies"], "tendency_allowed": tendency_allowed,
        "analysis": v["analysis"], "summary": v["summary"],
        "logs": v["logs"], "log_avg": v["log_avg"],
    }}


# ── 1) 성적 입력 & 분석 ─────────────────────────────────
class GradeSaveReq(BaseModel):
    student_name: str
    naesin: list = None
    mock: list = None
    naesin_scale: str = ""


@app.post("/api/admin/counsel/grades", dependencies=[Depends(verify_admin)])
def save_grades(req: GradeSaveReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    if not name:
        return {"success": False, "detail": "학생을 먼저 선택해주세요."}
    payload = {"student_name": name, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
    if req.naesin_scale:
        payload["naesin_scale"] = normalize_scale(req.naesin_scale)
    if req.naesin is not None:
        payload["naesin"] = req.naesin[:200]
    if req.mock is not None:
        # 💡 원점수를 넣었는데 등급이 비어 있으면, 그 회차 등급컷으로 등급을 채워준다.
        #    원장님이 직접 적어 넣은 등급이 있으면 건드리지 않는다.
        mock_rows = req.mock[:200]
        cut_cache = {}
        for r in mock_rows:
            if _num(r.get("grade")) is not None or _num(r.get("raw")) is None:
                continue
            date = str(r.get("date", "")).strip()
            if date not in cut_cache:
                cut_cache[date] = find_cut_set(date)
            cset = cut_cache[date]
            subj = str(r.get("subject", "")).strip()
            cuts = None
            if cset:
                for s in (cset.get("subjects") or []):
                    if str(s.get("subject", "")).strip() == subj:
                        cuts = s.get("cuts")
                        break
            if cuts is None and is_absolute_subject(subj):
                cuts = ABSOLUTE_DEFAULT_CUTS
            g = raw_to_grade(r.get("raw"), cuts)
            if g is not None:
                r["grade"] = g
                r["grade_auto"] = True
        payload["mock"] = mock_rows
    counsel_ref(name).set(payload, merge=True)
    return {"success": True, "counsel": build_counsel_view(name)}


# ── 학생 인적사항 (상담 기초 자료) ─────────────────────
PROFILE_FIELDS = [
    "phone", "parent_phone", "parent_relation", "birth", "enrolled_at",
    "prev_academy", "target_univ", "target_major", "track",
    "strength", "weakness", "note",
]


class ProfileSaveReq(BaseModel):
    student_name: str
    school: str = ""
    grade: str = ""
    class_name: str = ""
    profile: dict = None
    create: bool = False


@app.post("/api/admin/counsel/profile", dependencies=[Depends(verify_admin)])
def save_counsel_profile(req: ProfileSaveReq):
    """상담 카드의 학생 인적사항을 저장한다.
    create=True면 명단에 없는 학생도 새로 등록하면서 인적사항을 함께 넣는다.
    (새 학생이 들어오면 상담 자료부터 만들어 두고 싶다는 요청)"""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    if not name:
        return {"success": False, "detail": "학생 이름을 입력해주세요."}

    s_ref = db.collection("students").document(sanitize_doc_id(name))
    exists = s_ref.get().exists
    if req.create and exists:
        return {"success": False, "detail": "이미 명단에 있는 이름입니다. 동명이인이면 이름 뒤에 구분을 붙여주세요."}
    if not req.create and not exists:
        return {"success": False, "detail": "명단에 없는 학생입니다."}

    student_patch = {}
    if req.school.strip():
        student_patch["school"] = req.school.strip()
    if req.grade.strip():
        student_patch["grade"] = req.grade.strip()
    if req.create or req.class_name:
        # 상담 카드의 '반'은 국어반 칸이다. 과목별 칸(class_names.korean)이 있으면 그쪽이 우선이므로 같이 맞춘다.
        student_patch["class_name"] = req.class_name.strip()
        student_patch["class_names"] = {"korean": req.class_name.strip()}
    if student_patch or req.create:
        s_ref.set(student_patch, merge=True)

    # 상담 카드에는 알려진 항목만 담는다 (엉뚱한 값이 섞이지 않도록)
    incoming = req.profile or {}
    clean = {k: str(incoming.get(k, "") or "").strip() for k in PROFILE_FIELDS}
    counsel_ref(name).set({
        "student_name": name,
        "profile": clean,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }, merge=True)

    if req.create:
        send_telegram_message(f"🆕 [신규 학생 등록]\n{req.school.strip()} {req.grade.strip()} {name} 학생이 명단에 추가되었습니다.")
    return {"success": True, "counsel": build_counsel_view(name)}


class CounselNameReq(BaseModel):
    student_name: str


@app.post("/api/admin/counsel/analyze", dependencies=[Depends(verify_admin)])
async def analyze_counsel(req: CounselNameReq):
    """성적 → 수시/정시 비중, 가능 대학 라인, 맞춤 학습 프로그램."""
    name = req.student_name.strip()
    view = build_counsel_view(name)
    # 💡 정시만 준비하는 학생은 내신을 넣지 않고, 고1은 모의고사가 없을 수 있다.
    #    둘 중 하나만 있어도 분석하고, 없는 쪽은 '미입력'으로 두고 넘어간다.
    has_naesin = view["naesin"]["avg"] is not None
    has_mock = view["mock"]["avg"] is not None or bool(view["mock"].get("absolute"))
    if not has_naesin and not has_mock:
        return {"success": False, "detail": "내신이나 모의고사 중 한 가지는 입력해주세요. 둘 다 채우실 필요는 없습니다."}

    prompt = f"""당신은 20년 경력의 대입 진학 상담 전문가입니다. 아래 학생의 성적 자료를 보고 상담문을 작성하세요.

[학생] {name}

[학생 기본 정보]
{fmt_profile_block(view)}

[원장님 상담 메모]
{fmt_memo_block(view)}

[성적 및 사전 판정]
{fmt_grade_block(view)}

[목표 대학까지의 거리 — 학원이 보유한 입결 자료 기준]
{fmt_target_block(view)}

[학습 성향 검사]
{fmt_tendency_block(view)}

[원내 학습 기록]
{fmt_log_block(view)}

[반드시 지킬 것]
1. 위에 적힌 '학원 기준표상 라인'은 이 학원이 관리하는 기준표에서 계산된 것입니다. 그 라인을 벗어난 다른 대학 이름을 새로 지어내지 마세요. 대학 이름은 위에 적힌 것만 사용합니다.
2. 구체적인 입시 경쟁률·컷·환산점수 같은 수치를 지어내지 마세요. 확인되지 않은 수치는 절대 쓰지 않습니다.
3. 수시와 정시는 '둘 다 준비한다'가 전제입니다. 어느 쪽을 버리라고 말하지 말고, 비중을 어떻게 나눌지로 설명하세요.
4. 학생과 학부모가 함께 읽는 문서입니다. 단정적으로 겁주지 말고, 근거를 들어 차분하게 쓰세요.
5. 내신이나 모의고사 중 한쪽이 '미입력'이면, 그 부분은 "아직 자료가 없어 판단을 미룬다"고만 적고 넘어가세요. 없는 성적을 추정해서 쓰지 마세요. 정시만 준비하는 학생은 내신이 없을 수 있고, 고1은 모의고사가 없을 수 있습니다.
6. 영어와 한국사는 절대평가라 백분위가 없습니다. 이 과목은 등급만 가지고 이야기하고, 다른 과목 평균과 섞지 마세요.

[출력 형식 — 아래 제목을 그대로 쓰고 순서도 지킬 것]
## 1. 현재 성적 진단
(내신과 모의고사를 각각 한 문단으로. 강한 쪽과 약한 쪽을 분명히 짚을 것)

## 2. 수시 · 정시 비중
(위 판정과 비중 퍼센트를 근거와 함께 설명. 왜 그 비중인지 성적 숫자로 설명할 것)

## 3. 현재 지원 가능 라인과 목표까지의 거리
(수시 라인과 정시 라인을 각각 설명. 위에 주어진 대학 이름만 사용.
 지금 성적을 유지했을 때와, 한 등급 올렸을 때 어디까지 달라지는지도 함께 적을 것.
 [목표 대학까지의 거리]에 자료가 있으면, 목표까지 몇 등급/몇 백분위가 더 필요한지
 그 숫자를 그대로 인용해 알려주고, 그 차이를 메우려면 무엇을 해야 하는지 적을 것.
 자료가 없다고 적혀 있으면 그 사실만 밝히고 수치를 지어내지 마세요.)

## 4. 맞춤 학습 프로그램
(국어 과목을 중심으로, 지금 당장 해야 할 것을 4~6개 항목으로.
 각 항목은 '무엇을 / 얼마나 자주 / 어떻게 확인할지'가 들어가야 함.
 학습 성향 검사 결과가 있다면 그 약점을 반영할 것)

## 5. 앞으로 3개월 로드맵
(1개월 / 2개월 / 3개월 차에 각각 무엇을 달성해야 하는지)
"""
    try:
        res = await asyncio.to_thread(lambda: safe_generate(prompt))
        text = (res.text or "").strip()
    except Exception as e:
        return {"success": False, "detail": f"AI 분석 실패: {friendly_ai_error(e)}"}

    at = datetime.now().strftime("%Y-%m-%d %H:%M")
    counsel_ref(name).set({"analysis": {"text": text, "at": at}, "updated_at": at}, merge=True)
    return {"success": True, "analysis": {"text": text, "at": at}}


# ── 2) 학습 성향 분석 ───────────────────────────────────
class TendencyAnalyzeReq(BaseModel):
    student_name: str
    set: str = DEFAULT_TENDENCY_SET


@app.post("/api/admin/counsel/tendency_analyze", dependencies=[Depends(verify_admin)])
async def analyze_tendency(req: TendencyAnalyzeReq):
    name = req.student_name.strip()
    view = build_counsel_view(name)
    tset = get_tendency_set(req.set)
    t = (view.get("tendencies") or {}).get(tset["key"]) or {}
    if not t.get("axes"):
        return {"success": False, "detail": f"학생이 아직 '{tset['name']}' 검사를 하지 않았습니다."}

    # 💡 검사지 문항이 바뀐 뒤라면 예전 답안을 새 문항 글에 짝지으면 엉뚱한 해석이 나온다.
    #    그때는 제출 당시 저장해 둔 '낮게 답한 문항'만 근거로 쓴다.
    answered = []
    if t.get("version", 1) == tset.get("version", 1):
        axis_names = {a["key"]: a["name"] for a in tset["axes"]}
        for q in tset["questions"]:
            v = (t.get("answers") or {}).get(str(q["id"]))
            if v is not None:
                rev = " (역채점)" if q.get("reverse") else ""
                answered.append(f"- ({axis_names.get(q['axis'], q['axis'])}) {q['text']} → {v}점{rev}")
    else:
        answered = [f"- ({w.get('axis_name', '')}) {w.get('text', '')} → 환산 {w.get('score')}점"
                    for w in (t.get("weak_items") or [])]
        answered.insert(0, "(예전 판 검사지로 응시 — 낮게 나온 문항만 표시)")

    axes_text = "\n".join(f"- {a['name']}: {a['score']}점 / 100 ({a['desc']})" for a in t["axes"])
    subject_hint = {
        "korean": "국어", "math": "수학", "english": "영어",
    }.get(tset["key"], "")
    prompt = f"""당신은 학습 코칭 전문가입니다. 아래 '{tset['name']}' 검사 결과를 해석해 주세요.

[학생] {name}
[검사지] {tset['name']} — {tset['desc']}
[척도] 각 축은 0~100점이며, 점수가 높을수록 그 영역이 잘 갖춰진 상태입니다.

[축별 점수]
{axes_text}

[문항별 응답] (학생이 고른 원래 값, 1 전혀 아니다 ~ 5 매우 그렇다. '(역채점)' 문항은 낮게 답할수록 좋은 상태이며, 축별 점수에는 이미 뒤집어 반영됨)
{chr(10).join(answered)}

[성적 참고]
{fmt_grade_block(view)}

[반드시 지킬 것]
1. 성격을 단정하거나 낙인찍지 마세요. '지금의 습관'에 대한 이야기로 쓰세요.
2. 점수가 낮은 축을 지적할 때는 반드시 바꿀 방법을 함께 제시하세요.
3. 학생이 직접 읽습니다. 존중하는 어조로 쓰되, 문제는 분명히 짚으세요.
4. {"이 검사는 " + subject_hint + " 과목을 공부하는 방식에 대한 것이므로, 동기·계획·집중 같은 일반 태도 이야기는 줄이고 " + (tset.get("analysis_hint") or subject_hint + " 공부와 연결지어 구체적으로 쓰세요.") if subject_hint else "이 검사는 특정 과목이 아니라 공부하는 태도 전반에 대한 것입니다. 과목을 특정하지 말고 생활 습관과 태도에 초점을 맞춰 쓰세요."}

[출력 형식 — 제목을 그대로 쓸 것]
## 1. 한눈에 보는 학습 성향
(가장 높은 축 2개와 가장 낮은 축 2개를 근거로 3~4문장 요약)

## 2. 지금 가장 큰 문제점
(낮은 축 중심으로 2~3가지. 각각 '이 습관이 시험장에서 어떤 결과로 나타나는지'까지 적을 것)

## 3. 발전 가능성
(높은 축을 지렛대 삼아 어디까지 좋아질 수 있는지. 근거 있는 기대치로)

## 4. 개선해야 할 점 — 실행 목록
(4~6개. 각 항목은 '이번 주부터 할 수 있는 행동' 수준으로 아주 구체적으로.
 {"과목 특성이 드러나는 행동으로" if subject_hint else "생활 습관 수준의 행동으로"})

## 5. 원장님께 드리는 지도 제안
(학원이 수업과 관리에서 이 학생에게 보완해 줄 점 3가지.
 이 칸은 인쇄물과 학생 화면에 '로지에듀에서는 이런 점을 보완하겠습니다.'라는 제목으로 나갑니다.
 그러니 원장님을 부르는 말 없이, 학원이 할 일을 '~하겠습니다' 문체로 쓰세요.
 예: '비문학 지문은 문단 요약을 수업마다 확인하겠습니다.')
"""
    try:
        res = await asyncio.to_thread(lambda: safe_generate(prompt))
        text = (res.text or "").strip()
    except Exception as e:
        return {"success": False, "detail": f"AI 분석 실패: {friendly_ai_error(e)}"}

    at = datetime.now().strftime("%Y-%m-%d %H:%M")
    t["analysis"] = text
    t["analyzed_at"] = at
    data = load_counsel(name)
    tendencies = _collect_tendencies(data)
    tendencies[tset["key"]] = t
    update = {"tendencies": tendencies, "updated_at": at}
    if tset["key"] == "korean":
        update["tendency"] = t
    counsel_ref(name).set(update, merge=True)
    return {"success": True, "analysis": text, "at": at, "set": tset["key"]}


# ── 3) 학생부 정성 평가 ─────────────────────────────────
DEFAULT_RECORD_CRITERIA = """[평가 영역과 기준]

■ 학업 역량 — 교과 학습의 깊이, 지적 호기심이 실제 탐구 활동으로 이어졌는가
  A: 교과 내용을 넘어선 심화 탐구가 있고, 그 과정과 결과가 구체적으로 적혀 있다
  B: 교과 관련 탐구가 있으나 깊이가 얕거나 결과 서술이 빈약하다
  C: 수업 참여는 성실하나 스스로 파고든 흔적이 드러나지 않는다
  D: 학업에 대한 태도나 역량을 읽어낼 근거가 거의 없다

■ 진로 역량 — 희망 전공과 활동의 연결성, 탐구의 일관성과 심화 정도
  A: 학년이 올라가며 전공 관련 활동이 이어지고 점점 깊어진다
  B: 전공 관련 활동이 있으나 단발적이거나 연결이 느슨하다
  C: 활동은 많으나 전공과의 관련성이 잘 드러나지 않는다
  D: 진로 방향을 읽어낼 근거가 거의 없다

■ 공동체 역량 — 협업·나눔·성실성이 구체적 장면으로 드러나는가
  A: 구체적 상황과 행동이 적혀 있어 인성이 장면으로 보인다
  B: 긍정적 평가는 있으나 추상적 칭찬에 가깝다
  C: 형식적인 문구 위주다
  D: 관련 서술이 거의 없다

■ 서술의 구체성 — 추상적 칭찬이 아니라 '무엇을 어떻게 했는지'가 적혀 있는가
  A: 활동의 동기·과정·결과·변화가 모두 드러난다
  B: 활동 내용은 있으나 과정이나 변화가 빠져 있다
  C: 결과만 나열되어 있다
  D: 무엇을 했는지조차 파악하기 어렵다

[추가 지침]
- 위 기준에 없는 잣대를 새로 만들어 쓰지 마세요.
"""


def get_record_criteria() -> str:
    if db is None:
        return DEFAULT_RECORD_CRITERIA
    try:
        doc = db.collection("settings").document("record_criteria").get()
        if doc.exists:
            t = str((doc.to_dict() or {}).get("text", "")).strip()
            if t:
                return t
    except Exception:
        pass
    return DEFAULT_RECORD_CRITERIA


@app.get("/api/admin/counsel/record_criteria", dependencies=[Depends(verify_admin)])
def get_record_criteria_admin():
    return {"success": True, "text": get_record_criteria(), "default": DEFAULT_RECORD_CRITERIA}


class RecordCriteriaReq(BaseModel):
    text: str


@app.post("/api/admin/counsel/record_criteria", dependencies=[Depends(verify_admin)])
def save_record_criteria(req: RecordCriteriaReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    db.collection("settings").document("record_criteria").set({"text": req.text.strip()})
    return {"success": True}


# ── 학교별 주요 사항 (학생부종합 평가 기준) ──────────────
#   학종은 공통 기준 위에 대학마다 다른 잣대가 모집요강에 적혀 있다.
#   원장님이 대학별로 그 내용을 넣어두면, 평가할 때 그 대학 기준으로 본다.
def univ_criteria_ref(univ: str):
    return db.collection("univ_criteria").document(sanitize_doc_id(univ.strip()))


def load_univ_criteria(univ: str) -> dict:
    if db is None or not (univ or "").strip():
        return {}
    try:
        doc = univ_criteria_ref(univ).get()
        return doc.to_dict() if doc.exists else {}
    except Exception:
        return {}


@app.get("/api/admin/counsel/univ_criteria", dependencies=[Depends(verify_admin)])
def list_univ_criteria(univ: str = ""):
    """대학별 주요 사항 — 하나를 콕 집어 보거나(univ), 전체 목록을 본다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류", "items": []}
    if univ.strip():
        d = load_univ_criteria(univ)
        return {"success": True, "univ": univ.strip(), "text": d.get("text", ""),
                "updated_at": d.get("updated_at", "")}
    items = []
    for doc in db.collection("univ_criteria").stream():
        d = doc.to_dict() or {}
        items.append({"univ": d.get("univ", doc.id), "updated_at": d.get("updated_at", ""),
                      "preview": str(d.get("text", ""))[:80]})
    items.sort(key=lambda x: x["univ"])
    return {"success": True, "items": items}


class UnivCriteriaReq(BaseModel):
    univ: str
    text: str = ""


@app.post("/api/admin/counsel/univ_criteria", dependencies=[Depends(verify_admin)])
def save_univ_criteria(req: UnivCriteriaReq):
    """대학 하나의 학생부종합 평가 기준을 저장한다. 내용을 비우면 지운다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    univ = req.univ.strip()
    if not univ:
        return {"success": False, "detail": "대학 이름을 적어주세요."}
    text = (req.text or "").strip()
    if not text:
        univ_criteria_ref(univ).delete()
        return {"success": True, "deleted": True}
    univ_criteria_ref(univ).set({
        "univ": univ[:60], "text": text[:8000],
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    return {"success": True}


class RecordEvalReq(BaseModel):
    student_name: str
    record_text: str
    target_major: str = ""
    target_univ: str = ""


@app.post("/api/admin/counsel/record_eval", dependencies=[Depends(verify_admin)])
async def eval_record(req: RecordEvalReq):
    name = req.student_name.strip()
    body = (req.record_text or "").strip()
    if len(body) < 50:
        return {"success": False, "detail": "학생부 내용을 조금 더 붙여넣어 주세요. (최소 50자)"}

    view = build_counsel_view(name)
    profile = view.get("profile") or {}
    major = req.target_major.strip() or profile.get("target_major") or "미정"
    univ = req.target_univ.strip() or str(profile.get("target_univ", "")).strip()
    criteria = get_record_criteria()

    # 💡 학종은 대학마다 모집요강에 적어둔 잣대가 다르다. 그 대학 기준이 저장돼
    #    있으면 공통 기준 위에 얹어, 그 대학 눈으로 본 평가를 함께 내놓는다.
    univ_block, univ_sections = "", ""
    used_univ_criteria = False
    if univ:
        saved = load_univ_criteria(univ)
        body_txt = str(saved.get("text", "")).strip()
        if body_txt:
            used_univ_criteria = True
            univ_block = f"""

[{univ} 학교별 주요 사항 — 이 대학이 모집요강에 밝힌 평가 기준입니다]
아래 내용은 위 공통 기준보다 우선합니다. 공통 기준과 어긋나는 대목이 있으면 이쪽을 따르세요.
{body_txt[:6000]}"""
            univ_sections = f"""

## 6. {univ} 기준으로 본 평가
(위 '{univ} 학교별 주요 사항'의 항목을 하나씩 짚어, 이 학생부가 그 기준에 얼마나 맞는지 근거와 함께 적을 것)

## 7. {univ} 지원을 위해 남은 기간에 채워야 할 것
(그 대학 기준에서 지금 약한 대목을 메우려면 무엇을 해야 하는지 3~5가지, 실행 가능한 수준으로)"""

    prompt = f"""당신은 대학 학생부종합전형 서류평가 경험이 있는 평가자입니다.
아래 학생부 기록을 실제 서류평가 관점에서 정성적으로 평가하세요.

[학생] {name}
[희망 대학] {univ or "미정"}
[희망 전공] {major}

[성적 참고]
{fmt_grade_block(view)}

[학생부 원문]
{body[:12000]}

[평가 기준 — 이 학원의 기준입니다. 반드시 이 기준만 사용하세요]
{criteria}{univ_block}

[반드시 지킬 것]
0. 위 [평가 기준]에 적힌 영역과 등급 잣대만 사용하세요. 기준에 없는 영역을 새로 만들거나, 기준과 다른 잣대로 등급을 매기지 마세요.
1. 반드시 원문에 실제로 적힌 문장을 근거로 인용하며 평가하세요. 원문에 없는 활동을 지어내지 마세요.
2. 합격/불합격이나 합격 확률을 단정하지 마세요.
3. 좋은 점만 나열하지 말고, 평가자 눈에 약해 보이는 지점을 분명히 지적하세요.

[출력 형식 — 제목을 그대로 쓸 것]
## 1. 총평
(3~4문장. 이 학생부가 남기는 전체 인상)

## 2. 영역별 평가
(위 [평가 기준]에 적힌 영역을 하나도 빠짐없이, 각각: 등급 / 근거가 된 원문 대목 / 평가 사유를 적을 것)

## 3. 강점 — 이 기록의 무기
(2~3가지. 어느 대목이 왜 강한지)

## 4. 약점 — 평가자가 걸릴 지점
(2~3가지. 구체적으로)

## 5. 남은 학기 보완 전략
(앞으로 어떤 활동·탐구를 채워야 하는지 4~5개. 실행 가능한 수준으로){univ_sections}
"""
    try:
        res = await asyncio.to_thread(lambda: safe_generate(prompt))
        text = (res.text or "").strip()
    except Exception as e:
        return {"success": False, "detail": f"AI 평가 실패\n{friendly_ai_error(e)}"}

    at = datetime.now().strftime("%Y-%m-%d %H:%M")
    counsel_ref(name).set({
        "student_name": name, "record_text": body, "target_major": major,
        "record_eval": text, "record_eval_at": at, "updated_at": at,
        "record_eval_univ": univ,
    }, merge=True)
    return {"success": True, "record_eval": text, "at": at,
            "univ": univ, "used_univ_criteria": used_univ_criteria}


# ── 학생부에서 출결·봉사·독서만 따로 뽑아내기 ─────────────
#   학생부 양식은 학교마다·연도마다 표기가 조금씩 달라서 규칙으로 긁으면 꼭 어긋난다.
#   그래서 AI에게 '원문에 적힌 것만' 뽑아 표로 정리하게 하고, 합계는 서버가 직접 센다.
RECORD_FACTS_PROMPT = """아래는 한 학생의 학교생활기록부 원문입니다.
여기서 '교과 성적(내신)', '출결상황', '봉사활동 시간', '독서활동(읽은 책)' 네 가지를 뽑아 JSON으로 정리해줘.

[반드시 지킬 것]
- 원문에 적힌 것만 옮겨라. 원문에 없는 숫자나 책 제목을 절대 지어내지 마라.
- 찾지 못한 항목은 빈 배열로 두어라. 억지로 채우지 마라.
- 숫자는 숫자로만 적어라(단위·글자 빼고). 모르면 null.
- 학년은 "1", "2", "3" 처럼 숫자만. 학년 구분이 없으면 "".
- 교과 성적(naesin)은 '교과학습발달상황' 표의 과목을 한 줄도 빠뜨리지 말고 모두 옮겨라.
  · term: "학년-학기" 형태. 예) 1학년 1학기 → "1-1"
  · unit: 단위수(이수단위). rank_grade: 석차등급(1~9 또는 1~5).
  · rank: 석차(등수), total: 수강자수. '12/250' 처럼 적혀 있으면 rank=12, total=250.
  · 석차등급이 없는 과목(진로선택 과목 등)은 rank_grade를 null로 두고 그대로 넣어라.
- 다른 설명 없이 아래 형태의 JSON 객체 하나만 출력해라.

{
  "naesin": [
    {"term":"1-1","subject":"국어","unit":4,"score":88,"subject_avg":72.3,
     "rank_grade":2,"rank":25,"total":250,"achievement":"A"}
  ],
  "attendance": [
    {"grade":"1","school_days":190,"absence_illness":0,"absence_unauth":0,"absence_etc":0,
     "late":0,"leave_early":0,"result":0,"note":"특기사항 원문 그대로"}
  ],
  "volunteer": [
    {"grade":"1","hours":15,"detail":"활동 내용 원문 그대로"}
  ],
  "books": [
    {"grade":"1","subject":"국어","title":"책 제목","author":"지은이"}
  ]
}

[학생부 원문]
"""


def build_naesin_rows(raw_rows: list) -> list:
    """학생부에서 뽑아낸 교과 성적을 성적표에 그대로 넣을 수 있는 형태로 다듬는다.
    석차와 수강자수가 함께 있으면 석차백분율까지 계산해 준다 — 백분율이 있어야
    9등급제·5등급제 환산이 정확해지기 때문."""
    out = []
    for r in raw_rows[:200]:
        subject = str(r.get("subject", "")).strip()
        if not subject:
            continue
        term = str(r.get("term", "")).strip()
        row = {"term": term, "subject": subject[:40]}
        unit = _num(r.get("unit"))
        if unit is not None:
            row["unit"] = unit
        grade = _num(r.get("rank_grade"))
        if grade is not None:
            row["grade"] = grade
        rank, total = _num(r.get("rank")), _num(r.get("total"))
        if rank is not None and total:
            row["pct"] = round(rank / total * 100, 2)
        out.append(row)
    return out


def _facts_num(v):
    n = _num(v)
    return n if n is not None else None


def summarize_record_facts(facts: dict) -> dict:
    """뽑아낸 표에서 합계를 서버가 직접 센다 (AI가 더한 숫자는 믿지 않는다)."""
    att = facts.get("attendance") or []
    vol = facts.get("volunteer") or []
    books = facts.get("books") or []

    def total(rows, key):
        vals = [_facts_num(r.get(key)) for r in rows]
        vals = [v for v in vals if v is not None]
        return round(sum(vals), 1) if vals else 0

    unauth = total(att, "absence_unauth") + total(att, "late") + total(att, "leave_early") + total(att, "result")
    naesin = facts.get("naesin") or []
    return {
        "naesin_count": len(naesin),
        "naesin_terms": sorted({str(r.get("term", "")).strip() for r in naesin if str(r.get("term", "")).strip()}),
        "attendance_total": {
            "absence_illness": total(att, "absence_illness"),
            "absence_unauth": total(att, "absence_unauth"),
            "absence_etc": total(att, "absence_etc"),
            "late": total(att, "late"),
            "leave_early": total(att, "leave_early"),
            "result": total(att, "result"),
        },
        "attendance_clean": unauth == 0,
        "volunteer_total": total(vol, "hours"),
        "book_count": len(books),
        "book_subjects": sorted({str(b.get("subject", "")).strip() for b in books if str(b.get("subject", "")).strip()}),
    }


class RecordFactsReq(BaseModel):
    student_name: str
    record_text: str = ""


@app.post("/api/admin/counsel/record_facts", dependencies=[Depends(verify_admin)])
async def extract_record_facts(req: RecordFactsReq):
    """학생부에서 출결·봉사시간·독서활동을 뽑아 표로 만든다."""
    name = req.student_name.strip()
    if not name:
        return {"success": False, "detail": "학생을 먼저 선택해주세요."}
    body = (req.record_text or "").strip()
    if not body:
        body = str((load_counsel(name) or {}).get("record_text", "")).strip()
    if len(body) < 30:
        return {"success": False, "detail": "학생부 내용을 먼저 붙여넣어 주세요."}

    try:
        res = await asyncio.to_thread(lambda: safe_generate(RECORD_FACTS_PROMPT + body[:20000]))
        raw = (res.text or "").strip()
    except Exception as e:
        return {"success": False, "detail": f"AI 정리 실패\n{friendly_ai_error(e)}"}

    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
    start, end = raw.find("{"), raw.rfind("}")
    try:
        facts = json.loads(raw[start:end + 1] if start >= 0 and end > start else raw)
    except Exception:
        # 💡 왜 실패했는지 그대로 보여준다 — 뭉뚱그린 안내는 원인 파악을 막는다
        return {"success": False, "detail": f"AI가 표 형태로 답하지 않았습니다. 받은 내용 앞부분: {raw[:200]}"}

    facts = {
        "naesin": build_naesin_rows(list(facts.get("naesin") or [])),
        "attendance": list(facts.get("attendance") or [])[:6],
        "volunteer": list(facts.get("volunteer") or [])[:20],
        "books": list(facts.get("books") or [])[:200],
    }
    summary = summarize_record_facts(facts)
    at = datetime.now().strftime("%Y-%m-%d %H:%M")
    payload = {**facts, "summary": summary, "at": at}
    await asyncio.to_thread(lambda: counsel_ref(name).set({
        "student_name": name, "record_text": body,
        "record_facts": payload, "updated_at": at,
    }, merge=True))
    return {"success": True, "facts": payload}


# ── 모의고사 성적표를 그대로 읽어 성적으로 만들기 ─────────
#   성적표는 학교·기관마다 양식이 제각각이고, 대개 캡처 이미지나 PDF로 온다.
#   규칙으로 긁지 않고 AI에게 그대로 보여주고 읽게 한다.
MOCK_EXTRACT_PROMPT = """아래 자료는 한 학생의 모의고사(또는 수능) 성적표입니다.
과목별 성적을 빠짐없이 뽑아 JSON으로 정리해줘.

[반드시 지킬 것]
- 성적표에 실제로 적힌 것만 옮겨라. 없는 숫자를 지어내지 마라.
- date: 시행 시기를 "연도-월" 두 자리 월로. 예) 2026년 6월 시행 → "2026-06". 연도가 없으면 월만 "-06"이 아니라 "" 로 두어라.
- subject: 성적표에 적힌 과목 이름 그대로(국어, 수학, 영어, 한국사, 생활과윤리 …).
  선택과목이 따로 적혀 있으면 "국어(언어와매체)"처럼 괄호로 붙여라.
- raw: 원점수, standard: 표준점수, percentile: 백분위, grade: 등급.
- 영어·한국사·제2외국어는 절대평가라 백분위가 없다. 없으면 null로 두어라.
- 한 성적표에 여러 회차가 함께 있으면 회차마다 모든 과목을 각각 넣어라.
- 다른 설명 없이 아래 형태의 JSON 객체 하나만 출력해라.

{"rows":[{"date":"2026-06","subject":"국어","raw":88,"standard":129,"percentile":92,"grade":2}]}
"""


def build_mock_rows(raw_rows: list) -> list:
    """성적표에서 뽑아낸 줄을 모의고사 성적표에 그대로 넣을 수 있는 형태로 다듬는다."""
    out = []
    for r in raw_rows[:200]:
        subject = str((r or {}).get("subject", "")).strip()
        if not subject:
            continue
        row = {"subject": subject[:40], "date": str(r.get("date", "")).strip()[:10]}
        for key, src in (("raw", "raw"), ("grade", "grade"), ("percentile", "percentile")):
            v = _num(r.get(src))
            if v is not None:
                row[key] = v
        # 영어·한국사처럼 절대평가 과목에 백분위가 잘못 들어오면 빼 준다
        if is_absolute_subject(subject):
            row.pop("percentile", None)
        out.append(row)
    return out


def is_absolute_subject(name: str) -> bool:
    """절대평가라 백분위가 없는 과목인지."""
    n = str(name or "")
    return any(k in n for k in ["영어", "한국사", "제2외국어", "한문", "아랍어", "일본어",
                                 "중국어", "독일어", "프랑스어", "스페인어", "러시아어", "베트남어"])


@app.post("/api/admin/counsel/mock_extract", dependencies=[Depends(verify_admin)])
async def extract_mock_scores(student_name: str = Form(...), text: str = Form(""),
                              files: Optional[List[UploadFile]] = File(None)):
    """모의고사 성적표(사진·캡처·PDF·엑셀·붙여넣은 글)를 읽어 성적 줄로 만들어 준다."""
    name = student_name.strip()
    if not name:
        return {"success": False, "detail": "학생을 먼저 선택해주세요."}

    parts, extra_text = [], (text or "").strip()
    for f in (files or []):
        if not f.filename:
            continue
        raw = await f.read()
        low = f.filename.lower()
        if low.endswith(".pdf"):
            try:
                pdf_doc = fitz.open(stream=raw, filetype="pdf")
                for page in pdf_doc[:10]:
                    pix = page.get_pixmap(dpi=150)
                    parts.append({"mime_type": "image/png", "data": pix.tobytes("png")})
                pdf_doc.close()
            except Exception as e:
                return {"success": False, "detail": f"PDF를 읽지 못했습니다: {e}"}
        elif low.endswith((".xlsx", ".csv")):
            try:
                rows = await asyncio.to_thread(_read_sheet, raw, f.filename, "", 300)
            except Exception as e:
                return {"success": False, "detail": f"파일을 읽지 못했습니다: {e}"}
            table = "\n".join(" | ".join(str(c or "").strip() for c in r)
                              for r in rows if any(str(c or "").strip() for c in r))
            extra_text = (extra_text + "\n" + table).strip()
        elif (f.content_type or "").startswith("image/"):
            cdata, ctype = compress_image_for_ai(raw, f.content_type)
            parts.append({"mime_type": ctype, "data": cdata})
        else:
            return {"success": False, "detail": f"'{f.filename}' 은(는) 읽을 수 없는 형식입니다. 사진·캡처 이미지, PDF, 엑셀만 올려주세요."}

    if not parts and not extra_text:
        return {"success": False, "detail": "성적표 사진이나 파일을 올리거나, 성적표 내용을 붙여넣어 주세요."}

    contents = [MOCK_EXTRACT_PROMPT + (f"\n\n[성적표 내용]\n{extra_text[:12000]}" if extra_text else "")] + parts
    try:
        resp = await asyncio.to_thread(lambda: safe_generate(contents))
        raw_text = (resp.text or "").strip()
    except Exception as e:
        return {"success": False, "detail": f"AI 읽기 실패\n{friendly_ai_error(e)}"}

    match = re.search(r"\{.*\}", raw_text, re.S)
    if not match:
        preview = re.sub(r"\s+", " ", raw_text)[:200]
        return {"success": False,
                "detail": "AI가 성적표 형식으로 답하지 않았습니다." + (f" 받은 내용: {preview}" if preview else " (빈 응답)")}
    try:
        parsed = json.loads(match.group(0))
    except (ValueError, TypeError) as e:
        return {"success": False, "detail": f"AI 응답을 해석하지 못했습니다: {e}"}

    rows = build_mock_rows(parsed.get("rows") or [])
    if not rows:
        return {"success": False, "detail": "성적표에서 과목별 성적을 찾지 못했습니다. 과목·점수가 또렷하게 보이는 사진인지 확인해주세요."}
    dates = sorted({r["date"] for r in rows if r.get("date")})
    return {"success": True, "rows": rows, "count": len(rows), "dates": dates}


class RecordSearchReq(BaseModel):
    student_name: str
    keyword: str
    context: int = 140


@app.post("/api/admin/counsel/record_search", dependencies=[Depends(verify_admin)])
def search_record(req: RecordSearchReq):
    """학생부 원문에서 원장님이 넣은 낱말을 찾아, 그 앞뒤 내용까지 함께 보여준다.
    (AI를 거치지 않는다 — 원문 그대로여야 하고, 즉시 나와야 하므로)"""
    name = req.student_name.strip()
    if not name:
        return {"success": False, "detail": "학생을 먼저 선택해주세요."}
    body = str((load_counsel(name) or {}).get("record_text", ""))
    if not body.strip():
        return {"success": False, "detail": "저장된 학생부 내용이 없습니다. 먼저 학생부를 붙여넣고 저장해주세요."}

    # 쉼표로 여러 낱말을 한 번에 찾을 수 있다
    words = [w.strip() for w in re.split(r"[,\n]", req.keyword or "") if w.strip()]
    if not words:
        return {"success": False, "detail": "찾을 낱말을 입력해주세요."}

    pad = max(20, min(400, int(req.context or 140)))
    low = body.lower()
    groups = []
    for w in words[:10]:
        needle = w.lower()
        hits, pos = [], 0
        while len(hits) < 30:
            i = low.find(needle, pos)
            if i < 0:
                break
            s, e = max(0, i - pad), min(len(body), i + len(w) + pad)
            hits.append({
                "before": ("…" if s > 0 else "") + body[s:i],
                "match": body[i:i + len(w)],
                "after": body[i + len(w):e] + ("…" if e < len(body) else ""),
                "pos": i,
            })
            pos = i + len(w)
        groups.append({"keyword": w, "count": len(hits), "hits": hits})

    return {"success": True, "total": sum(g["count"] for g in groups),
            "groups": groups, "length": len(body)}


# ── 4) 학습 기록 누적 ───────────────────────────────────
class CounselLogReq(BaseModel):
    student_name: str
    date: str = ""
    title: str
    content: str = ""
    score: str = ""
    max_score: str = ""
    memo: str = ""


@app.post("/api/admin/counsel/log", dependencies=[Depends(verify_admin)])
def add_counsel_log(req: CounselLogReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    if not name or not req.title.strip():
        return {"success": False, "detail": "학생과 제목을 입력해주세요."}

    entry = {
        "id": uuid.uuid4().hex[:12],
        "date": req.date.strip() or datetime.now().strftime("%Y-%m-%d"),
        "title": req.title.strip(),
        "content": req.content.strip(),
        "score": req.score.strip(),
        "max_score": req.max_score.strip(),
        "memo": req.memo.strip(),
    }
    data = load_counsel(name)
    logs = data.get("logs", [])
    logs.insert(0, entry)
    counsel_ref(name).set({
        "student_name": name, "logs": logs[:300],
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }, merge=True)
    return {"success": True, "counsel": build_counsel_view(name)}


class CounselLogDeleteReq(BaseModel):
    student_name: str
    log_id: str


@app.post("/api/admin/counsel/log/delete", dependencies=[Depends(verify_admin)])
def delete_counsel_log(req: CounselLogDeleteReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    data = load_counsel(name)
    logs = [l for l in data.get("logs", []) if l.get("id") != req.log_id]
    counsel_ref(name).set({"logs": logs, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}, merge=True)
    return {"success": True, "counsel": build_counsel_view(name)}


# ── 상담 메모 ──────────────────────────────────────────
#   상담하면서 그때그때 적어 둔 메모. 종합 소견서를 쓸 때 함께 읽는다.
class CounselMemoReq(BaseModel):
    student_name: str
    text: str


@app.post("/api/admin/counsel/memo", dependencies=[Depends(verify_admin)])
def add_counsel_memo(req: CounselMemoReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    text = req.text.strip()
    if not name:
        return {"success": False, "detail": "학생을 먼저 선택해주세요."}
    if not text:
        return {"success": False, "detail": "메모 내용을 입력해주세요."}

    entry = {
        "id": uuid.uuid4().hex[:12],
        "at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "text": text[:4000],
    }
    data = load_counsel(name)
    memos = data.get("memos", [])
    memos.insert(0, entry)
    counsel_ref(name).set({
        "student_name": name, "memos": memos[:300],
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }, merge=True)
    return {"success": True, "counsel": build_counsel_view(name)}


class CounselMemoDeleteReq(BaseModel):
    student_name: str
    memo_id: str


@app.post("/api/admin/counsel/memo/delete", dependencies=[Depends(verify_admin)])
def delete_counsel_memo(req: CounselMemoDeleteReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    name = req.student_name.strip()
    data = load_counsel(name)
    memos = [m for m in data.get("memos", []) if m.get("id") != req.memo_id]
    counsel_ref(name).set({"memos": memos, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}, merge=True)
    return {"success": True, "counsel": build_counsel_view(name)}


# ── 통합 종합 소견 ──────────────────────────────────────
@app.post("/api/admin/counsel/summary", dependencies=[Depends(verify_admin)])
async def make_summary(req: CounselNameReq):
    """1~4번을 한 장으로 묶어 학부모 상담에 그대로 쓸 수 있는 소견서를 만든다."""
    name = req.student_name.strip()
    view = build_counsel_view(name)

    has = []
    if view["naesin"]["avg"] is not None or view["mock"]["avg"] is not None: has.append("성적")
    for k, t in (view.get("tendencies") or {}).items():
        if t.get("axes"):
            has.append(t.get("set_name") or get_tendency_set(k)["name"])
    if view.get("record_eval"): has.append("학생부평가")
    if view.get("logs"): has.append("학습기록")
    if view.get("memos"): has.append("상담메모")
    if not has:
        return {"success": False, "detail": "성적·성향검사·학생부·학습기록 중 아무거나 하나만 채우시면 소견서를 만들 수 있습니다."}

    prompt = f"""당신은 학원 원장님을 대신해 학부모 상담 소견서를 쓰는 진학 상담 전문가입니다.
아래 자료를 종합해 학부모님께 그대로 전달할 수 있는 한 장짜리 소견서를 작성하세요.

[학생] {name}
[확보된 자료] {', '.join(has)}

[학생 기본 정보]
{fmt_profile_block(view)}

[성적]
{fmt_grade_block(view)}

[학습 성향]
{fmt_tendency_block(view)}


[학생부 정성 평가]
{view.get('record_eval', '') or '평가 전'}

[원내 학습 기록]
{fmt_log_block(view)}
{f"(기록된 점수 평균 {view['log_avg']}%)" if view.get('log_avg') is not None else ''}

[원장님 상담 메모 — 직접 보고 적으신 내용입니다. 다른 어떤 자료보다 우선해서 반영하세요]
{fmt_memo_block(view)}

[반드시 지킬 것]
1. 위 자료에 없는 사실을 지어내지 마세요. 빠진 자료는 '아직 확보되지 않았다'고 적으세요.
1-1. [원장님 상담 메모]는 원장님이 학생을 직접 보고 적으신 것입니다. 숫자로 드러나지 않는 사정(가정 형편, 건강, 태도 변화, 진로 고민 등)이 담겨 있으니, 소견서 곳곳에 자연스럽게 녹여 반영하세요. 메모 내용과 다른 자료가 어긋나면 메모를 따르세요.
2. 대학 이름은 위 성적 항목에 적힌 라인의 대학만 쓰세요.
3. 학부모님이 읽습니다. 전문 용어는 풀어 쓰고, 아이를 깎아내리지 마세요.
4. 전체 분량은 A4 한 장 정도로 압축하세요.

[출력 형식 — 제목을 그대로 쓸 것]
## 한 줄 요약
(이 학생을 한 문장으로)

## 지금 어디에 서 있는가
(성적과 학습 태도를 묶어 4~6문장)

## 수시 · 정시 전략
(비중과 이유, 현재 가능 라인을 3~5문장으로)

## 이 아이의 가장 큰 강점
(2가지)

## 반드시 고쳐야 할 것
(2가지. 무엇을 어떻게 바꿀지까지)

## 앞으로 학원에서 할 지도
(4가지. 원장님이 실제로 실행할 항목으로)

## 가정에서 도와주실 일
(2~3가지)
"""
    try:
        res = await asyncio.to_thread(lambda: safe_generate(prompt))
        text = (res.text or "").strip()
    except Exception as e:
        return {"success": False, "detail": f"AI 소견 작성 실패: {friendly_ai_error(e)}"}

    at = datetime.now().strftime("%Y-%m-%d %H:%M")
    counsel_ref(name).set({"summary": {"text": text, "at": at}, "updated_at": at}, merge=True)
    return {"success": True, "summary": {"text": text, "at": at}}


# ── 입결 자료 (엑셀 업로드) ─────────────────────────────
#   원장님이 이미 엑셀로 관리하시는 입결 자료를 그대로 올려 쓴다.
#   파일마다 열 구성이 달라서, 먼저 열 이름을 읽어 보여주고
#   "이 열이 대학, 이 열이 등급" 하고 짝지어 받은 뒤에 저장한다.
# 💡 입결 자료는 전형 종류에 따라 견줄 성적이 다르다.
#    수시(교과·종합)는 내신, 논술은 논술전형 입결, 정시는 수능 — 셋을 섞으면 판단이 어긋난다.
UNIV_KINDS = ("susi", "nonsul", "jeongsi", "yeche")
UNIV_KIND_LABELS = {"susi": "수시", "nonsul": "논술", "jeongsi": "정시", "yeche": "예체능"}


def normalize_univ_kind(value: str) -> str:
    v = str(value or "").strip().lower()
    if v.startswith("정") or v == "jeongsi":
        return "jeongsi"
    if v.startswith("논") or v in ("nonsul", "논술"):
        return "nonsul"
    # 예체능 — 실기가 함께 반영되어 수능·내신만으로는 판단할 수 없다
    if v.startswith("예") or v in ("yeche", "yechenung", "arts", "실기"):
        return "yeche"
    return "susi"


UNIV_CHUNK_SIZE = 700          # Firestore 문서 하나에 담을 행 수(최대)
# 💡 Firestore 문서 하나는 1MiB를 넘을 수 없다. 비고·주요사항처럼 긴 칸이 많은 자료는
#    700줄이 1MiB를 넘어 저장이 통째로 실패했다. 줄 수와 함께 크기로도 끊는다.
UNIV_CHUNK_BYTES = 600_000


def _univ_chunks(rows: list) -> list:
    """입결 줄을 Firestore 문서 하나에 들어갈 만큼씩 나눈다."""
    chunks, cur, size = [], [], 0
    for r in rows:
        n = len(json.dumps(r, ensure_ascii=False).encode("utf-8")) + 16
        if cur and (len(cur) >= UNIV_CHUNK_SIZE or size + n > UNIV_CHUNK_BYTES):
            chunks.append(cur)
            cur, size = [], 0
        cur.append(r)
        size += n
    if cur:
        chunks.append(cur)
    return chunks


def save_univ_rows(rows: list) -> None:
    """입결 자료 전체를 새로 저장한다.

    💡 예전에는 기존 문서를 먼저 다 지우고 새로 썼다. 그러다 중간에 쓰기가 실패하면
       (문서가 너무 크거나 연결이 끊기면) 기존 자료까지 사라졌다. 이제는 새 자료를
       다른 이름의 문서에 먼저 다 쓰고, 다 써진 다음에만 예전 문서를 지운다.
       실패하면 새로 쓴 것만 지우고 예전 자료는 그대로 둔다."""
    old_ids = [d.id for d in db.collection("univ_table").stream()]
    gen = datetime.now().strftime("g%Y%m%d%H%M%S%f")
    written = []
    try:
        for i, chunk in enumerate(_univ_chunks(rows)):
            doc_id = f"{gen}_{i:04d}"
            db.collection("univ_table").document(doc_id).set({"rows": chunk})
            written.append(doc_id)
    except Exception:
        for doc_id in written:
            try:
                db.collection("univ_table").document(doc_id).delete()
            except Exception:
                pass
        invalidate_univ_cache()
        raise
    for doc_id in old_ids:
        if doc_id not in written:
            db.collection("univ_table").document(doc_id).delete()
    invalidate_univ_cache()
UNIV_MAX_ROWS = 30000


def _sheet_names(raw: bytes, filename: str):
    if (filename or "").lower().endswith(".csv"):
        return ["(csv)"]
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    names = list(wb.sheetnames)
    wb.close()
    return names


def _read_sheet(raw: bytes, filename: str, sheet: str = "", max_rows: int = 0):
    """엑셀(.xlsx) 또는 CSV를 읽어 [[셀,...], ...] 로 돌려준다.
    💡 실제 입결 파일은 시트가 여러 개이고 첫 시트가 표지인 경우가 많아
       시트를 고를 수 있어야 한다."""
    name = (filename or "").lower()
    if name.endswith(".csv"):
        for enc in ("utf-8-sig", "cp949", "euc-kr", "utf-8"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("CSV 파일의 글자 인코딩을 읽지 못했습니다.")
        import csv as _csv
        return [row for row in _csv.reader(io.StringIO(text))]

    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError("서버에 엑셀 읽기 기능이 준비되지 않았습니다. 잠시 후 다시 시도해주세요.")
    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    target = sheet if sheet and sheet in wb.sheetnames else wb.sheetnames[0]
    ws = wb[target]
    cap = max_rows or (UNIV_MAX_ROWS + 40)
    rows = []
    for r in ws.iter_rows(values_only=True):
        rows.append(["" if c is None else str(c).strip().replace("\n", " ") for c in r])
        if len(rows) >= cap:
            break
    wb.close()
    return rows


def _is_dummy_row(row) -> bool:
    """'*' 나 '-' 만 늘어놓은 안내용 더미 줄인지."""
    vals = [c for c in row if str(c).strip()]
    return bool(vals) and all(str(c).strip() in ("*", "-", "·", "–") for c in vals)


def _merge_header(rows, header_idx: int, span: int = 1):
    """헤더가 두 줄로 나뉜 파일이 많다. 윗줄과 아랫줄을 합쳐 하나로 만든다.
    예) 윗줄 '최종등록자 대학별환산' + 아랫줄 '70% cut' → '최종등록자 대학별환산 70% cut'"""
    if header_idx >= len(rows):
        return []
    width = max((len(r) for r in rows[header_idx:header_idx + span + 6]), default=0)

    def at(ri, ci):
        if ri >= len(rows):
            return ""
        r = rows[ri]
        return r[ci] if ci < len(r) else ""

    out = []
    for c in range(width):
        parts = []
        # 병합 셀 때문에 윗줄이 비어 있으면 왼쪽에서 이어받는다
        top = at(header_idx, c)
        if not top:
            for back in range(c - 1, -1, -1):
                prev = at(header_idx, back)
                if prev:
                    # 바로 왼쪽 칸이 비어 있던 구간만 이어받는다
                    if all(not at(header_idx, k) for k in range(back + 1, c + 1)):
                        top = prev
                    break
        if top:
            parts.append(top)
        for s in range(1, span + 1):
            sub = at(header_idx + s, c)
            if sub and sub not in parts:
                parts.append(sub)
        label = " ".join(parts).strip()
        out.append(label or f"(이름 없는 {c + 1}번째 열)")
    return out


def _guess_header_row(rows) -> int:
    """값이 가장 많이 채워진 앞쪽 줄을 헤더로 본다."""
    best, best_score = 0, -1
    for i, r in enumerate(rows[:25]):
        filled = sum(1 for c in r if str(c).strip())
        # 숫자만 잔뜩 있는 줄은 데이터일 가능성이 높으니 점수를 깎는다
        numeric = sum(1 for c in r if _num(c) is not None)
        score = filled - numeric * 2
        if score > best_score:
            best, best_score = i, score
    return best


# ── 입결 자료 표준 양식 ──────────────────────────────────
# 💡 쓰시던 엑셀을 그대로 올려 열을 하나하나 짝지어도 되지만, 매번 짝짓는 게 번거롭다.
# 아래 표준 양식대로 채워 오면 열 짝짓기가 자동으로 끝난다 — 그 '기준이 되는 틀'.
# 수시와 정시는 보는 숫자가 달라서(수시: 인원·수능최저·경쟁률 / 정시: 영어등급) 양식을 나눴다.
# (key, 열 이름, 필수 여부, 예시, 설명)
_COL_UNIV = ("univ", "대학", True, "중앙대학교",
             "대학 이름. '중앙대', '중앙대학교' 어느 쪽이든 괜찮습니다. 캠퍼스가 다르면 '고려대학교(세종)'처럼 적어주세요.")
_COL_REGION = ("region", "소재지", False, "서울 동작구",
               "이 칸을 채우면 학생의 지원 가능 대학이 지도 위에 표시됩니다. '서울 동작구'처럼 시도와 시군구를 함께 적으면 가장 정확합니다.")
_COL_MAJOR = ("major", "학과", True, "미디어커뮤니케이션학부", "모집단위·학과 이름.")
_COL_YEAR = ("year", "연도", False, "2026", "이 입결이 어느 학년도 자료인지.")
_COL_NOTE = ("note", "비고", False, "", "그 밖에 상담 때 같이 보고 싶은 내용.")

UNIV_TEMPLATES = {
    "susi": {
        "label": "수시",
        "filename": "입결자료_수시양식.xlsx",
        "columns": [
            _COL_UNIV, _COL_REGION, _COL_MAJOR,
            ("type", "전형 유형", False, "학생부종합", "전형의 큰 갈래. 학생부교과 / 학생부종합 / 논술 / 실기 등."),
            ("subtype", "세부 전형", False, "지역균형", "그 전형 안의 세부 이름. 예: 지역균형, ACE, 일반전형 등."),
            ("quota", "모집 인원", False, "12", "모집 인원."),
            ("method", "전형 방법", False, "학생부 100%", "전형 요소별 반영 비율. 예: 학생부 100%, 학생부70+면접30 등."),
            ("subjects", "반영 과목", False, "전과목", "내신 산출에 반영하는 과목. 예: 국,수,영,탐구2 / 전과목 등."),
            ("cut50", "50%컷", False, "1.9", "합격자 50%컷(중간) 등급."),
            ("cut70", "70%컷", True, "2.1", "합격자 70%컷 등급. 합격선 판단의 기준으로 씁니다."),
            ("min_suneung", "수능최저", False, "국수영탐 3합 7",
             "수능 최저학력기준. 적어두면 상담 때 학과마다 함께 보여줍니다."),
            ("rate", "경쟁률", False, "12.4", "경쟁률. 숫자만 적어주세요(예: 12.4)."),
            ("key_points", "학교별 주요 사항", False, "서류 100%, 전공적합성보다 학업역량 비중 큼",
             "학생부종합에서 이 대학만의 평가 잣대나 유의사항. 모집요강에 적힌 내용을 옮겨두면 "
             "상담 화면에서 학과마다 함께 보여주고, 학생부 평가에도 참고합니다."),
            _COL_YEAR, _COL_NOTE,
        ],
        "samples": [
            {"univ": "중앙대학교", "region": "서울 동작구", "major": "미디어커뮤니케이션학부",
             "type": "학생부교과", "subtype": "지역균형", "quota": "12",
             "method": "학생부 100%", "subjects": "국,수,영,사/과 중 3과목",
             "cut50": "1.9", "cut70": "2.1",
             "min_suneung": "국수영탐 3합 7", "rate": "12.4",
             "key_points": "서류 100%, 학업역량 비중 큼", "year": "2026", "note": ""},
            {"univ": "아주대학교", "region": "경기 수원시 영통구", "major": "경영학과",
             "type": "학생부종합", "subtype": "ACE", "quota": "20",
             "method": "서류 100%", "subjects": "전과목",
             "cut50": "2.4", "cut70": "2.7",
             "min_suneung": "없음", "rate": "9.8",
             "key_points": "면접 없음, 전공 관련 탐구의 연속성 중시", "year": "2026", "note": ""},
        ],
        "tips": [
            "● 첫 줄(열 이름)은 지우거나 바꾸지 마세요. 이 이름을 보고 프로그램이 알아서 열을 짝지어 줍니다.",
            "● 2번째 줄부터가 실제 자료입니다. 예시로 넣어둔 두 줄은 지우고 쓰시면 됩니다.",
            "● 합격선은 70%컷을 기준으로 판단합니다. 70%컷이 없으면 50%컷으로 대신합니다.",
            "● 수시 자료는 학생의 내신 등급과 견줍니다. 등급이 아닌 점수로 적으실 거면 올릴 때 '점수 종류'를 바꿔주세요.",
            "● 전형 유형(학생부교과/학생부종합/논술/실기 등)과 세부 전형(그 학교만의 전형 이름)을 나눠 적으면, 상담 화면에서 학과마다 두 가지를 함께 볼 수 있습니다.",
            "● 소재지를 채우면 상담 화면 지도에 지원 가능 대학이 표시됩니다. 비워두면 이름이 알려진 대학은 자동으로 채워집니다.",
            "● 논술 자료는 올릴 때 '논술'을 골라주세요. 같은 양식을 그대로 쓰시면 됩니다.",
        ],
    },
    "yeche": {
        "label": "예체능",
        "filename": "입결자료_예체능양식.xlsx",
        "columns": [
            _COL_UNIV, _COL_REGION, _COL_MAJOR,
            ("track", "계열", False, "음악", "음악 / 미술 / 체육 / 연기·무용 등."),
            ("type", "전형 유형", False, "실기위주", "전형의 큰 갈래. 실기위주 / 학생부교과(실기) / 수능위주(실기) 등."),
            ("subtype", "세부 전형", False, "일반전형", "그 전형 안의 세부 이름."),
            ("quota", "모집 인원", False, "15", "모집 인원."),
            ("method", "전형 방법", False, "실기 70 + 수능 30",
             "실기와 수능·학생부의 반영 비율. 예: 실기 70+수능 30, 실기 100 등."),
            ("practical", "실기 종목", False, "피아노 자유곡 1곡",
             "무엇을 어떻게 보는지. 예: 피아노 자유곡 1곡 / 기초디자인 / 100m·제자리멀리뛰기."),
            ("practical_note", "실기 기준", False, "지정곡 없음, 4분 이내",
             "실기에서 눈여겨보는 점이나 조건. 상담 때 그대로 보여줍니다."),
            ("subjects", "수능 반영 과목", False, "국어,영어",
             "수능을 반영한다면 어떤 과목인지. 예: 국어,영어 / 국수탐 중 상위 2. 실기 100%면 비워두세요."),
            ("metric_col", "점수종류", False, "백분위 합",
             "아래 컷이 무엇으로 적힌 숫자인지. 예체능은 수시(학생부 등급)와 정시(수능 백분위)를 "
             "한 파일에 함께 담게 되므로 줄마다 적어둡니다. '백분위 합' / '백분위' / '등급' / '점수'."),
            ("cut50", "50%컷", False, "",
             "합격자 50%컷. 수능을 반영하면 그 기준 점수를, 실기 100%면 비워두세요."),
            ("cut70", "70%컷", False, "",
             "합격자 70%컷. 이 값이 있어야 합격선을 숫자로 견줄 수 있습니다. 실기 100%라 숫자가 없으면 비워두셔도 되고, 그때는 목록에만 보입니다."),
            ("rate", "경쟁률", False, "18.5", "경쟁률. 숫자만 적어주세요."),
            _COL_YEAR, _COL_NOTE,
        ],
        "samples": [
            {"univ": "한양대학교", "region": "서울 성동구", "major": "성악과", "track": "음악",
             "type": "실기위주", "subtype": "일반전형", "quota": "15",
             "method": "실기 70 + 수능 30", "practical": "가곡·아리아 각 1곡",
             "practical_note": "암보 필수, 반주자 동반", "subjects": "국어,영어",
             "metric_col": "백분위 합",
             "cut50": "150.0", "cut70": "145.0", "rate": "18.5", "year": "2026", "note": ""},
            {"univ": "경희대학교", "region": "서울 동대문구", "major": "체육학과", "track": "체육",
             "type": "실기위주", "subtype": "일반전형", "quota": "20",
             "method": "실기 100", "practical": "제자리멀리뛰기·배근력·20m 왕복달리기",
             "practical_note": "종목별 환산표 적용", "subjects": "",
             "metric_col": "",
             "cut50": "", "cut70": "", "rate": "12.3", "year": "2026", "note": "수능 미반영"},
        ],
        "tips": [
            "● 첫 줄(열 이름)은 지우거나 바꾸지 마세요. 이 이름을 보고 프로그램이 알아서 열을 짝지어 줍니다.",
            "● 2번째 줄부터가 실제 자료입니다. 예시로 넣어둔 두 줄은 지우고 쓰시면 됩니다.",
            "● 예체능은 실기 비중이 커서 수능 점수만으로는 합격 여부를 판단할 수 없습니다. 그래서 '실기 종목'과 '전형 방법'을 함께 적어두면 상담 화면에서 학과마다 같이 보여줍니다.",
            "● 수능을 반영하는 전형이면 '수능 반영 과목'과 70%컷을 채워주세요. 그러면 학생 백분위와 견줘 가능·부족을 숫자로 보여줍니다.",
            "● 실기 100% 전형이라 수능 컷이 없으면 50%컷·70%컷을 비워두세요. 그런 학과는 합격선 비교 없이 목록과 실기 정보만 보여줍니다.",
            "● 예체능은 수시(학생부 등급)와 정시(수능 백분위)를 한 파일에 같이 담게 됩니다. 줄마다 '점수종류' 칸에 '등급' 또는 '백분위 합'을 적어두면 줄마다 알맞은 기준으로 견줍니다. 비워두면 올릴 때 고른 종류를 씁니다.",
            "● 올릴 때 '이 자료는 수시인가요, 정시인가요?'에서 반드시 '예체능'을 골라주세요.",
            "● 소재지를 채우면 상담 화면 지도에 표시됩니다.",
        ],
    },
    "jeongsi": {
        "label": "정시",
        "filename": "입결자료_정시양식.xlsx",
        "columns": [
            _COL_UNIV, _COL_REGION, _COL_MAJOR,
            ("type", "전형", False, "수능위주(일반전형)", "전형 이름."),
            ("subjects", "반영 과목", False, "국수탐",
             "이 대학이 백분위를 몇 과목 반영하는지. '국수탐'(3과목) / '국어,수학'(2과목) / "
             "'국수탐 중 상위 2' 처럼 적으면 그대로 계산합니다. 비우면 국수탐 3과목으로 봅니다."),
            ("cut50", "50%컷", False, "89.5", "합격자 50%컷(중간)."),
            ("cut70", "70%컷", True, "88.0", "합격자 70%컷. 합격선 판단의 기준으로 씁니다."),
            ("eng", "영어등급", False, "2", "영어 반영·최저 등급."),
            _COL_YEAR, _COL_NOTE,
        ],
        "samples": [
            {"univ": "부산대학교", "region": "부산 금정구", "major": "경영학과",
             "type": "수능위주(일반전형)", "subjects": "국수탐",
             "cut50": "265.0", "cut70": "258.0", "eng": "2",
             "year": "2026", "note": "국어+수학+탐구평균 백분위 합"},
            {"univ": "충남대학교", "region": "대전 유성구", "major": "행정학부",
             "type": "수능위주(일반전형)", "subjects": "국어,수학",
             "cut50": "172.0", "cut70": "168.0", "eng": "3",
             "year": "2026", "note": "국어+수학 두 과목만 반영"},
        ],
        "tips": [
            "● 첫 줄(열 이름)은 지우거나 바꾸지 마세요. 이 이름을 보고 프로그램이 알아서 열을 짝지어 줍니다.",
            "● 2번째 줄부터가 실제 자료입니다. 예시로 넣어둔 두 줄은 지우고 쓰시면 됩니다.",
            "● 합격선은 70%컷을 기준으로 판단합니다. 70%컷이 없으면 50%컷으로 대신합니다.",
            "● 정시 자료는 학생의 수능 백분위(또는 원점수)와 견줍니다. 올릴 때 '점수 종류'를 백분위 평균/백분위 합/점수 중 맞는 것으로 골라주세요.",
            "● 대학마다 반영 과목 수가 다릅니다(2과목·3과목). '반영 과목' 칸에 '국수탐' / '국어,수학' / '국수탐 중 상위 2'처럼 적어두면, 그 대학 방식대로 학생 백분위를 더해 견줍니다. 비워두면 국수탐 3과목으로 봅니다.",
            "● 농어촌·기회균등 같은 특별전형은 합격선이 낮아 일반 학생 기준을 왜곡합니다. '전형' 칸에 그 이름을 적어두면 상담 화면에서 빼고 볼 수 있습니다.",
            "● 소재지를 채우면 상담 화면 지도에 지원 가능 대학이 표시됩니다. 비워두면 이름이 알려진 대학은 자동으로 채워집니다.",
        ],
    },
}

# 예전 이름 — 수시 양식을 가리킨다
UNIV_TEMPLATE_COLUMNS = UNIV_TEMPLATES["susi"]["columns"]

# 자동 짝짓기용 — 열 이름에 이 낱말이 들어 있으면 그 자리로 본다
UNIV_HEADER_HINTS = {
    "univ": ["대학명", "대학교", "대학", "학교명", "univ"],
    "major": ["모집단위", "학과", "전공", "학부", "major"],
    "type": ["전형유형", "전형명", "전형", "type"],
    "subtype": ["세부전형", "세부전형명", "전형세부", "세부", "subtype"],
    "method": ["전형방법", "반영방법", "선발방법", "method"],
    "subjects": ["반영과목", "반영교과", "교과목", "subjects"],
    "track": ["계열", "모집계열", "track"],
    "region": ["소재지", "지역", "위치", "캠퍼스소재", "region"],
    "year": ["학년도", "연도", "년도", "year"],
    "quota": ["모집인원", "인원", "선발인원", "quota"],
    "cut70": ["70%컷", "70퍼컷", "70컷", "70%", "70cut"],
    "cut50": ["50%컷", "50퍼컷", "50컷", "50%", "50cut", "평균등급", "중간값"],
    "min_suneung": ["수능최저", "최저학력", "최저기준", "수능최저학력기준", "최저"],
    "rate": ["경쟁률", "경쟁율", "지원율", "rate"],
    "cut": ["기준점수", "합격선", "등급컷", "커트", "cut", "점수"],
    "metric_col": ["점수종류", "점수구분", "기준구분", "metric"],
    "eng": ["영어등급", "영어", "eng"],
    "practical": ["실기종목", "실기과목", "실기", "practical"],
    "key_points": ["학교별주요사항", "주요사항", "평가기준", "유의사항", "keypoints"],
    "practical_note": ["실기기준", "실기안내", "실기비고"],
    "note": ["비고", "메모", "note"],
}


def guess_univ_mapping(columns: list) -> dict:
    """열 이름을 보고 무엇이 무엇인지 스스로 짝지어 본다.
    표준 양식대로 올렸으면 이것만으로 짝짓기가 끝난다."""
    norm = [re.sub(r"[\s()·\-_/]", "", str(c or "")).lower() for c in columns]
    out, used = {}, set()
    # 💡 이름이 똑같은 짝을 '모든 열'에 대해 먼저 맞춘 뒤에야 '들어 있는' 짝을 본다.
    #    한 열씩 끝까지 보던 예전 방식에서는, 앞자리 열쇠가 가진 느슨한 낱말이
    #    뒷자리 열쇠의 정확한 이름을 가로챘다. ('점수종류' 열을 기준점수(cut)가
    #    '점수'로 집어가 버려서, 줄마다 점수 종류를 적어도 무시됐다.)
    for exact in (True, False):
        for key, hints in UNIV_HEADER_HINTS.items():
            if key in out:
                continue
            for hint in hints:
                h = hint.lower()
                for i, c in enumerate(norm):
                    if i in used or not c:
                        continue
                    if (c == h) if exact else (h in c):
                        out[key] = i
                        used.add(i)
                        break
                if key in out:
                    break
    return out


def build_univ_template_xlsx(kind: str = "susi") -> bytes:
    """수시/정시 표준 양식 엑셀 파일을 만들어 돌려준다 (작성 안내 시트 포함)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    spec = UNIV_TEMPLATES.get(kind) or UNIV_TEMPLATES["susi"]
    columns = spec["columns"]

    wb = Workbook()
    ws = wb.active
    ws.title = f"{spec['label']}입결"

    head_fill = PatternFill("solid", fgColor="1F3864")
    req_fill = PatternFill("solid", fgColor="C00000")
    white_bold = Font(color="FFFFFF", bold=True, size=11)

    for i, (_key, label, required, _example, _desc) in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=i, value=label + ("*" if required else ""))
        cell.fill = req_fill if required else head_fill
        cell.font = white_bold
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[cell.column_letter].width = max(12, min(30, len(label) * 2 + 9))
    for r, sample in enumerate(spec["samples"], start=2):
        for i, (key, *_rest) in enumerate(columns, start=1):
            ws.cell(row=r, column=i, value=sample.get(key, ""))
    ws.freeze_panes = "A2"

    guide = wb.create_sheet("작성안내")
    guide.column_dimensions["A"].width = 16
    guide.column_dimensions["B"].width = 10
    guide.column_dimensions["C"].width = 24
    guide.column_dimensions["D"].width = 86
    for i, text in enumerate(["열 이름", "필수", "예시", "설명"], start=1):
        c = guide.cell(row=1, column=i, value=text)
        c.fill = head_fill
        c.font = white_bold
    for r, (_key, label, required, example, desc) in enumerate(columns, start=2):
        guide.cell(row=r, column=1, value=label)
        guide.cell(row=r, column=2, value="필수" if required else "선택")
        guide.cell(row=r, column=3, value=example)
        guide.cell(row=r, column=4, value=desc)
    for r, line in enumerate(spec["tips"], start=len(columns) + 3):
        guide.cell(row=r, column=1, value=line)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_univ_export_xlsx(kind: str, rows: list) -> bytes:
    """지금 저장돼 있는 입결 자료를 표준 양식 그대로 엑셀로 만든다.

    💡 이미 수천 줄을 올려두셨는데 '반영 과목' 같은 칸을 새로 채우려고 원본을
       다시 만드는 건 너무 번거롭다. 저장된 내용을 그대로 양식에 부어 내려주면,
       빈 칸만 채워서 다시 올리면 된다."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    spec = UNIV_TEMPLATES.get(kind) or UNIV_TEMPLATES["susi"]
    columns = spec["columns"]

    wb = Workbook()
    ws = wb.active
    ws.title = f"{spec['label']}입결"

    head_fill = PatternFill("solid", fgColor="1F3864")
    req_fill = PatternFill("solid", fgColor="C00000")
    empty_fill = PatternFill("solid", fgColor="FFF2CC")   # 채워 넣으시라고 노란 칸
    white_bold = Font(color="FFFFFF", bold=True, size=11)

    for i, (_key, label, required, _example, _desc) in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=i, value=label + ("*" if required else ""))
        cell.fill = req_fill if required else head_fill
        cell.font = white_bold
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[cell.column_letter].width = max(12, min(30, len(label) * 2 + 9))

    for r, row in enumerate(rows, start=2):
        for i, (key, *_rest) in enumerate(columns, start=1):
            # 컷은 저장할 때 70%컷을 우선 썼으므로 되돌려 줄 때도 같은 자리에 넣는다
            if key == "cut70":
                v = row.get("cut70", row.get("cut", ""))
            elif key == "cut50":
                v = row.get("cut50", "")
            else:
                v = row.get(key, "")
            c = ws.cell(row=r, column=i, value="" if v is None else v)
            if (v is None or v == "") and key == "subjects":
                c.fill = empty_fill
    ws.freeze_panes = "A2"

    guide = wb.create_sheet("작성안내")
    guide.column_dimensions["A"].width = 16
    guide.column_dimensions["B"].width = 10
    guide.column_dimensions["C"].width = 24
    guide.column_dimensions["D"].width = 86
    for i, text in enumerate(["열 이름", "필수", "예시", "설명"], start=1):
        c = guide.cell(row=1, column=i, value=text)
        c.fill = head_fill
        c.font = white_bold
    for r, (_key, label, required, example, desc) in enumerate(columns, start=2):
        guide.cell(row=r, column=1, value=label)
        guide.cell(row=r, column=2, value="필수" if required else "선택")
        guide.cell(row=r, column=3, value=example)
        guide.cell(row=r, column=4, value=desc)
    base = len(columns) + 3
    guide.cell(row=base, column=1, value="※ 이 파일은 지금 저장돼 있는 자료를 그대로 내려받은 것입니다.")
    guide.cell(row=base + 1, column=1, value="※ 노란 칸(반영 과목)을 채운 뒤 그대로 다시 올리시면 됩니다. 올릴 때 '덧붙이기'는 끄세요.")
    for r, line in enumerate(spec["tips"], start=base + 3):
        guide.cell(row=r, column=1, value=line)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@app.get("/api/admin/univ_table/export", dependencies=[Depends(verify_admin)])
def export_univ_table(kind: str = "jeongsi"):
    """저장된 입결 자료를 표준 양식 엑셀로 내려받는다 (빈 칸만 채워 다시 올리도록)."""
    key = normalize_univ_kind(kind)
    rows = [r for r in load_univ_table() if normalize_univ_kind(r.get("kind", "susi")) == key]
    if not rows:
        raise HTTPException(status_code=404, detail=f"{UNIV_KIND_LABELS.get(key, key)} 자료가 없습니다.")
    template_key = key if key in UNIV_TEMPLATES else "susi"
    try:
        data = build_univ_export_xlsx(template_key, rows)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"엑셀을 만들지 못했습니다: {e}")
    label = UNIV_KIND_LABELS.get(key, key)
    fname = urllib.parse.quote(f"입결자료_{label}_내려받기.xlsx".encode("utf-8"))
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )


@app.get("/api/admin/univ_table/template", dependencies=[Depends(verify_admin)])
def download_univ_template(kind: str = "susi"):
    key = normalize_univ_kind(kind)
    if key not in UNIV_TEMPLATES:
        key = "susi"
    try:
        data = build_univ_template_xlsx(key)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"양식을 만들지 못했습니다: {e}")
    fname = urllib.parse.quote(UNIV_TEMPLATES[key]["filename"].encode("utf-8"))
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )


@app.post("/api/admin/univ_table/preview", dependencies=[Depends(verify_admin)])
async def preview_univ_table(file: UploadFile = File(...), sheet: str = Form(""),
                             header_row: int = Form(-1), header_span: int = Form(0)):
    """올린 파일의 시트 목록·열 이름·앞부분 몇 줄을 돌려준다 (짝짓기 화면용)."""
    raw = await file.read()
    if not raw:
        return {"success": False, "detail": "빈 파일입니다."}
    try:
        sheets = _sheet_names(raw, file.filename)
        rows = _read_sheet(raw, file.filename, sheet, max_rows=80)
    except Exception as e:
        return {"success": False, "detail": f"파일을 읽지 못했습니다: {e}"}
    if not rows:
        return {"success": False, "detail": "내용이 없는 시트입니다."}

    hidx = header_row if header_row >= 0 else _guess_header_row(rows)
    hidx = max(0, min(hidx, len(rows) - 1))
    span = max(0, min(int(header_span or 0), 3))
    columns = _merge_header(rows, hidx, span)

    # 헤더 아래 실제 데이터 줄
    body = [r for r in rows[hidx + span + 1:] if any(str(c).strip() for c in r) and not _is_dummy_row(r)]
    width = len(columns)
    sample = [[(r[i] if i < len(r) else "") for i in range(width)] for r in body[:5]]

    # 전체 줄 수는 따로 세어 본다 (미리보기는 80줄만 읽었으므로)
    try:
        all_rows = _read_sheet(raw, file.filename, sheet, max_rows=UNIV_MAX_ROWS + 40)
        total = len([r for r in all_rows[hidx + span + 1:]
                     if any(str(c).strip() for c in r) and not _is_dummy_row(r)])
    except Exception:
        total = len(body)

    # 헤더를 고르기 쉽도록 앞 15줄을 그대로 보여준다
    head_preview = [[(r[i] if i < len(r) else "") for i in range(min(width or 12, 14))] for r in rows[:15]]

    # 열 이름만 보고 자동으로 짝지어 본다 — 표준 양식이면 이것만으로 끝난다
    auto = guess_univ_mapping(columns)
    # 💡 수시/정시 양식의 '필수' 열(대학·학과·70%컷)은 서로 똑같아서, 필수 열만
    # 보고 고르면 늘 먼저 나오는 수시로만 판정된다(실제로 정시 파일을 올려도
    # '수시'로 잘못 판정되던 버그). 두 양식에만 있는 나머지 열(세부 전형·전형
    # 방법·반영 과목 vs 영어등급)까지 함께 보고, 더 많이 들어맞는 쪽을 고른다.
    is_template, template_kind, best_score = False, "", -1
    for key, spec in UNIV_TEMPLATES.items():
        required = [k for k, _l, req, *_x in spec["columns"] if req]
        if not all(k in auto for k in required):
            continue
        all_keys = [k for k, *_rest in spec["columns"]]
        score = sum(1 for k in all_keys if k in auto)
        if score > best_score:
            is_template, template_kind, best_score = True, key, score

    return {"success": True, "sheets": sheets, "sheet": sheet or (sheets[0] if sheets else ""),
            "header_row": hidx, "header_span": span, "columns": columns, "sample": sample,
            "row_count": total, "filename": file.filename, "head_preview": head_preview,
            "auto_mapping": auto, "is_template": is_template, "template_kind": template_kind}


@app.post("/api/admin/univ_table/import", dependencies=[Depends(verify_admin)])
async def import_univ_table(
    file: UploadFile = File(...),
    mapping: str = Form(...),
    label: str = Form(""),
    sheet: str = Form(""),
    header_row: int = Form(-1),
    header_span: int = Form(0),
    append: bool = Form(False),
    kind: str = Form("susi"),
):
    """짝지어 준 열 구성대로 입결 자료를 저장한다.
    kind는 이 자료가 수시용인지 정시용인지 — 견줄 성적이 달라진다."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    try:
        m = json.loads(mapping)
    except ValueError:
        return {"success": False, "detail": "열 짝짓기 정보를 읽지 못했습니다."}

    raw = await file.read()
    try:
        rows = _read_sheet(raw, file.filename, sheet, max_rows=UNIV_MAX_ROWS + 40)
    except Exception as e:
        return {"success": False, "detail": f"파일을 읽지 못했습니다: {e}"}

    hidx = header_row if header_row >= 0 else _guess_header_row(rows)
    span = max(0, min(int(header_span or 0), 3))
    body = [r for r in rows[hidx + span + 1:]
            if any(str(c).strip() for c in r) and not _is_dummy_row(r)]
    if not body:
        return {"success": False, "detail": "저장할 내용이 없습니다. 헤더 줄을 제대로 골랐는지 확인해주세요."}

    def cell(r, key):
        idx = m.get(key)
        if idx is None or idx == "" or int(idx) < 0:
            return ""
        idx = int(idx)
        return str(r[idx]).strip() if idx < len(r) else ""

    fixed_metric = str(m.get("metric", "grade"))
    # 💡 'percentile_sum'을 빠뜨려서, 올릴 때 '백분위 합'을 골라도 조용히 '등급'으로
    #    저장되고 있었다(화면에서는 고른 대로 보여 원인을 찾기 어려웠음).
    if fixed_metric not in ("grade", "percentile", "percentile_sum", "score", "eng_grade"):
        fixed_metric = "grade"
    kind = normalize_univ_kind(kind)

    def metric_of(r):
        # 점수 종류가 행마다 다른 파일(예: '점수구분' 열에 백분위/환산점수)을 위해
        raw_txt = cell(r, "metric_col")
        if not raw_txt:
            return fixed_metric
        t = raw_txt.replace(" ", "")
        if "백분위" in t and ("합" in t or "국수탐" in t):
            return "percentile_sum"
        if "백분위" in t:
            return "percentile"
        if "등급" in t:
            return "grade"
        if "점수" in t or "환산" in t or "표준" in t or "원점" in t:
            return "score"
        return fixed_metric

    entries, skipped = [], 0
    for r in body:
        univ = cell(r, "univ")
        # 💡 표준 양식은 50%컷·70%컷을 따로 받는다. 합격선 판단은 70%컷을 쓰고,
        #    70%컷이 비어 있으면 50%컷으로, 그것도 없으면 예전 '기준점수' 열로 대신한다.
        cut70 = _num(cell(r, "cut70"))
        cut50 = _num(cell(r, "cut50"))
        cut = cut70 if cut70 is not None else (cut50 if cut50 is not None else _num(cell(r, "cut")))
        # 💡 예체능은 실기 100% 전형처럼 수능 합격선 숫자가 아예 없는 학과가 많다.
        #    그런 줄까지 버리면 목록에서 통째로 사라지므로, 예체능은 컷이 없어도 담는다.
        if not univ or (cut is None and kind != "yeche"):
            skipped += 1
            continue
        e = {
            "univ": univ[:60],
            "major": cell(r, "major")[:80],
            "track": cell(r, "track")[:20],
            "type": cell(r, "type")[:40],
            "subtype": cell(r, "subtype")[:40],
            "method": cell(r, "method")[:80],
            "subjects": cell(r, "subjects")[:80],
            "cut": round(cut, 3) if cut is not None else None,
            "metric": metric_of(r),
            "kind": kind,
            "note": cell(r, "note")[:120],
        }
        if cut70 is not None:
            e["cut70"] = round(cut70, 3)
        if cut50 is not None:
            e["cut50"] = round(cut50, 3)
        quota = _num(cell(r, "quota"))
        if quota is not None:
            e["quota"] = int(quota)
        rate = _num(cell(r, "rate"))
        if rate is not None:
            e["rate"] = round(rate, 2)
        for key in ("practical", "practical_note", "key_points"):
            v = cell(r, key)
            if v:
                e[key] = v[:120]
        min_suneung = cell(r, "min_suneung")
        if min_suneung:
            e["min_suneung"] = min_suneung[:60]
        year = cell(r, "year")
        if year:
            e["year"] = year[:10]
        region = cell(r, "region")
        if region:
            e["region"] = region[:20]
        eng = _num(cell(r, "eng"))
        if eng is not None:
            e["eng"] = round(eng, 2)
        entries.append(e)
        if len(entries) >= UNIV_MAX_ROWS:
            break

    if not entries:
        return {"success": False, "detail": "대학 이름과 기준 점수를 모두 읽어낸 줄이 하나도 없습니다. 헤더 줄과 열 짝짓기를 확인해주세요."}

    existing = []
    if append:
        invalidate_univ_cache()          # 덧붙일 때는 캐시 말고 DB에 실제로 있는 자료에 붙인다
        existing = load_univ_table()

    merged = (existing + entries)[:UNIV_MAX_ROWS]
    try:
        save_univ_rows(merged)
    except Exception as e:
        print("[univ_table/import] 저장 실패:", repr(e))
        return {"success": False,
                "detail": f"DB에 저장하지 못했습니다. 기존 자료는 그대로 남아 있습니다. ({type(e).__name__}: {str(e)[:200]})"}
    meta_prev = load_univ_meta() if append else {}
    labels = [x for x in [meta_prev.get("label", ""), (label or file.filename or "").strip()] if x]
    kinds = {}
    for e in merged:
        k = e.get("kind", "susi")
        kinds[k] = kinds.get(k, 0) + 1
    invalidate_univ_cache()
    db.collection("settings").document("univ_table_meta").set({
        "label": " + ".join(dict.fromkeys(labels))[:160] or "입결 자료",
        "count": len(merged),
        "metric": fixed_metric,
        "susi_count": kinds.get("susi", 0),
        "nonsul_count": kinds.get("nonsul", 0),
        "jeongsi_count": kinds.get("jeongsi", 0),
        "uploaded_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })

    total_rows = len(body)
    warning = ""
    if skipped > len(entries):
        warning = (f"전체 {total_rows}줄 중 {len(entries)}줄만 읽었고 {skipped}줄은 건너뛰었습니다. "
                   f"헤더 줄과 '대학'·'기준 점수' 열을 다시 확인해주세요.")
    elif len(entries) >= UNIV_MAX_ROWS:
        warning = f"자료가 너무 많아 앞에서부터 {UNIV_MAX_ROWS:,}줄까지만 저장했습니다."
    elif skipped:
        warning = f"{skipped}줄은 대학 이름이나 기준 점수가 비어 있어 건너뛰었습니다."
    return {"success": True, "count": len(entries), "stored": len(merged), "skipped": skipped,
            "total_rows": total_rows, "metric": fixed_metric, "warning": warning}


# 수능 성적으로 견주는 점수 종류 — 이 기준으로 저장된 자료는 정시 자료다.
SUNEUNG_METRICS = ("percentile", "percentile_sum", "score", "eng_grade")


def fix_kind_by_metric(row: dict) -> dict:
    """갈래가 '수시'인데 점수 기준이 백분위·점수처럼 수능 기준이면 정시로 본다.

    💡 수시는 정의상 내신 등급으로 견주므로 '수시 + 백분위 합' 같은 조합은
       성립하지 않는다. 올릴 때 화면의 수시/정시 선택을 놓치면 기본값(수시)
       그대로 저장돼 정시 자료가 통째로 수시로 묻히는 일이 실제로 있었고,
       그러면 정시 지도에 아무것도 뜨지 않는다. 원장님이 직접 갈래를 다시
       맞추지 않아도 되도록 읽을 때 자동으로 바로잡는다.
       (논술은 원장님이 직접 고른 값이므로 건드리지 않는다.)"""
    if row.get("kind", "susi") in ("susi", "", None) and row.get("metric") in SUNEUNG_METRICS:
        row = dict(row)
        row["kind"] = "jeongsi"
    return row


# 💡 입결 자료는 수천 줄인데 원장님이 가끔 올릴 뿐 거의 바뀌지 않는다. 그런데
#    상담 화면을 한 번 열 때마다(상담 카드 → 목표 대학 거리 → 지도) 같은 자료를
#    Firestore에서 통째로 두세 번씩 다시 읽어 느렸다. 한 번 읽어두고 재사용한다.
_univ_table_cache = {"rows": None, "at": 0.0}
UNIV_CACHE_TTL = 300.0     # 5분 — 여러 대에 나눠 떠 있을 때를 대비한 안전장치


def invalidate_univ_cache():
    """자료를 새로 올리거나 고친 직후 — 다음 요청은 다시 읽어오게 한다."""
    _univ_table_cache["rows"] = None
    _univ_table_cache["at"] = 0.0


def load_univ_table() -> list:
    if db is None:
        return []
    now = time.time()
    cached = _univ_table_cache["rows"]
    if cached is not None and (now - _univ_table_cache["at"]) < UNIV_CACHE_TTL:
        return cached
    out = []
    for d in db.collection("univ_table").stream():
        out.extend(fix_kind_by_metric(r) for r in ((d.to_dict() or {}).get("rows") or []))
    _univ_table_cache["rows"] = out
    _univ_table_cache["at"] = now
    return out


def load_univ_meta() -> dict:
    if db is None:
        return {}
    doc = db.collection("settings").document("univ_table_meta").get()
    return doc.to_dict() if doc.exists else {}


@app.get("/api/admin/univ_table", dependencies=[Depends(verify_admin)])
def get_univ_table(q: str = "", limit: int = 50):
    meta = load_univ_meta()
    rows = load_univ_table()
    key = q.strip()
    if key:
        rows = [r for r in rows if key in r.get("univ", "") or key in r.get("major", "")]
    return {"success": True, "meta": meta, "count": len(rows), "rows": rows[:max(1, min(500, limit))]}


@app.post("/api/admin/univ_table/clear", dependencies=[Depends(verify_admin)])
def clear_univ_table():
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    for d in db.collection("univ_table").stream():
        d.reference.delete()
    db.collection("settings").document("univ_table_meta").delete()
    invalidate_univ_cache()
    return {"success": True}


@app.post("/api/admin/univ_table/fix_metric", dependencies=[Depends(verify_admin)])
def fix_univ_metric(kind: str = Form(...), from_metric: str = Form(...), to_metric: str = Form(...)):
    """이미 저장된 자료의 '점수 종류'를 통째로 바꾼다.
    예) 정시 자료를 올릴 때 '기준 점수의 종류'를 등급 그대로 두고 올려서, 백분위 자료인데
    등급으로 잘못 저장됐을 때 — 다시 올리지 않고 바로 고칠 수 있게."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    kind_n = normalize_univ_kind(kind)
    valid_metrics = ("grade", "percentile", "percentile_sum", "score", "eng_grade")
    if to_metric not in valid_metrics:
        return {"success": False, "detail": "바꿀 점수 종류가 올바르지 않습니다."}
    # 💡 "any" = 지금 값이 무엇이든 — 화면에서 지금 무엇으로 저장돼 있는지 확신하기
    #    어려울 때(고치기를 눌러도 '해당 자료 없음'만 반복될 때) 쓰라고 열어둔다.
    if from_metric != "any" and from_metric not in valid_metrics:
        return {"success": False, "detail": "지금 점수 종류가 올바르지 않습니다."}

    rows = load_univ_table()
    changed = 0
    for r in rows:
        if normalize_univ_kind(r.get("kind", "susi")) != kind_n:
            continue
        if from_metric != "any" and r.get("metric", "grade") != from_metric:
            continue
        if r.get("metric", "grade") == to_metric:
            continue
        r["metric"] = to_metric
        changed += 1
    if changed:
        save_univ_rows(rows)
        # 목록 화면 위쪽에 뜨는 '등급 기준/백분위 기준' 문구도, 자료 전체가 이번에
        # 바뀐 갈래 하나뿐이었다면 함께 맞춰준다 (수시·정시가 섞여 있으면 그대로 둠)
        meta = load_univ_meta()
        if meta:
            all_kinds = {normalize_univ_kind(r.get("kind", "susi")) for r in rows}
            if all_kinds == {kind_n}:
                meta["metric"] = to_metric
                db.collection("settings").document("univ_table_meta").set(meta)
    if changed:
        invalidate_univ_cache()
    return {"success": True, "changed": changed}


@app.post("/api/admin/univ_table/fix_kind", dependencies=[Depends(verify_admin)])
def fix_univ_kind(from_kind: str = Form(...), to_kind: str = Form(...)):
    """이미 저장된 자료의 갈래(수시/논술/정시)를 통째로 바꾼다.
    예) 정시 표준 양식을 올렸는데 화면의 '수시/정시' 선택을 그대로 두고 올려서
    (또는 옛 버전의 자동판정 오류로) 전부 '수시'로 잘못 저장됐을 때 —
    다시 올리지 않고 바로 고칠 수 있게. 이 갈래 전체를 바꾸므로, 같은 갈래
    안에 서로 다른 자료가 섞여 있지 않을 때만 안전하다(관리자가 확인 후 사용)."""
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    to_n = normalize_univ_kind(to_kind)
    # 💡 "any" = 지금 갈래가 무엇이든 (저장된 값이 뭔지 확신하기 어려울 때)
    from_n = "any" if str(from_kind).strip().lower() == "any" else normalize_univ_kind(from_kind)
    if from_n == to_n:
        return {"success": False, "detail": "지금 갈래와 바꿀 갈래가 같습니다."}

    rows = load_univ_table()
    changed = 0
    for r in rows:
        cur = normalize_univ_kind(r.get("kind", "susi"))
        if from_n != "any" and cur != from_n:
            continue
        if cur == to_n:
            continue
        r["kind"] = to_n
        changed += 1
    if changed:
        save_univ_rows(rows)
    if changed:
        invalidate_univ_cache()
    return {"success": True, "changed": changed}


# ─────────────────────────────────────────────────────────
# 대학 소재지 — 지원 가능 대학을 지도에 뿌리기 위한 자료
#   입결 엑셀에 '소재지' 열이 있으면 그것을 먼저 쓰고, 없으면 아래 표로 채운다.
#   시군구 이름은 화면에서 쓰는 지도 데이터(korea-map.js, 통계청 2013 행정구역)와
#   같은 표기를 써야 지도 위에서 짝이 맞는다. (예: 수원시는 '수원시영통구'처럼 구까지)
# ─────────────────────────────────────────────────────────
SIDO_CODES = {
    "서울": "11", "부산": "21", "대구": "22", "인천": "23", "광주": "24", "대전": "25",
    "울산": "26", "세종": "29", "경기": "31", "강원": "32", "충북": "33", "충남": "34",
    "전북": "35", "전남": "36", "경북": "37", "경남": "38", "제주": "39",
}
SIDO_NAMES = {v: k for k, v in SIDO_CODES.items()}
# 특별시·광역시·특별자치시 — 이 안의 시군구는 구/군이라 이름이 '시'로 시작하지 않는다
METRO_SIDO = {"서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종"}
# 길게 적힌 시도 이름도 알아듣게
SIDO_ALIASES = {
    "서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천",
    "광주광역시": "광주", "대전광역시": "대전", "울산광역시": "울산",
    "세종특별자치시": "세종", "세종시": "세종", "경기도": "경기",
    "강원도": "강원", "강원특별자치도": "강원", "충청북도": "충북", "충청남도": "충남",
    "전라북도": "전북", "전북특별자치도": "전북", "전라남도": "전남",
    "경상북도": "경북", "경상남도": "경남", "제주특별자치도": "제주", "제주도": "제주",
}

UNIV_REGIONS = {
    # ── 서울 ──
    "서울대": ("11", "관악구"), "연세대": ("11", "서대문구"), "고려대": ("11", "성북구"),
    "서강대": ("11", "마포구"), "성균관대": ("11", "종로구"), "한양대": ("11", "성동구"),
    "중앙대": ("11", "동작구"), "경희대": ("11", "동대문구"), "한국외대": ("11", "동대문구"),
    "서울시립대": ("11", "동대문구"), "건국대": ("11", "광진구"), "동국대": ("11", "중구"),
    "홍익대": ("11", "마포구"), "숙명여대": ("11", "용산구"), "국민대": ("11", "성북구"),
    "숭실대": ("11", "동작구"), "세종대": ("11", "광진구"), "광운대": ("11", "노원구"),
    "명지대": ("11", "서대문구"), "상명대": ("11", "종로구"), "서울여대": ("11", "노원구"),
    "성신여대": ("11", "성북구"), "덕성여대": ("11", "도봉구"), "동덕여대": ("11", "성북구"),
    "이화여대": ("11", "서대문구"), "삼육대": ("11", "노원구"), "서경대": ("11", "성북구"),
    "한성대": ("11", "성북구"), "서울과학기술대": ("11", "노원구"), "서울과기대": ("11", "노원구"),
    "한국체육대": ("11", "송파구"), "서울교대": ("11", "서초구"), "서울교육대": ("11", "서초구"),
    "총신대": ("11", "동작구"), "장로회신학대": ("11", "광진구"), "감리교신학대": ("11", "서대문구"),
    "성공회대": ("11", "구로구"), "추계예술대": ("11", "서대문구"),
    "한국예술종합": ("11", "성북구"), "한예종": ("11", "성북구"),
    "서울기독대": ("11", "은평구"), "kc대": ("11", "강서구"),
    "육군사관": ("11", "노원구"), "경기대(서울)": ("11", "서대문구"),
    # ── 경기 ──
    "아주대": ("31", "수원시영통구"), "경기대": ("31", "수원시영통구"),
    "성균관대(자연)": ("31", "수원시장안구"), "성균관대(수원)": ("31", "수원시장안구"),
    "경희대(국제)": ("31", "용인시기흥구"), "단국대": ("31", "용인시수지구"),
    "명지대(자연)": ("31", "용인시처인구"), "한국외대(글로벌)": ("31", "용인시처인구"),
    "강남대": ("31", "용인시기흥구"), "용인대": ("31", "용인시처인구"),
    "루터대": ("31", "용인시기흥구"), "칼빈대": ("31", "용인시처인구"),
    "한양대(erica)": ("31", "안산시상록구"), "한양대(안산)": ("31", "안산시상록구"),
    "한신대": ("31", "오산시"), "대진대": ("31", "포천시"), "차의과학대": ("31", "포천시"),
    "가천대": ("31", "성남시수정구"), "을지대": ("31", "성남시수정구"),
    "신한대": ("31", "의정부시"), "한세대": ("31", "군포시"), "평택대": ("31", "평택시"),
    "협성대": ("31", "화성시"), "수원대": ("31", "화성시"), "수원가톨릭대": ("31", "화성시"),
    "가톨릭대": ("31", "부천시원미구"), "서울신학대": ("31", "부천시원미구"),
    "안양대": ("31", "안양시만안구"), "성결대": ("31", "안양시만안구"),
    "경동대(양주)": ("31", "양주시"), "서정대": ("31", "양주시"),
    "동국대(바이오메디)": ("31", "고양시일산동구"), "동국대(일산)": ("31", "고양시일산동구"),
    "한국항공대": ("31", "고양시덕양구"), "중앙대(안성)": ("31", "안성시"),
    "한경대": ("31", "안성시"), "한경국립대": ("31", "안성시"),
    # ── 인천 ──
    # 인천 남구는 2018년에 미추홀구로 이름이 바뀌었다
    "인하대": ("23", "미추홀구"), "인천대": ("23", "연수구"), "경인교대": ("23", "계양구"),
    "경인교육대": ("23", "계양구"), "인천가톨릭대": ("23", "강화군"),
    "가천대(메디컬)": ("23", "남동구"),
    # ── 부산 ──
    "부산대": ("21", "금정구"), "동아대": ("21", "사하구"), "부경대": ("21", "남구"),
    "한국해양대": ("21", "영도구"), "동의대": ("21", "부산진구"), "경성대": ("21", "남구"),
    "신라대": ("21", "사상구"), "부산외대": ("21", "금정구"), "동서대": ("21", "사상구"),
    "고신대": ("21", "영도구"), "동명대": ("21", "남구"), "부산가톨릭대": ("21", "금정구"),
    "부산교대": ("21", "연제구"), "부산교육대": ("21", "연제구"),
    # ── 대구 ──
    "경북대": ("22", "북구"), "계명대": ("22", "달서구"), "대구교대": ("22", "남구"),
    "대구교육대": ("22", "남구"), "대구보건대": ("22", "북구"),
    # ── 인천·경기 외 광역시 ──
    "전남대": ("24", "북구"), "조선대": ("24", "동구"), "지스트": ("24", "북구"),
    "광주과학기술원": ("24", "북구"), "gist": ("24", "북구"), "호남대": ("24", "광산구"),
    "광주대": ("24", "남구"), "광주여대": ("24", "광산구"), "남부대": ("24", "광산구"),
    "송원대": ("24", "남구"), "광주교대": ("24", "북구"), "광주교육대": ("24", "북구"),
    "충남대": ("25", "유성구"), "한남대": ("25", "대덕구"), "배재대": ("25", "서구"),
    "목원대": ("25", "서구"), "대전대": ("25", "동구"), "우송대": ("25", "동구"),
    "한밭대": ("25", "유성구"), "카이스트": ("25", "유성구"), "kaist": ("25", "유성구"),
    "한국과학기술원": ("25", "유성구"), "을지대(대전)": ("25", "중구"),
    "침례신학대": ("25", "유성구"), "대전교대": ("25", "서구"), "대전교육대": ("25", "서구"),
    "울산대": ("26", "남구"), "유니스트": ("26", "울주군"), "unist": ("26", "울주군"),
    "울산과학기술원": ("26", "울주군"), "울산과학대": ("26", "동구"),
    "고려대(세종)": ("29", "세종시"), "홍익대(세종)": ("29", "세종시"),
    "한국영상대": ("29", "세종시"),
    # ── 강원 ──
    "강원대": ("32", "춘천시"), "연세대(미래)": ("32", "원주시"), "연세대(원주)": ("32", "원주시"),
    "한림대": ("32", "춘천시"), "강릉원주대": ("32", "강릉시"), "상지대": ("32", "원주시"),
    "한라대": ("32", "원주시"), "가톨릭관동대": ("32", "강릉시"), "경동대": ("32", "고성군"),
    "강원대(삼척)": ("32", "삼척시"), "춘천교대": ("32", "춘천시"), "춘천교육대": ("32", "춘천시"),
    # ── 충북 ──
    "충북대": ("33", "청주시흥덕구"), "한국교통대": ("33", "충주시"),
    "청주대": ("33", "청주시상당구"), "서원대": ("33", "청주시흥덕구"),
    "세명대": ("33", "제천시"), "건국대(글로컬)": ("33", "충주시"), "건국대(충주)": ("33", "충주시"),
    "중원대": ("33", "괴산군"), "한국교원대": ("33", "청주시흥덕구"),
    "청주교대": ("33", "청주시흥덕구"), "청주교육대": ("33", "청주시흥덕구"),
    "유원대": ("33", "영동군"), "극동대": ("33", "음성군"),
    # ── 충남 ──
    "단국대(천안)": ("34", "천안시동남구"), "순천향대": ("34", "아산시"), "호서대": ("34", "아산시"),
    "선문대": ("34", "아산시"), "남서울대": ("34", "천안시서북구"),
    "상명대(천안)": ("34", "천안시동남구"), "백석대": ("34", "천안시동남구"),
    "공주대": ("34", "공주시"), "한국기술교육대": ("34", "천안시동남구"),
    "코리아텍": ("34", "천안시동남구"), "나사렛대": ("34", "천안시서북구"),
    "건양대": ("34", "논산시"), "중부대": ("34", "금산군"), "청운대": ("34", "홍성군"),
    "한서대": ("34", "서산시"), "공주교대": ("34", "공주시"), "공주교육대": ("34", "공주시"),
    # ── 전북 ──
    "전북대": ("35", "전주시덕진구"), "원광대": ("35", "익산시"), "전주대": ("35", "전주시완산구"),
    "군산대": ("35", "군산시"), "우석대": ("35", "완주군"), "호원대": ("35", "군산시"),
    "예수대": ("35", "전주시완산구"), "한일장신대": ("35", "완주군"),
    "전주교대": ("35", "전주시완산구"), "전주교육대": ("35", "전주시완산구"),
    # ── 전남 ──
    "순천대": ("36", "순천시"), "목포대": ("36", "무안군"), "목포해양대": ("36", "목포시"),
    "동신대": ("36", "나주시"), "초당대": ("36", "무안군"), "세한대": ("36", "영암군"),
    "광주가톨릭대": ("36", "나주시"), "한국에너지공대": ("36", "나주시"), "켄텍": ("36", "나주시"),
    "목포가톨릭대": ("36", "목포시"),
    # ── 경북 ──
    "포항공대": ("37", "포항시남구"), "포스텍": ("37", "포항시남구"), "postech": ("37", "포항시남구"),
    "한동대": ("37", "포항시북구"), "영남대": ("37", "경산시"), "대구대": ("37", "경산시"),
    "대구가톨릭대": ("37", "경산시"), "경일대": ("37", "경산시"), "대구한의대": ("37", "경산시"),
    "금오공대": ("37", "구미시"), "안동대": ("37", "안동시"), "위덕대": ("37", "경주시"),
    "동국대(경주)": ("37", "경주시"), "경주대": ("37", "경주시"), "김천대": ("37", "김천시"),
    "경운대": ("37", "구미시"), "대구예술대": ("37", "칠곡군"),
    # ── 경남 ──
    "경상국립대": ("38", "진주시"), "경상대": ("38", "진주시"), "창원대": ("38", "창원시의창구"),
    "인제대": ("38", "김해시"), "경남대": ("38", "창원시마산합포구"), "영산대": ("38", "양산시"),
    "부산장신대": ("38", "김해시"), "가야대": ("38", "김해시"),
    "진주교대": ("38", "진주시"), "진주교육대": ("38", "진주시"), "한국국제대": ("38", "진주시"),
    # ── 제주 ──
    "제주대": ("39", "제주시"), "제주국제대": ("39", "제주시"),
    # ── 캠퍼스가 갈린 대학 ──
    # 💡 받아 온 입결 자료는 캠퍼스가 갈린 대학도 '대학 주소' 한 줄만 적어 놓는 일이
    #    많아(단국대(천안)에 용인 주소, 고려대(세종)에 성북 주소), 그대로 두면 지도에서
    #    엉뚱한 지역에 찍힌다. 캠퍼스 이름이 적혀 온 줄은 여기서 바로잡는다.
    "가야대(김해)": ("38", "김해시"),
    "가천대(글로벌)": ("31", "성남시수정구"), "가천대(메디컬)": ("23", "남동구"),
    "가톨릭대(성심)": ("31", "부천시원미구"), "가톨릭대(성신)": ("11", "종로구"),
    "가톨릭대(성의)": ("11", "서초구"),
    "강원대(강릉)": ("32", "강릉시"), "강원대(원주)": ("32", "원주시"),
    "강원대(도계)": ("32", "삼척시"),
    "건양대(메디컬)": ("25", "서구"),
    "경동대(원주문막)": ("32", "원주시"),
    "경북대(상주)": ("37", "상주시"),
    "경상국립대(창원)": ("38", "창원시의창구"), "경상국립대(칠암)": ("38", "진주시"),
    "계명대(대명)": ("22", "남구"), "계명대(성서)": ("22", "달서구"),
    "공주대(예산)": ("34", "예산군"), "공주대(천안)": ("34", "천안시서북구"),
    "단국대(죽전)": ("31", "용인시수지구"),
    "대구한의대(삼성)": ("37", "경산시"),
    "동국대(wise)": ("37", "경주시"),
    "동아대(승학)": ("21", "사하구"), "동아대(구덕)": ("21", "서구"),
    "동아대(부민)": ("21", "서구"),
    "동양대(영주)": ("37", "영주시"), "동양대(동두천)": ("31", "동두천시"),
    "명지대(서울)": ("11", "서대문구"),
    "목포대(담양)": ("36", "담양군"),
    "부경대(용당)": ("21", "남구"),
    "부산대(밀양)": ("38", "밀양시"), "부산대(양산)": ("38", "양산시"),
    "상명대(서울)": ("11", "종로구"),
    "성신여대(돈암수정)": ("11", "성북구"), "성신여대(미아운정)": ("11", "강북구"),
    "신한대(의정부)": ("31", "의정부시"), "신한대(동두천)": ("31", "동두천시"),
    "안양대(강화)": ("23", "강화군"),
    "연세대(국제)": ("23", "연수구"),
    "영남대(대구)": ("22", "남구"), "영산대(양산)": ("38", "양산시"),
    "우석대(전주)": ("35", "전주시완산구"),
    "유원대(아산)": ("34", "아산시"),
    "을지대(성남)": ("31", "성남시수정구"), "을지대(의정부)": ("31", "의정부시"),
    "인제대(부산)": ("21", "부산진구"),
    "전남대(여수)": ("36", "여수시"), "전북대(익산)": ("35", "익산시"),
    "제주대(사라)": ("39", "제주시"),
    "중부대(고양)": ("31", "고양시덕양구"), "중앙대(다빈치)": ("31", "안성시"),
    "창원대(거창)": ("38", "거창군"),
    "청운대(인천)": ("23", "미추홀구"),
    "한경국립대(안성)": ("31", "안성시"), "한경국립대(평택)": ("31", "평택시"),
    "한국교통대(의왕)": ("31", "의왕시"), "한국교통대(증평)": ("33", "증평군"),
    "한국외대(글)": ("31", "용인시처인구"),
    "한서대(태안)": ("34", "태안군"),
    "호서대(아산)": ("34", "아산시"), "호서대(천안)": ("34", "천안시동남구"),
    "호서대(당진)": ("34", "당진시"),
}

# 캠퍼스를 가리키는 말 — '고려대 세종캠퍼스'처럼 붙어 오면 캠퍼스별 소재지로 찾는다
UNIV_CAMPUS_HINTS = ["세종", "글로벌", "국제", "erica", "안산", "미래", "원주문막", "원주",
                     "천안", "경주", "자연", "수원", "안성", "충주", "글로컬", "삼척", "일산",
                     "바이오메디", "메디컬", "대전", "서울", "양주",
                     # 입결 자료에 실제로 적혀 오는 캠퍼스 이름들
                     "김해", "성심", "성신", "성의", "강릉", "도계", "상주", "창원", "칠암",
                     "대명", "성서", "예산", "죽전", "삼성", "wise", "승학", "구덕", "부민",
                     "영주", "동두천", "담양", "용당", "밀양", "양산", "돈암수정", "미아운정",
                     "의정부", "강화", "대구", "전주", "아산", "성남", "부산", "여수", "익산",
                     "사라", "고양", "다빈치", "거창", "인천", "평택", "의왕", "증평",
                     "태안", "당진", "글"]


def normalize_univ_name(name: str) -> str:
    """'서울대학교' → '서울대' 처럼 견주기 좋은 형태로 다듬는다."""
    s = re.sub(r"\s+", "", str(name or "")).lower()
    s = s.replace("캠퍼스", "").replace("학교", "")
    s = re.sub(r"[\[\]{}<>]", "", s)
    return s


def univ_lookup_keys(name: str) -> list:
    """캠퍼스까지 맞춘 키를 먼저, 그다음 본교 키를 돌려준다."""
    s = normalize_univ_name(name)
    if not s:
        return []
    inner = re.findall(r"[(（]([^)）]*)[)）]", s)
    base = re.sub(r"[(（][^)）]*[)）]", "", s).strip()
    keys = []
    campus_words = []
    for token in inner:
        for hint in UNIV_CAMPUS_HINTS:
            if hint in token:
                campus_words.append(hint)
    # 괄호가 없더라도 '한양대erica'처럼 뒤에 붙어 오는 경우
    if not campus_words:
        for hint in UNIV_CAMPUS_HINTS:
            if base.endswith(hint) and len(base) > len(hint) + 1:
                campus_words.append(hint)
                base = base[: -len(hint)]
                break
    for w in campus_words:
        keys.append(f"{base}({w})")
    keys.append(base)
    return keys


def univ_has_multi_campus(univ: str) -> bool:
    """이 대학이 캠퍼스를 여러 곳 두고 있는지 (내장 소재지 표 기준).

    💡 '연세대'라고만 적혀 오면 본교(서울) 자리로 찍히는데, 실제로는 미래(원주)
       캠퍼스 자료일 수 있다. 그런 대학은 소재지를 직접 적어주셔야 정확하다."""
    keys = univ_lookup_keys(univ)
    base = keys[-1] if keys else ""
    if not base:
        return False
    # '연세대'가 본교로 들어 있고, '연세대(...)' 형태가 하나라도 더 있으면 여러 곳
    return any(k.startswith(base + "(") for k in UNIV_REGIONS)


def trim_to_sigungu(rest: str) -> str:
    """시도를 떼고 남은 글자에서 시군구까지만 남긴다.

    💡 어디가·대학알리미에서 받은 자료는 소재지가 '경상남도 김해시 삼계로 208'처럼
       도로명 주소 전체로 들어온다. 그대로 두면 시군구가 '김해시삼계로208'이 되어
       지도에서 짝을 못 찾는다. 도로명·번지를 잘라내 '김해시'만 남긴다.
       '수원시 영통구'처럼 시 아래 구가 또 있는 곳은 둘 다 살린다."""
    t = str(rest or "")
    m = re.match(r"([가-힣]{1,6}?[시군구])", t)
    if not m:
        return t
    head, tail = m.group(1), t[m.end():]
    if head.endswith("시"):
        m2 = re.match(r"([가-힣]{1,6}?구)", tail)
        if m2:
            head += m2.group(1)
    return head


def resolve_univ_region(univ: str, region_text: str = "") -> dict:
    """대학이 어느 시도·시군구에 있는지 정한다.
    ① 엑셀 '소재지' 열 → ② 내장 소재지 표 → ③ 알 수 없음."""
    txt = re.sub(r"\s+", " ", str(region_text or "")).strip()
    if txt:
        flat = txt.replace(" ", "")
        # 긴 이름('서울특별시')을 먼저 맞춰 보고, 그다음 짧은 이름('서울')을 본다
        hit = None
        for full, short in sorted(SIDO_ALIASES.items(), key=lambda kv: -len(kv[0])):
            if flat.startswith(full):
                hit = (short, flat[len(full):])
                break
        if hit is None:
            for short, code in SIDO_CODES.items():
                if flat.startswith(short):
                    rest = flat[len(short):]
                    # 💡 '서울시 동작구'처럼 짧은 이름 뒤에 시/도가 더 붙어 오면 그것까지 떼야
                    #    '동작구'가 남는다. 안 떼면 '시동작구'가 되어 지도에서 짝을 못 찾는다.
                    #    다만 도(道)에서는 '경기 시흥시'처럼 시군구 이름이 '시'로 시작할 수 있어
                    #    '도'만 떼고 '시'는 건드리지 않는다.
                    tails = ("특별자치시", "광역시", "특별시", "시") if short in METRO_SIDO \
                        else ("특별자치도", "도")
                    for tail in tails:
                        if rest.startswith(tail):
                            rest = rest[len(tail):]
                            break
                    hit = (short, rest)
                    break
        if hit:
            short, rest = hit
            # 세종은 시 전체가 하나의 시군구다. 읍·면을 적어 와도 지도에서는 한 칸이므로
            # 무엇이 적혀 있든 '세종시'로 본다.
            rest = "세종시" if short == "세종" else trim_to_sigungu(rest)
            return {"sido": short, "sido_code": SIDO_CODES[short], "sigungu": rest, "source": "file"}

    for key in univ_lookup_keys(univ):
        hit = UNIV_REGIONS.get(key)
        if hit:
            code, sigungu = hit
            return {"sido": SIDO_NAMES[code], "sido_code": code, "sigungu": sigungu, "source": "table"}
    return {"sido": "", "sido_code": "", "sigungu": "", "source": "unknown"}


# 💡 "가능한 대학"을 다 보여주면 한참 아래 대학까지 수백 곳이 쏟아져 상담에 쓸 수 없다.
#    점수 기준마다 단위가 다르므로(등급 1~9 / 백분위 0~100 / 백분위 합 0~300),
#    기준별로 '한 칸'의 크기를 정해 두고 그 칸으로 상향·적정·안정을 가른다.
UNIV_BAND_BY_METRIC = {
    "grade": 0.5,
    "percentile": 5.0,
    "percentile_sum": 12.0,
    "score": 12.0,
    "eng_grade": 0.5,
}
UNIV_LINE_LABELS = {"challenge": "상향", "fit": "적정", "safe": "안정", "low": "많이 낮음"}


def univ_line_of(gap, metric: str) -> str:
    """내 점수와 컷의 차이를 상향·적정·안정·많이 낮음으로 가른다.
    gap 은 '모자란 정도'라 음수면 내가 컷을 넘어선 것."""
    if gap is None:
        return ""
    band = UNIV_BAND_BY_METRIC.get(metric, 12.0)
    if gap > band:
        return "far"          # 한 칸보다 더 모자람 — 지금은 무리
    if gap > 0:
        return "challenge"    # 조금 모자람 — 상향 지원권
    if gap >= -band:
        return "fit"          # 컷 언저리 — 적정
    if gap >= -band * 2:
        return "safe"         # 여유 있음 — 안정
    return "low"              # 너무 아래 — 상담에서 볼 필요가 적다


class UnivPossibleReq(BaseModel):
    student_name: str = ""
    kind: str = "jeongsi"
    # 비워두면 학생의 실제 성적으로 본다. 숫자를 넣으면 '그 점수라면 어디까지
    # 가능한지'를 미리 본다 — 성적이 오르내릴 때를 대비한 상담용.
    percentile_sum: Optional[float] = None
    percentile: Optional[float] = None
    grade: Optional[float] = None
    eng_grade: Optional[float] = None
    # 과목별로 직접 넣거나(kor/math/tamgu), 지금 성적에서 ±로 움직여 본다(kor_delta 등)
    kor: Optional[float] = None
    math: Optional[float] = None
    tamgu: Optional[float] = None
    kor_delta: float = 0
    math_delta: float = 0
    tamgu_delta: float = 0
    only_reachable: bool = False
    # 농어촌·기회균등 같은 특별전형은 합격선이 낮아 일반 학생 기준을 왜곡한다
    exclude_special: bool = True
    # 내 점수에서 어느 정도 범위만 볼지 — 기본은 상향·적정·안정까지만 본다
    # (한참 아래 대학까지 다 나오면 상담에 쓸 수 없어서)
    lines: List[str] = ["challenge", "fit", "safe"]
    limit: int = 80


@app.post("/api/admin/counsel/univ_possible", dependencies=[Depends(verify_admin)])
def get_univ_possible(req: UnivPossibleReq):
    """가능한 '대학'을 먼저 보여주고, 대학마다 가능한 '학과'와 모자란 점수를 함께 준다.

    💡 지도는 지역별로 훑어보는 용도라 '어느 대학이 되는지'를 한눈에 보기 어려웠다.
       여기서는 대학을 가까운 순서로 줄 세우고, 그 안에 학과를 담아 돌려준다.
       '가능 백분위'를 넣으면 학생 실제 성적 대신 그 점수로 견줘, 성적이 이만큼
       되면 어디까지 열리는지 미리 볼 수 있다."""
    rows = load_univ_table()
    if not rows:
        return {"success": False, "detail": "입결 자료가 아직 올라오지 않았습니다. '입결 자료(엑셀) 관리'에서 먼저 올려주세요."}

    name = (req.student_name or "").strip()
    mine_all = {"grade": None, "percentile": None, "percentile_sum": None, "score": None, "eng_grade": None}
    if name:
        mine_all = student_scores(build_counsel_view(name))

    # 직접 넣은 값이 있으면 그것을 우선한다(가정 점수로 미리 보기)
    used = dict(mine_all)
    overridden = []
    for key in ("percentile_sum", "percentile", "grade", "eng_grade"):
        v = getattr(req, key, None)
        if v is not None:
            used[key] = float(v)
            overridden.append(key)

    # 💡 과목별로 얼마나 오르내렸을 때 어디가 달라지는지 — 상담에서 가장 많이 묻는 것.
    #    값을 직접 넣거나(kor=70), 지금 성적에서 ±로 움직여 볼 수 있다(kor_delta=+5).
    base_pcts = dict(mine_all.get("subject_pcts") or {})
    pcts = dict(base_pcts)
    for key, field, delta_field in (("국어", "kor", "kor_delta"),
                                    ("수학", "math", "math_delta"),
                                    ("탐구", "tamgu", "tamgu_delta")):
        v = getattr(req, field, None)
        d = float(getattr(req, delta_field, 0) or 0)
        if v is not None:
            pcts[key] = float(v)
            overridden.append(field)
        elif d and pcts.get(key) is not None:
            pcts[key] = max(0.0, min(100.0, round(pcts[key] + d, 2)))
            overridden.append(delta_field)
    if req.percentile_sum is not None:
        # 💡 합계만 직접 넣은 경우엔 과목별로 어떻게 나뉘는지 알 수 없다. 과목별 값을
        #    비워, 국수탐 3과목을 반영하는 대학만 그 합계로 견주게 한다(2과목 반영
        #    대학은 합계만으로는 계산할 수 없으므로 건너뛴다).
        used["subject_pcts"] = {}
    else:
        used["subject_pcts"] = pcts
        if all(pcts.get(k) is not None for k in ("국어", "수학", "탐구")):
            used["percentile_sum"] = round(pcts["국어"] + pcts["수학"] + pcts["탐구"], 2)

    kind_n = normalize_univ_kind(req.kind)
    allow_lines = set(req.lines or ["challenge", "fit", "safe"])
    merged = {}
    skipped_special = 0
    skipped_line = 0
    for r in rows:
        if normalize_univ_kind(r.get("kind", "susi")) != kind_n:
            continue
        if req.exclude_special and special_admission_label(r):
            skipped_special += 1
            continue
        item = compare_univ_row(r, used)
        # 💡 예체능 실기 100% 전형처럼 견줄 숫자가 없는 학과도 목록에는 보여야 한다.
        #    점수 비교만 못 할 뿐, 어떤 실기를 보는지가 상담에서 더 중요하다.
        score_free = kind_n == "yeche"
        if not item:
            if not score_free:
                continue
            item = {"univ": r.get("univ", ""), "major": r.get("major", ""), "type": r.get("type", ""),
                    "subtype": r.get("subtype", ""), "method": r.get("method", ""),
                    "subjects": r.get("subjects", ""), "reflect": "", "year": r.get("year", ""),
                    "cut": None, "unit": "", "gap": None, "reach": None, "mine": None,
                    "quota": r.get("quota"), "rate": r.get("rate"),
                    "min_suneung": r.get("min_suneung", ""), "eng_cut": r.get("eng"),
                    "practical": r.get("practical", ""), "practical_note": r.get("practical_note", "")}
        elif item["gap"] is None and not score_free:
            continue
        # 💡 범위 밖(한참 위 / 한참 아래) 학과는 상담에 쓰이지 않으므로, 대학을
        #    만들기 전에 먼저 거른다. 여기서 대학을 먼저 만들면 학과가 하나도
        #    안 남은 대학이 빈 채로 목록에 남는다.
        #    예체능처럼 견줄 숫자가 없는 줄(line "")은 그대로 남긴다.
        line = univ_line_of(item["gap"], item.get("metric", ""))
        if line and line not in allow_lines:
            skipped_line += 1
            continue
        item["line"] = line
        slot = merged.setdefault(item["univ"], {
            "univ": item["univ"], "majors": [], "reach_count": 0, "total": 0,
            "best_gap": None, "unit": item["unit"], "region_text": r.get("region", ""),
        })
        slot["total"] += 1
        if item["reach"]:
            slot["reach_count"] += 1
        if item["gap"] is not None and (slot["best_gap"] is None or item["gap"] < slot["best_gap"]):
            slot["best_gap"] = item["gap"]
        if len(slot["majors"]) < 60:
            slot["majors"].append({
                "major": item["major"], "type": item["type"], "subtype": item["subtype"],
                "method": item["method"], "subjects": item["subjects"], "year": item["year"],
                "cut": item["cut"], "unit": item["unit"], "gap": item["gap"],
                "reach": item["reach"],
                "short_by": None if (item["reach"] or item["gap"] is None) else abs(item["gap"]),
                "quota": item["quota"], "rate": item["rate"],
                "min_suneung": item["min_suneung"], "eng_cut": item["eng_cut"],
                # 이 학과가 몇 과목을 어떻게 반영하는지 + 그 기준으로 본 내 점수
                "reflect": item.get("reflect", ""), "mine": item.get("mine"),
                "practical": item.get("practical", ""), "practical_note": item.get("practical_note", ""),
                "key_points": item.get("key_points", ""),
                "line": item.get("line", ""), "line_label": UNIV_LINE_LABELS.get(item.get("line", ""), ""),
            })
        if not slot["region_text"]:
            slot["region_text"] = r.get("region", "")

    univs = list(merged.values())
    if req.only_reachable:
        univs = [u for u in univs if u["reach_count"]]
    for u in univs:
        # 견줄 숫자가 없는 학과(실기 100% 등)는 맨 뒤로 보낸다
        u["majors"].sort(key=lambda m: (m["gap"] is None, m["gap"] if m["gap"] is not None else 0))
        u["short_by"] = None if u["best_gap"] is None or u["best_gap"] <= 0 else round(u["best_gap"], 2)
        u["line"] = u["majors"][0].get("line", "") if u["majors"] else ""
        u["line_label"] = UNIV_LINE_LABELS.get(u["line"], "")
        reg = resolve_univ_region(u["univ"], u.get("region_text", ""))
        u["sido"], u["sigungu"] = reg.get("sido", ""), reg.get("sigungu", "")
        u["region_source"] = reg.get("source", "")
        # 💡 연세대·동국대·건국대처럼 캠퍼스가 여러 곳인 대학은, 이름에 캠퍼스가
        #    안 적혀 있고 소재지 칸도 비어 있으면 본교 자리로 찍힌다. 실제로는
        #    분교 자료일 수 있으므로 '확인 필요'로 표시해 둔다.
        u["campus_check"] = bool(
            reg.get("source") == "table"
            and not str(u.get("region_text", "")).strip()
            and univ_has_multi_campus(u["univ"])
        )
    # 닿는 대학을 먼저, 그다음 조금이라도 덜 모자란 순서로
    univs.sort(key=lambda u: (0 if u["reach_count"] else 1,
                              u["best_gap"] is None, u["best_gap"] if u["best_gap"] is not None else 0))

    return {
        "success": True, "kind": kind_n, "student": name,
        "mine": mine_all, "used": used, "overridden": overridden,
        "subject_pcts": pcts, "base_subject_pcts": base_pcts,
        "excluded_special": skipped_special if req.exclude_special else 0,
        "excluded_line": skipped_line, "lines": sorted(allow_lines),
        "band": UNIV_BAND_BY_METRIC.get(
            "percentile_sum" if kind_n in ("jeongsi", "yeche") else "grade", 12.0),
        "reach_univ_count": sum(1 for u in univs if u["reach_count"]),
        "total_univ_count": len(univs),
        "univs": univs[: max(1, min(300, req.limit))],
    }


class UnivMapReq(BaseModel):
    student_name: str
    kind: str = "susi"
    only_reachable: bool = True


@app.post("/api/admin/counsel/univ_map", dependencies=[Depends(verify_admin)])
def get_univ_map(req: UnivMapReq):
    """학생의 지금 성적으로 지원 가능한 대학을 소재지와 함께 돌려준다.
    화면에서는 이걸 전국 지도 → 시도 지도 → 대학 목록 순으로 파고들며 본다."""
    name = req.student_name.strip()
    if not name:
        return {"success": False, "detail": "학생을 먼저 선택해주세요."}
    rows = load_univ_table()
    if not rows:
        return {"success": False, "detail": "입결 자료가 아직 올라오지 않았습니다. '입결 자료(엑셀) 관리'에서 먼저 올려주세요."}

    view = build_counsel_view(name)
    mine_all = student_scores(view)
    # 💡 '전체'로 보면 수시·논술·정시를 한 지도 위에 서로 다른 색으로 함께 본다
    want_all = str(req.kind).strip().lower() in ("all", "전체", "함께")
    kind = "all" if want_all else normalize_univ_kind(req.kind)
    kinds = list(UNIV_KINDS) if want_all else [kind]

    # 💡 견줄 성적이 아예 없으면 지도가 텅 비어 나온다 — 왜 비었는지 먼저 알려준다
    if kind == "susi" and mine_all["grade"] is None:
        return {"success": False, "detail": "내신 성적이 입력되어 있지 않아 수시 지원 가능 대학을 계산할 수 없습니다. '성적 · 진학 전략' 탭에서 내신을 먼저 입력하고 저장해주세요."}
    if kind == "jeongsi" and mine_all["percentile"] is None and mine_all["score"] is None:
        return {"success": False, "detail": "모의고사 백분위(또는 원점수)가 입력되어 있지 않아 정시 지원 가능 대학을 계산할 수 없습니다. 모의고사 성적을 먼저 입력해주세요."}
    # 논술 입결은 자료마다 기준이 내신 등급일 수도, 논술·수능 점수일 수도 있어 둘 다 본다
    if kind in ("nonsul", "all") and all(mine_all[k] is None for k in ("grade", "percentile", "score")):
        return {"success": False, "detail": "견줄 성적이 없어 지원 가능 대학을 계산할 수 없습니다. 내신이나 모의고사 성적을 먼저 입력해주세요."}

    # 대학 하나로 묶는다 — 같은 대학의 여러 학과 중 가장 가까운(잘 닿는) 줄을 대표로.
    # 한 대학이 수시에도 정시에도 있을 수 있어 전형 갈래까지 함께 열쇠로 삼는다.
    merged = {}
    for r in rows:
        r_kind = normalize_univ_kind(r.get("kind", "susi"))
        if r_kind not in kinds:
            continue
        item = compare_univ_row(r, mine_all)
        if not item or item["gap"] is None:
            continue
        univ = item["univ"]
        slot = merged.setdefault((univ, r_kind), {
            "univ": univ, "kind": r_kind, "total": 0, "reachable": 0,
            "best": None, "majors": [], "region_text": "",
        })
        slot["total"] += 1
        if item["reach"]:
            slot["reachable"] += 1
        if slot["best"] is None or item["gap"] < slot["best"]["gap"]:
            slot["best"] = item
        if len(slot["majors"]) < 40:
            slot["majors"].append({
                "major": item["major"], "type": item["type"], "cut": item["cut"],
                "subtype": item["subtype"], "method": item["method"], "subjects": item["subjects"],
                "gap": item["gap"], "reach": item["reach"], "unit": item["unit"],
                "cut50": item["cut50"], "cut70": item["cut70"],
                "quota": item["quota"], "rate": item["rate"],
                "min_suneung": item["min_suneung"], "eng_cut": item["eng_cut"],
            })
        if not slot["region_text"]:
            slot["region_text"] = r.get("region", "")

    out, unknown = [], []
    region_sources = {"file": 0, "table": 0, "unknown": 0}
    for (univ, r_kind), slot in merged.items():
        if req.only_reachable and not slot["reachable"]:
            continue
        reg = resolve_univ_region(univ, slot.get("region_text", ""))
        region_sources[reg["source"]] = region_sources.get(reg["source"], 0) + 1
        best = slot["best"]
        entry = {
            "univ": univ, "kind": r_kind, "kind_name": UNIV_KIND_LABELS.get(r_kind, r_kind),
            "total": slot["total"], "reachable": slot["reachable"],
            "gap": best["gap"], "cut": best["cut"], "unit": best["unit"],
            "mine": best["mine"], "metric": best["metric"],
            "majors": sorted(slot["majors"], key=lambda m: m["gap"])[:20],
            **reg,
        }
        if entry["sido_code"]:
            out.append(entry)
        else:
            unknown.append(entry)

    out.sort(key=lambda e: (e["sido_code"], e["gap"]))
    unknown.sort(key=lambda e: e["gap"])

    by_sido = {}
    for e in out:
        s = by_sido.setdefault(e["sido_code"], {"sido": e["sido"], "univ_count": 0, "reachable": 0,
                                                "kinds": {}})
        s["univ_count"] += 1
        s["reachable"] += e["reachable"]
        s["kinds"][e["kind"]] = s["kinds"].get(e["kind"], 0) + 1

    return {
        "success": True, "kind": kind,
        "kinds": kinds,
        "student": name,
        "mine": mine_all,
        "univs": out[:600], "unknown": unknown[:100],
        "by_sido": by_sido,
        "region_sources": region_sources,
        "only_reachable": req.only_reachable,
        "note": "수시·논술은 내신 등급, 정시는 백분위·점수를 기준으로 견줍니다.",
    }


def match_univ_rows(rows: list, univ: str, major: str = "") -> list:
    """목표 대학·학과에 해당하는 줄을 고른다. 학과가 비면 그 대학 전체."""
    u, mj = univ.strip(), major.strip()
    if not u:
        return []
    hit = [r for r in rows if u in r.get("univ", "") or r.get("univ", "") in u]
    if mj:
        narrowed = [r for r in hit if mj in r.get("major", "") or (r.get("major", "") and r.get("major", "") in mj)]
        if narrowed:
            return narrowed
    return hit


def student_scores(view: dict) -> dict:
    """입결 자료와 견줄 학생 성적을 한자리에 모은다."""
    eng = None
    for a in (view["mock"].get("absolute") or []):
        if "영어" in str(a.get("subject", "")):
            eng = _num(a.get("grade"))
            break
    return {
        "grade": view["naesin"]["avg"],
        "percentile": view["mock"]["pct_avg"],
        "percentile_sum": view["mock"].get("pct_sum_gst"),
        "percentile_sum_missing": view["mock"].get("pct_sum_missing") or [],
        "percentile_sum_date": view["mock"].get("pct_sum_date"),
        "subject_pcts": view["mock"].get("subject_pcts") or {},
        "latest_date": view["mock"].get("latest"),
        "score": view["mock"].get("raw_sum"),
        "eng_grade": eng,
    }


def compare_univ_row(r: dict, mine_all: dict):
    """입결 한 줄을 학생 성적과 견준다. 점수 종류마다 좋고 나쁨의 방향이 다르다."""
    metric = r.get("metric", "grade")
    cut = _num(r.get("cut"))
    if cut is None:
        return None
    reflect_label = ""
    if metric == "grade":
        mine, unit, lower_is_better = mine_all["grade"], "등급", True
    elif metric == "percentile":
        mine, unit, lower_is_better = mine_all["percentile"], "백분위", False
    elif metric == "percentile_sum":
        # 💡 대학마다 반영 과목이 다르다(국수탐 셋 / 국+수 둘 / 국수탐 중 상위 2 …).
        #    같은 '백분위 합'이라도 2과목 합과 3과목 합은 크기가 전혀 달라 그대로
        #    견주면 안 된다. 그 대학이 '반영 과목' 칸에 적어둔 대로 다시 더해 견준다.
        rule = parse_reflect_rule(r.get("subjects", ""))
        pcts = mine_all.get("subject_pcts") or {}
        mine, _missing = reflected_percentile_sum(pcts, rule)
        if mine is None and not pcts:
            # 과목별 값이 아예 없으면 예전처럼 국수탐 합이라도 써 본다
            mine = mine_all.get("percentile_sum")
        unit, lower_is_better = "백분위 합", False
        reflect_label = rule.get("label", "")
    elif metric == "eng_grade":
        mine, unit, lower_is_better = mine_all["eng_grade"], "영어 등급", True
    else:   # score — 원점수·표준점수·대학별 환산점수
        mine, unit, lower_is_better = mine_all["score"], "점", False
    gap = None if mine is None else round((mine - cut) if lower_is_better else (cut - mine), 2)
    return {
        "univ": r.get("univ", ""), "major": r.get("major", ""),
        "track": r.get("track", ""), "type": r.get("type", ""),
        "subtype": r.get("subtype", ""), "method": r.get("method", ""),
        "subjects": r.get("subjects", ""), "reflect": reflect_label,
        "practical": r.get("practical", ""), "practical_note": r.get("practical_note", ""),
        "key_points": r.get("key_points", ""),
        "year": r.get("year", ""), "kind": r.get("kind", "susi"),
        "cut": cut, "metric": metric, "unit": unit,
        "cut50": r.get("cut50"), "cut70": r.get("cut70"),
        "quota": r.get("quota"), "rate": r.get("rate"),
        "min_suneung": r.get("min_suneung", ""),
        "mine": mine, "gap": gap,
        "reach": None if gap is None else gap <= 0,
        "eng_cut": r.get("eng"), "note": r.get("note", ""),
        "special": special_admission_label(r),
    }


# 농어촌·기회균등 같은 특별전형 — 일반 학생과 견주면 합격선이 낮아 결과가 왜곡된다.
SPECIAL_ADMISSION_WORDS = [
    "농어촌", "기회균등", "기회균형", "기초생활", "차상위", "국가보훈", "보훈",
    "특성화고", "만학도", "재직자", "westudy", "고른기회", "사회배려", "사회통합",
    "특수교육대상", "장애인", "북한이탈", "다문화", "저소득",
]


def special_admission_label(row: dict) -> str:
    """이 줄이 특별전형이면 어떤 전형인지 돌려준다(아니면 빈 문자열)."""
    hay = re.sub(r"\s+", "", " ".join(str(row.get(k, "") or "")
                                      for k in ("type", "subtype", "major", "method", "note"))).lower()
    for w in SPECIAL_ADMISSION_WORDS:
        if w.lower() in hay:
            return w
    return ""


def build_target_gap(view: dict) -> dict:
    """지금 성적으로 목표 대학까지 얼마나 모자란지 수시·정시로 갈라 계산한다."""
    profile = view.get("profile") or {}
    univ = str(profile.get("target_univ", "")).strip()
    major = str(profile.get("target_major", "")).strip()
    if not univ:
        return {"status": "no_target", "message": "학생 정보에 희망 대학을 적으면 목표까지 얼마나 남았는지 계산합니다."}

    rows = load_univ_table()
    if not rows:
        return {"status": "no_table", "univ": univ, "major": major,
                "message": "입결 자료가 아직 올라오지 않았습니다. 엑셀을 올리면 목표까지의 거리를 계산합니다."}

    hits = match_univ_rows(rows, univ, major)
    if not hits:
        return {"status": "not_found", "univ": univ, "major": major,
                "message": f"입결 자료에서 '{univ}{(' ' + major) if major else ''}'을(를) 찾지 못했습니다. 대학 이름이 자료와 같은지 확인해주세요."}

    mine_all = student_scores(view)
    groups = {k: [] for k in UNIV_KINDS}
    for r in hits[:200]:
        item = compare_univ_row(r, mine_all)
        if item:
            groups[item["kind"] if item["kind"] in groups else "susi"].append(item)

    out = {"status": "ok", "univ": univ, "major": major}
    for k in UNIV_KINDS:
        items = groups[k]
        scored = sorted([i for i in items if i["gap"] is not None], key=lambda x: x["gap"])
        out[k] = {
            "items": items[:20],
            "closest": scored[0] if scored else None,
            "reachable": sum(1 for i in scored if i["reach"]),
            "total": len(scored),
            "count": len(items),
        }
    if not any(out[k]["count"] for k in UNIV_KINDS):
        return {"status": "not_found", "univ": univ, "major": major,
                "message": "찾은 줄에 기준 점수가 비어 있습니다."}
    return out


class UnivMajorsReq(BaseModel):
    student_name: str
    univ: str
    kind: str = ""
    only_reachable: bool = False


@app.post("/api/admin/univ_table/majors", dependencies=[Depends(verify_admin)])
def get_univ_majors(req: UnivMajorsReq):
    """대학 하나를 골라, 그 대학에서 지금 성적으로 가능한 학과를 찾아준다.
    지원 가능 라인에 뜬 대학을 눌렀을 때 쓴다."""
    univ = req.univ.strip()
    if not univ:
        return {"success": False, "detail": "대학 이름이 비어 있습니다."}

    rows = load_univ_table()
    if not rows:
        return {"success": False, "detail": "입결 자료가 아직 올라오지 않았습니다. 왼쪽 '입결 자료(엑셀) 관리'에서 먼저 올려주세요."}

    hits = match_univ_rows(rows, univ, "")
    if not hits:
        return {"success": False,
                "detail": f"입결 자료에서 '{univ}'을(를) 찾지 못했습니다.\n'경기권 대학'처럼 묶어 부르는 이름은 찾을 수 없습니다. 기준표에 실제 대학 이름을 적어주세요."}

    view = build_counsel_view(req.student_name.strip()) if req.student_name.strip() else None
    mine_all = student_scores(view) if view else {"grade": None, "percentile": None, "score": None, "eng_grade": None}

    groups = {k: [] for k in UNIV_KINDS}
    for r in hits[:600]:
        item = compare_univ_row(r, mine_all)
        if not item:
            continue
        k = item["kind"] if item["kind"] in groups else "susi"
        if req.kind and req.kind in groups and k != req.kind:
            continue
        if req.only_reachable and item["reach"] is not True:
            continue
        groups[k].append(item)

    out = {"success": True, "univ": univ, "mine": mine_all}
    for k in UNIV_KINDS:
        items = groups[k]
        # 도달한 것을 먼저, 그 안에서는 기준이 높은(=좋은) 학과부터
        reached = sorted([i for i in items if i["reach"] is True],
                         key=lambda x: x["gap"])
        near = sorted([i for i in items if i["reach"] is False], key=lambda x: x["gap"])
        unknown = [i for i in items if i["reach"] is None]
        out[k] = {
            "reached": reached[:80],
            "near": near[:80],
            "unknown": unknown[:80],
            "count": len(items),
            "reach_count": len(reached),
        }
    return out


def fmt_target_block(view: dict) -> str:
    g = view.get("target_gap") or {}
    if g.get("status") != "ok":
        return f"- {g.get('message', '목표 대학 정보 없음')}"
    lines = [f"- 목표: {g['univ']} {g.get('major', '')}".rstrip()]
    for key, title in (("susi", "수시"), ("jeongsi", "정시")):
        blk = g.get(key) or {}
        if not blk.get("count"):
            lines.append(f"- [{title}] 이 대학의 {title} 자료가 없습니다.")
            continue
        c = blk.get("closest")
        if not c:
            lines.append(f"- [{title}] 자료는 {blk['count']}건 있으나 학생 성적이 없어 비교하지 못했습니다.")
        elif c["reach"]:
            lines.append(f"- [{title}] 가장 가까운 기준({c['univ']} {c['major']} {c['type']}): 기준 {c['cut']}{c['unit']}, 현재 {c['mine']}{c['unit']} — 이미 넘었습니다.")
        else:
            lines.append(f"- [{title}] 가장 가까운 기준({c['univ']} {c['major']} {c['type']}): 기준 {c['cut']}{c['unit']}, 현재 {c['mine']}{c['unit']} — {abs(c['gap'])}{c['unit']} 모자랍니다.")
        lines.append(f"  자료 {blk['total']}건 중 현재 성적으로 기준을 넘은 것: {blk['reachable']}건")
        for i in blk["items"][:6]:
            if i["gap"] is None:
                continue
            state = "도달" if i["reach"] else f"{abs(i['gap'])}{i['unit']} 부족"
            eng = f", 영어 {i['eng_cut']}등급 필요" if i.get("eng_cut") is not None else ""
            lines.append(f"  · {i['univ']} {i['major']} ({i['type']}) 기준 {i['cut']}{i['unit']}{eng} → {state}")
    return "\n".join(lines)


# ── 대학 라인 기준표 관리 ───────────────────────────────
@app.get("/api/admin/counsel/admission_table", dependencies=[Depends(verify_admin)])
def get_admission_table():
    return {"success": True, "table": load_admission_table(), "default": DEFAULT_ADMISSION_TABLE}


class AdmissionTableReq(BaseModel):
    susi: list
    jeongsi: list
    note: str = ""
    scale: str = "9"


@app.post("/api/admin/counsel/admission_table", dependencies=[Depends(verify_admin)])
def save_admission_table(req: AdmissionTableReq):
    if db is None:
        return {"success": False, "detail": "DB 연결 오류"}
    db.collection("settings").document("admission_table").set({
        "susi": req.susi, "jeongsi": req.jeongsi,
        "scale": normalize_scale(req.scale),
        "note": req.note.strip() or DEFAULT_ADMISSION_TABLE["note"],
    })
    return {"success": True, "table": load_admission_table()}


# ⚠️ 이 라우트는 반드시 파일에서 가장 마지막에 등록되어야 한다.
#    FastAPI는 먼저 등록된 경로부터 맞춰보기 때문에, 이 {student_name} 라우트가
#    위에 있으면 /api/admin/counsel/admission_table 까지 학생 이름으로 삼켜버린다.
@app.get("/api/admin/counsel/{student_name}", dependencies=[Depends(verify_admin)])
def get_counsel_admin(student_name: str):
    if db is None:
        return {"success": False}
    name = urllib.parse.unquote(student_name)
    view = build_counsel_view(name)
    s_doc = db.collection("students").document(sanitize_doc_id(name)).get()
    view["tendency_allowed"] = bool(s_doc.to_dict().get("tendency_allowed")) if s_doc.exists else False
    return {"success": True, "counsel": view}


# ─────────────────────────────────────────────────────────
# 📝 문제 공장 (question_maker) — 이 서버의 /qm/ 주소에 붙인다
#   지문 보관함에 쌓아 둔 지문으로 매일 정한 시각에 문제를 만들어 둔다.
#   자료는 Firestore의 qm_ 컬렉션에 저장한다(Render는 배포 때마다 파일이 지워지므로).
#   들어갈 때는 관리자 이름과 비밀번호로 로그인한다(이름을 비우면 원장님).
# ─────────────────────────────────────────────────────────
def _question_maker_login(name: str, password: str) -> bool:
    """학원 앱 관리자 로그인(/api/auth)과 같은 규칙: 이름을 비우거나 '관리자'라고 적으면 원장님,
    등록되지 않은 이름(예: 원장님 본명)이라도 원장님 비밀번호가 맞으면 들어온다."""
    if not password:
        return False
    ensure_owner_admin()
    name = (name or "").strip()
    if name in ("", "관리자"):
        name = "원장님"

    def ok(adoc):
        return bool(adoc) and _hash_password(password, adoc.get("salt", "")) == adoc.get("password_hash")

    adoc = get_admin_doc(name)
    if ok(adoc):
        return True
    return not adoc and name != "원장님" and ok(get_admin_doc("원장님"))


def _question_maker_token(token: str) -> bool:
    """학원 앱에 이미 관리자로 로그인해 받은 토큰이면 비밀번호 없이 들여보낸다(조교 계정은 출제 불가)."""
    name = _resolve_admin_token(token)
    return bool(name) and admin_role_of(name) != admin_roles.ASSISTANT


@app.get("/api/homework/paper")
def homework_paper(title: str = ""):
    """문제 공장에서 낸 과제의 문제지(정답 · 해설 없이). 학생 과제 카드의 [📄 문제지 보기]."""
    if db is None or not title:
        return HTMLResponse("<p>문제지를 찾지 못했습니다.</p>", status_code=404)
    d = db.collection("homework_papers").document(sanitize_doc_id(title)).get()
    if not d.exists:
        return HTMLResponse("<p>이 과제에는 문제지가 없습니다.</p>", status_code=404)
    from question_maker.render import render_paper
    p = d.to_dict() or {}
    return HTMLResponse(render_paper(p.get("sets") or [], p.get("style") or {}, "paper"))


class _HomeworkBridge:
    """문제 공장(/qm) · 텔레그램 봇에서 만든 문제 세트를 학생 앱 과제 · 클리닉으로 낸다 (2026-11-10)."""

    def classes(self) -> list:
        if db is None:
            return []
        docs = [_class_doc(d) for d in db.collection("classes").stream()]
        docs.sort(key=_class_sort_key)
        return [c.get("name") for c in docs if c.get("name")]

    def publish(self, row: dict, style: dict, kind: str, target_class: str) -> dict:
        from question_maker.publish import homework_answers, unique_title
        if db is None:
            raise RuntimeError("DB 연결 오류")
        answers, expl = homework_answers(row.get("data") or {})
        title = unique_title(row.get("title") or "",
                             lambda t: db.collection("homeworks").document(sanitize_doc_id(t)).get().exists)
        res = asyncio.run(create_homework(
            title=title, desc="문제 공장에서 만든 문제예요. [📄 문제지 보기]로 문제를 보고 OMR로 답을 내세요.",
            answer_text="", kind=kind, answers=json.dumps(answers, ensure_ascii=False),
            explanations=json.dumps(expl, ensure_ascii=False), old_title="",
            target_classes=target_class, target_students="", deadline="", group="", answer_file=None,
            bank_save="0", _=True))
        if not res.get("success"):
            raise RuntimeError("과제를 저장하지 못했습니다.")
        title = res.get("title") or title          # 같은 제목이 다른 반에 있으면 '제목 (반)'으로 저장된다
        safe = sanitize_doc_id(title)
        db.collection("homework_papers").document(safe).set({
            "title": title, "sets": [{"title": row.get("title") or title, "data": row.get("data") or {}}],
            "style": style or {}, "qm_set_id": row.get("id"), "created_at": now_kst().strftime("%Y-%m-%d %H:%M")})
        db.collection("homeworks").document(safe).set({"has_paper": True, "source": "문제 공장"}, merge=True)
        aud = audience_names("", normalize_target_classes(target_class)) if target_class else audience_names("", [])
        return {"title": title, "question_count": res.get("question_count", len(answers)), "audience": len(aud)}


if db is not None:
    try:
        from question_maker.app import create_app as _create_question_maker
        from question_maker.storage import FirestoreStore as _QMFirestoreStore

        @app.get("/qm", include_in_schema=False)
        def question_maker_redirect():
            return RedirectResponse("/qm/")

        # 텔레그램 봇이 받은 말을 보낼 주소. Render가 RENDER_EXTERNAL_URL에 이 서버 주소를 넣어 준다.
        _qm_public = (os.environ.get("QM_PUBLIC_URL") or
                      (os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/") + "/qm"
                       if os.environ.get("RENDER_EXTERNAL_URL") else ""))
        app.mount("/qm", _create_question_maker(store=_QMFirestoreStore(db),
                                                check_login=_question_maker_login,
                                                check_token=_question_maker_token,
                                                public_url=_qm_public, homework=_HomeworkBridge()))
    except Exception as e:
        print("문제 공장 연결 실패:", e)


# ─────────────────────────────────────────────────────────
# 📣 홍보글 공장 (sns_maker) — 이 서버의 /sns/ 주소에 붙인다
#   학원 인스타그램 글 · 카드뉴스 그림 · 블로그 글을 만들어 준다.
#   자료는 Firestore의 sns_ 컬렉션에 저장하고, 로그인은 문제 공장과 같다(관리자 계정).
# ─────────────────────────────────────────────────────────
if db is not None:
    try:
        from sns_maker.app import create_app as _create_sns_maker
        from sns_maker.storage import FirestoreStore as _SNSFirestoreStore

        @app.get("/sns", include_in_schema=False)
        def sns_maker_redirect():
            return RedirectResponse("/sns/")

        # 인스타그램이 카드 그림을 가져갈 주소 (Render가 RENDER_EXTERNAL_URL에 이 서버 주소를 넣어 준다)
        _sns_public = (os.environ.get("SNS_PUBLIC_URL") or
                       (os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/") + "/sns"
                        if os.environ.get("RENDER_EXTERNAL_URL") else ""))
        app.mount("/sns", _create_sns_maker(store=_SNSFirestoreStore(db), check_login=_question_maker_login,
                                            check_token=_question_maker_token, public_url=_sns_public))
    except Exception as e:
        print("홍보글 공장 연결 실패:", e)


# ── 문제지 만들기 교재 → 과제 정답 · 해설 (maker_import.py) ──
try:
    import maker_import as _maker_import
    _maker_import.register(app, {"verify_admin": verify_admin, "safe_generate": safe_generate})
except Exception as _e:
    print("문제지 만들기 가져오기 연결 실패:", _e)


# ── 오답 순서대로 고치기 (fix_flow.py) ──
try:
    import fix_flow as _fix_flow
    _fix_flow.register(app, {
        "verify_admin": verify_admin, "safe_generate": safe_generate, "db": lambda: db,
        "sanitize_doc_id": sanitize_doc_id, "find_report": find_report, "homework_doc": homework_doc,
        "parse_answer_list": parse_answer_list, "parse_explanation_map": parse_explanation_map,
        "answer_matches": answer_matches, "slot_kind": slot_kind, "is_preview": is_preview,
    })
except Exception as _e:
    print("오답 고치기 연결 실패:", _e)


# ── 첫 화면: 공지 새 글 · 팝업 · 계절 장식 (landing.py) ── 2026-12-27
try:
    import landing as _landing
    _landing.register(app, {"verify_admin": verify_admin, "db": lambda: db, "now_kst": now_kst,
                            "task_target_classes": task_target_classes, "board_post_files": board_post_files,
                            # 원장님이 '첫 화면에 보이기'를 켠 수업 영상(2026-12-28)
                            "public_videos": lambda: __import__("lecture_room").public_rows(db)})
except Exception as _e:
    print("첫 화면 연결 실패:", _e)


# ── 미리 낸 학생에게 해설 열어 주기 (expl_early.py) ── 2026-12-29 원장님
try:
    import expl_early as _expl_early
    _expl_early.register(app, {
        "db": lambda: db, "is_preview": is_preview, "find_report": find_report, "homework_doc": homework_doc,
        "homework_expl_locked": homework_expl_locked, "parse_explanation_map": parse_explanation_map,
        "parse_meta_map": study_extras.parse_meta_map,
    })
except Exception as _e:
    print("해설 미리 열기 연결 실패:", _e)

# ── 학생 성적 리포트 (score_report.py) ── 2026-12-28 원장님: 낸 숙제 · 점수 · 취약 영역 · 클리닉 결과 · 제언
try:
    import score_report as _score_report
    _score_report.register(app, {
        "db": lambda: db, "now_kst": now_kst, "is_preview": is_preview, "deadline_passed": deadline_passed,
        "parse_answer_list": parse_answer_list, "is_skip_slot": is_skip_slot,
        "normalize_homework_kind": normalize_homework_kind, "student_targeting_info": student_targeting_info,
        "homework_visible_to_student": homework_visible_to_student,
        "weakness_of": lambda name, rows=None: _weakness_of(name, rows),
    })
except Exception as _e:
    print("성적 리포트 연결 실패:", _e)


# ── 클리닉 과제 학부모 안내문 (clinic_report.py) ── 2026-12-26
try:
    import clinic_report as _clinic_report
    _clinic_report.register(app, {
        "verify_admin": verify_admin, "db": lambda: db, "homework_doc": homework_doc, "now_kst": now_kst,
        "parse_answer_list": parse_answer_list, "is_skip_slot": is_skip_slot, "is_preview": is_preview,
    })
except Exception as _e:
    print("클리닉 안내문 연결 실패:", _e)


# ── 키오스크 클리닉 연결 (clinic.py) ── 시작
#   키오스크에서 이름을 누르면 클리닉 단계가 이어지는 기능. 코드는 clinic.py에 있고,
#   여기서는 필요한 함수만 넘겨 연결한다. 혹시 연결에 실패해도 서버 전체는 멈추지 않게 한다.
try:
    import clinic as _clinic
    _g = globals()
    _clinic.register(app, {
        **{_k: _g[_k] for _k in ("safe_generate", "add_xp", "save_report", "verify_admin", "student_targeting_info",
                                  "send_push_to_student", "send_telegram_message", "is_preview", "save_bytes",
                                  "sanitize_doc_id", "normalize_subject", "normalize_grade") if _k in _g},
        "db": lambda: db,
        "qna_coll": _g.get("QNA_COLL", "qna_posts"),
    })
except Exception as _e:
    print("키오스크 클리닉 연결 실패:", _e)
    try:
        send_telegram_message(f"⚠️ [클리닉] 키오스크 클리닉 기능을 켜지 못했습니다: {_e}")
    except Exception:
        pass
# ── 키오스크 클리닉 연결 (clinic.py) ── 끝


# ── 재촉(듀오링고식) 연결 (nudge_api.py) ── 2026-11-24
#   연속 기록 🔥 · 방패 · 반별 주간 리그 · 시간 맞춘 앱 알림/카톡 · 원장님 '빠진 학생' 보기.
try:
    import nudge_api as _nudge_api
    _g = globals()
    _nudge_api.register(app, {
        **{_k: _g[_k] for _k in ("add_xp", "verify_admin", "send_push_to_student", "kakao_message", "is_preview",
                                  "sanitize_doc_id", "now_kst", "targeting_info_from",
                                  "homework_visible_to_student") if _k in _g},
        "db": lambda: db,
        "increment": firestore.Increment,
        "activity_hooks": ACTIVITY_HOOKS,
        "xp_hooks": XP_HOOKS,
    })
except Exception as _e:
    print("재촉 기능 연결 실패:", _e)
# ── 재촉 연결 ── 끝


# ── 스마트 국어 어휘 연결 (vocab_api.py) ── 2026-12-15
#   중1 ~ 고3 매일 어휘(카드 → 퀴즈) · 간격 반복 · 틀린 단어장 · 반별 숙제 · 연속 기록 🔥.
try:
    import vocab_api as _vocab_api
    _g = globals()
    _vocab_api.register(app, {
        **{_k: _g[_k] for _k in ("add_xp", "verify_admin", "is_preview", "sanitize_doc_id", "now_kst",
                                  "targeting_info_from", "task_visible_to_student",
                                  "normalize_target_classes") if _k in _g},
        "read_sheet": _read_sheet,
        "db": lambda: db,
        "activity_hooks": ACTIVITY_HOOKS,
    })
except Exception as _e:
    print("스마트 어휘 연결 실패:", _e)
# ── 스마트 어휘 연결 ── 끝


# ── 🎄 내 트리 꾸미기 연결 (xmas_tree.py) ── 2026-12-24
#   이벤트 기간에 얻은 경험치만큼 트리 포인트가 쌓이고, 그 포인트로 장식을 달아 트리를 완성하면 선물.
try:
    import xmas_tree as _xmas_tree
    _g = globals()
    _xmas_tree.register(app, {
        **{_k: _g[_k] for _k in ("verify_admin", "is_preview", "sanitize_doc_id", "now_kst") if _k in _g},
        "db": lambda: db,
        "increment": firestore.Increment,
        "xp_hooks": XP_HOOKS,
    })
except Exception as _e:
    print("트리 꾸미기 연결 실패:", _e)
# ── 트리 꾸미기 연결 ── 끝


# ── 수업 진행 순서 · 학생별 오늘 할 일 (lesson_api.py) ── 2026-12-19
#   교실마다 수업을 켜면 선생님 화면과 학생 태블릿에 같은 순서 · 남은 시간이 뜬다. 교실 여러 곳 동시에.
#   문제 풀이 단계에 과제를 붙이면 학생이 수업 화면에서 답을 내고 과제 채점(omr_submit)으로 바로 채점된다.
def _lesson_hw_info(title: str):
    if db is None or not title:
        return None
    d = db.collection("homeworks").document(sanitize_doc_id(title)).get()
    if not d.exists:
        return None
    v = d.to_dict() or {}
    key = parse_answer_list(v.get("answers") or [])
    return {"title": v.get("title") or title, "qk": [slot_kind(a) for a in key], "paper": bool(v.get("has_paper"))}


def _lesson_hw_list() -> list:
    if db is None:
        return []
    out = []
    for d in db.collection("homeworks").order_by("created_at", direction=firestore.Query.DESCENDING).limit(300).stream():
        v = d.to_dict() or {}
        n = len(parse_answer_list(v.get("answers") or []))
        if n:
            out.append({"title": v.get("title") or d.id, "n": n, "paper": bool(v.get("has_paper")),
                        "group": v.get("group", ""), "created": str(v.get("created_at", ""))[:10]})
    return out


def _lesson_grade(title: str, name: str, answers: list) -> dict:
    """수업 중 문제 풀이 답 → 과제 채점과 똑같이(과제 제출 기록 · 알림까지)."""
    sd = db.collection("students").document(name).get() if db is not None else None
    sv = (sd.to_dict() or {}) if sd is not None and sd.exists else {}
    return asyncio.run(submit_homework_omr(HomeworkOmrReq(
        student_name=name, title=title, answers=list(answers),
        school=str(sv.get("school", "")), grade=str(sv.get("grade", "")))))


def _lesson_hw_expl(title: str, nums: list) -> list:
    """🧑‍🏫 수업 질문에 쓸 '원장님이 넣어 둔 해설' — 문항별 문제 글 · 해설. 마감 전 과제는 주지 않는다."""
    import qna_problem
    hw = homework_doc(title)
    if not hw or homework_expl_locked(hw):
        return []
    paper = None
    if hw.get("has_paper"):
        d = db.collection("homework_papers").document(sanitize_doc_id(title)).get()
        paper = (d.to_dict() or {}) if d.exists else None
    hw = dict(hw, explanations=parse_explanation_map(hw.get("explanations")))
    info = qna_problem.lookup(hw, nums, paper, None, None, with_answers=True)
    out = []
    for it in info.get("items") or []:
        prob = "\n".join(x for x in (it.get("intro"), it.get("passage"), it.get("problem")) if str(x or "").strip())
        out.append({"n": it.get("no"), "problem": prob, "explanation": it.get("explanation") or ""})
    return out


def _lesson_ask_ai(prompt: str, photo=None) -> str:
    """🙋 수업 중 학생 질문 → AI(빠른 모델) 답. photo 는 (바이트, 종류) 또는 None. 20초 넘으면 그만둔다."""
    contents = [prompt]
    if photo:
        contents.append({"mime_type": photo[1], "data": photo[0]})
    return (safe_generate(contents, False, False, timeout=20).text or "").strip()


try:
    import lesson_api as _lesson_api
    _g = globals()
    _lesson_api.register(app, {
        **{_k: _g[_k] for _k in ("verify_admin", "is_preview", "sanitize_doc_id", "now_kst",
                                  "targeting_info_from") if _k in _g},
        "resolve_admin_token": _resolve_admin_token,
        "is_owner": lambda _n: bool((get_admin_doc(_n) or {}).get("is_owner")) if _n else False,
        "hw_info": _lesson_hw_info, "hw_list": _lesson_hw_list, "grade_hw": _lesson_grade,
        "ask_ai": _lesson_ask_ai, "ai_guide": lambda: get_ai_guidelines("korean"), "hw_expl": _lesson_hw_expl,
        "db": lambda: db,
    })
except Exception as _e:
    print("수업 진행 연결 실패:", _e)
# ── 수업 진행 연결 ── 끝


# ── 수업 질문 · 시험지 촬영 · 학부모 리포트 (assist_api.py) ── 2026-12-15
def _delete_upload(url: str):
    """'/uploads/폴더/파일' 을 저장소에서 지운다(시험지 사진 보관 기간 · 퇴원)."""
    m = re.match(r"^/uploads/([^/]+)/([^/?#]+)$", str(url or ""))
    if not m:
        return
    path = f"uploads/{get_safe_filename(m.group(1))}/{get_safe_filename(m.group(2))}"
    if bucket:
        try:
            bucket.blob(path).delete()
        except Exception as e:
            print("사진 지우기 실패:", e)
    elif os.path.exists(path):
        os.remove(path)


try:
    import assist_api as _assist_api
    _g = globals()
    _assist_api.register(app, {
        **{_k: _g[_k] for _k in ("verify_admin", "sanitize_doc_id", "now_kst", "targeting_info_from",
                                  "task_visible_to_student", "task_target_classes", "explanations_for",
                                  "qmeta_for", "class_roster", "save_bytes", "send_telegram_message",
                                  "send_push_to_student", "admin_role_of") if _k in _g},
        "resolve_admin_token": _resolve_admin_token,
        "latest_reports": _latest_reports,
        "score_text": _score_text,
        "score_pct": __import__("overview").score_pct,
        "delete_upload": _delete_upload,
        "db": lambda: db,
        "qna_hooks": QNA_HOOKS,
        "withdraw_hooks": WITHDRAW_HOOKS,
    })
    REPORT_LINK_VAR["fn"] = _assist_api.report_var_for
except Exception as _e:
    print("수업 질문 연결 실패:", _e)
# ── 수업 질문 연결 ── 끝

# ── 홈페이지 관리자 화면의 '스마트 프로그램 소식' (2026-12-28 원장님) ──
try:
    import site_feed as _site_feed
    _site_feed.register(app, {"db": lambda: db, "now_kst": now_kst, "is_preview": is_preview,
                              "task_target_classes": task_target_classes, "targeting_info_from": targeting_info_from,
                              "normalize_homework_kind": normalize_homework_kind, "activity_percent": activity_percent})
except Exception as _e:
    print("스마트 프로그램 소식 연결 실패:", _e)
# ── 스마트 프로그램 소식 ── 끝

# ── 수업 영상 (2026-12-28 원장님: 수업 영상 · 릴스 영상을 학생이 더 편하게) ──
try:
    import lecture_room as _lecture_room
    _lecture_room.register(app, {"db": lambda: db, "verify_admin": verify_admin, "now_kst": now_kst,
                                 "normalize_target_classes": normalize_target_classes,
                                 "task_target_classes": task_target_classes,
                                 "task_visible_to_student": task_visible_to_student,
                                 "student_targeting_info": student_targeting_info,
                                 "on_change": lambda: __import__("landing")._cache.update(data=None)})
except Exception as _e:
    print("수업 영상 연결 실패:", _e)
# ── 수업 영상 ── 끝


# ── 재원생 자료실 (materials.py) ── 2026-12-28
try:
    import materials as _materials
    _materials.register(app, {"db": lambda: db, "verify_admin": verify_admin, "now_kst": now_kst,
                              "is_preview": is_preview,
                              "normalize_target_classes": normalize_target_classes,
                              "task_target_classes": task_target_classes,
                              "task_visible_to_student": task_visible_to_student,
                              "student_targeting_info": student_targeting_info,
                              "save_bytes": save_bytes, "delete_upload": lambda u: _delete_upload(u)})
except Exception as _e:
    print("자료실 연결 실패:", _e)


# ── 단계 클리닉 (step_clinic.py) ── 2026-12-29 원장님: 학생마다 1단계부터 마지막 단계까지
try:
    import step_clinic as _step_clinic
    _step_clinic.register(app, {"db": lambda: db, "verify_admin": verify_admin, "now_kst": now_kst,
                                "is_preview": is_preview, "sanitize_doc_id": sanitize_doc_id,
                                "normalize_target_classes": normalize_target_classes,
                                "task_target_classes": task_target_classes,
                                "task_visible_to_student": task_visible_to_student,
                                "student_targeting_info": student_targeting_info,
                                "save_bytes": save_bytes, "delete_upload": lambda u: _delete_upload(u)})
except Exception as _e:
    print("단계 클리닉 연결 실패:", _e)


# ── 워크북 '이 문제를 수업 시간에 다뤄주세요!' (class_ask.py) ── 2026-12-28
try:
    import class_ask as _class_ask
    _class_ask.register(app, {"db": lambda: db, "verify_admin": verify_admin, "now_kst": now_kst,
                              "sanitize_doc_id": sanitize_doc_id, "homework_doc": homework_doc,
                              "parse_answer_list": parse_answer_list, "is_skip_slot": is_skip_slot,
                              "is_preview": is_preview, "student_targeting_info": student_targeting_info,
                              "homework_visible_to_student": homework_visible_to_student})
except Exception as _e:
    print("수업 시간에 다뤄주세요 연결 실패:", _e)


# ── 정규수업 조교 기록 (ta_log.py) ── 2027-01-02 원장님 개발 요청서
try:
    import ta_log as _ta_log
    _ta_log.register(app, {"db": lambda: db, "now_kst": now_kst, "resolve_admin_token": _resolve_admin_token,
                           "admin_role_of": admin_role_of, "class_roster": class_roster})
except Exception as _e:
    print("조교 기록 연결 실패:", _e)
