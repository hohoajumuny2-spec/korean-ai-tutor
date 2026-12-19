"""수업 진행 순서 · 학생별 오늘 할 일 — 서버 주소 (2026-12-19, 원장님 요청). 계산은 lesson_flow.py.

DB(Firestore)
  lesson_sessions/{id}        수업 하나(교실 · 학생 · 순서 · 시계). 진행 중인 수업은 서버 메모리에도 둔다.
  lesson_marks/{id__학생}     학생이 단계마다 '다 했어요'를 누른 기록(걸린 초)
  lesson_templates/{id}       자주 쓰는 수업 순서
  student_tasks/{id}          선생님이 학생에게 준 할 일 {student_name, text, due, created, by, done_at}

💡 태블릿 · 선생님 화면이 몇 초마다 묻기 때문에, 진행 중인 수업은 서버 메모리에서 바로 답한다
   (저장소 읽기를 줄이려고 — 교실 세 곳에서 동시에 해도 읽기 비용이 거의 늘지 않는다). 바뀔 때만 저장소에 쓴다.
   서버가 다시 켜지면 오늘 진행 중이던 수업을 저장소에서 다시 읽어 온다.

📷 교실 보기 (2026-12-19, 원장님 요청): 관리자 화면에서 교실 모습을 본다.
   교실 화면 태블릿은 누군가 '교실 보기'를 열어 둔 동안에만 카메라 사진을 1초에 한 장쯤 올린다.
   사진은 서버 메모리에 교실마다 마지막 한 장만 두고(저장소에 쓰지 않음, 10초 지나면 버림), 소리는 보내지 않는다.
   보는 사람이 카메라 전환(앞 · 뒤)과 확대(1~4배, 볼 자리)를 고르면 서버 메모리에 두고, 교실 화면이 받아서 그대로 찍어 보낸다.
"""
import copy
import threading
import uuid
from typing import List, Optional

from fastapi import Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel

import lesson_flow as lf

SESS, MARKS, TPL, TASKS = "lesson_sessions", "lesson_marks", "lesson_templates", "student_tasks"
H: dict = {}
_lock = threading.Lock()
_live: dict = {}          # id → 진행 중인 수업(done 은 lesson_marks 를 합친 것)
_loaded = {"ok": False}
_screens: dict = {}       # 교실 → 교실 화면이 마지막으로 물은 시각(메모리에만)
_screen_cam: dict = {}    # 교실 → 교실 화면의 카메라가 켜져 있나
_cams: dict = {}          # 교실 → {"jpg": 마지막 사진, "at": 받은 시각} — 메모리에만
_watch: dict = {}         # 교실 → 누군가 '교실 보기'로 마지막으로 본 시각
CAM_MAX = 400_000         # 사진 한 장 최대 크기(바이트)
CAM_FRESH = 10            # 이보다 오래된 사진은 버린다(초)
WATCH_SEC = 8             # 이 안에 본 사람이 있으면 태블릿이 사진을 올린다
_cam_ctl: dict = {}       # 교실 → {"sw": 전환 횟수, "zoom": 배율, "x", "y": 볼 자리(0~1)} — 메모리에만
_cam_name: dict = {}      # 교실 → 지금 쓰는 카메라 이름(앞 카메라 · 뒤 카메라 …)
ZOOM_MAX = 4.0


def _db():
    return H["db"]()


def _today() -> str:
    return H["now_kst"]().date().isoformat()


def _now() -> float:
    return H.get("clock", lf.now_sec)()


def _sid(v: str) -> str:
    return H["sanitize_doc_id"](v)


def _load_live():
    """처음 한 번(또는 서버가 다시 켜진 뒤) 진행 중인 수업을 읽어 온다. 지난날 켜 둔 수업은 끝낸 것으로."""
    if _loaded["ok"]:
        return
    db, today = _db(), _today()
    for d in db.collection(SESS).where("status", "==", "running").stream():
        s = d.to_dict() or {}
        if not s.get("id"):
            continue
        if s.get("date") != today:
            lf.end(s, _now())
            db.collection(SESS).document(s["id"]).set(s)
            continue
        s["done"] = {}
        for m in db.collection(MARKS).where("sid", "==", s["id"]).stream():
            v = m.to_dict() or {}
            s["done"][v.get("name", "")] = dict(v.get("steps") or {})
        _live[s["id"]] = s
    _loaded["ok"] = True


def _save(s: dict):
    _db().collection(SESS).document(s["id"]).set({k: v for k, v in s.items() if k != "done"})


