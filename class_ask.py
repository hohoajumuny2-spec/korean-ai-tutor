"""워크북 '이 문제를 수업 시간에 다뤄주세요!' (class_ask.py)

2026-12-28 원장님: "워크북의 경우 학생들이 '이 문제를 수업 시간에 다뤄주세요!'라는 버튼을 추가해줘.
  그리고 그것들을 정리해서 내가 볼 수 있도록 해줘."

  · 학생: 과제의 문항마다 단추를 눌러 표시한다(다시 누르면 취소). 답을 내기 전에도, 낸 뒤에도 누를 수 있다.
  · 원장님: 과제별 · 문항별로 몇 명이 눌렀는지, 누가(어느 반) 눌렀는지 많이 눌린 순서로 본다.
            수업에서 다룬 문항은 '다뤘어요'로 표시해 아래로 내린다.

저장:
  class_asks/{과제}__{학생}   = {title, student_name, nos: [3, 7], updated_at}
  class_ask_done/{과제}       = {title, nos: [3]}            ← 원장님이 수업에서 다룬 문항
로그에는 이름을 남기지 않는다. 원장님 체험 신분이 누른 것은 저장하지 않는다(메모리에만).
"""
from typing import Dict, List, Optional

from fastapi import Depends
from pydantic import BaseModel

H: dict = {}
COL, DONE = "class_asks", "class_ask_done"
NO_MAX = 40                      # 한 과제에서 한 학생이 표시할 수 있는 문항 수
_preview: Dict[str, List[int]] = {}


def _db():
    return H["db"]()


def _key(title: str, name: str = "") -> str:
    t = H["sanitize_doc_id"](title)
    return f"{t}__{H['sanitize_doc_id'](name)}" if name else t


def clean_nos(raw, count: int = 0) -> List[int]:
    out = set()
    for x in (raw if isinstance(raw, (list, tuple, set)) else []):
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n >= 1 and (not count or n <= count):
            out.add(n)
    return sorted(out)


def label_of(sections, no: int) -> str:
    """문항 이름표: 영역마다 1번부터인 문제지는 종이처럼 '문학 1'로 보여 준다(학생 화면과 같은 규칙)."""
    for g in (sections if isinstance(sections, list) else []):
        try:
            first, count, start = int(g.get("first")), int(g.get("count")), int(g.get("start") or 1)
        except (AttributeError, TypeError, ValueError):
            continue
        if first <= no < first + count:
            return f"{str(g.get('name') or '').strip()} {no - first + start}".strip()
    return str(no)


def toggle(nos: List[int], no: int, on: bool) -> List[int]:
    s = set(nos)
    (s.add if on else s.discard)(no)
    return sorted(s)


def summarize(rows: List[dict], done: Dict[str, List[int]], hw_of, class_of) -> List[dict]:
    """rows: class_asks 문서들. 과제별로 묶어, 문항은 아직 안 다룬 것 · 많이 눌린 것부터."""
    by: Dict[str, dict] = {}
    for r in rows:
        title, name = str(r.get("title") or ""), str(r.get("student_name") or "")
        nos = clean_nos(r.get("nos"))
        if not title or not name or not nos:
            continue
        g = by.setdefault(title, {"qs": {}, "students": set(), "last": ""})
        g["students"].add(name)
        g["last"] = max(g["last"], str(r.get("updated_at") or ""))
        for n in nos:
            g["qs"].setdefault(n, []).append(name)
    out = []
    for title, g in by.items():
        hw = hw_of(title) or {}
        fin = set(clean_nos(done.get(title)))
        qs = []
        for n, names in g["qs"].items():
            names = sorted(names)
            classes: Dict[str, List[str]] = {}
            for nm in names:
                classes.setdefault(class_of(nm) or "반 없음", []).append(nm)
            qs.append({"no": n, "label": label_of(hw.get("sections"), n), "count": len(names), "names": names,
                       "classes": [{"name": c, "names": v} for c, v in sorted(classes.items())], "done": n in fin})
        qs.sort(key=lambda q: (q["done"], -q["count"], q["no"]))
        out.append({"title": title, "group": str(hw.get("group") or ""), "deadline": str(hw.get("deadline") or ""),
                    "missing": not hw, "students": len(g["students"]),
                    "open": sum(1 for q in qs if not q["done"]), "questions": qs, "last": g["last"]})
    out.sort(key=lambda x: x["last"], reverse=True)
    out.sort(key=lambda x: x["open"] == 0)          # 아직 다룰 문항이 남은 과제가 위로
    return out


