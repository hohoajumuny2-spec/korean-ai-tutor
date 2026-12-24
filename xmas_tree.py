"""🎄 내 트리 꾸미기 — 학생별 크리스마스 트리 이벤트 (2026-12-24, 원장님 요청).

학생마다 트리가 하나씩 있다. 이벤트 기간에 공부해서 얻은 경험치만큼 '트리 포인트'가 쌓이고,
그 포인트로 장식을 하나씩 사서 단다. 빈자리를 다 채우면 꼭대기 별이 켜지고(완성),
원장님 화면의 '완성한 학생' 목록에 올라 학원에서 선물을 받는다.

- 포인트: 기간(start ~ end, 한국 날짜) 안에 add_xp 로 오른 경험치가 그대로 쌓인다(main.XP_HOOKS).
  경험치 자체는 쓰지 않는다 — 레벨 · 순위에는 아무 영향이 없다.
- 장식: 빈자리에 달 때만 포인트(cost)를 쓴다. 이미 단 장식의 모양을 바꾸는 것은 공짜.
  장식마다 낼 때의 값을 적어 두므로, 원장님이 도중에 값을 바꿔도 이미 단 장식은 그대로다.
- 기간이 끝나면 포인트는 더 쌓이지 않고, 남은 포인트로 다는 것과 트리 보기는 GRACE_DAYS 일 더 된다(선물 받는 기간).
- 원장님 체험은 저장하지 않는다(서버 메모리에 연습용 포인트만).
- 친구들 트리 구경(gallery, 2026-12-24 원장님 요청): 장식을 하나라도 단 다른 학생의 트리를 이름 · 장식만 보여 준다.
  포인트 · 선물 받았는지는 보여 주지 않는다. 원장님이 끌 수 있다.

DB
  settings/xmas_tree     {on, start, end, slots, cost, gift, gallery}
  xmas_tree/{이름}       {student_name, earned, ornaments{자리: {kind, cost, at}}, done_at, given, given_at}
"""
import time
from datetime import date, timedelta
from typing import Dict, List, Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel

H: Dict = {}
COLL = "xmas_tree"
CONFIG_DOC = "xmas_tree"
KINDS = ["red", "gold", "blue", "bell", "cane", "gift", "snow", "sock", "candle", "heart"]
DEFAULTS = {"on": True, "start": "2026-12-24", "end": "2026-12-31", "slots": 6, "cost": 40, "gift": "", "gallery": True}
SLOTS_MIN, SLOTS_MAX = 3, 12
COST_MIN, COST_MAX = 5, 1000
GRACE_DAYS = 7
GIFT_MAX = 80
CACHE_SEC = 60
PREVIEW_POINTS = 3          # 원장님 체험: 장식 이만큼 달 수 있는 연습용 포인트
GALLERY_MAX = 80            # 친구들 트리 구경: 한 번에 보여 주는 트리 수
GALLERY_SEC = 30            # 구경 목록을 이만큼은 다시 읽지 않는다(여러 학생이 자주 열어도 DB 를 아낀다)

_cache = {"at": 0.0, "cfg": None}
_gal = {"at": 0.0, "rows": None}
_preview: Dict[str, dict] = {}


# ── 계산(DB 없이) ───────────────────────────────────────
def _iso(v, fallback: str) -> str:
    try:
        return date.fromisoformat(str(v or "").strip()[:10]).isoformat()
    except ValueError:
        return fallback


def clean_config(v: Optional[dict]) -> dict:
    v = v or {}

    def num(key, lo, hi):
        try:
            return max(lo, min(hi, int(v.get(key, DEFAULTS[key]))))
        except (TypeError, ValueError):
            return DEFAULTS[key]

    start = _iso(v.get("start"), DEFAULTS["start"])
    end = _iso(v.get("end"), DEFAULTS["end"])
    if end < start:
        end = start
    return {"on": bool(v.get("on", DEFAULTS["on"])), "start": start, "end": end,
            "slots": num("slots", SLOTS_MIN, SLOTS_MAX), "cost": num("cost", COST_MIN, COST_MAX),
            "gift": " ".join(str(v.get("gift") or "").split())[:GIFT_MAX],
            "gallery": bool(v.get("gallery", DEFAULTS["gallery"]))}


