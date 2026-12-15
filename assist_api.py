"""수업 질문 · 시험지 촬영 · 학부모 리포트 (2026-12-15, 원장님 개발 요청서).

주말 수업을 조교와 함께 운영하려고 만든다. 조교는 설명하지 않고 관리 · 감독만 한다.

① 수업 질문 (요청서 2번)
   학생 질문에 시험(퀴즈 · 모의고사 · 과제)과 문항 번호를 붙이고, 내용 질문이면
   '내가 고른 답과 이유' · '해설에서 막힌 문장'을 반드시 적게 한다(qna_posts 에 같이 저장).
   흐름(flow): wait(조교 확인 대기) → done(해설로 해결) 또는 principal(원장 답변 대기) → done.
   조교는 그 문항의 정답 · 해설 · 해설 영상을 불러와 학생과 함께 보고, 세 가지 중 하나만 고른다.
     해설로 해결   → 끝. 결과 '해설 확인 후 이해'
     해설 봐도 모름 → 막힌 문장을 적어 원장 목록으로
     해설 없음      → 원장 목록 + 해설 제작 목록
   원장 질문이 3건 쌓이거나, 같은 문항을 3명 이상 물으면 텔레그램으로 알린다.
② 시험지 촬영 (요청서 3번)
   반 · 시험을 고르고 학생을 누르면 카메라가 열리고, 찍는 즉시 그 학생 그 시험에 저장된다.
   조교 계정은 원장님이 등록한 학원 태블릿에서만 찍을 수 있다. 보관 기간이 지나면 지우고,
   퇴원하면 바로 지운다.
③ 학부모 리포트 (요청서 4번)
   그날의 결과 · 틀린 문제 · 시험지 사진 · 오늘 한 질문. 생활 · 상담 질문과 다른 학생 정보는 넣지 않는다.
   학생마다 추측할 수 없는 주소를 만들고 30일 뒤 막는다. 수업 후 성적 카톡에 주소를 붙일 수 있다.
"""
import json
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import Depends, File, Form, Header, HTTPException, Request, UploadFile
from pydantic import BaseModel

H: dict = {}

QNA = "qna_posts"
PHOTOS = "exam_photos"
REPORTS = "parent_reports"
CONFIG_DOC = ("settings", "assist_config")
DEVICES_DOC = ("settings", "assist_devices")

KINDS = ["내용", "해설 위치", "제출·일정", "기기", "생활", "상담", "기타"]
PRIVATE_KINDS = {"생활", "상담"}            # 리포트에 넣지 않는다(원장님이 따로 연락)
EXAM_TOPICS = {"quiz": "퀴즈", "exam": "모의고사", "homework": "과제"}
FLOW_LABEL = {"wait": "조교 확인 대기", "principal": "원장 답변 대기", "done": "완료", "returned": "반려"}
ACTIONS = {"solved": "해설로 해결", "unclear": "해설 봐도 모름", "none": "해설 없음"}
RESULT_SOLVED = "해설 확인 후 이해"
RESULT_ANSWERED = "원장 답변 완료"
RESULT_LATER = "다음 수업에서 답변 예정"
FIELD_MAX = 300
ALERT_EVERY = 3                              # 원장 질문이 3건 쌓일 때마다
DUP_ALERT = 3                                # 같은 문항을 3명 이상
DUP_DAYS = 14                                # 같은 문항 묻기는 최근 2주만 센다
REPORT_DAYS = 30                             # 리포트 주소는 30일 뒤 막힌다
DEFAULT_CONFIG = {"retention_days": 90, "pass_percent": 80, "report_var": "",
                  "report_base": "https://logyedu.co.kr/report.html"}
PHOTO_MAX_BYTES = 8 * 1024 * 1024
PHOTO_MAX_PER_EXAM = 12
CIRCLED = {"1": "①", "2": "②", "3": "③", "4": "④", "5": "⑤"}


# ── 공통 ────────────────────────────────────────────────
def _db():
    d = H["db"]()
    if d is None:
        raise HTTPException(status_code=503, detail="DB 연결 오류")
    return d


def _sid(v: str) -> str:
    return H["sanitize_doc_id"](str(v or ""))


def _now() -> datetime:
    return H["now_kst"]()


def _today() -> str:
    return _now().strftime("%Y-%m-%d")


def _stamp() -> str:
    return _now().strftime("%Y-%m-%d %H:%M:%S")


def _clip(v, n: int = FIELD_MAX) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _admin_name(x_admin_token: Optional[str]) -> str:
    name = H["resolve_admin_token"](x_admin_token) if x_admin_token else None
    if not name:
        raise HTTPException(status_code=401, detail="관리자 인증이 필요합니다.")
    return name


def _role(name: str) -> str:
    return H["admin_role_of"](name)


def _require_principal(x_admin_token: Optional[str]) -> str:
    """원장님 · 관리자만(조교는 안 됨)."""
    name = _admin_name(x_admin_token)
    if _role(name) == "assistant":
        raise HTTPException(status_code=403, detail="원장님만 할 수 있습니다.")
    return name


def _require_owner(x_admin_token: Optional[str]) -> str:
    name = _admin_name(x_admin_token)
    if _role(name) != "owner":
        raise HTTPException(status_code=403, detail="원장님 계정만 할 수 있습니다.")
    return name


def _telegram(text: str):
    fn = H.get("send_telegram_message")
    if fn:
        try:
            fn(text)
        except Exception as e:
            print("[수업 질문] 텔레그램 실패:", e)


def load_config() -> dict:
    snap = _db().collection(CONFIG_DOC[0]).document(CONFIG_DOC[1]).get()
    v = (snap.to_dict() or {}) if snap.exists else {}
    out = dict(DEFAULT_CONFIG)
    for k in out:
        if k in v and v[k] not in (None,):
            out[k] = v[k]
    out["retention_days"] = max(7, min(365, int(out["retention_days"] or 90)))
    out["pass_percent"] = max(0, min(100, int(out["pass_percent"] or 80)))
    out["report_var"] = _clip(out["report_var"], 20)
    out["report_base"] = _clip(out["report_base"], 200) or DEFAULT_CONFIG["report_base"]
    return out


