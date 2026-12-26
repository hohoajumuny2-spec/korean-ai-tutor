"""클리닉 과제 학부모 안내문 (2026-12-26 원장님).

학생이 클리닉 과제의 답을 입력하면, 그날 클리닉에 온 학생마다 학부모에게 보낼 안내문을 만든다.
  채점(1차 → 2차 · 영역별) · 푸는 속도 · 실수 · 약한 부분 · 오답 정리 · 보완할 점 · 선생님 한마디

AI를 쓰지 않는다 — 기록에 있는 숫자와 정해 둔 문장으로만 쓴다(없는 말을 지어내지 않게).
안내문은 원장님 화면에 보여 주기만 하고, 보내는 것은 원장님이 읽고 고친 뒤 알림장 · 카톡에 붙여 보낸다.

쓰는 기록
  reports   과제 제출 기록. first_* = 1차(제한 시간 안에 푼 답), two_pass = 2차로 낸 때의 모습, reasons = 틀린 이유,
            fix = 오답 고치기, first_minutes = 1차에 걸린 시간(분 · 학생이 적는다)
  homeworks 과제. qmeta = 문항 유형, sections = 이름표 묶음(독서 · 문학 · 문법), time_limit = 1차 제한 시간(분)
  clinic_checks  그날 출석 · 메모(원장님 메모는 안내문에 자동으로 넣지 않고 화면에만 보여 준다)
"""
import math
import re
from datetime import date as _date
from typing import Dict, Iterable, List, Optional

from fastapi import Depends

import fix_flow
import study_extras

H: dict = {}
KIND = "과제 제출"
MINUTES_MAX = 600
WEEK = "월화수목금토일"
SPEED_LABEL = {"fast": "빠른 편", "ok": "알맞은 편", "slow": "느린 편", "": ""}
MISTAKE_LABEL = {"none": "거의 없음", "some": "조금 있음", "many": "많은 편"}
REASON_LABEL = {"guess": "몰라서 찍은 문제", "two": "둘 중에서 고민하다 틀린 문제", "misread": "문제를 잘못 읽은 문제"}


def clean_minutes(v) -> int:
    """걸린 시간 · 제한 시간(분). 숫자가 아니거나 범위를 벗어나면 0(모름)."""
    try:
        n = int(round(float(str(v).strip())))
    except (TypeError, ValueError):
        return 0
    return n if 0 < n <= MINUTES_MAX else 0


def default_limit(count: int) -> int:
    """제한 시간을 안 정한 과제의 기준: 3문항에 10분."""
    return int(math.ceil(max(0, int(count or 0)) * 10 / 3))


def _nums(v) -> List[int]:
    out = []
    for x in v or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in out:
            out.append(n)
    return sorted(out)


def _frac(v):
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", str(v or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def speed(minutes: int, limit: int, blanks: int, time_nos: int, total: int) -> str:
    """fast · ok · slow · ''(알 수 없음). 제한 시간을 넘겼거나, 1차에 비워 둔 문제가 있거나,
    시간을 더 주니 맞힌 문제가 많으면 느린 편."""
    many_time = time_nos >= max(2, math.ceil(total * 0.2)) if total else False
    if (minutes and limit and minutes > limit) or blanks or many_time:
        return "slow"
    if minutes and limit:
        return "fast" if minutes <= limit * 0.8 and not time_nos else "ok"
    return ""


def mistake_level(n: int, wrong_ever: int) -> str:
    if n <= 0:
        return "none"
    return "many" if n >= max(2, math.ceil(wrong_ever * 0.3)) else "some"