def _get(sid: str) -> dict:
    with _lock:
        _load_live()
        s = _live.get(sid)
    if s is None:
        snap = _db().collection(SESS).document(_sid(sid)).get()
        if not snap.exists:
            raise HTTPException(status_code=404, detail="없는 수업입니다.")
        s = snap.to_dict() or {}
        s["done"] = {}
        for m in _db().collection(MARKS).where("sid", "==", s["id"]).stream():
            v = m.to_dict() or {}
            s["done"][v.get("name", "")] = dict(v.get("steps") or {})
    return s


def _cam_tidy(now: float):
    for room in [r for r, c in _cams.items() if now - c["at"] > CAM_FRESH]:
        _cams.pop(room, None)


def _screen_rows(now: float) -> List[dict]:
    """지금 켜져 있는 교실 화면들(교실 보기 목록)."""
    _cam_tidy(now)
    return [{"room": r, "cam": bool(_screen_cam.get(r)), "live": r in _cams, "name": _cam_name.get(r, ""),
             "ctl": _ctl(r)}
            for r, t in sorted(_screens.items()) if now - t <= lf.SCREEN_ALIVE_SEC]


def _ctl(room: str) -> dict:
    return dict(_cam_ctl.get(room) or {"sw": 0, "zoom": 1.0, "x": 0.5, "y": 0.5})


def cam_ctl_apply(c: dict, act: str, zoom: float = 1.0, x: float = 0.5, y: float = 0.5) -> Optional[dict]:
    """카메라 전환 · 확대. switch: 다음 카메라로 / zoom: 배율과 볼 자리 / reset: 원래대로."""
    c = dict(c)
    if act == "switch":
        c["sw"] = int(c.get("sw", 0)) + 1
    elif act == "zoom":
        c["zoom"] = round(min(ZOOM_MAX, max(1.0, float(zoom))), 2)
        c["x"] = round(min(1.0, max(0.0, float(x))), 4)
        c["y"] = round(min(1.0, max(0.0, float(y))), 4)
        if c["zoom"] <= 1.0:
            c["x"] = c["y"] = 0.5
    elif act == "reset":
        c.update(zoom=1.0, x=0.5, y=0.5)
    else:
        return None
    return c


def _running() -> List[dict]:
    with _lock:
        _load_live()
        return [s for s in _live.values() if s.get("status") == "running"]


def _roster() -> List[dict]:
    info_from = H.get("targeting_info_from")
    out = []
    for d in _db().collection("students").stream():
        v = d.to_dict() or {}
        info = info_from(v) if info_from else {"all_classes": [v.get("class_name")] if v.get("class_name") else []}
        if v.get("withdrawn") or info.get("withdrawn"):
            continue
        out.append({"name": d.id, "school": v.get("school", ""), "grade": v.get("grade", ""),
                    "classes": [c for c in info.get("all_classes") or [] if c]})
    out.sort(key=lambda r: r["name"])
    return out


def _vocab_today(name: str) -> Optional[dict]:
    """스마트 어휘 오늘 몫을 했나(어휘를 시작한 학생만)."""
    try:
        snap = _db().collection("kvocab_progress").document(_sid(name)).get()
    except Exception:
        return None
    if not snap.exists:
        return None
    day = ((snap.to_dict() or {}).get("days") or {}).get(_today()) or {}
    return {"done": bool(day.get("done"))}


# ── 요청 모양 ───────────────────────────────────────────
class StepIn(BaseModel):
    kind: str = "활동"
    title: str = ""
    minutes: int = 10
    note: str = ""
    tnote: str = ""


class StartReq(BaseModel):
    title: str = ""
    room: str = ""
    students: List[str] = []
    steps: List[StepIn] = []


class ActReq(BaseModel):
    act: str
    to: int = 0
    n: int = 0
    kind: str = ""        # alert: quiet · sleep · focus · good · say · noise · drowsy
    who: str = ""         # alert: 학생 이름(비우면 모두)
    text: str = ""        # alert(say): 화면 · 목소리로 할 말


class TplReq(BaseModel):
    id: str = ""
    name: str
    steps: List[StepIn] = []


class TaskReq(BaseModel):
    students: List[str] = []
    text: str
    due: str = ""


class DoneReq(BaseModel):
    student_name: str
    id: str
    step: int
    undo: bool = False


class HereReq(BaseModel):
    student_name: str
    id: str
    n: int


class CamCtlReq(BaseModel):
    room: str
    act: str              # switch · zoom · reset
    zoom: float = 1.0
    x: float = 0.5
    y: float = 0.5