def earning(cfg: dict, today: str) -> bool:
    """지금 얻는 경험치가 트리 포인트로 쌓이는 날인가."""
    return bool(cfg["on"]) and cfg["start"] <= today <= cfg["end"]


def visible(cfg: dict, today: str) -> bool:
    """학생에게 트리가 보이는 날인가(시작 ~ 끝난 뒤 GRACE_DAYS 일)."""
    last = (date.fromisoformat(cfg["end"]) + timedelta(days=GRACE_DAYS)).isoformat()
    return bool(cfg["on"]) and cfg["start"] <= today <= last


def ornaments_of(row: dict, slots: int) -> Dict[str, dict]:
    out = {}
    for k, o in ((row or {}).get("ornaments") or {}).items():
        if str(k).isdigit() and int(k) < slots and isinstance(o, dict) and o.get("kind") in KINDS:
            out[str(int(k))] = o
    return out


def state(row: Optional[dict], cfg: dict) -> dict:
    """학생 한 명의 트리. spent 는 단 장식 값의 합, points 는 지금 쓸 수 있는 포인트."""
    row = row or {}
    orn = ornaments_of(row, cfg["slots"])
    earned = max(0, int(row.get("earned") or 0))
    spent = sum(max(0, int(o.get("cost") or 0)) for o in (row.get("ornaments") or {}).values() if isinstance(o, dict))
    points = max(0, earned - spent)
    left = cfg["slots"] - len(orn)
    return {"earned": earned, "spent": spent, "points": points,
            "ornaments": {k: o["kind"] for k, o in orn.items()}, "count": len(orn),
            "done": left <= 0, "need": max(0, left * cfg["cost"] - points),
            "given": bool(row.get("given")), "done_at": row.get("done_at") or ""}


def hang(row: dict, cfg: dict, slot: int, kind: str, now: str) -> dict:
    """장식 달기. row 를 고친다. 돌려주는 값: {ok, detail, paid, just_done}."""
    if kind not in KINDS:
        return {"ok": False, "detail": "없는 장식이에요."}
    if not 0 <= slot < cfg["slots"]:
        return {"ok": False, "detail": "없는 자리예요."}
    orn = row.setdefault("ornaments", {})
    key = str(slot)
    old = orn.get(key)
    if isinstance(old, dict) and old.get("kind") in KINDS:      # 이미 단 자리는 모양만 바꾼다(공짜)
        old["kind"] = kind
        return {"ok": True, "detail": "", "paid": 0, "just_done": False}
    st = state(row, cfg)
    if st["points"] < cfg["cost"]:
        return {"ok": False, "detail": f"포인트가 {cfg['cost'] - st['points']}점 모자라요. 공부하면 쌓여요!"}
    orn[key] = {"kind": kind, "cost": cfg["cost"], "at": now}
    done = state(row, cfg)["done"]
    if done and not row.get("done_at"):
        row["done_at"] = now
    return {"ok": True, "detail": "", "paid": cfg["cost"], "just_done": done}


def admin_rows(rows: List[dict], cfg: dict) -> List[dict]:
    """원장님 목록: 선물 줄 학생(완성 · 아직 안 줌) 먼저, 그다음 많이 단 순."""
    out = []
    for r in rows:
        name = str(r.get("student_name") or "").strip()
        if not name:
            continue
        st = state(r, cfg)
        out.append({"name": name, "earned": st["earned"], "points": st["points"], "count": st["count"],
                    "done": st["done"], "done_at": st["done_at"], "given": st["given"]})
    out.sort(key=lambda x: (not (x["done"] and not x["given"]), not x["done"], -x["count"], -x["earned"], x["name"]))
    return out