def student_class(name: str, data: Optional[dict] = None) -> str:
    """학생의 국어 반(없으면 처음 반)."""
    if data is None:
        snap = _db().collection("students").document(_sid(name)).get()
        data = (snap.to_dict() or {}) if snap.exists else {}
    info = H["targeting_info_from"](data) if H.get("targeting_info_from") else {}
    cls = (info.get("classes") or {}).get("korean") or ""
    return cls or ((info.get("all_classes") or [""])[0] or "")


# ── 문항 · 해설 찾기 ─────────────────────────────────────
def _task_doc(topic: str, title: str) -> dict:
    col = {"quiz": "quizzes", "exam": "exams", "homework": "homeworks"}.get(topic)
    if not col or not title:
        return {}
    snap = _db().collection(col).document(_sid(title)).get()
    return (snap.to_dict() or {}) if snap.exists else {}


def _exam_questions(doc: dict) -> list:
    raw = doc.get("exam_data")
    try:
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        data = {}
    return list((data or {}).get("questions") or [])


def item_count(topic: str, doc: dict) -> int:
    if topic == "quiz":
        return len(doc.get("questions") or [])
    if topic == "exam":
        return len(_exam_questions(doc))
    n = doc.get("question_count")
    try:
        return int(n or 0) or len(doc.get("answers") or [])
    except Exception:
        return len(doc.get("answers") or [])


def _answer_text(v) -> str:
    s = str(v if v is not None else "").strip()
    if not s:
        return ""
    parts = [CIRCLED.get(p.strip(), p.strip()) for p in re.split(r"[,/]", s) if p.strip()]
    return ", ".join(parts)[:80]


def solution_for(topic: str, title: str, no) -> dict:
    """조교 화면에 보여 줄 그 문항의 정답 · 해설 · 해설 영상.
    문항 해설이 없고 해설 파일만 통째로 있으면 그 파일을 열어 준다(file)."""
    no = str(no or "").strip()
    out = {"answer": "", "explanation": "", "video": "", "file": "", "video_all": "", "found": False}
    doc = _task_doc(topic, title)
    if not doc or not no.isdigit():
        return out
    i = int(no) - 1
    kind = {"quiz": "quiz", "exam": "exam", "homework": "homework"}[topic]
    expl = (H["explanations_for"](kind, title) if H.get("explanations_for") else {}) or {}
    meta = (H["qmeta_for"](kind, title) if H.get("qmeta_for") else {}) or {}
    out["explanation"] = str(expl.get(no) or "").strip()
    m = meta.get(no) or {}
    out["video"] = str(m.get("video") or "").strip()
    if not out["explanation"] and m.get("summary"):
        out["explanation"] = str(m.get("summary")).strip()
    if topic == "quiz":
        qs = doc.get("questions") or []
        if 0 <= i < len(qs):
            out["answer"] = _answer_text((qs[i] or {}).get("answer"))
    elif topic == "exam":
        qs = _exam_questions(doc)
        if 0 <= i < len(qs):
            out["answer"] = _answer_text((qs[i] or {}).get("ans"))
        out["file"] = str(doc.get("ans_pdf_url") or "").strip()
        out["video_all"] = str(doc.get("video_url") or "").strip()
    else:
        ans = doc.get("answers") or []
        if 0 <= i < len(ans):
            out["answer"] = _answer_text(ans[i])
        out["file"] = str(doc.get("answer_file") or "").strip()
    out["found"] = bool(out["explanation"] or out["video"])
    return out


def item_tag(topic: str, title: str, no) -> str:
    meta = (H["qmeta_for"](topic, title) if H.get("qmeta_for") else {}) or {}
    return str((meta.get(str(no)) or {}).get("tag") or "")


def set_item_explanation(topic: str, title: str, no: str, text: str, video: str = "") -> str:
    """원장님 답을 그 문항 해설로도 넣는다(해설 제작 목록에서 빠진다). 넣은 곳을 돌려준다."""
    no = str(no or "").strip()
    if not no.isdigit() or not (text or video):
        return ""
    col = {"quiz": "quizzes", "exam": "exams", "homework": "homeworks"}.get(topic)
    ref = _db().collection(col).document(_sid(title)) if col else None
    snap = ref.get() if ref else None
    if not snap or not snap.exists:
        return ""
    doc = snap.to_dict() or {}
    if topic == "quiz":
        qs = list(doc.get("questions") or [])
        i = int(no) - 1
        if not 0 <= i < len(qs):
            return ""
        q = dict(qs[i] or {})
        if text:
            old = str(q.get("explanation") or "").strip()
            q["explanation"] = (old + "\n\n[질문 답변] " + text) if old and text not in old else (old or text)
        if video:
            q["video"] = video
        qs[i] = q
        ref.set({"questions": qs}, merge=True)
    else:
        upd = {}
        if text:
            expl = doc.get("explanations") or {}
            if isinstance(expl, str):
                try:
                    expl = json.loads(expl)
                except Exception:
                    expl = {}
            expl = dict(expl or {})
            old = str(expl.get(no) or "").strip()
            expl[no] = (old + "\n\n[질문 답변] " + text) if old and text not in old else (old or text)
            upd["explanations"] = expl
        if video:
            meta = doc.get("qmeta") or {}
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {}
            meta = dict(meta or {})
            meta[no] = {**(meta.get(no) or {}), "video": video}
            upd["qmeta"] = meta
        if upd:
            ref.set(upd, merge=True)
    return f"{title} {no}번"


