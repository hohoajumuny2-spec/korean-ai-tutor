"""스마트 국어 어휘 — 학생 앱 · 관리자 서버 연결 (2026-12-15, 원장님 요청).

계산은 vocab_daily.py, 여기서는 DB 읽기 · 쓰기와 주소만 맡는다. main.py 끝에서 register(app, H)로 붙인다.
예전 영어 단어(/api/vocab…)와 섞이지 않게 주소는 /api/kvocab… 로 둔다.

DB
  kvocab_progress/{이름}            학생 기록 (vocab_daily.new_progress 모양 + student_name, updated)
  kvocab_custom/{자동}              선생님이 엑셀로 올린 단어 {level, word, hanja, kind, meaning, example, created}
  kvocab_hw/{자동}                  숙제 {title, level, start, end, target_classes[], due, pass_score, created, by}
  kvocab_hw_results/{숙제}__{이름}  {hw_id, student_name, best, last, attempts, wrong[], at}
  settings/kvocab_config            {daily_new, daily_concept, daily_analysis}
"""
import io
import re
import time
import urllib.parse
import uuid
from typing import Dict, List, Optional

from fastapi import Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel

import vocab_daily as vd

H: Dict = {}
PROGRESS = "kvocab_progress"
CUSTOM = "kvocab_custom"
HW = "kvocab_hw"
HW_RES = "kvocab_hw_results"
AUTO = "kvocab_auto"          # 주간 자동 시험 계획(반마다 한 번 정해 두면 요일마다 시험이 나온다)
CUSTOM_MAX = 3000
CACHE_SEC = 60

_base: Dict[str, List[dict]] = {}
_cache = {"at": 0.0, "bank": None}
_preview: Dict[str, dict] = {}      # 원장님 체험: 저장하지 않고 서버 메모리에만(하루 지나면 새로)


def _db():
    return H["db"]()


def _sid(v: str) -> str:
    return H["sanitize_doc_id"](v)


def _today() -> str:
    return H["now_kst"]().date().isoformat()


def _preview_on(name: str) -> bool:
    return bool(H.get("is_preview", lambda n: False)(name))


def bank(force: bool = False) -> Dict[str, List[dict]]:
    global _base
    if not _base:
        _base = vd.load_bank()
    now = time.time()
    if force or _cache["bank"] is None or now - _cache["at"] > CACHE_SEC:
        custom = []
        try:
            for d in _db().collection(CUSTOM).stream():
                v = d.to_dict() or {}
                custom.append({**v, "id": "c-" + d.id})
        except Exception as e:  # DB 가 잠깐 안 돼도 기본 단어장으로는 공부할 수 있게
            print("어휘 단어장(선생님 단어) 읽기 실패:", e)
        _cache.update(at=now, bank=vd.merge_custom(_base, custom))
    return _cache["bank"]


def _name(v) -> str:
    name = str(v or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="학생 이름이 없습니다.")
    return name


def _student(name: str) -> dict:
    snap = _db().collection("students").document(name).get()
    return (snap.to_dict() or {}) if snap.exists else {}


def _grade_key(data: dict) -> str:
    import homework_status as hs
    return hs.grade_key(data.get("school"), data.get("grade"))


def load_progress(name: str) -> dict:
    if _preview_on(name):
        p = _preview.get(name)
        if not p or p.get("_day") != _today():
            p = {**vd.new_progress("h1"), "_day": _today()}
            _preview[name] = p
        return p
    snap = _db().collection(PROGRESS).document(_sid(name)).get()
    if snap.exists:
        return snap.to_dict() or vd.new_progress("m1")
    return vd.new_progress(vd.level_from_grade(_grade_key(_student(name))))


def save_progress(name: str, prog: dict):
    if _preview_on(name):
        return
    prog["student_name"] = name
    prog["updated"] = H["now_kst"]().isoformat(timespec="seconds")
    _db().collection(PROGRESS).document(_sid(name)).set(prog)