def gallery_rows(rows: List[dict], cfg: dict, me: str = "") -> List[dict]:
    """친구들 트리 구경: 장식을 하나라도 단 다른 학생의 트리. 이름 · 장식 · 완성 여부만 낸다(포인트는 내지 않는다).
    먼저 완성한 학생부터, 그다음 많이 단 순."""
    out = []
    for r in rows:
        name = str(r.get("student_name") or "").strip()
        if not name or name == me:
            continue
        st = state(r, cfg)
        if st["count"] < 1:
            continue
        out.append({"name": name, "ornaments": st["ornaments"], "count": st["count"], "done": st["done"],
                    "_at": st["done_at"]})
    out.sort(key=lambda x: (not x["done"], x["_at"] or "9", -x["count"], x["name"]))
    return [{k: v for k, v in x.items() if k != "_at"} for x in out[:GALLERY_MAX]]


# ── DB ─────────────────────────────────────────────────
def _db():
    return H["db"]()


def _sid(v: str) -> str:
    return H["sanitize_doc_id"](v)


def _today() -> str:
    return H["now_kst"]().date().isoformat()


def _now() -> str:
    return H["now_kst"]().isoformat(timespec="seconds")


def _preview_on(name: str) -> bool:
    return bool(H.get("is_preview", lambda n: False)(name))


def _name(v) -> str:
    name = str(v or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="학생 이름이 없습니다.")
    return name


def load_config(force: bool = False) -> dict:
    now = time.time()
    if force or _cache["cfg"] is None or now - _cache["at"] > CACHE_SEC:
        snap = _db().collection("settings").document(CONFIG_DOC).get()
        _cache.update(at=now, cfg=clean_config((snap.to_dict() or {}) if snap.exists else {}))
    return _cache["cfg"]


def _load(name: str, cfg: dict) -> dict:
    if _preview_on(name):
        p = _preview.get(name)
        if not p or p.get("_day") != _today():
            p = {"earned": cfg["cost"] * PREVIEW_POINTS, "ornaments": {}, "_day": _today()}
            _preview[name] = p
        return p
    snap = _db().collection(COLL).document(_sid(name)).get()
    return (snap.to_dict() or {}) if snap.exists else {}


def _all_rows(force: bool = False) -> List[dict]:
    now = time.time()
    if force or _gal["rows"] is None or now - _gal["at"] > GALLERY_SEC:
        _gal.update(at=now, rows=[d.to_dict() or {} for d in _db().collection(COLL).stream()])
    return _gal["rows"]


def add_points(name: str, amount) -> bool:
    """경험치가 오를 때 불린다(main.XP_HOOKS). 기간 안이면 그만큼 트리 포인트로 쌓는다."""
    name = str(name or "").strip()
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return False
    if not name or amount <= 0 or _preview_on(name) or not earning(load_config(), _today()):
        return False
    _db().collection(COLL).document(_sid(name)).set(
        {"student_name": name, "earned": H["increment"](amount)}, merge=True)
    return True


def _view(name: str, cfg: dict, row: dict) -> dict:
    today = _today()
    end = date.fromisoformat(cfg["end"])
    return {"success": True, "on": True, "earning": earning(cfg, today),
            "start": cfg["start"], "end": cfg["end"], "days_left": max(0, (end - date.fromisoformat(today)).days),
            "slots": cfg["slots"], "cost": cfg["cost"], "gift": cfg["gift"], "kinds": KINDS, "gallery": cfg["gallery"],
            "preview": _preview_on(name), **state(row, cfg)}


class HangReq(BaseModel):
    student_name: str
    slot: int
    kind: str


class ConfigReq(BaseModel):
    on: bool = True
    start: str = DEFAULTS["start"]
    end: str = DEFAULTS["end"]
    slots: int = DEFAULTS["slots"]
    cost: int = DEFAULTS["cost"]
    gift: str = ""
    gallery: bool = True


class GiveReq(BaseModel):
    student_name: str
    given: bool = True