class CheckReq(BaseModel):
    student_name: str
    id: str
    done: bool = True


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]

    def who(request: Request = None, x_admin_token: Optional[str] = Header(None)) -> str:
        fn = H.get("resolve_admin_token")
        return (fn(x_admin_token) if fn and x_admin_token else "") or ""

    def _name(v) -> str:
        n = str(v or "").strip()
        if not n:
            raise HTTPException(status_code=400, detail="학생 이름이 없습니다.")
        return n

    # ── 선생님(관리자 · 조교) ─────────────────────────
    @app.get("/api/admin/lesson/roster", dependencies=[Depends(verify_admin)])
    def lesson_roster():
        rows = _roster()
        classes = sorted({c for r in rows for c in r["classes"]})
        return {"success": True, "students": rows, "classes": classes, "kinds": lf.KINDS,
                "default_steps": lf.DEFAULT_STEPS}

    @app.get("/api/admin/lesson/templates", dependencies=[Depends(verify_admin)])
    def lesson_templates():
        rows = [{"id": d.id, **(d.to_dict() or {})} for d in _db().collection(TPL).stream()]
        rows.sort(key=lambda r: r.get("name", ""))
        return {"success": True, "templates": rows}

    @app.post("/api/admin/lesson/templates", dependencies=[Depends(verify_admin)])
    def lesson_template_save(req: TplReq):
        name = req.name.strip()[:lf.TITLE_MAX]
        steps = lf.clean_steps([s.dict() for s in req.steps])
        if not name or not steps:
            raise HTTPException(status_code=400, detail="순서 이름과 단계를 하나 이상 적어 주세요.")
        tid = _sid(req.id) if req.id else uuid.uuid4().hex[:10]
        _db().collection(TPL).document(tid).set({"name": name, "steps": steps, "updated": _today()})
        return {"success": True, "id": tid}

    @app.delete("/api/admin/lesson/templates/{tid}", dependencies=[Depends(verify_admin)])
    def lesson_template_delete(tid: str):
        ref = _db().collection(TPL).document(_sid(tid))
        if hasattr(ref, "delete"):
            ref.delete()
        return {"success": True}

    @app.get("/api/admin/lesson/live", dependencies=[Depends(verify_admin)])
    def lesson_live(screen_room: str = "", cam: int = 0, camname: str = ""):
        """진행 중인 수업 전부. 교실 화면은 screen_room(자기 교실)을 붙여 묻는다 — 그 교실 수업에 '교실 화면 켜짐'을 남기고,
        수업이 끝나도 같은 교실에서 새 수업이 켜지면 저절로 따라간다. cam=1 이면 그 교실 화면의 카메라가 켜져 있다.
        watch: 누군가 이 교실을 '교실 보기'로 보고 있다 — 교실 화면은 그동안만 사진을 올린다."""
        now = _now()
        rows = sorted(_running(), key=lambda s: s.get("room", ""))
        room = lf.clean_room(screen_room) if screen_room.strip() else ""
        out = {"success": True, "lessons": [], "server_now": now}
        with _lock:
            if room:
                _screens[room] = now
                _screen_cam[room] = bool(cam)
                _cam_name[room] = camname.strip()[:20]
                if not cam:
                    _cams.pop(room, None)
                for s in rows:
                    if s.get("room") == room:
                        s["screen_at"] = now
                out["watch"] = bool(cam) and now - _watch.get(room, 0.0) <= WATCH_SEC
                out["cam_ctl"] = _ctl(room)
            out["screens"] = _screen_rows(now)
        out["lessons"] = [lf.teacher_view(s, now) for s in rows]
        return out

    @app.post("/api/admin/lesson/cam", dependencies=[Depends(verify_admin)])
    async def lesson_cam_put(request: Request, room: str):
        """교실 화면 태블릿이 카메라 사진(JPEG) 한 장을 올린다. 메모리에 마지막 한 장만 — 저장소에는 쓰지 않는다."""
        room = lf.clean_room(room)
        body = await request.body()
        if not body.startswith(b"\xff\xd8") or len(body) > CAM_MAX:
            raise HTTPException(status_code=400, detail="카메라 사진이 아닙니다.")
        now = _now()
        with _lock:
            watched = now - _watch.get(room, 0.0) <= WATCH_SEC
            if watched:                       # 보는 사람이 없으면 받지 않는다
                _cams[room] = {"jpg": body, "at": now}
                _screen_cam[room] = True
            else:
                _cams.pop(room, None)
            ctl = _ctl(room)
        return {"success": True, "watch": watched, "cam_ctl": ctl}

    @app.post("/api/admin/lesson/cam/ctl", dependencies=[Depends(verify_admin)])
    def lesson_cam_ctl(req: CamCtlReq):
        """'교실 보기'에서 카메라 전환 · 확대. 교실 화면이 다음에 물을 때(1~2초 안) 따른다."""
        room = lf.clean_room(req.room)
        with _lock:
            c = cam_ctl_apply(_ctl(room), req.act, req.zoom, req.x, req.y)
            if c is None:
                raise HTTPException(status_code=400, detail="알 수 없는 동작입니다.")
            _cam_ctl[room] = c
        return {"success": True, "cam_ctl": c}

    @app.get("/api/admin/lesson/cam", dependencies=[Depends(verify_admin)])
    def lesson_cam_get(room: str):
        """'교실 보기' — 그 교실의 마지막 사진. 묻는 동안 교실 화면이 사진을 올린다."""
        room = lf.clean_room(room)
        now = _now()
        with _lock:
            _watch[room] = now
            _cam_tidy(now)
            c = _cams.get(room)
        if not c:
            raise HTTPException(status_code=404, detail="아직 카메라 화면이 없어요.")
        return Response(content=c["jpg"], media_type="image/jpeg",
                        headers={"Cache-Control": "no-store", "X-Cam-Age": f"{now - c['at']:.1f}"})

    @app.post("/api/admin/lesson/start", dependencies=[Depends(verify_admin)])
    def lesson_start(req: StartReq, teacher: str = Depends(who)):
        students = lf.clean_students(req.students)
        steps = lf.clean_steps([s.dict() for s in req.steps])
        if not students:
            raise HTTPException(status_code=400, detail="수업할 학생을 골라 주세요.")
        if not steps:
            raise HTTPException(status_code=400, detail="수업 순서를 하나 이상 적어 주세요.")
        room = lf.clean_room(req.room)
        with _lock:
            _load_live()
            busy = lf.room_busy(list(_live.values()), room)
            if busy:
                raise HTTPException(status_code=409, detail=f"{room}에서 이미 수업 중입니다({', '.join(busy['students'])}). 먼저 끝내 주세요.")
            today = _today()
            s = lf.new_session(f"{today}-{uuid.uuid4().hex[:6]}", req.title, room, students, steps, teacher,
                               _now(), today)
            s["screen_at"] = _screens.get(room, 0.0)     # 교실 화면이 미리 켜져 있으면 처음부터 '켜짐'
            _live[s["id"]] = s
            _save(s)
        return {"success": True, "lesson": lf.teacher_view(s, _now())}

    @app.get("/api/admin/lesson/s/{sid}", dependencies=[Depends(verify_admin)])
    def lesson_get(sid: str, screen: int = 0):
        s = _get(sid)
        if screen and s.get("status") == "running":
            with _lock:
                s["screen_at"] = _now()     # 교실 화면이 켜져 있다 — 메모리에만(저장하지 않음)
        return {"success": True, "lesson": lf.teacher_view(s, _now())}

    @app.post("/api/admin/lesson/s/{sid}/act", dependencies=[Depends(verify_admin)])
    def lesson_act(sid: str, req: ActReq, teacher: str = Depends(who)):
        with _lock:
            _load_live()
            s = _live.get(sid)
            if s is None:
                raise HTTPException(status_code=404, detail="진행 중인 수업이 아닙니다.")
            now = _now()
            a = req.act
            if a == "next":
                lf.go(s, s["cur"] + 1, now)
            elif a == "prev":
                lf.go(s, s["cur"] - 1, now)
            elif a == "go":
                lf.go(s, req.to, now)
            elif a == "pause":
                lf.pause(s, now)
            elif a == "resume":
                lf.resume(s, now)
            elif a == "add":
                lf.add_minutes(s, req.n)
            elif a == "alert":
                if lf.alert(s, req.kind, req.who, req.text, now, by=teacher) is None:
                    raise HTTPException(status_code=400, detail="경고 종류나 할 말을 확인해 주세요.")
            elif a == "check":
                lf.start_check(s, now)
            elif a == "end":
                lf.end(s, now)
                _live.pop(sid, None)
            else:
                raise HTTPException(status_code=400, detail="알 수 없는 동작입니다.")
            _save(s)
        return {"success": True, "lesson": lf.teacher_view(s, now)}

    @app.get("/api/admin/lesson/tasks", dependencies=[Depends(verify_admin)])
    def lesson_tasks(student: str = ""):
        q = _db().collection(TASKS)
        if student:
            q = q.where("student_name", "==", student.strip())
        rows = [{"id": d.id, **(d.to_dict() or {})} for d in q.stream()]
        rows = lf.visible_tasks(rows, _today())
        return {"success": True, "tasks": rows[:200]}

    @app.post("/api/admin/lesson/tasks", dependencies=[Depends(verify_admin)])
    def lesson_task_add(req: TaskReq, teacher: str = Depends(who)):
        text, students = lf.clean_task(req.text), lf.clean_students(req.students)
        if not text or not students:
            raise HTTPException(status_code=400, detail="학생과 할 일을 적어 주세요.")
        due = req.due.strip()[:10]
        created = H["now_kst"]().isoformat(timespec="seconds")
        ids = []
        for n in students:
            tid = uuid.uuid4().hex[:12]
            _db().collection(TASKS).document(tid).set({"student_name": n, "text": text, "due": due,
                                                        "created": created, "by": teacher, "done_at": ""})
            ids.append(tid)
        return {"success": True, "ids": ids}

    @app.delete("/api/admin/lesson/tasks/{tid}", dependencies=[Depends(verify_admin)])
    def lesson_task_delete(tid: str):
        ref = _db().collection(TASKS).document(_sid(tid))
        if hasattr(ref, "delete"):
            ref.delete()
        return {"success": True}

    # ── 학생(태블릿 · 휴대폰) ─────────────────────────
    @app.get("/api/student/lesson")
    def student_lesson(student_name: str = ""):
        name = _name(student_name)
        s = lf.pick_for_student(_running(), name)
        return {"success": True, "lesson": lf.student_view(s, name, _now()) if s else None}

    @app.post("/api/student/lesson/done")
    def student_lesson_done(req: DoneReq):
        name = _name(req.student_name)
        with _lock:
            _load_live()
            s = _live.get(req.id)
            if s is None:
                raise HTTPException(status_code=404, detail="진행 중인 수업이 아닙니다.")
            sec = lf.mark_done(s, name, req.step, _now(), undo=req.undo)
            if sec is None:
                raise HTTPException(status_code=409, detail="선생님이 다음 단계로 넘어갔어요. 화면을 다시 볼게요.")
            mine = copy.deepcopy(s["done"].get(name, {}))
        _db().collection(MARKS).document(_sid(f"{req.id}__{name}")).set({"sid": req.id, "name": name, "steps": mine})
        return {"success": True, "sec": sec, "lesson": lf.student_view(s, name, _now())}

    @app.post("/api/student/lesson/here")
    def student_lesson_here(req: HereReq):
        """집중 체크에 '여기 있어요'. 메모리에만 둔다(몇 초 뒤면 쓸모없는 값이라)."""
        name = _name(req.student_name)
        with _lock:
            _load_live()
            s = _live.get(req.id)
            if s is None:
                raise HTTPException(status_code=404, detail="진행 중인 수업이 아닙니다.")
            sec = lf.answer_check(s, name, req.n, _now())
        if sec is None:
            raise HTTPException(status_code=409, detail="집중 체크 시간이 지났어요.")
        return {"success": True, "sec": sec}

    @app.get("/api/student/today_tasks")
    def student_today_tasks(student_name: str = ""):
        name = _name(student_name)
        rows = [{"id": d.id, **(d.to_dict() or {})}
                for d in _db().collection(TASKS).where("student_name", "==", name).stream()]
        tasks = [{k: r.get(k, "") for k in ("id", "text", "due", "done_at")} for r in lf.visible_tasks(rows, _today())]
        s = lf.pick_for_student(_running(), name)
        live = None
        if s:
            v = lf.student_view(s, name, _now())
            live = {"id": v["id"], "room": v["room"], "title": v["title"], "cur": v["cur"],
                    "steps": len(v["steps"]), "step": v["steps"][v["cur"]]["title"]}
        return {"success": True, "tasks": tasks, "lesson": live, "vocab": _vocab_today(name)}

    @app.post("/api/student/task/check")
    def student_task_check(req: CheckReq):
        name = _name(req.student_name)
        ref = _db().collection(TASKS).document(_sid(req.id))
        snap = ref.get()
        if not snap.exists or (snap.to_dict() or {}).get("student_name") != name:
            raise HTTPException(status_code=404, detail="없는 할 일입니다.")
        done_at = H["now_kst"]().isoformat(timespec="seconds") if req.done else ""
        if not H.get("is_preview", lambda n: False)(name):
            ref.set({"done_at": done_at}, merge=True)
        return {"success": True, "done_at": done_at}