# ── 수업 질문: 학생이 올릴 때 ─────────────────────────────
def check_question(f: dict) -> dict:
    """학생이 질문을 올릴 때(main.qna_create 가 부른다).
    시험 문항 질문이거나 종류를 고른 질문이면 수업 질문 흐름에 올린다.
    내용 질문은 문항 번호 · 내가 고른 답과 이유 · 막힌 문장이 다 있어야 한다."""
    topic = str(f.get("topic") or "").strip()
    kind = str(f.get("kind") or "").strip()
    if topic not in EXAM_TOPICS and not kind:
        return {}                                 # 예전 자유 질문(클리닉 · 일반)은 그대로
    if kind not in KINDS:
        kind = "내용" if topic in EXAM_TOPICS else "기타"
    nums = [n for n in re.split(r"[^0-9]+", f"{f.get('qnum') or ''},{f.get('qnums') or ''}") if n and 0 < int(n) <= 999]
    ans, why, blk = _clip(f.get("student_answer"), 80), _clip(f.get("student_reason")), _clip(f.get("blocked_line"))
    if kind == "내용":
        missing = []
        if topic not in EXAM_TOPICS or not nums:
            missing.append("문제 번호")
        if not ans or not why:
            missing.append("내가 고른 답과 그렇게 생각한 이유")
        if not blk:
            missing.append("해설에서 이해되지 않는 문장")
        if missing:
            return {"error": "다음을 채워 주세요: " + ", ".join(missing)}
    fields = {"flow": "wait", "kind": kind, "student_answer": ans, "student_reason": why,
              "blocked_line": blk, "flow_at": _stamp()}
    lines = []
    if ans:
        lines.append(f"내가 고른 답: {ans}")
    if why:
        lines.append(f"그렇게 생각한 이유: {why}")
    if blk:
        lines.append(f"해설에서 막힌 문장: {blk}")
    return {"fields": fields, "text": "\n".join(lines)}


def on_created(row: dict, pid: str):
    """질문이 생기면 반을 적어 두고, 같은 문항을 3명째 물었는지 본다."""
    try:
        cls = student_class(row.get("author", ""))
        if cls:
            _db().collection(QNA).document(_sid(pid)).set({"class_name": cls}, merge=True)
        _check_duplicates({**row, "class_name": cls})
    except Exception as e:
        print("[수업 질문] 만든 뒤 처리 실패:", e)


def _item_key(p: dict) -> str:
    if p.get("topic") not in EXAM_TOPICS or not p.get("qnum"):
        return ""
    return f"{p.get('topic')}|{p.get('task_title', '')}|{p.get('qnum')}"


def _item_label(p: dict) -> str:
    if p.get("topic") not in EXAM_TOPICS:
        return ""
    return f"{EXAM_TOPICS[p['topic']]} {p.get('task_title', '')} {p.get('qnum', '')}번".strip()


def _flow_rows(days: int = 60) -> List[dict]:
    since = (_now() - timedelta(days=days)).strftime("%Y-%m-%d")
    out = []
    for d in _db().collection(QNA).where("created_at", ">=", since).stream():
        v = d.to_dict() or {}
        if v.get("flow"):
            out.append({**v, "id": d.id})
    return out


def _check_duplicates(row: dict):
    key = _item_key(row)
    if not key:
        return
    since = (_now() - timedelta(days=DUP_DAYS)).strftime("%Y-%m-%d")
    who = {p.get("author") for p in _flow_rows(DUP_DAYS) if _item_key(p) == key and p.get("created_at", "") >= since}
    if len(who) == DUP_ALERT:
        _telegram(f"📌 [수업 질문] 같은 문항을 {len(who)}명이 물었습니다: {_item_label(row)}\n"
                  f"다음 수업에서 전체 설명하거나 해설 영상을 만들어 주세요.")


def _check_principal_pile():
    n = sum(1 for p in _flow_rows() if p.get("flow") == "principal")
    if n and n % ALERT_EVERY == 0:
        _telegram(f"🙋 [수업 질문] 원장님 답변을 기다리는 질문이 {n}건 쌓였습니다.")


def principal_answered(post: dict, pid: str, text: str, admin: str):
    """질문 게시판에서 원장님이 답을 달면 수업 질문도 끝낸다(main.qna_answer 가 부른다)."""
    if not post.get("flow") or H.get("admin_role_of", lambda n: "")(admin) == "assistant":
        return
    _db().collection(QNA).document(_sid(pid)).set({
        "flow": "done", "result": RESULT_ANSWERED, "principal_answer": _clip(text, 2000),
        "principal_by": admin, "flow_at": _stamp(), "solved": True}, merge=True)


def _view(p: dict, with_solution_hint: bool = False) -> dict:
    return {"id": p.get("id"), "student": p.get("author", ""), "class_name": p.get("class_name", ""),
            "topic": p.get("topic", ""), "topic_name": EXAM_TOPICS.get(p.get("topic", ""), ""),
            "title": p.get("task_title", ""), "no": p.get("qnum", ""), "item": _item_label(p),
            "kind": p.get("kind", "기타"), "flow": p.get("flow", ""), "flow_name": FLOW_LABEL.get(p.get("flow", ""), ""),
            "student_answer": p.get("student_answer", ""), "student_reason": p.get("student_reason", ""),
            "blocked_line": p.get("blocked_line", ""), "text": p.get("text", ""), "images": p.get("images") or [],
            "assistant_action": p.get("assistant_action", ""),
            "assistant_action_name": ACTIONS.get(p.get("assistant_action", ""), ""),
            "assistant_block": p.get("assistant_block", ""), "assistant_by": p.get("assistant_by", ""),
            "shown_solution": p.get("shown_solution") or {}, "principal_answer": p.get("principal_answer", ""),
            "result": p.get("result", ""), "created_at": p.get("created_at", ""), "flow_at": p.get("flow_at", ""),
            "written_by": p.get("written_by", "")}