def load_config() -> dict:
    snap = _db().collection("settings").document("kvocab_config").get()
    v = (snap.to_dict() or {}) if snap.exists else {}
    return {"daily_new": vd.clamp_daily(v.get("daily_new", vd.DAILY_NEW)),
            "daily_concept": vd.clamp_concept(v.get("daily_concept", vd.DAILY_CONCEPT)),
            "daily_analysis": vd.clamp_analysis(v.get("daily_analysis", vd.DAILY_ANALYSIS))}


def _today_payload(name: str, prog: dict, b: dict, today: str) -> dict:
    cfg = load_config()
    plan = vd.plan_today(prog, b, today, cfg["daily_new"], daily_concept=cfg["daily_concept"],
                         daily_analysis=cfg["daily_analysis"])
    idx = vd.index_bank(b)
    day = prog["days"][today]
    return {
        "success": True, "date": today,
        "cards": [vd.card(idx[i]) for i in plan["new"] if i in idx and not vd.is_analysis(idx[i])],  # 문장 분석은 바로 문제로
        "questions": vd.today_questions(plan, b, today),
        "answered": day.get("answered") or {},
        "done": bool(day.get("done")),
        "level_up": vd.level_label(plan.get("level_up") or "") if plan.get("level_up") else "",
        "summary": vd.summary(prog, b, today),
        "stars": vd.star_ids(prog, idx),
    }


def _hw_visible(hw: dict, name: str, info=None) -> bool:
    fn = H.get("task_visible_to_student")
    if not fn:
        return True
    if info is None:
        return fn("korean", hw.get("target_classes") or [], name)
    return fn("korean", hw.get("target_classes") or [], name, info)


def _hw_view(d) -> dict:
    v = d.to_dict() or {}
    return {"id": d.id, "title": v.get("title", ""), "level": v.get("level", "m1"),
            "level_name": vd.level_label(v.get("level", "m1")), "start": int(v.get("start") or 1),
            "end": int(v.get("end") or 1), "target_classes": v.get("target_classes") or [],
            "due": v.get("due", ""), "pass_score": int(v.get("pass_score") or 80),
            "created": v.get("created", "")}


def _auto_plans() -> List[dict]:
    out = []
    for d in _db().collection(AUTO).stream():
        v = d.to_dict() or {}
        out.append(vd.auto_plan({**v, "id": d.id}))
    out.sort(key=lambda x: x.get("created", ""))
    return out


def _get_test(test_id: str) -> dict:
    """숙제 id 또는 자동 시험 id('계획@날짜')로 시험을 찾는다. 앞날 시험은 아직 열지 않는다."""
    pid, day = vd.split_auto_id(test_id)
    if pid:
        snap = _db().collection(AUTO).document(_sid(pid)).get()
        if not snap.exists or day > _today():
            raise HTTPException(status_code=404, detail="시험을 찾지 못했습니다.")
        plan = {**(snap.to_dict() or {}), "id": snap.id}
        if plan.get("paused"):
            raise HTTPException(status_code=404, detail="멈춘 시험입니다.")
        t = vd.auto_test(plan, bank(), day)
        if not t:
            raise HTTPException(status_code=404, detail="그날은 시험이 없습니다.")
        return t
    snap = _db().collection(HW).document(_sid(test_id)).get()
    if not snap.exists:
        raise HTTPException(status_code=404, detail="숙제를 찾지 못했습니다.")
    return _hw_view(snap)


def _result(db, test_id: str, name: str) -> dict:
    r = db.collection(HW_RES).document(_sid(f"{test_id}__{name}")).get()
    return (r.to_dict() or {}) if r.exists else {}


class AnswerReq(BaseModel):
    student_name: str
    id: str
    type: str = "mw"
    choice: str = ""
    mode: str = "daily"          # daily | practice
    unsure: bool = False         # '잘 모르겠어요'를 켜고 고른 답(맞혀도 상자는 안 올리고 내 단어장으로)


class StarReq(BaseModel):
    student_name: str
    id: str
    on: bool = True