class AskReq(BaseModel):
    student_name: str
    title: str
    no: int
    on: bool = True


class DoneReq(BaseModel):
    title: str
    no: int
    done: bool = True


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]

    def _class_of(name: str) -> str:
        try:
            info = H["student_targeting_info"](name) or {}
        except Exception:
            return ""
        return next((c for c in (info.get("all_classes") or []) if c), "")

    @app.get("/api/homework/class_asks")
    def my_asks(student_name: str = ""):
        """학생이 표시해 둔 문항: {과제 제목: [번호]}"""
        name = student_name.strip()
        if not name or _db() is None:
            return {"success": True, "asks": {}}
        if H["is_preview"](name):
            return {"success": True, "asks": {t: list(v) for t, v in _preview.items() if v}}
        asks = {}
        for d in _db().collection(COL).where("student_name", "==", name).stream():
            r = d.to_dict() or {}
            nos = clean_nos(r.get("nos"))
            if r.get("title") and nos:
                asks[str(r["title"])] = nos
        return {"success": True, "asks": asks}

    @app.post("/api/homework/class_ask")
    def ask(req: AskReq):
        name, title = req.student_name.strip(), req.title.strip()
        if not name or not title or _db() is None:
            return {"success": False, "detail": "과제를 찾지 못했어요."}
        hw = H["homework_doc"](title)
        if not hw:
            return {"success": False, "detail": "과제를 찾지 못했어요."}
        key = H["parse_answer_list"](hw.get("answers") or [])
        if not (1 <= req.no <= len(key)) or H["is_skip_slot"](key[req.no - 1]):
            return {"success": False, "detail": "이 과제에 없는 문항이에요."}
        if H["is_preview"](name):
            _preview[title] = toggle(_preview.get(title) or [], req.no, req.on)
            return {"success": True, "nos": _preview[title]}
        if H["student_targeting_info"](name) is None or not H["homework_visible_to_student"](hw, name):
            return {"success": False, "detail": "이 과제를 받은 학생만 누를 수 있어요."}
        ref = _db().collection(COL).document(_key(title, name))
        snap = ref.get()
        nos = toggle(clean_nos((snap.to_dict() or {}).get("nos") if snap.exists else [], len(key)), req.no, req.on)
        if len(nos) > NO_MAX:
            return {"success": False, "detail": f"한 과제에서 {NO_MAX}문항까지만 표시할 수 있어요."}
        ref.set({"title": title, "student_name": name, "nos": nos, "updated_at": H["now_kst"]().isoformat()})
        return {"success": True, "nos": nos}

    @app.get("/api/admin/class_asks", dependencies=[Depends(verify_admin)])
    def admin_asks():
        if _db() is None:
            return {"success": True, "homeworks": [], "open": 0}
        rows = [d.to_dict() or {} for d in _db().collection(COL).stream()]
        done = {}
        for d in _db().collection(DONE).stream():
            r = d.to_dict() or {}
            if r.get("title"):
                done[str(r["title"])] = clean_nos(r.get("nos"))
        cache: Dict[str, str] = {}

        def class_of(nm: str) -> str:
            if nm not in cache:
                cache[nm] = _class_of(nm)
            return cache[nm]
        hws = summarize(rows, done, H["homework_doc"], class_of)
        return {"success": True, "homeworks": hws, "open": sum(h["open"] for h in hws)}

    @app.post("/api/admin/class_ask/done", dependencies=[Depends(verify_admin)])
    def mark_done(req: DoneReq):
        title = req.title.strip()
        if not title or req.no < 1 or _db() is None:
            return {"success": False, "detail": "과제와 문항을 확인해 주세요."}
        ref = _db().collection(DONE).document(_key(title))
        snap = ref.get()
        nos = toggle(clean_nos((snap.to_dict() or {}).get("nos") if snap.exists else []), req.no, req.done)
        ref.set({"title": title, "nos": nos})
        return {"success": True, "nos": nos}

    @app.post("/api/admin/class_ask/clear", dependencies=[Depends(verify_admin)])
    def clear(req: DoneReq):
        """한 과제의 표시를 모두 지운다(지난 워크북 정리). no 는 쓰지 않는다."""
        title = req.title.strip()
        if not title or _db() is None:
            return {"success": False, "detail": "과제를 확인해 주세요."}
        n = 0
        for d in _db().collection(COL).where("title", "==", title).stream():
            d.reference.delete()
            n += 1
        _db().collection(DONE).document(_key(title)).delete()
        return {"success": True, "removed": n}