def _snapshot(sol: dict) -> dict:
    """조교가 보여 준 해설을 원장님께 그대로 넘긴다(무엇을 보여 줬는지)."""
    return {"answer": sol.get("answer", ""), "explanation": str(sol.get("explanation", ""))[:600],
            "video": sol.get("video", ""), "file": sol.get("file", ""), "found": bool(sol.get("found"))}


# ── 시험지 사진 ──────────────────────────────────────────
def _blob_delete(url: str):
    fn = H.get("delete_upload")
    if fn and url:
        try:
            fn(url)
        except Exception as e:
            print("[시험지 사진] 파일 지우기 실패:", e)


def purge_photos(student: str = "") -> int:
    """보관 기간이 지난 사진(student 를 주면 그 학생 사진 전부)을 지운다."""
    db = _db()
    n = 0
    if student:
        rows = db.collection(PHOTOS).where("student", "==", student).stream()
    else:
        rows = db.collection(PHOTOS).where("expires_at", "<", _today()).stream()
    for d in rows:
        _blob_delete((d.to_dict() or {}).get("url", ""))
        db.collection(PHOTOS).document(d.id).delete()
        n += 1
    return n


_last_purge = {"at": 0.0}


def _maybe_purge():
    if time.time() - _last_purge["at"] > 3600:
        _last_purge["at"] = time.time()
        try:
            purge_photos()
        except Exception as e:
            print("[시험지 사진] 지난 사진 지우기 실패:", e)


def _photo_view(d) -> dict:
    v = d.to_dict() or {}
    return {"id": d.id, "student": v.get("student", ""), "topic": v.get("topic", ""), "title": v.get("title", ""),
            "page": int(v.get("page") or 1), "url": v.get("url", ""), "taken_at": v.get("taken_at", ""),
            "taken_by": v.get("taken_by", ""), "expires_at": v.get("expires_at", "")}


def _devices() -> dict:
    snap = _db().collection(DEVICES_DOC[0]).document(DEVICES_DOC[1]).get()
    return ((snap.to_dict() or {}).get("keys") or {}) if snap.exists else {}


def _device_ok(key: Optional[str]) -> bool:
    return bool(key) and str(key) in _devices()


# ── 학부모 리포트 ────────────────────────────────────────
def _report_rows(name: str) -> List[dict]:
    return [d.to_dict() or {} for d in _db().collection("reports").where("student_name", "==", name).limit(1500).stream()]


def _pct(r: dict) -> Optional[float]:
    fn = H.get("score_pct")
    p = fn(r) if fn else None
    if p is None and r.get("percent") not in (None, ""):
        try:
            p = float(r.get("percent"))
        except Exception:
            p = None
    return p


TOPIC_OF_TYPE = {"모의고사": "exam", "타임어택 퀴즈": "quiz", "과제 제출": "homework"}


def _class_average(title: str, typ: str, cls: str) -> Optional[float]:
    if not cls or not H.get("latest_reports") or not H.get("class_roster"):
        return None
    roster = set(H["class_roster"](cls))
    vals = [p for n, r in H["latest_reports"](title, typ).items() if n in roster for p in [_pct(r)] if p is not None]
    return round(sum(vals) / len(vals), 1) if vals else None


def _summary_line(p: dict) -> str:
    """질문 요지 한 줄(학생이 쓴 글 전체는 보내지 않는다)."""
    if p.get("blocked_line"):
        line = str(p["blocked_line"]).strip()
        if len(line) > 2 and line[0] in "'\"‘“" and line[-1] in "'\"’”":
            line = line[1:-1].strip()
        line = _clip(line, 60)
        s = f"해설에서 막힌 문장 “{line}”"
    else:
        first = re.split(r"[\n.?!]", str(p.get("text") or ""))[0]
        s = _clip(first, 60) or "질문을 남겼습니다"
    return s


def report_payload(name: str, day: str) -> dict:
    """그날 리포트: 결과 · 틀린 문제 · 시험지 사진 · 질문. 다른 학생 이름 · 점수는 넣지 않는다(반 평균만)."""
    cfg = load_config()
    cls = student_class(name)
    results = []
    for r in _report_rows(name):
        when = str(r.get("submitted_at") or r.get("updated_at") or "")
        if not when.startswith(day) or r.get("type") not in TOPIC_OF_TYPE:
            continue
        title, typ = str(r.get("task_name") or ""), r.get("type")
        topic = TOPIC_OF_TYPE[typ]
        pct = _pct(r)
        wrongs = [str(w) for w in (r.get("wrongs") or []) if str(w).strip()][:40]
        results.append({
            "title": title, "type": typ, "score": H["score_text"](r) if H.get("score_text") else str(r.get("score", "")),
            "percent": round(pct, 1) if pct is not None else None,
            "class_average": _class_average(title, typ, cls),
            "passed": (pct >= cfg["pass_percent"]) if pct is not None else None,
            "wrong": [{"no": w, "tag": item_tag(topic, title, w)} for w in wrongs],
            "topic": topic,
        })
    seen = set()
    results = [x for x in sorted(results, key=lambda x: x["title"]) if not (x["title"] in seen or seen.add(x["title"]))]
    photos = []
    for d in _db().collection(PHOTOS).where("student", "==", name).stream():
        v = _photo_view(d)
        if v["taken_at"].startswith(day) or any(v["title"] == x["title"] for x in results):
            photos.append({"title": v["title"], "page": v["page"], "url": v["url"]})
    photos.sort(key=lambda x: (x["title"], x["page"]))
    questions = []
    for d in _db().collection(QNA).where("author", "==", name).stream():
        p = d.to_dict() or {}
        if not str(p.get("created_at", "")).startswith(day) or not p.get("flow"):
            continue
        if p.get("kind") in PRIVATE_KINDS or p.get("flow") == "returned":
            continue
        res = p.get("result") or ""
        if p.get("flow") in ("wait", "principal") and not res:
            res = RESULT_LATER if p.get("flow") == "principal" else "확인 중"
        questions.append({"where": _item_label(p) or "질문", "what": _summary_line(p), "result": res,
                          "answer": p.get("principal_answer", "") if res == RESULT_ANSWERED else ""})
    return {"name": name, "date": day, "results": results, "photos": photos, "questions": questions,
            "pass_percent": cfg["pass_percent"]}