class LevelReq(BaseModel):
    student_name: str
    level: str


class HwAnswer(BaseModel):
    id: str
    type: str = "mw"
    choice: str = ""
    unsure: bool = False


class HwSubmitReq(BaseModel):
    student_name: str
    hw_id: str
    answers: List[HwAnswer] = []


class HwCreateReq(BaseModel):
    title: str = ""
    level: str = "m1"
    start: int = 1
    end: int = 20
    target_classes: List[str] = []
    due: str = ""
    pass_score: int = 80


class AutoReq(BaseModel):
    title: str = ""
    level: str = "m1"
    start: int = 1
    per_day: int = vd.AUTO_PER_DAY
    days: List[int] = vd.AUTO_DAYS
    review_day: int = vd.AUTO_REVIEW_DAY
    target_classes: List[str] = []
    pass_score: int = 80
    start_date: str = ""
    paused: bool = False


class ConfigReq(BaseModel):
    daily_new: int = vd.DAILY_NEW
    daily_concept: Optional[int] = None
    daily_analysis: Optional[int] = None


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]

    # ── 학생 ─────────────────────────────────────────
    @app.get("/api/kvocab/today")
    def kvocab_today(student_name: str = ""):
        name = _name(student_name)
        b, today = bank(), _today()
        prog = load_progress(name)
        had = today in (prog.get("days") or {})
        out = _today_payload(name, prog, b, today)
        if not had:
            save_progress(name, prog)
        return out

    @app.post("/api/kvocab/answer")
    def kvocab_answer(req: AnswerReq):
        name = _name(req.student_name)
        b, today = bank(), _today()
        w = vd.index_bank(b).get(req.id)
        if not w:
            raise HTTPException(status_code=404, detail="없는 단어입니다.")
        ok = vd.grade(w, req.type, req.choice)
        prog = load_progress(name)
        res = {"success": True, "correct": ok, "answer": vd.expected(w, req.type), "card": vd.card(w),
               "just_done": False, "xp": 0}
        if vd.is_analysis(w):
            res["answers"] = list(w.get("answer") or [])
        if req.mode == "practice":
            res.update(vd.answer_practice(prog, req.id, ok, today, req.unsure))
        else:
            cfg = load_config()
            vd.plan_today(prog, b, today, cfg["daily_new"], daily_concept=cfg["daily_concept"],
                          daily_analysis=cfg["daily_analysis"])
            r = vd.answer_daily(prog, req.id, ok, today, req.unsure)
            res.update(just_done=r["just_done"], counted=r["counted"])
            if r["just_done"]:
                xp = vd.XP_DAY + (vd.XP_PERFECT if r.get("perfect") else 0)
                res.update(xp=xp, perfect=bool(r.get("perfect")))
                if not _preview_on(name):
                    try:
                        H["add_xp"](name, xp)
                    except Exception as e:
                        print("어휘 경험치 올리기 실패:", e)
                    for hook in H.get("activity_hooks") or []:   # 오늘을 '공부한 날'로(연속 기록 🔥)
                        hook(name)
        save_progress(name, prog)
        res["summary"] = vd.summary(prog, b, today)
        res["stars"] = vd.star_ids(prog, vd.index_bank(b))
        return res

    @app.post("/api/kvocab/star")
    def kvocab_star(req: StarReq):
        """내 단어장(☆): 학생이 '모르는 단어'로 체크하거나 푼다."""
        name = _name(req.student_name)
        b, today = bank(), _today()
        idx = vd.index_bank(b)
        if req.id not in idx:
            raise HTTPException(status_code=404, detail="없는 단어입니다.")
        prog = load_progress(name)
        r = vd.set_star(prog, req.id, req.on, today)
        if r["full"]:
            raise HTTPException(status_code=400, detail=f"내 단어장에는 {vd.STAR_MAX}개까지 담을 수 있어요. 아는 단어의 ☆를 꺼 주세요.")
        save_progress(name, prog)
        return {"success": True, "on": r["on"], "stars": vd.star_ids(prog, idx),
                "summary": vd.summary(prog, b, today)}

    @app.get("/api/kvocab/misses")
    def kvocab_misses(student_name: str = ""):
        name = _name(student_name)
        b, today = bank(), _today()
        prog = load_progress(name)
        rows = vd.miss_list(prog, b)
        starred = vd.star_list(prog, b)
        idx = vd.index_bank(b)
        seed = f"miss|{today}|{int(time.time() // 60)}"
        qs = [vd.make_question(idx[r["id"]], b, seed) for r in rows[:20]]
        sqs = [vd.make_question(idx[r["id"]], b, seed) for r in starred[:20]]
        return {"success": True, "words": rows, "questions": qs, "starred": starred, "star_questions": sqs,
                "stars": vd.star_ids(prog, idx), "summary": vd.summary(prog, b, today)}

    @app.post("/api/kvocab/level")
    def kvocab_level(req: LevelReq):
        name = _name(req.student_name)
        if req.level not in vd.LEVELS:
            raise HTTPException(status_code=400, detail="단계는 중1 ~ 고3 중에서 골라 주세요.")
        b, today = bank(), _today()
        prog = load_progress(name)
        prog["level"] = req.level
        day = (prog.get("days") or {}).get(today)
        if day and not day.get("answered"):
            del prog["days"][today]      # 아직 시작 안 했으면 오늘 새 단어도 바뀐 단계로
        save_progress(name, prog)
        return {"success": True, "summary": vd.summary(prog, b, today)}

    @app.get("/api/kvocab/hw")
    def kvocab_hw_list(student_name: str = ""):
        name = _name(student_name)
        db = _db()
        b, today = bank(), _today()
        tests = [_hw_view(d) for d in db.collection(HW).stream()]
        for plan in _auto_plans():
            if not plan.get("paused"):
                tests += vd.auto_week(plan, b, today)
        out = []
        for hw in tests:
            if not _hw_visible(hw, name):
                continue
            rv = _result(db, hw["id"], name)
            out.append({**{k: v for k, v in hw.items() if k != "ids"}, "count": len(vd.hw_word_ids(hw, b)),
                        "best": rv.get("best"), "attempts": int(rv.get("attempts") or 0),
                        "today": hw.get("date") == today,
                        "passed": rv.get("best") is not None and int(rv.get("best") or 0) >= hw["pass_score"]})
        # 안 끝낸 것 먼저, 그 안에서는 오늘 시험 → 마감 빠른 순
        out.sort(key=lambda x: (x["passed"], not x["today"], x["due"] or "9999", x["created"]))
        return {"success": True, "homeworks": out}

    @app.get("/api/kvocab/hw/{hw_id}")
    def kvocab_hw_start(hw_id: str, student_name: str = ""):
        name = _name(student_name)
        hw = _get_test(hw_id)
        if not _hw_visible(hw, name):
            raise HTTPException(status_code=403, detail="이 숙제는 다른 반 숙제입니다.")
        b = bank()
        idx = vd.index_bank(b)
        ids = vd.hw_word_ids(hw, b)
        return {"success": True, "homework": {k: v for k, v in hw.items() if k != "ids"},
                "cards": [vd.card(idx[i]) for i in ids if not vd.is_analysis(idx[i])],
                "questions": vd.hw_questions(hw, b, uuid.uuid4().hex[:8]),
                "stars": vd.star_ids(load_progress(name), idx)}

    @app.post("/api/kvocab/hw/submit")
    def kvocab_hw_submit(req: HwSubmitReq):
        name = _name(req.student_name)
        db = _db()
        hw = _get_test(req.hw_id)
        if not _hw_visible(hw, name):
            raise HTTPException(status_code=403, detail="이 숙제는 다른 반 숙제입니다.")
        b, today = bank(), _today()
        idx = vd.index_bank(b)
        ids = vd.hw_word_ids(hw, b)
        got = {a.id: a for a in req.answers if a.id in ids}
        results, wrong, unsure = [], [], []
        for i in ids:
            a = got.get(i)
            ok = bool(a) and vd.grade(idx[i], a.type, a.choice)
            un = bool(a) and bool(a.unsure)
            results.append({"id": i, "correct": ok, "answer": vd.expected(idx[i], a.type if a else "mw"),
                            "card": vd.card(idx[i]), "unsure": un})
            if not ok:
                wrong.append(i)
            if un:
                unsure.append(i)
        score = round(100 * (len(ids) - len(wrong)) / len(ids)) if ids else 0
        best = score
        prog = load_progress(name)
        if not _preview_on(name):
            for r in results:
                vd.answer_homework(prog, r["id"], r["correct"], today, r["unsure"])
            save_progress(name, prog)
            ref = db.collection(HW_RES).document(_sid(f"{hw['id']}__{name}"))
            old = ref.get()
            ov = (old.to_dict() or {}) if old.exists else {}
            best = max(score, int(ov.get("best") or 0)) if ov.get("best") is not None else score
            ref.set({"hw_id": hw["id"], "plan_id": hw.get("plan_id", ""), "date": hw.get("date", ""),
                     "student_name": name, "best": best, "last": score,
                     "attempts": int(ov.get("attempts") or 0) + 1, "wrong": wrong, "unsure": unsure,
                     "at": H["now_kst"]().isoformat(timespec="seconds")})
            for hook in H.get("activity_hooks") or []:
                hook(name)
        return {"success": True, "score": score, "best": best, "passed": score >= hw["pass_score"],
                "pass_score": hw["pass_score"], "results": results, "stars": vd.star_ids(prog, idx)}

    # ── 관리자 ───────────────────────────────────────
    @app.get("/api/admin/kvocab/config", dependencies=[Depends(verify_admin)])
    def kvocab_config_get():
        b = bank(force=True)
        return {"success": True, **load_config(),
                "levels": [{"level": lv, "name": vd.level_label(lv), "count": len(b[lv])} for lv in vd.SETS],
                "concept_max": vd.DAILY_CONCEPT_MAX, "analysis_max": vd.DAILY_ANALYSIS_MAX,
                "min": vd.DAILY_NEW_MIN, "max": vd.DAILY_NEW_MAX}

    @app.post("/api/admin/kvocab/config", dependencies=[Depends(verify_admin)])
    def kvocab_config_set(req: ConfigReq):
        n = vd.clamp_daily(req.daily_new)
        data = {"daily_new": n}
        if req.daily_concept is not None:
            data["daily_concept"] = vd.clamp_concept(req.daily_concept)
        if req.daily_analysis is not None:
            data["daily_analysis"] = vd.clamp_analysis(req.daily_analysis)
        _db().collection("settings").document("kvocab_config").set(data, merge=True)
        return {"success": True, **load_config()}

    @app.get("/api/admin/kvocab/words", dependencies=[Depends(verify_admin)])
    def kvocab_words(level: str = "m1"):
        if level not in vd.SETS:
            raise HTTPException(status_code=400, detail="단계를 확인해 주세요.")
        rows = bank(force=True)[level]
        return {"success": True, "level": level, "name": vd.level_label(level),
                "words": [{"no": n, **vd.card(w), "custom": w["id"].startswith("c-"), "mine": w.get("src") == "user"}
                          for n, w in enumerate(rows, 1)]}

    @app.get("/api/admin/kvocab/overview", dependencies=[Depends(verify_admin)])
    def kvocab_overview():
        db, b, today = _db(), bank(), _today()
        progs = {}
        for d in db.collection(PROGRESS).stream():
            v = d.to_dict() or {}
            progs[str(v.get("student_name") or d.id)] = v
        info_of = H.get("targeting_info_from") or (lambda v: {"classes": {}, "all_classes": []})
        rows = []
        for d in db.collection("students").stream():
            v = d.to_dict() or {}
            if v.get("withdrawn"):
                continue
            info = info_of(v)
            cls = (info.get("classes") or {}).get("korean") or (info.get("all_classes") or [""])[0]
            p = progs.get(d.id)
            s = vd.summary(p, b, today) if p else None
            rows.append({"name": d.id, "class_name": cls, "grade": _grade_key(v), "started": bool(p),
                         **({k: s[k] for k in ("level_name", "learned", "mastered", "misses", "streak",
                                                "best_streak", "total_days", "today_done")} if s else {}),
                         "week_done": sum(1 for x in s["week"] if x["done"]) if s else 0,
                         "last_done": (p or {}).get("last_done", "")})
        rows.sort(key=lambda r: (r["class_name"] or "힣", r["name"]))
        return {"success": True, "date": today, "students": rows,
                "done_today": sum(1 for r in rows if r.get("today_done"))}

    @app.get("/api/admin/kvocab/hw", dependencies=[Depends(verify_admin)])
    def kvocab_hw_admin_list():
        b = bank()
        out = [{**_hw_view(d), "count": len(vd.hw_word_ids(_hw_view(d), b))} for d in _db().collection(HW).stream()]
        out.sort(key=lambda x: x["created"], reverse=True)
        return {"success": True, "homeworks": out}

    @app.post("/api/admin/kvocab/hw", dependencies=[Depends(verify_admin)])
    def kvocab_hw_create(req: HwCreateReq):
        if req.level not in vd.SETS:
            raise HTTPException(status_code=400, detail="단계를 확인해 주세요.")
        total = len(bank(force=True)[req.level])
        start = max(1, int(req.start or 1))
        end = min(total, max(start, int(req.end or start)))
        if start > total:
            raise HTTPException(status_code=400, detail=f"{vd.level_label(req.level)} 단어는 {total}개입니다.")
        if end - start + 1 > vd.HW_MAX_WORDS:
            raise HTTPException(status_code=400, detail=f"숙제 하나에 {vd.HW_MAX_WORDS}단어까지 넣을 수 있어요.")
        title = req.title.strip()[:60] or f"{vd.level_label(req.level)} {start}~{end}번 어휘"
        norm = H.get("normalize_target_classes") or (lambda v: [str(x).strip() for x in v if str(x).strip()])
        data = {"title": title, "level": req.level, "start": start, "end": end,
                "target_classes": norm(req.target_classes), "due": str(req.due or "")[:10],
                "pass_score": max(0, min(100, int(req.pass_score or 80))),
                "created": H["now_kst"]().isoformat(timespec="seconds")}
        ref = _db().collection(HW).document(uuid.uuid4().hex[:16])
        ref.set(data)
        return {"success": True, "id": ref.id, **data}

    @app.delete("/api/admin/kvocab/hw/{hw_id}", dependencies=[Depends(verify_admin)])
    def kvocab_hw_delete(hw_id: str):
        db = _db()
        db.collection(HW).document(_sid(hw_id)).delete()
        for d in db.collection(HW_RES).where("hw_id", "==", hw_id).stream():
            db.collection(HW_RES).document(d.id).delete()
        return {"success": True}

    @app.get("/api/admin/kvocab/hw/{hw_id}/status", dependencies=[Depends(verify_admin)])
    def kvocab_hw_status(hw_id: str):
        db = _db()
        hw = _get_test(hw_id)
        res = {}
        for d in db.collection(HW_RES).where("hw_id", "==", hw_id).stream():
            v = d.to_dict() or {}
            res[str(v.get("student_name"))] = v
        info_of = H.get("targeting_info_from")
        idx = vd.index_bank(bank())
        rows = []
        for d in db.collection("students").stream():
            v = d.to_dict() or {}
            if v.get("withdrawn"):
                continue
            if info_of and not _hw_visible(hw, d.id, info_of(v)):
                continue
            r = res.get(d.id) or {}
            rows.append({"name": d.id, "best": r.get("best"), "last": r.get("last"),
                         "attempts": int(r.get("attempts") or 0), "at": r.get("at", ""),
                         "passed": r.get("best") is not None and int(r.get("best") or 0) >= hw["pass_score"],
                         "wrong": [idx[i]["word"] for i in (r.get("wrong") or []) if i in idx]})
        rows.sort(key=lambda x: (x["best"] is None, -(x["best"] or 0), x["name"]))
        return {"success": True, "homework": {k: v for k, v in hw.items() if k != "ids"}, "students": rows}

    # ── 주간 자동 시험 ─────────────────────────────────
    def _auto_save(req: AutoReq, pid: str = ""):
        if req.level not in vd.SETS:
            raise HTTPException(status_code=400, detail="단계를 확인해 주세요.")
        total = len(bank(force=True)[req.level])
        if int(req.start or 1) > total:
            raise HTTPException(status_code=400, detail=f"{vd.level_label(req.level)} 단어는 {total}개입니다.")
        norm = H.get("normalize_target_classes") or (lambda v: [str(x).strip() for x in v if str(x).strip()])
        classes = norm(req.target_classes)
        sd = str(req.start_date or "")[:10]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", sd):
            sd = _today()
        plan = vd.auto_plan({"level": req.level, "start": req.start, "per_day": req.per_day,
                             "days": req.days, "review_day": req.review_day, "start_date": sd})
        data = {**plan, "title": req.title.strip()[:40] or (", ".join(classes) or "전체") + " 어휘 시험",
                "target_classes": classes, "pass_score": max(0, min(100, int(req.pass_score or 80))),
                "paused": bool(req.paused)}
        db = _db()
        ref = db.collection(AUTO).document(_sid(pid) if pid else uuid.uuid4().hex[:12])
        old = ref.get()
        data["created"] = ((old.to_dict() or {}).get("created") if old.exists else "") or \
            H["now_kst"]().isoformat(timespec="seconds")
        ref.set(data)
        return {"success": True, "id": ref.id, **data, "week": vd.auto_schedule({**data, "id": ref.id}, bank(), _today())}

    @app.get("/api/admin/kvocab/auto", dependencies=[Depends(verify_admin)])
    def kvocab_auto_list():
        b, today = bank(), _today()
        return {"success": True, "today": today,
                "plans": [{**p, "level_name": vd.level_label(p["level"]),
                           "week": vd.auto_schedule(p, b, today)} for p in _auto_plans()]}

    @app.post("/api/admin/kvocab/auto", dependencies=[Depends(verify_admin)])
    def kvocab_auto_create(req: AutoReq):
        return _auto_save(req)

    @app.post("/api/admin/kvocab/auto/{plan_id}", dependencies=[Depends(verify_admin)])
    def kvocab_auto_update(plan_id: str, req: AutoReq):
        if not _db().collection(AUTO).document(_sid(plan_id)).get().exists:
            raise HTTPException(status_code=404, detail="계획을 찾지 못했습니다.")
        return _auto_save(req, plan_id)

    @app.delete("/api/admin/kvocab/auto/{plan_id}", dependencies=[Depends(verify_admin)])
    def kvocab_auto_delete(plan_id: str):
        db = _db()
        db.collection(AUTO).document(_sid(plan_id)).delete()
        for d in db.collection(HW_RES).where("plan_id", "==", plan_id).stream():
            db.collection(HW_RES).document(d.id).delete()
        return {"success": True}

    @app.get("/api/admin/kvocab/auto/{plan_id}/week", dependencies=[Depends(verify_admin)])
    def kvocab_auto_week(plan_id: str):
        """이번 주 시험별로 반 학생 점수를 한 표로."""
        db = _db()
        snap = db.collection(AUTO).document(_sid(plan_id)).get()
        if not snap.exists:
            raise HTTPException(status_code=404, detail="계획을 찾지 못했습니다.")
        plan = vd.auto_plan({**(snap.to_dict() or {}), "id": snap.id})
        b, today = bank(), _today()
        tests = vd.auto_week(plan, b, today)
        res = {}
        for d in db.collection(HW_RES).where("plan_id", "==", plan["id"]).stream():
            v = d.to_dict() or {}
            res[(str(v.get("hw_id")), str(v.get("student_name")))] = v
        info_of = H.get("targeting_info_from")
        rows = []
        for d in db.collection("students").stream():
            v = d.to_dict() or {}
            if v.get("withdrawn"):
                continue
            if info_of and not _hw_visible(plan, d.id, info_of(v)):
                continue
            scores = [res.get((t["id"], d.id), {}).get("best") for t in tests]
            rows.append({"name": d.id, "scores": scores,
                         "missing": sum(1 for x in scores if x is None)})
        rows.sort(key=lambda x: (-x["missing"], x["name"]))
        return {"success": True, "plan": plan, "pass_score": plan.get("pass_score", 80),
                "tests": [{"id": t["id"], "title": t["title"], "date": t["date"], "kind": t["kind"],
                           "count": len(t["ids"])} for t in tests], "students": rows}

    @app.get("/api/admin/kvocab/template", dependencies=[Depends(verify_admin)])
    def kvocab_template():
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "어휘"
        ws.append(["레벨", "단어", "한자", "종류", "뜻", "예문"])
        ws.append(["고1", "간과하다", "看過", "한자어", "큰 관심 없이 대강 보아 넘기다.", "작은 실수라도 {간과}해서는 안 된다."])
        ws.append(["중2", "발이 넓다", "", "관용 표현", "아는 사람이 많다.", "그는 {발이 넓어서} 모르는 사람이 없다."])
        ws.append(["개념어", "설의법", "設疑法", "개념어", "누구나 아는 사실을 일부러 의문의 형식으로 나타내는 방법.",
                   "이 아름다운 강산을 누가 사랑하지 않겠는가?"])
        for col, w in zip("ABCDEF", (8, 16, 10, 12, 40, 44)):
            ws.column_dimensions[col].width = w
        buf = io.BytesIO()
        wb.save(buf)
        fname = urllib.parse.quote("국어어휘_입력양식.xlsx".encode("utf-8"))
        return Response(content=buf.getvalue(),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"})

    @app.post("/api/admin/kvocab/upload", dependencies=[Depends(verify_admin)])
    async def kvocab_upload(file: UploadFile = File(...)):
        raw = await file.read()
        fname = file.filename or ""
        if not fname.lower().endswith((".xlsx", ".csv")):
            return {"success": False, "detail": "엑셀(.xlsx)이나 CSV 파일을 올려 주세요."}
        try:
            rows = H["read_sheet"](raw, fname, "", 2000)
        except Exception as e:
            return {"success": False, "detail": f"파일을 읽지 못했습니다: {e}"}
        items, errors = vd.parse_rows(rows)
        db = _db()
        existing = {(w.get("level"), w.get("word")) for lv in vd.SETS for w in bank(force=True)[lv]}
        have = sum(1 for _ in db.collection(CUSTOM).stream())
        added = 0
        now = H["now_kst"]().isoformat(timespec="seconds")
        for it in items:
            if (it["level"], it["word"]) in existing:
                errors.append(f"{it['word']}: 이미 {vd.level_label(it['level'])} 단어장에 있어 건너뛰었어요.")
                continue
            if have + added >= CUSTOM_MAX:
                errors.append(f"선생님 단어는 {CUSTOM_MAX}개까지 넣을 수 있어요.")
                break
            db.collection(CUSTOM).document(uuid.uuid4().hex[:16]).set({**it, "created": now})
            existing.add((it["level"], it["word"]))
            added += 1
        bank(force=True)
        return {"success": True, "added": added, "errors": errors[:50]}

    @app.delete("/api/admin/kvocab/custom/{word_id}", dependencies=[Depends(verify_admin)])
    def kvocab_custom_delete(word_id: str):
        doc_id = word_id[2:] if word_id.startswith("c-") else word_id
        _db().collection(CUSTOM).document(_sid(doc_id)).delete()
        bank(force=True)
        return {"success": True}