def build(rep: dict, hw: dict, skip: Iterable[int] = ()) -> dict:
    """기록 하나(과제 하나) → 안내문에 쓸 숫자들. skip: 답을 안 내도 되는 문항 번호."""
    skip = set(skip or ())
    count = int(hw.get("question_count") or len(hw.get("answers") or []) or 0)
    scored = [n for n in range(1, count + 1) if n not in skip]
    tp = rep.get("two_pass") if isinstance(rep.get("two_pass"), dict) else None
    two = bool(tp) and "first_score" in rep
    first = _frac(rep.get("first_score"))
    last = _frac((tp or {}).get("score") if two else rep.get("score"))
    wrong1 = set(_nums(rep.get("first_wrongs"))) if first else set()
    wrong2 = set(_nums((tp or {}).get("wrongs") if two else rep.get("wrongs")))
    kinds = {k: _nums(((tp or {}).get("kinds") or {}).get(k)) for k in ("time", "read", "shaky")} if two else {}
    # 1차에 비워 둔 문제 = 시간 안에 손대지 못한 문제
    mine1 = list(rep.get("first_mine") or []) if two else []
    blanks = sum(1 for n in scored if n - 1 < len(mine1) and not str(mine1[n - 1] or "").strip()) if mine1 else 0
    minutes = clean_minutes(rep.get("first_minutes"))
    limit = clean_minutes(hw.get("time_limit")) or (default_limit(len(scored)) if two else 0)
    sp = speed(minutes, limit, blanks, len(kinds.get("time") or []), len(scored)) if two else ""

    reasons = {str(k): str(v) for k, v in (rep.get("reasons") or {}).items()}
    by_reason = {}
    for no, r in reasons.items():
        if r in REASON_LABEL:
            by_reason[r] = by_reason.get(r, 0) + 1
    shaky = set(kinds.get("shaky") or [])
    misread = {int(n) for n, r in reasons.items() if r == "misread" and str(n).isdigit()}
    mistakes = len(shaky | misread)
    wrong_ever = len(wrong1 | wrong2)

    # 영역(이름표 묶음)별 점수 — 독서 8/10 · 문학 9/10
    secs = []
    for g in study_extras.clean_sections(hw.get("sections"), count):
        nos = [n for n in range(g["first"], g["first"] + g["count"]) if n not in skip]
        if nos:
            secs.append({"name": g["name"], "total": len(nos), "correct": len([n for n in nos if n not in wrong2]),
                         "first": len([n for n in nos if n not in wrong1]) if first else None})
    # 유형별 — 틀린 것이 있는 유형만, 많이 틀린 순
    tags: Dict[str, dict] = {}
    for no_s, m in study_extras.parse_meta_map(hw.get("qmeta")).items():
        tag, no = (m or {}).get("tag"), int(no_s)
        if not tag or no in skip or no > count:
            continue
        t = tags.setdefault(tag, {"tag": tag, "n": 0, "wrong": 0})
        t["n"] += 1
        t["wrong"] += 1 if no in wrong2 else 0
    weak = sorted([t for t in tags.values() if t["wrong"]], key=lambda t: (-t["wrong"], -t["wrong"] / t["n"], t["tag"]))[:3]

    fx = fix_flow.summarize("", rep)
    c = fx["counts"]
    return {
        "title": str(hw.get("title") or rep.get("task_name") or ""), "total": len(scored), "two": two,
        "first": first, "last": last, "sections": secs, "kinds": kinds, "blanks": blanks,
        "minutes": minutes, "limit": limit, "speed": sp,
        "mistakes": mistakes, "mistake_level": mistake_level(mistakes, wrong_ever),
        "shaky": len(shaky), "misread": len(misread), "reasons": by_reason, "weak": weak,
        "fix": {"wrong": fx["wrong"], "done": fx["done"], "pending": len(fx["pending"]), "started": fx["started"],
                "self": c.get("hint1", 0) + c.get("hint2", 0) + c.get("fixed", 0),
                "explain": c.get("explain", 0) + c.get("video", 0), "asked": c.get("ask", 0) + c.get("video_ask", 0)},
        "edited": bool(rep.get("edit_count")),
    }


