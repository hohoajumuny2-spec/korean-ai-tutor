"""단계 클리닉 (step_clinic.py)

2026-12-29 원장님: (국최의 국어 클리닉 1회 — 1단계 단서 찾기 … 6단계 정답 증명하기, 문제편 · 정답과 해설 PDF)
  "이것을 바탕으로 클리닉을 단계별로 진행했으면 해. 학생이 1단계부터 시작해서 마지막 단계까지 나가는 것을
   목표로 할 수 있도록." · "학생 한 명 한 명이 자신의 단계를 밟아나갈 수 있도록."

  · 클리닉 하나에 단계가 여러 개. 단계마다 문제편 PDF · 정답과 해설 PDF · 정답.
    PDF는 쪽마다 그림으로 바꿔 둔다(그림뿐인 PDF라 글자를 꺼낼 수 없다). 표지 다음 쪽부터 한 쪽이 한 문항.
  · 학생은 자기 단계만 연다. 앞 단계를 통과해야 다음 단계가 열린다.
  · 답을 내면 서버가 채점한다. 틀린 번호만 알려 주고 정답은 알려 주지 않는다.
    통과 점수를 넘으면 그 단계의 해설이 열리고 다음 단계가 열린다.
  · 정해진 횟수 안에 통과하지 못하면 '선생님 확인'에서 멈춘다. 선생님이 다시 풀게 하거나 통과시킨다.

저장: step_clinics/{id} = {title, target_classes, pass_score, max_tries, hidden, created_at,
                          stages: {"1": {name, answers, q_pages, a_pages}, …}}
      step_clinic_runs/{id}__{학생} = {clinic, student, stages: {"1": {tries: [{answers, score, wrong, at}],
                                                                   passed, passed_at, by_teacher}}, updated_at}
그림은 다른 올린 파일과 같은 곳(/uploads/step_clinic/…)에 둔다. 로그에는 학생 이름 · 파일 이름을 남기지 않는다.

2026-12-29 원장님: "클리닉 프로그램에서 쌍둥이 문제들의 짝을 … 만들어줘."
  · 문항마다 쌍둥이 문제(같은 유형의 다른 문제) 하나. 원장님이 쌍둥이 파일(JSON)을 한 번 올리면 단계별로 나눠 둔다.
    문제 글은 저장소에 두지 않는다(교재 문제라서) — step_clinic_twins/{id}__{단계} = {clinic, stage, items: {"3": {…}}}
    클리닉 문서에는 어느 번호에 쌍둥이가 있는지만 적는다: twins = {"1": [1, 2, …]}
  · 학생은 그 단계에서 한 번이라도 틀린 번호의 쌍둥이만 받는다. 한 문제에 한 번 답하고, 답하면 정답 · 해설이 열린다.
    쌍둥이를 풀지 않아도 다시 풀기는 막지 않는다(선생님 화면에 푼 개수 · 맞힌 개수가 보인다).
    기록: step_clinic_runs 의 stages.{단계}.twins = {"3": {pick, ok, at}}
"""
import io
import json
import re
from typing import Optional

from fastapi import Body, Depends, File, Form, HTTPException, UploadFile

H: dict = {}
COL, RUNS, FOLDER = "step_clinics", "step_clinic_runs", "step_clinic"
TWINS = "step_clinic_twins"
TWIN_DOC_BYTES = 900_000       # Firestore 문서 한 개(1MB) 안에 들도록 — 한 단계가 문서 하나
TITLE_MAX, NAME_MAX, STAGE_MAX, Q_MAX, PAGE_MAX = 80, 40, 12, 60, 80
PASS_DEFAULT_PCT, TRIES_DEFAULT, TRIES_MAX = 80, 3, 9
PAGE_WIDTH = 1240          # 화면용 그림 너비(A4 150dpi)


def _text(v, n: int) -> str:
    return re.sub(r"[ \t]+", " ", str(v or "")).strip()[:n]


def _int(v, default=0, lo=None, hi=None) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        n = default
    if lo is not None:
        n = max(lo, n)
    if hi is not None:
        n = min(hi, n)
    return n