def _safe(fn):
    def run(*a):
        try:
            return fn(*a)
        except Exception as e:          # 트리 때문에 채점 · 제출이 막히면 안 된다
            print("트리 포인트 쌓기 실패:", type(e).__name__)
    return run


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]
    H["xp_hooks"].append(_safe(add_points))

    @app.get("/api/xmas/tree")
    def xmas_tree(student_name: str = ""):
        name = _name(student_name)
        cfg = load_config()
        if not visible(cfg, _today()):
            return {"success": True, "on": False}
        return _view(name, cfg, _load(name, cfg))

    @app.post("/api/xmas/hang")
    def xmas_hang(req: HangReq):
        name = _name(req.student_name)
        cfg = load_config()
        if not visible(cfg, _today()):
            raise HTTPException(status_code=400, detail="지금은 트리 꾸미기 기간이 아니에요.")
        row = _load(name, cfg)
        r = hang(row, cfg, req.slot, req.kind, _now())
        if not r["ok"]:
            raise HTTPException(status_code=400, detail=r["detail"])
        if not _preview_on(name):
            patch = {"student_name": name, "ornaments": row["ornaments"]}
            if row.get("done_at"):
                patch["done_at"] = row["done_at"]
            _db().collection(COLL).document(_sid(name)).set(patch, merge=True)
            _gal["at"] = 0.0            # 방금 단 장식이 친구들 화면에 바로 보이게
        return {**_view(name, cfg, row), "paid": r["paid"], "just_done": r["just_done"]}

    @app.get("/api/xmas/gallery")
    def xmas_gallery(student_name: str = ""):
        """친구들 트리 구경: 이름 · 장식 · 완성 여부만. 포인트 · 선물 지급은 내지 않는다."""
        name = _name(student_name)
        cfg = load_config()
        if not visible(cfg, _today()) or not cfg["gallery"]:
            return {"success": True, "on": False, "trees": []}
        trees = gallery_rows(_all_rows(), cfg, me=name)
        return {"success": True, "on": True, "slots": cfg["slots"], "trees": trees,
                "done": sum(1 for t in trees if t["done"])}

    @app.get("/api/admin/xmas", dependencies=[Depends(verify_admin)])
    def xmas_admin():
        cfg = load_config(force=True)
        rows = admin_rows([d.to_dict() or {} for d in _db().collection(COLL).stream()], cfg)
        today = _today()
        return {"success": True, "config": cfg, "today": today, "earning": earning(cfg, today),
                "visible": visible(cfg, today), "kinds": KINDS,
                "limits": {"slots": [SLOTS_MIN, SLOTS_MAX], "cost": [COST_MIN, COST_MAX], "gift": GIFT_MAX,
                           "grace_days": GRACE_DAYS},
                "students": rows, "done": sum(1 for r in rows if r["done"]),
                "to_give": sum(1 for r in rows if r["done"] and not r["given"])}

    @app.post("/api/admin/xmas/config", dependencies=[Depends(verify_admin)])
    def xmas_config(req: ConfigReq):
        cfg = clean_config(req.dict())
        _db().collection("settings").document(CONFIG_DOC).set({**cfg, "updated": _now()})
        _cache.update(at=time.time(), cfg=cfg)
        return {"success": True, "config": cfg}

    @app.post("/api/admin/xmas/give", dependencies=[Depends(verify_admin)])
    def xmas_give(req: GiveReq):
        name = _name(req.student_name)
        ref = _db().collection(COLL).document(_sid(name))
        snap = ref.get()
        if not snap.exists:
            raise HTTPException(status_code=404, detail="트리가 없는 학생입니다.")
        if req.given and not state(snap.to_dict() or {}, load_config())["done"]:
            raise HTTPException(status_code=400, detail="아직 트리를 완성하지 않은 학생입니다.")
        ref.set({"given": bool(req.given), "given_at": _now() if req.given else ""}, merge=True)
        return {"success": True, "given": bool(req.given)}