def todo(b: dict) -> List[str]:
    """보완할 점 — 기록에서 드러난 것만 정해 둔 문장으로."""
    out = []
    if b["speed"] == "slow":
        out.append("시간을 재고 푸는 연습이 필요합니다. 지문 한 세트마다 제한 시간을 정해 두고 풀게 하겠습니다.")
    read = len((b["kinds"] or {}).get("read") or [])
    if b["weak"] and (read or not b["two"]):
        t = b["weak"][0]
        out.append(f"'{t['tag']}' 유형에서 {t['n']}문항 중 {t['wrong']}문항을 틀렸습니다. 이 유형을 해설과 함께 다시 정리하겠습니다.")
    elif read:
        out.append(f"시간을 더 줘도 틀린 문제가 {read}문항 있습니다. 지문에서 근거를 찾는 연습을 더 하겠습니다.")
    if b["shaky"]:
        out.append("맞았던 답을 고쳐서 틀린 문제가 있습니다. 답을 바꿀 때는 지문에서 근거를 다시 확인하게 하겠습니다.")
    if b["misread"]:
        out.append("문제를 잘못 읽어 틀린 문제가 있습니다. 발문의 '옳은 것 · 옳지 않은 것'에 표시하고 풀게 하겠습니다.")
    if b["fix"]["pending"]:
        out.append(f"오답 고치기가 {b['fix']['pending']}문항 남아 있습니다. 집에서 앱으로 마무리하도록 해 주세요.")
    if not out and b["last"] and b["last"][0] == b["last"][1]:
        out.append("오늘은 틀린 문제가 없었습니다.")
    return out


def _item_lines(b: dict) -> List[str]:
    L = []
    if b["two"] and b["first"] and b["last"]:
        L += ["■ 채점", f"1차(제한 시간 안에) {b['first'][0]}/{b['first'][1]} → 2차(시간 제한 없이 다시) {b['last'][0]}/{b['last'][1]}"]
    elif b["last"]:
        L += ["■ 채점", (f"처음 {b['first'][0]}/{b['first'][1]} → 고친 뒤 " if b["first"] and b["edited"] else "") + f"{b['last'][0]}/{b['last'][1]}"]
    if b["sections"]:
        L.append("영역별: " + " · ".join(f"{s['name']} {s['correct']}/{s['total']}" for s in b["sections"]))
    if b["two"]:
        bits = []
        if b["minutes"]:
            bits.append(f"제한 시간 {b['limit']}분 중 {b['minutes']}분 사용" if b["limit"] else f"{b['minutes']}분 사용")
        if b["blanks"]:
            bits.append(f"1차에 비워 둔 문제 {b['blanks']}문항")
        n_time = len(b["kinds"].get("time") or [])
        if n_time:
            bits.append(f"시간을 더 주니 맞힌 문제 {n_time}문항")
        if b["speed"] or bits:
            L += ["", "■ 푸는 속도" + (f": {SPEED_LABEL[b['speed']]}" if b["speed"] else ""), " · ".join(bits) or "1차를 제한 시간 안에 풀었습니다."]
    bits = []
    if b["shaky"]:
        bits.append(f"맞았던 답을 고쳐서 틀린 문제 {b['shaky']}문항")
    if b["misread"]:
        bits.append(f"문제를 잘못 읽은 문제 {b['misread']}문항")
    if b["two"] or b["reasons"]:
        L += ["", f"■ 실수: {MISTAKE_LABEL[b['mistake_level']]}", " · ".join(bits) or "실수로 틀린 문제는 보이지 않았습니다."]
    if b["weak"]:
        L += ["", "■ 약한 부분", " · ".join(f"{t['tag']}({t['n']}문항 중 {t['wrong']}문항 틀림)" for t in b["weak"])]
    f = b["fix"]
    if f["wrong"]:
        how = [x for x in (f"스스로 고침 {f['self']}" if f["self"] else "", f"해설 보고 이해 {f['explain']}" if f["explain"] else "",
                           f"선생님께 질문 {f['asked']}" if f["asked"] else "") if x]
        L += ["", "■ 오답 정리", (f"틀린 {f['wrong']}문항 중 {f['done']}문항을 고쳤습니다" + (f" ({' · '.join(how)})" if how else "") + "."
                              + (f" {f['pending']}문항이 남았습니다." if f["pending"] else "")) if f["started"]
              else f"틀린 {f['wrong']}문항의 오답 고치기를 아직 시작하지 않았습니다."]
    return L


