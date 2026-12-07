"""매일 올리기 — 원장님이 적어 둔 주제를 하루에 하나씩 인스타그램 글로 만들어 올린다.

저장 모양 (설정 'schedule'):
  {"enabled": True, "time": "21:00",
   "items": [{"id", "date": "YYYY-MM-DD", "topic", "subject", "kind",
              "status", "post_id", "error", "at"}]}

status: queued(대기) → writing(쓰는 중) → ready(준비됨) → posting(올리는 중) → posted(올림)
        · failed(실패) · missed(놓침: 날짜가 지나도록 쓰지 못함)
"""

import re
import secrets
from datetime import date, datetime, timedelta

from . import catalog

DEFAULT_TIME = "21:00"
PREP_HOURS = 3            # 올리는 시각 3시간 전에 미리 써 둔다 (그 사이에 살펴보고 고칠 수 있게)
DEFAULT_KIND = "intro"    # 학원을 알리는 글
MAX_ITEMS = 120
EDITABLE = ("queued", "missed", "failed")     # 아직 쓰지 않았거나 다시 해야 하는 것만 고친다
TAKEN = ("queued", "writing", "ready", "posting", "posted")   # 그 날짜를 차지한 것
NOT_CONNECTED = "인스타그램 연결 전 — 카드를 내려받아 직접 올려 주세요."


def clean_time(value) -> str:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(value or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return DEFAULT_TIME
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def load(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    items = [dict(i) for i in (raw.get("items") or []) if isinstance(i, dict) and i.get("id")]
    return {"enabled": bool(raw.get("enabled", True)), "time": clean_time(raw.get("time")), "items": items}


def post_time(sch: dict, day: date, tz) -> datetime:
    h, m = map(int, sch["time"].split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=tz)


def prep_time(sch: dict, day: date, tz) -> datetime:
    return post_time(sch, day, tz) - timedelta(hours=PREP_HOURS)


def parse_day(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def first_free_day(sch: dict, now: datetime) -> date:
    """새 주제가 들어갈 수 있는 가장 이른 날: 오늘 쓸 시각이 아직 안 됐으면 오늘, 아니면 내일."""
    today = now.date()
    return today if now < prep_time(sch, today, now.tzinfo) else today + timedelta(days=1)


def add_topics(sch: dict, text: str, subject: str, start, now: datetime, kind: str = "") -> list:
    """한 줄에 주제 하나. 비어 있는 날짜를 차례로 채운다. 새로 넣은 것을 돌려준다."""
    topics = [re.sub(r"^\s*(?:[-*•·]|\d+[.)])\s*", "", t).strip() for t in str(text or "").splitlines()]
    topics = [t[:300] for t in topics if t]
    earliest = first_free_day(sch, now)
    day = max(parse_day(start) or earliest, earliest)
    taken = {i["date"] for i in sch["items"] if i.get("status") in TAKEN}
    kind = kind if kind in catalog.KINDS else DEFAULT_KIND
    added = []
    for topic in topics:
        if len(sch["items"]) >= MAX_ITEMS:
            break
        while day.isoformat() in taken:
            day += timedelta(days=1)
        item = {"id": secrets.token_hex(4), "date": day.isoformat(), "topic": topic,
                "subject": str(subject or "").strip()[:20], "kind": kind,
                "status": "queued", "post_id": None, "error": "", "at": ""}
        sch["items"].append(item)
        taken.add(item["date"])
        added.append(item)
    sort_items(sch)
    return added


def sort_items(sch: dict):
    sch["items"].sort(key=lambda i: (i.get("date", ""), i.get("id", "")))


def find(sch: dict, item_id: str):
    return next((i for i in sch["items"] if i["id"] == item_id), None)


def request_for(item: dict) -> dict:
    """주제 하나로 만들 인스타그램 글 요청."""
    return {"channels": ["instagram"], "topic": item["topic"], "subject": item.get("subject", ""),
            "kinds": [item.get("kind") or DEFAULT_KIND], "tone": "friendly", "audience": "both", "slide_count": 6}