def report_link(name: str, day: str, base: str = "") -> str:
    """학생 · 날짜마다 추측할 수 없는 주소. 이미 있으면 그 주소를 그대로 쓴다."""
    db = _db()
    key = _sid(f"{name}__{day}")
    idx = db.collection(REPORTS + "_idx").document(key).get()
    token = ((idx.to_dict() or {}).get("token") if idx.exists else "") or ""
    if token:
        t = db.collection(REPORTS).document(token).get()
        if not t.exists or str((t.to_dict() or {}).get("expires_at", "")) < _today():
            token = ""
    if not token:
        token = secrets.token_urlsafe(18)
        exp = (_now() + timedelta(days=REPORT_DAYS)).strftime("%Y-%m-%d")
        db.collection(REPORTS).document(token).set({"name": name, "date": day, "created_at": _stamp(), "expires_at": exp})
        db.collection(REPORTS + "_idx").document(key).set({"token": token})
    base = base or load_config()["report_base"]
    return f"{base}#t={token}"


def report_var_for(name: str, day: str = "") -> Dict[str, str]:
    """수업 후 성적 카톡에 붙일 리포트 주소 변수. 설정에 변수 이름이 없으면 빈 묶음(지금 템플릿 그대로)."""
    try:
        cfg = load_config()
        if not cfg["report_var"]:
            return {}
        return {cfg["report_var"]: report_link(name, day or _today())}
    except Exception as e:
        print("[학부모 리포트] 주소 만들기 실패:", e)
        return {}


# ── 요청 모양 ────────────────────────────────────────────
class WriteReq(BaseModel):
    student: str
    topic: str = ""
    title: str = ""
    no: str = ""
    kind: str = "내용"
    student_answer: str = ""
    student_reason: str = ""
    blocked_line: str = ""
    memo: str = ""


class ActionReq(BaseModel):
    action: str                  # solved · unclear · none · returned · reopen · kind
    blocked_line: str = ""
    kind: str = ""


class AnswerReq(BaseModel):
    text: str = ""
    video: str = ""
    later: bool = False          # 다음 수업에서 답변
    also_explain: bool = False   # 이 답을 그 문항 해설로도 넣기


class ConfigReq(BaseModel):
    retention_days: int = 90
    pass_percent: int = 80
    report_var: str = ""
    report_base: str = ""


class DeviceReq(BaseModel):
    name: str = "학원 태블릿"