def day_label(day: str) -> str:
    try:
        d = _date.fromisoformat(day)
    except ValueError:
        return day
    return f"{d.month}월 {d.day}일({WEEK[d.weekday()]})"


def text(name: str, day: str, items: List[dict], note: str = "") -> str:
    """학부모에게 보낼 글. items: build() 결과들(그날 낸 클리닉 과제마다 하나)."""
    L = [f"[로지에듀 클리닉 안내] {name} 학생 · {day_label(day)}", ""]
    if len(items) == 1:
        b = items[0]
        L += ["■ 오늘 푼 것", f"{b['title']} ({b['total']}문항)", ""] + _item_lines(b)
    else:
        for b in items:
            L += [f"▶ {b['title']} ({b['total']}문항)"] + _item_lines(b) + [""]
    todos = []
    for b in items:
        for t in todo(b):
            if t not in todos:
                todos.append(t)
    if todos:
        L += ["", "■ 보완할 점"] + [f"- {t}" for t in todos]
    if (note or "").strip():
        L += ["", "■ 선생님 한마디", note.strip()]
    out = "\n".join(L)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]

    def _skip(hw: dict) -> set:
        key = H["parse_answer_list"](hw.get("answers") or [])
        return {i + 1 for i, a in enumerate(key) if H["is_skip_slot"](a)}

    @app.get("/api/admin/clinic_report", dependencies=[Depends(verify_admin)])
    def clinic_report(date: str = ""):
        """그날 클리닉 과제를 낸 학생마다 안내문 하나."""
        db = H["db"]()
        day = (date or "").strip() or H["now_kst"]().strftime("%Y-%m-%d")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            return {"success": False, "detail": "날짜를 2026-12-26 형식으로 주세요."}
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        by, hws = {}, {}
        for d in db.collection("reports").where("submitted_at", ">=", day).stream():
            r = d.to_dict() or {}
            if str(r.get("submitted_at", ""))[:10] != day or r.get("type") != KIND or r.get("homework_kind") != "clinic":
                continue
            name, title = str(r.get("student_name") or "").strip(), str(r.get("task_name") or "")
            if not name or H["is_preview"](name):
                continue
            if title not in hws:
                hws[title] = H["homework_doc"](title) or {}
            hw = hws[title]
            if not hw:
                continue
            cur = by.setdefault(name, {})
            if title not in cur or str(r.get("submitted_at", "")) >= cur[title][0]:      # 같은 과제는 가장 나중 기록
                cur[title] = (str(r.get("submitted_at", "")), build(r, {**hw, "title": title}, _skip(hw)))
        checks = {}
        for d in db.collection("clinic_checks").where("date", "==", day).stream():
            c = d.to_dict() or {}
            checks[str(c.get("student_name") or "")] = c
        rows = []
        for name in sorted(by):
            items = [b for _at, b in sorted(by[name].values(), key=lambda x: x[0])]
            c = checks.get(name) or {}
            rows.append({"student_name": name, "items": items, "text": text(name, day, items),
                         "memo": str(c.get("memo") or ""), "attended": c.get("attended")})
        # 출석은 했는데 클리닉 과제를 내지 않은 학생 — 안내문을 못 만든 까닭을 알려 준다
        missing = sorted(n for n, c in checks.items() if n and c.get("attended") and n not in by)
        return {"success": True, "date": day, "rows": rows, "missing": missing}