def parse_answers(raw) -> list:
    """'2 5 2 3 5 / 3 2 4 4 3' · '25235,32443' · [2,5,…] → [2,5,2,…]. 1~5만."""
    if isinstance(raw, (list, tuple)):
        vals = [_int(v) for v in raw]
        return vals if all(1 <= v <= 5 for v in vals) else []
    s = str(raw or "")
    for a, b in zip("①②③④⑤", "12345"):
        s = s.replace(a, b)
    return [int(ch) for ch in re.findall(r"[1-5]", s)][:Q_MAX]


def clean_pages(raw) -> list:
    out = []
    for u in (raw if isinstance(raw, list) else []):
        u = str(u or "")
        if re.match(r"^/uploads/step_clinic/(?!\.)[^/?#]+$", u):      # 여기서 올린 그림만
            out.append(u)
    return out[:PAGE_MAX]


def stage_keys(row: dict) -> list:
    """단계 번호를 작은 것부터. 문항이 준비된(정답 · 문제 그림이 있는) 단계만 학생에게 보인다."""
    st = row.get("stages") if isinstance(row.get("stages"), dict) else {}
    return sorted((k for k in st if str(k).isdigit() and isinstance(st[k], dict)), key=int)


def stage_ready(s: dict) -> bool:
    return bool(parse_answers(s.get("answers"))) and bool(clean_pages(s.get("q_pages")))