class LinkReq(BaseModel):
    name: str
    date: str = ""


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]
    hooks = H.get("qna_hooks")
    if hooks is not None:
        hooks.update(check=check_question, created=on_created, principal_answered=principal_answered)
    if H.get("withdraw_hooks") is not None:
        H["withdraw_hooks"].append(lambda name: purge_photos(name))

    # ── 시험 고르기 목록 ─────────────────────────────────
    def _tasks(visible) -> List[dict]:
        db = _db()
        since = (_now() - timedelta(days=120)).strftime("%Y-%m-%d")
        out = []
        for topic, col in (("homework", "homeworks"), ("quiz", "quizzes"), ("exam", "exams")):
            for d in db.collection(col).stream():
                v = d.to_dict() or {}
                if v.get("hidden") or v.get("practice_only"):
                    continue
                if str(v.get("created_at", "")) and str(v.get("created_at", ""))[:10] < since:
                    continue
                if not visible(topic, v):
                    continue
                n = item_count(topic, v)
                out.append({"topic": topic, "topic_name": EXAM_TOPICS[topic], "title": v.get("title") or d.id,
                            "count": n, "created_at": str(v.get("created_at", ""))[:10]})
        out.sort(key=lambda x: x["created_at"], reverse=True)
        return out[:150]

    @app.get("/api/assist/tasks")
    def assist_tasks(student_name: str = ""):
        """학생 질문 화면: 내가 받은 퀴즈 · 모의고사 · 과제(문항 수와 함께)."""
        name = _clip(student_name, 40)
        if not name:
            raise HTTPException(status_code=400, detail="학생 이름이 없습니다.")
        tv = H["task_visible_to_student"]
        subj = lambda topic, v: "" if topic == "homework" else str(v.get("subject", "") or "")
        return {"success": True, "kinds": KINDS,
                "tasks": _tasks(lambda topic, v: tv(subj(topic, v), H["task_target_classes"](v), name))}

    @app.get("/api/admin/assist/tasks", dependencies=[Depends(verify_admin)])
    def assist_admin_tasks(class_name: str = ""):
        cls = _clip(class_name, 60)
        tc = H["task_target_classes"]
        return {"success": True, "kinds": KINDS,
                "tasks": _tasks(lambda topic, v: not cls or not tc(v) or cls in tc(v))}

    # ── 수업 질문 대기판 ────────────────────────────────
    @app.get("/api/admin/assist/board", dependencies=[Depends(verify_admin)])
    def assist_board(status: str = "open", class_name: str = "", x_admin_token: Optional[str] = Header(None)):
        rows = _flow_rows()
        cls = _clip(class_name, 60)
        counts = {k: 0 for k in FLOW_LABEL}
        for p in rows:
            counts[p.get("flow", "wait")] = counts.get(p.get("flow", "wait"), 0) + 1
        dup: Dict[str, set] = {}
        since = (_now() - timedelta(days=DUP_DAYS)).strftime("%Y-%m-%d")
        for p in rows:
            k = _item_key(p)
            if k and p.get("created_at", "") >= since and p.get("flow") != "returned":
                dup.setdefault(k, set()).add(p.get("author"))
        dups = [{"item": _item_label(next(p for p in rows if _item_key(p) == k)), "count": len(v)}
                for k, v in dup.items() if len(v) >= DUP_ALERT]
        want = {"open": {"wait", "principal"}, "wait": {"wait"}, "principal": {"principal"},
                "done": {"done", "returned"}, "all": set(FLOW_LABEL)}.get(status, {"wait", "principal"})
        sel = [p for p in rows if p.get("flow") in want and (not cls or p.get("class_name") == cls)]
        sel.sort(key=lambda p: p.get("created_at", ""), reverse=status in ("done", "all"))
        today = _today()
        return {"success": True, "counts": counts, "dups": sorted(dups, key=lambda x: -x["count"]),
                "today_done": sum(1 for p in rows if p.get("flow") == "done" and str(p.get("flow_at", "")).startswith(today)),
                "classes": sorted({p.get("class_name") for p in rows if p.get("class_name")}),
                "questions": [_view(p) for p in sel[:200]], "kinds": KINDS,
                "role": _role(_admin_name(x_admin_token))}

    @app.post("/api/admin/assist/questions", dependencies=[Depends(verify_admin)])
    def assist_write(req: WriteReq, x_admin_token: Optional[str] = Header(None)):
        """수업 중에 조교가 학생 대신 받아 적어 올린다."""
        who = _admin_name(x_admin_token)
        name = _clip(req.student, 40)
        snap = _db().collection("students").document(_sid(name)).get()
        if not name or not snap.exists:
            raise HTTPException(status_code=400, detail="명부에 있는 학생 이름을 넣어 주세요.")
        topic = req.topic if req.topic in EXAM_TOPICS else ""
        chk = check_question({"topic": topic, "kind": req.kind, "qnum": req.no, "student_answer": req.student_answer,
                              "student_reason": req.student_reason, "blocked_line": req.blocked_line})
        if chk.get("error"):
            raise HTTPException(status_code=400, detail=chk["error"])
        if not chk:
            chk = check_question({"topic": "", "kind": "기타"})
        sdata = snap.to_dict() or {}
        no = (re.findall(r"\d+", str(req.no or "")) or [""])[0] if topic else ""
        text = chk.get("text") or ""
        if req.memo.strip():
            text = (text + "\n" if text else "") + "메모: " + _clip(req.memo)
        row = {"author": name, "is_admin": False, "school": sdata.get("school", ""), "grade": sdata.get("grade", ""),
               "subject": "국어", "text": text or "(조교가 받아 적은 질문)", "images": [], "solved": False,
               "answers": [], "created_at": _stamp(), "topic": topic, "task_title": _clip(req.title, 80) if topic else "",
               "qnum": no, "qnums": [no] if no else [], "reasons": [], "private": True,
               "class_name": student_class(name, sdata), "written_by": who, **chk["fields"]}
        ref = _db().collection(QNA).document()
        ref.set(row)
        _check_duplicates(row)
        return {"success": True, "question": _view({**row, "id": ref.id})}

    @app.get("/api/admin/assist/questions/{qid}/solution", dependencies=[Depends(verify_admin)])
    def assist_solution(qid: str):
        snap = _db().collection(QNA).document(_sid(qid)).get()
        if not snap.exists:
            raise HTTPException(status_code=404, detail="질문을 찾지 못했습니다.")
        p = snap.to_dict() or {}
        if p.get("topic") not in EXAM_TOPICS or not p.get("qnum"):
            return {"success": True, "solution": None, "detail": "시험 문항이 붙지 않은 질문입니다."}
        return {"success": True, "solution": solution_for(p["topic"], p.get("task_title", ""), p.get("qnum"))}

    @app.post("/api/admin/assist/questions/{qid}/action", dependencies=[Depends(verify_admin)])
    def assist_action(qid: str, req: ActionReq, x_admin_token: Optional[str] = Header(None)):
        who = _admin_name(x_admin_token)
        ref = _db().collection(QNA).document(_sid(qid))
        snap = ref.get()
        if not snap.exists:
            raise HTTPException(status_code=404, detail="질문을 찾지 못했습니다.")
        p = snap.to_dict() or {}
        if not p.get("flow"):
            raise HTTPException(status_code=400, detail="수업 질문이 아닙니다.")
        upd = {"flow_at": _stamp(), "assistant_by": who}
        if req.action == "kind":
            if req.kind not in KINDS:
                raise HTTPException(status_code=400, detail="종류를 확인해 주세요.")
            upd = {"kind": req.kind}
        elif req.action in ACTIONS:
            if p.get("flow") != "wait":
                raise HTTPException(status_code=400, detail="이미 처리한 질문입니다.")
            sol = solution_for(p.get("topic", ""), p.get("task_title", ""), p.get("qnum")) \
                if p.get("topic") in EXAM_TOPICS else {}
            upd.update(assistant_action=req.action, shown_solution=_snapshot(sol) if sol else {})
            if req.action == "solved":
                upd.update(flow="done", result=RESULT_SOLVED, solved=True)
            else:
                blk = _clip(req.blocked_line) or p.get("blocked_line", "")
                if not blk:
                    raise HTTPException(status_code=400, detail="학생이 막힌 문장을 적어 주세요.")
                upd.update(flow="principal", assistant_block=blk, result="")
        elif req.action == "returned":
            upd.update(flow="returned", result="")
        elif req.action == "reopen":
            upd.update(flow="wait", result="", assistant_action="")
        else:
            raise HTTPException(status_code=400, detail="처리를 확인해 주세요.")
        ref.set(upd, merge=True)
        if upd.get("flow") == "principal":
            _check_principal_pile()
        return {"success": True, "question": _view({**p, **upd, "id": qid})}

    @app.post("/api/admin/assist/questions/{qid}/answer", dependencies=[Depends(verify_admin)])
    def assist_answer(qid: str, req: AnswerReq, x_admin_token: Optional[str] = Header(None)):
        """원장님 답변. 질문에 붙여 저장하고 학생 질문 게시판에도 답으로 달린다(학생 · 학부모 리포트에 같이 간다)."""
        who = _require_principal(x_admin_token)
        ref = _db().collection(QNA).document(_sid(qid))
        snap = ref.get()
        if not snap.exists:
            raise HTTPException(status_code=404, detail="질문을 찾지 못했습니다.")
        p = snap.to_dict() or {}
        text = str(req.text or "").strip()[:2000]
        video = str(req.video or "").strip()[:300]
        if video and not re.match(r"^https?://", video):
            video = ""
        if req.later:
            ref.set({"flow": "done", "result": RESULT_LATER, "flow_at": _stamp(), "principal_by": who}, merge=True)
            return {"success": True, "result": RESULT_LATER}
        if not text and not video:
            raise HTTPException(status_code=400, detail="답변을 적어 주세요.")
        ans = {"author": who, "is_admin": True, "id": uuid.uuid4().hex[:12], "text": text, "images": [],
               "video_url": video, "created_at": _stamp()}
        answers = list(p.get("answers") or []) + [ans]
        ref.set({"answers": answers, "flow": "done", "result": RESULT_ANSWERED, "principal_answer": text or video,
                 "principal_by": who, "flow_at": _stamp(), "solved": True}, merge=True)
        saved = ""
        if req.also_explain and p.get("topic") in EXAM_TOPICS:
            saved = set_item_explanation(p["topic"], p.get("task_title", ""), p.get("qnum", ""), text, video)
        push = H.get("send_push_to_student")
        if push and p.get("author"):
            try:
                push(p["author"], "내 질문에 답이 달렸어요", f"원장님: {(text or '해설 영상')[:80]}", "/#prog-qna", "qna")
            except Exception as e:
                print("[수업 질문] 알림 실패:", e)
        return {"success": True, "result": RESULT_ANSWERED, "saved_to": saved}

    @app.get("/api/admin/assist/needs_solution", dependencies=[Depends(verify_admin)])
    def assist_needs_solution():
        """'해설 없음'으로 넘어온 문항. 해설이 등록되면 저절로 빠진다."""
        groups: Dict[str, dict] = {}
        for p in _flow_rows(120):
            if p.get("assistant_action") != "none" or not _item_key(p):
                continue
            g = groups.setdefault(_item_key(p), {"topic": p["topic"], "title": p.get("task_title", ""),
                                                 "no": p.get("qnum"), "item": _item_label(p), "students": [],
                                                 "first": p.get("created_at", "")})
            if p.get("author") not in g["students"]:
                g["students"].append(p.get("author"))
            g["first"] = min(g["first"], p.get("created_at", ""))
        out = [g for g in groups.values() if not solution_for(g["topic"], g["title"], g["no"])["found"]]
        out.sort(key=lambda g: (-len(g["students"]), g["first"]))
        return {"success": True, "items": out}

    # ── 설정 · 학원 태블릿 ──────────────────────────────
    @app.get("/api/admin/assist/config", dependencies=[Depends(verify_admin)])
    def assist_config_get(x_admin_token: Optional[str] = Header(None)):
        name = _admin_name(x_admin_token)
        out = {"success": True, **load_config(), "role": _role(name)}
        if _role(name) == "owner":
            out["devices"] = [{"key_tail": k[-4:], "name": v.get("name", ""), "at": v.get("at", ""), "id": k[:8]}
                              for k, v in _devices().items()]
        return out

    @app.post("/api/admin/assist/config", dependencies=[Depends(verify_admin)])
    def assist_config_set(req: ConfigReq, x_admin_token: Optional[str] = Header(None)):
        _require_owner(x_admin_token)
        var = _clip(req.report_var, 20)
        if var and not re.fullmatch(r"[0-9A-Za-z가-힣_ ]+", var):
            raise HTTPException(status_code=400, detail="카톡 변수 이름은 글자 · 숫자만 써 주세요(#{ } 없이).")
        base = _clip(req.report_base, 200) or DEFAULT_CONFIG["report_base"]
        if not re.match(r"^https://", base):
            raise HTTPException(status_code=400, detail="리포트 주소는 https:// 로 시작해야 합니다.")
        _db().collection(CONFIG_DOC[0]).document(CONFIG_DOC[1]).set({
            "retention_days": max(7, min(365, int(req.retention_days or 90))),
            "pass_percent": max(0, min(100, int(req.pass_percent or 80))),
            "report_var": var, "report_base": base}, merge=True)
        return {"success": True, **load_config()}

    @app.post("/api/admin/assist/devices", dependencies=[Depends(verify_admin)])
    def assist_device_add(req: DeviceReq, x_admin_token: Optional[str] = Header(None)):
        """지금 이 기기를 학원 태블릿으로 등록한다(원장님 계정). 조교는 등록된 기기에서만 시험지를 찍는다."""
        _require_owner(x_admin_token)
        key = secrets.token_urlsafe(24)
        keys = _devices()
        keys[key] = {"name": _clip(req.name, 30) or "학원 태블릿", "at": _stamp()}
        _db().collection(DEVICES_DOC[0]).document(DEVICES_DOC[1]).set({"keys": keys})
        return {"success": True, "key": key}

    @app.delete("/api/admin/assist/devices/{dev_id}", dependencies=[Depends(verify_admin)])
    def assist_device_del(dev_id: str, x_admin_token: Optional[str] = Header(None)):
        _require_owner(x_admin_token)
        keys = {k: v for k, v in _devices().items() if k[:8] != dev_id}
        _db().collection(DEVICES_DOC[0]).document(DEVICES_DOC[1]).set({"keys": keys})
        return {"success": True}

    # ── 시험지 촬영 ────────────────────────────────────
    def _photo_rows(topic: str, title: str) -> List[dict]:
        return [_photo_view(d) for d in _db().collection(PHOTOS).where("title", "==", title).stream()
                if (d.to_dict() or {}).get("topic") == topic]

    @app.get("/api/admin/assist/photos/roster", dependencies=[Depends(verify_admin)])
    def assist_photo_roster(class_name: str, topic: str, title: str,
                            x_admin_token: Optional[str] = Header(None), x_device_key: Optional[str] = Header(None)):
        name = _admin_name(x_admin_token)
        _maybe_purge()
        cls, title = _clip(class_name, 60), _clip(title, 120)
        if topic not in EXAM_TOPICS or not cls or not title:
            raise HTTPException(status_code=400, detail="반과 시험을 골라 주세요.")
        roster = H["class_roster"](cls)
        counts: Dict[str, int] = {}
        for ph in _photo_rows(topic, title):
            counts[ph["student"]] = counts.get(ph["student"], 0) + 1
        rows = [{"name": n, "count": counts.get(n, 0)} for n in roster]
        return {"success": True, "students": rows, "missing": sum(1 for r in rows if not r["count"]),
                "device_ok": _role(name) != "assistant" or _device_ok(x_device_key),
                "retention_days": load_config()["retention_days"]}

    @app.get("/api/admin/assist/photos", dependencies=[Depends(verify_admin)])
    def assist_photos(student: str, topic: str, title: str):
        rows = [p for p in _photo_rows(topic, _clip(title, 120)) if p["student"] == student]
        rows.sort(key=lambda p: (p["page"], p["taken_at"]))
        return {"success": True, "photos": rows}

    @app.post("/api/admin/assist/photos", dependencies=[Depends(verify_admin)])
    async def assist_photo_add(student: str = Form(...), topic: str = Form(...), title: str = Form(...),
                               class_name: str = Form(""), file: UploadFile = File(...),
                               x_admin_token: Optional[str] = Header(None),
                               x_device_key: Optional[str] = Header(None)):
        """찍는 즉시 그 학생 그 시험 기록에 저장(저장 단추 없음)."""
        who = _admin_name(x_admin_token)
        if _role(who) == "assistant" and not _device_ok(x_device_key):
            raise HTTPException(status_code=403, detail="조교 계정은 원장님이 등록한 학원 태블릿에서만 찍을 수 있습니다.")
        name, title = _clip(student, 40), _clip(title, 120)
        if topic not in EXAM_TOPICS or not name or not title:
            raise HTTPException(status_code=400, detail="학생과 시험을 확인해 주세요.")
        if not _db().collection("students").document(_sid(name)).get().exists:
            raise HTTPException(status_code=400, detail="명부에 없는 학생입니다.")
        data = await file.read()
        if not data or len(data) > PHOTO_MAX_BYTES:
            raise HTTPException(status_code=400, detail="사진이 비었거나 너무 큽니다.")
        ctype = (file.content_type or "").lower()
        if not ctype.startswith("image/"):
            raise HTTPException(status_code=400, detail="사진만 올릴 수 있습니다.")
        have = [p for p in _photo_rows(topic, title) if p["student"] == name]
        if len(have) >= PHOTO_MAX_PER_EXAM:
            raise HTTPException(status_code=400, detail=f"한 시험에 {PHOTO_MAX_PER_EXAM}장까지 찍을 수 있습니다.")
        ext = ".png" if "png" in ctype else ".jpg"
        url = H["save_bytes"](data, f"p{uuid.uuid4().hex[:6]}{ext}", "exam_photos", ctype)
        page = max([p["page"] for p in have] or [0]) + 1
        exp = (_now() + timedelta(days=load_config()["retention_days"])).strftime("%Y-%m-%d")
        ref = _db().collection(PHOTOS).document()
        row = {"student": name, "class_name": _clip(class_name, 60), "topic": topic, "title": title, "page": page,
               "url": url, "taken_at": _stamp(), "taken_by": who, "expires_at": exp, "size": len(data)}
        ref.set(row)
        return {"success": True, "photo": {**row, "id": ref.id}, "count": len(have) + 1}

    @app.delete("/api/admin/assist/photos/{pid}", dependencies=[Depends(verify_admin)])
    def assist_photo_del(pid: str):
        ref = _db().collection(PHOTOS).document(_sid(pid))
        snap = ref.get()
        if snap.exists:
            _blob_delete((snap.to_dict() or {}).get("url", ""))
            ref.delete()
        return {"success": True}

    # ── 학부모 리포트 ──────────────────────────────────
    @app.get("/api/admin/assist/report", dependencies=[Depends(verify_admin)])
    def assist_report_preview(name: str, date: str = ""):
        day = date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(date or "")) else _today()
        return {"success": True, "report": report_payload(_clip(name, 40), day)}

    @app.post("/api/admin/assist/report_link", dependencies=[Depends(verify_admin)])
    def assist_report_link(req: LinkReq, x_admin_token: Optional[str] = Header(None)):
        _require_principal(x_admin_token)
        day = req.date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(req.date or "")) else _today()
        name = _clip(req.name, 40)
        if not _db().collection("students").document(_sid(name)).get().exists:
            raise HTTPException(status_code=400, detail="명부에 없는 학생입니다.")
        return {"success": True, "url": report_link(name, day)}

    @app.get("/api/report/{token}")
    def public_report(token: str):
        """학부모가 여는 리포트. 주소를 아는 사람만, 30일 동안."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", str(token or "")):
            raise HTTPException(status_code=404, detail="리포트를 찾지 못했습니다.")
        snap = _db().collection(REPORTS).document(token).get()
        if not snap.exists:
            raise HTTPException(status_code=404, detail="리포트를 찾지 못했습니다.")
        v = snap.to_dict() or {}
        if str(v.get("expires_at", "")) < _today():
            raise HTTPException(status_code=410, detail="기간(30일)이 지나 닫힌 리포트입니다.")
        rep = report_payload(v.get("name", ""), v.get("date", ""))
        return {"success": True, "report": rep, "expires_at": v.get("expires_at", "")}
