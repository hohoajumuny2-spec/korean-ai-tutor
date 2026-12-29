"""미리 낸 학생에게 해설 열어 주기 (2026-12-29, 원장님 요청).

날마다 마감이 다른 워크북 숙제를 마감 전에 미리 낸 학생은, 원하면 그 자리에서 해설을 열 수 있다.
해설에는 정답이 적혀 있어서, 해설을 연 뒤에는 그 과제의 답을 고쳐 다시 낼 수 없다(마감 전까지) —
점수는 해설을 열기 전 그대로 남는다. '틀린 문제 순서대로 고치기'는 계속 할 수 있다.
워크북 답지 배포 칸으로 낸 과제(workbook)만 해당한다. 다른 과제는 지금처럼 마감 뒤에 해설이 열린다.
기록: reports 문서의 expl_opened_at (연 시각).
"""
from datetime import datetime

from pydantic import BaseModel

H: dict = {}
FIELD = "expl_opened_at"
KIND = "과제 제출"
NO_EDIT = "해설을 연 과제는 답을 고쳐 다시 낼 수 없어요. 틀린 문제는 [틀린 문제 순서대로 고치기]로 풀어 봐요."
NOT_HERE = "이 과제의 해설은 마감 뒤에 열려요."
NEED_SUBMIT = "먼저 과제를 내야 해설을 볼 수 있어요."


def opened(rep) -> bool:
    return bool((rep or {}).get(FIELD))


def allowed(hw: dict) -> bool:
    """미리 열 수 있는 과제인가 — 워크북만. 1차 · 2차 답을 함께 내는 과제는 뺀다."""
    return bool((hw or {}).get("workbook")) and not (hw or {}).get("two_pass")


def has_content(hw: dict) -> bool:
    hw = hw or {}
    return bool(hw.get("explanations") or hw.get("qmeta") or hw.get("answer_file"))


def can_open(hw: dict, rep, deadline_locked: bool) -> bool:
    """'해설 지금 보기' 단추를 보여 줄 때인가 — 마감 전 · 워크북 · 이미 냄 · 아직 안 엶 · 볼 해설이 있음."""
    return bool(deadline_locked and rep is not None and not opened(rep) and allowed(hw) and has_content(hw))


def locked_for(hw: dict, rep, deadline_locked: bool) -> bool:
    """이 학생에게 해설을 아직 잠가 둘 때인가 — 미리 연 학생은 마감 전이어도 열려 있다."""
    return bool(deadline_locked) and not (opened(rep) and allowed(hw))


def edit_blocked(hw: dict, rep, deadline_locked: bool) -> bool:
    """해설을 미리 연 학생이 마감 전에 답을 고쳐 내려는가."""
    return bool(deadline_locked) and opened(rep) and allowed(hw)


class OpenReq(BaseModel):
    student_name: str = ""
    title: str = ""


def register(app, helpers: dict):
    H.update(helpers)

    @app.post("/api/homework/open_expl")
    def open_expl(req: OpenReq):
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        name, title = req.student_name.strip(), req.title.strip()
        if not name or not title:
            return {"success": False, "detail": "학생 · 과제 정보가 없습니다."}
        hw = H["homework_doc"](title)
        if not hw:
            return {"success": False, "detail": "그런 과제가 없습니다."}
        deadline_locked = H["homework_expl_locked"](hw)
        preview = H["is_preview"](name)
        rid, rep = (None, {}) if preview else H["find_report"](name, title, KIND)
        if not preview and not rid:
            return {"success": False, "detail": NEED_SUBMIT}
        if deadline_locked and not allowed(hw):
            return {"success": False, "detail": NOT_HERE}
        at = (rep or {}).get(FIELD, "")
        if deadline_locked and not preview and not at:
            at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            db.collection("reports").document(rid).set({FIELD: at}, merge=True)
        return {"success": True, "opened_at": at,
                "explanations": H["parse_explanation_map"](hw.get("explanations")),
                "meta": H["parse_meta_map"](hw.get("qmeta")),
                "answer_file": hw.get("answer_file", "")}