def pass_need(row: dict, n: int) -> int:
    """통과하려면 맞혀야 하는 개수. 적어 둔 값이 없으면 80%(올림)."""
    p = _int(row.get("pass_score"), 0)
    if p <= 0:
        p = -(-n * PASS_DEFAULT_PCT // 100)
    return max(1, min(n, p))


def max_tries(row: dict) -> int:
    return _int(row.get("max_tries"), TRIES_DEFAULT, 1, TRIES_MAX) if row.get("max_tries") else TRIES_DEFAULT


def _lines(v, n: int, each: int) -> list:
    """글 줄 목록. 시의 행 · 표처럼 맞춘 선지가 있어 앞 공백은 그대로 둔다."""
    return [str(x if x is not None else "").replace("\r", "").rstrip()[:each] for x in (v if isinstance(v, list) else [])[:n]]


def clean_twin(raw) -> Optional[dict]:
    """쌍둥이 문제 하나. 발문 · 선지 5개 · 정답 1~5가 갖춰지지 않으면 None."""
    if not isinstance(raw, dict):
        return None
    stem = str(raw.get("stem") or "").strip()[:600]
    choices = _lines(raw.get("choices"), 5, 600)
    answer = _int(raw.get("answer"), 0)
    if not stem or len(choices) != 5 or not all(c.strip() for c in choices) or not 1 <= answer <= 5:
        return None
    return {"kind": _text(raw.get("kind"), 10), "lead": _text(raw.get("lead"), 120),
            "passage": _lines(raw.get("passage"), 150, 3000), "notes": _lines(raw.get("notes"), 10, 300),
            "stem": stem, "box": _lines(raw.get("box"), 60, 2000), "choices": choices, "answer": answer,
            "explain": _lines(raw.get("explain"), 40, 2500), "src": _text(raw.get("src"), 160)}


def clean_twin_file(raw) -> dict:
    """올린 쌍둥이 파일 → {"1": {"3": 문제, …}, …}. 못 쓰는 파일이면 ValueError(원장님께 보일 말)."""
    stages = raw.get("stages") if isinstance(raw, dict) else None
    if not isinstance(stages, dict) or not stages:
        raise ValueError("쌍둥이 파일이 아닙니다. 받은 파일(…쌍둥이.json)을 그대로 골라 주세요.")
    out = {}
    for k, items in stages.items():
        n = _int(k, 0)
        if not 1 <= n <= STAGE_MAX or not isinstance(items, dict):
            continue
        good = {}
        for no, item in items.items():
            q = _int(no, 0)
            t = clean_twin(item)
            if 1 <= q <= Q_MAX and t:
                good[str(q)] = t
        if good:
            if len(json.dumps(good, ensure_ascii=False).encode("utf-8")) > TWIN_DOC_BYTES:
                raise ValueError(f"{n}단계 쌍둥이 문제가 너무 큽니다. 지문을 줄여 주세요.")
            out[str(n)] = good
    if not out:
        raise ValueError("쓸 수 있는 쌍둥이 문제가 없습니다(문제마다 발문 · 선지 5개 · 정답이 있어야 합니다).")
    return out


def twin_index(row: dict) -> dict:
    """{"1": {1, 2, …}} — 단계마다 쌍둥이가 있는 번호."""
    t = row.get("twins") if isinstance(row.get("twins"), dict) else {}
    return {str(k): {_int(n) for n in v if _int(n) >= 1} for k, v in t.items() if isinstance(v, list)}


def twin_public(no: int, item: dict, rec: Optional[dict]) -> dict:
    """학생에게 주는 쌍둥이 문제. 답하기 전에는 정답 · 해설을 주지 않는다. 출처는 주지 않는다."""
    out = {"no": no, **{k: item.get(k) for k in ("kind", "lead", "passage", "notes", "stem", "box", "choices")}, "done": bool(rec)}
    if rec:
        out.update({"pick": _int(rec.get("pick")), "ok": bool(rec.get("ok")), "answer": item.get("answer"), "explain": item.get("explain") or []})
    return out


def grade(answers: list, mine: list) -> tuple:
    mine = (list(mine) + [0] * len(answers))[:len(answers)]
    wrong = [i + 1 for i, a in enumerate(answers) if _int(mine[i]) != a]
    return len(answers) - len(wrong), wrong


def run_id(clinic_id: str, name: str) -> str:
    return f"{clinic_id}__{H['sanitize_doc_id'](name)}"


def stage_state(row: dict, run: dict, key: str, open_now: bool) -> dict:
    """한 단계의 지금 모습. state: done(통과) · open(풀 차례) · stuck(선생님 확인) · locked(앞 단계 먼저)."""
    s = row["stages"][key]
    answers = parse_answers(s.get("answers"))
    r = ((run.get("stages") or {}).get(key) or {}) if isinstance(run.get("stages"), dict) else {}
    tries = [t for t in (r.get("tries") or []) if isinstance(t, dict)]
    limit = max_tries(row)
    passed = bool(r.get("passed"))
    if passed:
        state = "done"
    elif not open_now:
        state = "locked"
    elif len(tries) >= limit:
        state = "stuck"
    else:
        state = "open"
    last = tries[-1] if tries else {}
    ever = {n for t in tries for n in (t.get("wrong") or []) if isinstance(n, int)}        # 한 번이라도 틀린 번호
    done = r.get("twins") if isinstance(r.get("twins"), dict) else {}
    twin_nos = sorted(ever & twin_index(row).get(key, set())) if state != "locked" else []
    return {"no": int(key), "twin_nos": twin_nos,
            "twin_done": {str(n): bool(done[str(n)].get("ok")) for n in twin_nos if isinstance(done.get(str(n)), dict)}, "name": str(s.get("name") or f"{key}단계"), "count": len(answers),
            "need": pass_need(row, len(answers)), "state": state, "tries": len(tries), "tries_left": max(0, limit - len(tries)),
            "score": _int(last.get("score"), 0) if tries else None,
            "best": max((_int(t.get("score")) for t in tries), default=None),
            "first": _int(tries[0].get("score")) if tries else None,
            "by_teacher": bool(r.get("by_teacher")),
            "wrong": [n for n in (last.get("wrong") or []) if isinstance(n, int)] if not passed else [],
            "mine": [_int(v) for v in (last.get("answers") or [])]}


def progress(row: dict, run: dict) -> list:
    """단계 목록 — 앞 단계가 통과여야 다음이 열린다."""
    out, open_now = [], True
    for k in stage_keys(row):
        if not stage_ready(row["stages"][k]):
            continue
        st = stage_state(row, run, k, open_now)
        out.append(st)
        open_now = open_now and st["state"] == "done"
    return out


def for_student(cid: str, row: dict, run: dict) -> dict:
    """학생에게 주는 모습. 정답은 주지 않는다. 문제 그림은 열린 단계 · 끝낸 단계만, 해설 그림은 통과한 단계만."""
    stages = progress(row, run)
    for st in stages:
        s = row["stages"][str(st["no"])]
        st["q_pages"] = clean_pages(s.get("q_pages")) if st["state"] != "locked" else []
        st["a_pages"] = clean_pages(s.get("a_pages")) if st["state"] == "done" else []
    done = sum(1 for st in stages if st["state"] == "done")
    return {"id": cid, "title": str(row.get("title") or ""), "stages": stages, "done": done, "total": len(stages),
            "finished": bool(stages) and done == len(stages)}


def pdf_to_pages(data: bytes) -> list:
    """PDF 한 쪽 = 그림 한 장(webp, 안 되면 jpg). [(바이트, 확장자), …]"""
    import fitz
    from PIL import Image
    out = []
    with fitz.open(stream=data, filetype="pdf") as doc:
        if doc.page_count > PAGE_MAX:
            raise ValueError(f"PDF는 {PAGE_MAX}쪽까지 올릴 수 있어요.")
        for page in doc:
            zoom = PAGE_WIDTH / max(1.0, page.rect.width)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            buf = io.BytesIO()
            try:
                im.save(buf, "WEBP", quality=72, method=4)
                ext = ".webp"
            except Exception:
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=78, optimize=True)
                ext = ".jpg"
            out.append((buf.getvalue(), ext))
    return out


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]

    def _now() -> str:
        return H["now_kst"]().strftime("%Y-%m-%d %H:%M:%S")

    def _clinic(db, cid: str):
        cid = str(cid or "").strip()
        if not cid or "/" in cid:
            return None, {}
        snap = db.collection(COL).document(cid).get()
        return (cid, snap.to_dict() or {}) if snap.exists else (None, {})

    def _run(db, cid: str, name: str) -> dict:
        snap = db.collection(RUNS).document(run_id(cid, name)).get()
        return (snap.to_dict() or {}) if snap.exists else {}

    def _can_see(row: dict, name: str) -> bool:
        if row.get("hidden"):
            return H["is_preview"](name)
        if H["is_preview"](name):                       # 원장님 체험 신분은 점검하려고 전부 본다
            return True
        info = H["student_targeting_info"](name)
        if info is None or info.get("withdrawn"):       # 명단에 없는 이름 · 퇴원한 학생
            return False
        return H["task_visible_to_student"]("", H["task_target_classes"](row), name, info)

    # ───────── 학생 ─────────
    @app.get("/api/step_clinic")
    def my_step_clinics(student_name: str = ""):
        db = H["db"]()
        name = str(student_name or "").strip()
        if db is None:
            return {"success": False, "clinics": []}
        if not name:
            return {"success": True, "clinics": []}
        rows = sorted(((d.id, d.to_dict() or {}) for d in db.collection(COL).stream()),
                      key=lambda x: str(x[1].get("created_at") or ""))
        out = []
        for cid, row in rows:
            if not _can_see(row, name):
                continue
            c = for_student(cid, row, _run(db, cid, name))
            if c["stages"]:
                out.append(c)
        return {"success": True, "clinics": out}

    @app.post("/api/step_clinic/submit")
    def submit_stage(body: dict = Body(...)):
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        name = str(body.get("student_name") or "").strip()
        cid, row = _clinic(db, body.get("clinic_id"))
        if not name or not cid or not _can_see(row, name):
            return {"success": False, "detail": "이 클리닉을 찾지 못했어요. 화면을 새로 고쳐 주세요."}
        key = str(_int(body.get("stage"), 0))
        run = _run(db, cid, name)
        st = next((s for s in progress(row, run) if str(s["no"]) == key), None)
        if st is None:
            return {"success": False, "detail": "이 단계를 찾지 못했어요."}
        if st["state"] == "done":
            return {"success": False, "detail": "이미 통과한 단계예요."}
        if st["state"] == "locked":
            return {"success": False, "detail": "앞 단계를 먼저 통과해야 열려요."}
        if st["state"] == "stuck":
            return {"success": False, "detail": "풀 수 있는 횟수를 다 썼어요. 선생님께 확인받아 주세요."}
        answers = parse_answers(row["stages"][key].get("answers"))
        mine = [_int(v, 0, 0, 5) for v in (body.get("answers") if isinstance(body.get("answers"), list) else [])]
        mine = (mine + [0] * len(answers))[:len(answers)]
        if 0 in mine:
            return {"success": False, "detail": f"아직 답을 고르지 않은 문제가 {mine.count(0)}개 있어요."}
        score, wrong = grade(answers, mine)
        passed = score >= st["need"]
        stages = dict(run.get("stages") or {})
        mine_run = dict(stages.get(key) or {})
        tries = [t for t in (mine_run.get("tries") or []) if isinstance(t, dict)]
        tries.append({"answers": mine, "score": score, "wrong": wrong, "at": _now()})
        mine_run["tries"] = tries
        if passed:
            mine_run.update({"passed": True, "passed_at": _now()})
        stages[key] = mine_run
        run.update({"clinic": cid, "student": name, "stages": stages, "updated_at": _now()})
        db.collection(RUNS).document(run_id(cid, name)).set(run)
        c = for_student(cid, row, run)
        return {"success": True, "score": score, "total": len(answers), "need": st["need"], "passed": passed,
                "wrong": [] if passed else wrong, "tries_left": max(0, max_tries(row) - len(tries)),
                "finished": c["finished"], "clinic": c}

    def _twin_items(db, cid: str, key: str) -> dict:
        snap = db.collection(TWINS).document(f"{cid}__{key}").get()
        items = ((snap.to_dict() or {}).get("items") if snap.exists else None) or {}
        return items if isinstance(items, dict) else {}

    def _twin_stage(db, body_or_q: dict):
        """(이름, cid, row, run, 단계 열쇠, 단계 모습) — 볼 수 없는 클리닉 · 잠긴 단계면 None."""
        name = str(body_or_q.get("student_name") or "").strip()
        cid, row = _clinic(db, body_or_q.get("clinic_id"))
        if not name or not cid or not _can_see(row, name):
            return None
        key = str(_int(body_or_q.get("stage"), 0))
        run = _run(db, cid, name)
        st = next((s for s in progress(row, run) if str(s["no"]) == key), None)
        if st is None or st["state"] == "locked":
            return None
        return name, cid, row, run, key, st

    @app.get("/api/step_clinic/twins")
    def my_twins(student_name: str = "", clinic_id: str = "", stage: int = 0):
        """이 단계에서 틀린 번호의 쌍둥이 문제들. 아직 답하지 않은 문제는 정답 · 해설 없이."""
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류", "items": []}
        got = _twin_stage(db, {"student_name": student_name, "clinic_id": clinic_id, "stage": stage})
        if not got:
            return {"success": False, "detail": "이 단계를 찾지 못했어요. 화면을 새로 고쳐 주세요.", "items": []}
        name, cid, row, run, key, st = got
        items = _twin_items(db, cid, key)
        done = ((run.get("stages") or {}).get(key) or {}).get("twins") or {}
        out = [twin_public(n, items[str(n)], done.get(str(n)) if isinstance(done.get(str(n)), dict) else None)
               for n in st["twin_nos"] if isinstance(items.get(str(n)), dict)]
        return {"success": True, "items": out}

    @app.post("/api/step_clinic/twin")
    def answer_twin(body: dict = Body(...)):
        """쌍둥이 한 문제에 답한다(한 번만). 맞았는지 · 정답 · 해설을 돌려준다."""
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        got = _twin_stage(db, body)
        if not got:
            return {"success": False, "detail": "이 단계를 찾지 못했어요. 화면을 새로 고쳐 주세요."}
        name, cid, row, run, key, st = got
        no = _int(body.get("no"), 0)
        item = _twin_items(db, cid, key).get(str(no)) if no in st["twin_nos"] else None
        if not isinstance(item, dict):
            return {"success": False, "detail": "이 번호의 쌍둥이 문제가 없어요."}
        stages = dict(run.get("stages") or {})
        mine_run = dict(stages.get(key) or {})
        done = dict(mine_run.get("twins") or {})
        rec = done.get(str(no)) if isinstance(done.get(str(no)), dict) else None
        if rec is None:
            pick = _int(body.get("pick"), 0)
            if not 1 <= pick <= 5:
                return {"success": False, "detail": "답을 골라 주세요."}
            rec = {"pick": pick, "ok": pick == _int(item.get("answer")), "at": _now()}
            done[str(no)] = rec
            mine_run["twins"] = done
            stages[key] = mine_run
            run.update({"clinic": cid, "student": name, "stages": stages, "updated_at": _now()})
            db.collection(RUNS).document(run_id(cid, name)).set(run)
        return {"success": True, "item": twin_public(no, item, rec),
                "done": sum(1 for n in st["twin_nos"] if str(n) in done), "total": len(st["twin_nos"])}

    # ───────── 선생님 ─────────
    def _admin_view(db, cid: str, row: dict) -> dict:
        stages = []
        for k in stage_keys(row):
            s = row["stages"][k]
            ans = parse_answers(s.get("answers"))
            stages.append({"no": int(k), "name": str(s.get("name") or f"{k}단계"), "answers": ans, "count": len(ans),
                           "q_pages": len(clean_pages(s.get("q_pages"))), "a_pages": len(clean_pages(s.get("a_pages"))),
                           "ready": stage_ready(s), "need": pass_need(row, len(ans)) if ans else 0,
                           "twins": len(twin_index(row).get(k, ()))})
        return {"id": cid, "title": str(row.get("title") or ""), "target_classes": H["task_target_classes"](row),
                "pass_score": _int(row.get("pass_score"), 0), "max_tries": max_tries(row), "hidden": bool(row.get("hidden")),
                "created_at": str(row.get("created_at") or ""), "stages": stages}

    @app.get("/api/admin/step_clinics", dependencies=[Depends(verify_admin)])
    def admin_step_clinics():
        db = H["db"]()
        if db is None:
            return {"success": False, "clinics": []}
        rows = {d.id: d.to_dict() or {} for d in db.collection(COL).stream()}
        runs = {}
        for d in db.collection(RUNS).stream():
            r = d.to_dict() or {}
            if r.get("clinic") in rows and r.get("student"):
                runs.setdefault(r["clinic"], []).append(r)
        out = []
        for cid, row in sorted(rows.items(), key=lambda x: str(x[1].get("created_at") or ""), reverse=True):
            c = _admin_view(db, cid, row)
            c["students"] = sorted(
                ({"name": r["student"], "updated_at": str(r.get("updated_at") or ""),
                  "stages": [{k: st[k] for k in ("no", "state", "tries", "score", "best", "first", "by_teacher", "wrong", "count", "need", "twin_nos", "twin_done")}
                             for st in progress(row, r)]} for r in runs.get(cid, [])),
                key=lambda s: s["name"])
            out.append(c)
        return {"success": True, "clinics": out}

    @app.post("/api/admin/step_clinic", dependencies=[Depends(verify_admin)])
    def save_step_clinic(body: dict = Body(...)):
        """클리닉 만들기 · 고치기(제목, 받는 반, 통과 개수, 풀 수 있는 횟수, 숨김)."""
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        title = _text(body.get("title"), TITLE_MAX)
        if not title:
            return {"success": False, "detail": "클리닉 이름을 적어 주세요."}
        row = {"title": title, "target_classes": H["normalize_target_classes"](body.get("target_classes") or ""),
               "pass_score": _int(body.get("pass_score"), 0, 0, Q_MAX),
               "max_tries": _int(body.get("max_tries"), TRIES_DEFAULT, 1, TRIES_MAX), "hidden": bool(body.get("hidden"))}
        cid = str(body.get("id") or "").strip()
        if cid:
            found, _ = _clinic(db, cid)
            if not found:
                return {"success": False, "detail": "그 클리닉을 찾지 못했습니다(이미 지웠을 수 있습니다)."}
            db.collection(COL).document(cid).set(row, merge=True)
            return {"success": True, "id": cid}
        cid = "sc" + H["now_kst"]().strftime("%Y%m%d%H%M%S")
        while db.collection(COL).document(cid).get().exists:
            cid += "x"
        db.collection(COL).document(cid).set({**row, "stages": {}, "created_at": _now()})
        return {"success": True, "id": cid}

    @app.post("/api/admin/step_clinic/stage", dependencies=[Depends(verify_admin)])
    async def save_stage(
        id: str = Form(""), no: str = Form(""), name: str = Form(""), answers: str = Form(""),
        q_pdf: Optional[UploadFile] = File(None), a_pdf: Optional[UploadFile] = File(None),
    ):
        """한 단계 넣기 · 고치기. 보낸 것만 바뀐다(이름 · 정답 · 문제편 PDF · 정답과 해설 PDF)."""
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        cid, row = _clinic(db, id)
        if not cid:
            return {"success": False, "detail": "그 클리닉을 찾지 못했습니다."}
        n = _int(no, 0)
        if not 1 <= n <= STAGE_MAX:
            return {"success": False, "detail": f"단계 번호는 1~{STAGE_MAX}로 적어 주세요."}
        key = str(n)
        stages = dict(row.get("stages") or {})
        s = dict(stages.get(key) or {})
        if _text(name, NAME_MAX):
            s["name"] = _text(name, NAME_MAX)
        if str(answers or "").strip():
            ans = parse_answers(answers)
            if not ans:
                return {"success": False, "detail": "정답은 1~5 숫자로 적어 주세요. 예: 2 5 2 3 5 / 3 2 4 4 3"}
            s["answers"] = ans
        added, old = [], []
        for field, up in (("q_pages", q_pdf), ("a_pages", a_pdf)):
            if up is None or not getattr(up, "filename", ""):
                continue
            data = await up.read()
            try:
                pages = pdf_to_pages(data)
            except ValueError as e:
                return {"success": False, "detail": str(e)}
            except Exception:
                return {"success": False, "detail": "PDF를 읽지 못했습니다. 파일을 다시 확인해 주세요."}
            if not pages:
                return {"success": False, "detail": "쪽이 없는 PDF입니다."}
            urls = []
            try:
                for i, (b, ext) in enumerate(pages):
                    urls.append(H["save_bytes"](b, f"s{n}{field[0]}{i:02d}{ext}", FOLDER, ""))
            except HTTPException as e:
                for u in urls + added:
                    H["delete_upload"](u)
                return {"success": False, "detail": str(e.detail)}
            added += urls
            old += clean_pages(s.get(field))
            s[field] = urls
        stages[key] = s
        db.collection(COL).document(cid).set({"stages": stages}, merge=True)
        for u in old:                                    # 새 그림으로 바꿨으면 옛 그림은 지운다
            H["delete_upload"](u)
        ans = parse_answers(s.get("answers"))
        q = len(clean_pages(s.get("q_pages")))
        note = ""
        if ans and q and q not in (len(ans), len(ans) + 1):
            note = f"문제편이 {q}쪽인데 정답은 {len(ans)}개입니다. 한 쪽에 한 문항(표지 1쪽)인지 확인해 주세요."
        return {"success": True, "no": n, "count": len(ans), "q_pages": q, "a_pages": len(clean_pages(s.get("a_pages"))),
                "ready": stage_ready(s), "note": note}

    @app.post("/api/admin/step_clinic/twins", dependencies=[Depends(verify_admin)])
    def save_twins(body: dict = Body(...)):
        """쌍둥이 파일 넣기. 파일에 든 단계만 바뀐다. clear=True면 이 클리닉의 쌍둥이를 모두 지운다."""
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        cid, row = _clinic(db, body.get("id"))
        if not cid:
            return {"success": False, "detail": "그 클리닉을 찾지 못했습니다."}
        index = {k: sorted(v) for k, v in twin_index(row).items()}
        if body.get("clear"):
            for k in index:
                db.collection(TWINS).document(f"{cid}__{k}").delete()
            db.collection(COL).document(cid).set({**row, "twins": {}})
            return {"success": True, "stages": {}}
        try:
            stages = clean_twin_file(body.get("file"))
        except ValueError as e:
            return {"success": False, "detail": str(e)}
        notes = []
        for k, items in stages.items():
            ans = parse_answers(((row.get("stages") or {}).get(k) or {}).get("answers"))
            if not ans:
                notes.append(f"{k}단계는 아직 정답이 없는 단계입니다(쌍둥이는 넣어 두었습니다).")
            elif any(_int(no) > len(ans) for no in items):
                notes.append(f"{k}단계 쌍둥이에 문항 수({len(ans)})보다 큰 번호가 있습니다.")
            db.collection(TWINS).document(f"{cid}__{k}").set({"clinic": cid, "stage": k, "items": items, "updated_at": _now()})
            index[k] = sorted(_int(no) for no in items)
        db.collection(COL).document(cid).set({**row, "twins": index})       # 통째로 바꿔 쓴다(merge는 지운 단계가 남는다)
        return {"success": True, "stages": {k: len(v) for k, v in index.items()}, "added": {k: len(v) for k, v in stages.items()},
                "note": " ".join(notes)}

    @app.get("/api/admin/step_clinic/twins", dependencies=[Depends(verify_admin)])
    def see_twins(id: str = "", stage: int = 0):
        """넣어 둔 쌍둥이 문제 보기(정답 · 해설 · 출처까지)."""
        db = H["db"]()
        if db is None:
            return {"success": False, "items": []}
        cid, row = _clinic(db, id)
        if not cid:
            return {"success": False, "detail": "그 클리닉을 찾지 못했습니다.", "items": []}
        items = _twin_items(db, cid, str(_int(stage, 0)))
        return {"success": True, "items": [{"no": _int(no), **it} for no, it in sorted(items.items(), key=lambda x: _int(x[0])) if isinstance(it, dict)]}

    @app.post("/api/admin/step_clinic/run", dependencies=[Depends(verify_admin)])
    def fix_run(body: dict = Body(...)):
        """선생님 확인: reset = 그 단계를 처음부터 다시 풀게, pass = 통과시키기."""
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        cid, row = _clinic(db, body.get("id"))
        name = str(body.get("student") or "").strip()
        key = str(_int(body.get("stage"), 0))
        action = str(body.get("action") or "")
        if not cid or not name or key not in stage_keys(row) or action not in ("reset", "pass"):
            return {"success": False, "detail": "무엇을 고칠지 알 수 없습니다."}
        run = _run(db, cid, name)
        stages = dict(run.get("stages") or {})
        s = dict(stages.get(key) or {})
        if action == "reset":
            if s.get("passed"):
                return {"success": False, "detail": "이미 통과한 단계입니다."}
            s = {"resets": _int(s.get("resets"), 0) + 1}
        else:
            s.update({"passed": True, "passed_at": _now(), "by_teacher": True})
        stages[key] = s
        run.update({"clinic": cid, "student": name, "stages": stages, "updated_at": _now()})
        db.collection(RUNS).document(run_id(cid, name)).set(run)
        return {"success": True}

    @app.delete("/api/admin/step_clinic/{clinic_id}", dependencies=[Depends(verify_admin)])
    def delete_step_clinic(clinic_id: str):
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        cid, row = _clinic(db, clinic_id)
        if cid:
            for k in stage_keys(row):
                for u in clean_pages(row["stages"][k].get("q_pages")) + clean_pages(row["stages"][k].get("a_pages")):
                    H["delete_upload"](u)
            for d in list(db.collection(RUNS).stream()):
                if (d.to_dict() or {}).get("clinic") == cid:
                    db.collection(RUNS).document(d.id).delete()
            for k in set(stage_keys(row)) | set(twin_index(row)):
                db.collection(TWINS).document(f"{cid}__{k}").delete()
            db.collection(COL).document(cid).delete()
        return {"success": True}
