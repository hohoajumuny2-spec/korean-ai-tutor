"""고2 국어반을 올패스 A · B · C 로 정리하는 한 번짜리 작업 (2026-12-21, 원장님 요청).

  · 미사고 · 하남고 · 풍산고 2학년        → 올패스 B (반을 만들고 그 반으로)
  · 미강고 2학년 토요일반                → 올패스 A
  · 미강고 2학년 일요일반                → 올패스 C
  · 따로 지정한 학생 두 명               → 올패스 B / 올패스 C

💡 반 이름은 원장님이 손으로 지은 것이라("고2 하남고" 처럼) 정확한 이름을 미리 알 수 없다.
   그래서 이름에 든 낱말로 찾고, 애매하면 건드리지 않고 '건너뜀'으로 남긴다.
   서버 기록(로그) · 공개 결과에는 학생 이름을 남기지 않는다 — 숫자만 남긴다.
"""
import re

A, B, C = "올패스 A", "올패스 B", "올패스 C"
B_SCHOOLS = ("미사고", "하남고", "풍산고")
AC_SCHOOL = "미강고"
OTHER_SUBJECT_WORDS = ("수학", "영어")
# 올패스 B 수업 시간은 원장님이 정해 준 값(토 19:00~22:00)
DEFAULTS = {
    A: {"days": "토", "start_time": "", "end_time": ""},
    B: {"days": "토", "start_time": "19:00", "end_time": "22:00"},
    C: {"days": "일", "start_time": "", "end_time": ""},
}


def _compact(s) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def is_grade2(class_name) -> bool:
    """반 이름이 2학년 반인지 — '고2 하남고' · '미강고 2학년 토요일반'."""
    t = _compact(class_name)
    return "고2" in t or "2학년" in t


def grade_is_2(grade) -> bool:
    """학생의 학년 칸 — '2학년' · '2' · '고2'."""
    return re.sub(r"\D", "", str(grade or "")) == "2"


def is_korean_class(name) -> bool:
    n = _compact(name)
    return not any(w in n for w in OTHER_SUBJECT_WORDS)


def class_school(name, schools) -> str:
    n = _compact(name)
    hit = [s for s in schools if s in n]
    return hit[0] if len(hit) == 1 else ""


def class_day(name, days="") -> str:
    """미강고 2학년 반이 토요일반인지 일요일반인지. 알 수 없으면 ''.

    반 이름에서 학교 · 학년 낱말을 뺀 나머지에서 '토' · '일' 을 찾고, 이름에 없으면 요일 칸을 본다.
    ('토요일' 에도 '일' 글자가 들어 있으므로 '요일' 은 먼저 지운다.)"""
    rest = _compact(name).replace(AC_SCHOOL, "").replace("2학년", "").replace("고2", "").replace("요일", "")
    sat, sun = "토" in rest, "일" in rest
    if sat != sun:
        return "토" if sat else "일"
    if sat and sun:
        return ""
    ds = {x.strip() for x in str(days or "").split(",") if x.strip()}
    if ds == {"토"}:
        return "토"
    if ds == {"일"}:
        return "일"
    return ""


def target_for_class(name, days="") -> str:
    """이 반을 어느 올패스 반으로 합칠지. 해당 없으면 ''. 미강고인데 요일을 모르면 '?'."""
    n = _compact(name)
    if "올패스" in n or not is_korean_class(n) or not is_grade2(n):
        return ""
    if class_school(n, B_SCHOOLS) and AC_SCHOOL not in n:
        return B
    if AC_SCHOOL in n and not class_school(n, B_SCHOOLS):
        day = class_day(n, days)
        return {"토": A, "일": C}.get(day, "?")
    return ""


def korean_class_of(data) -> str:
    data = data or {}
    names = data.get("class_names") or {}
    return str(names.get("korean") or data.get("class_name") or "").strip()


def takes_korean(data) -> bool:
    subs = (data or {}).get("subjects")
    return (not subs) or ("korean" in subs)


def run(db, *, doc_id, move_students, rename_targets, assign_fields, is_withdrawn,
        named=None) -> dict:
    """반 · 학생을 옮기고 결과를 숫자로 돌려준다. 여러 번 돌려도 결과가 같다.

    named: {학생 문서 이름: 옮길 반} — 따로 지정한 학생."""
    out = {"merged": {A: 0, B: 0, C: 0}, "students": {A: 0, B: 0, C: 0},
           "by_school": 0, "named_moved": 0, "named_missing": 0, "unclear_classes": 0, "retargeted": 0}
    classes = db.collection("classes")
    rows = [(d.id, d.to_dict() or {}) for d in classes.stream()]
    existing = {str(data.get("name") or cid): data for cid, data in rows}

    # 1) 반 합치기 — 옛 반의 요일 · 시간은 새 반에 빈 칸이 있을 때만 물려준다
    inherit = {A: {}, B: {}, C: {}}
    plan = []
    for cid, data in rows:
        name = str(data.get("name") or cid)
        target = target_for_class(name, data.get("days"))
        if target == "?":
            out["unclear_classes"] += 1
        elif target:
            plan.append((cid, name, target))
            for k in ("days", "start_time", "end_time"):
                if str(data.get(k) or "").strip() and k not in inherit[target]:
                    inherit[target][k] = str(data.get(k)).strip()

    for target in (A, B, C):
        cur = dict(existing.get(target) or {})
        # 올패스 B 는 정해 준 시간을, A · C 는 합쳐지는 옛 반의 시간을 먼저 쓴다
        order = (DEFAULTS[target], inherit[target]) if target == B else (inherit[target], DEFAULTS[target])
        payload = {"name": target, "memo": str(cur.get("memo") or "")}
        for k in ("days", "start_time", "end_time"):
            payload[k] = (str(cur.get(k) or "").strip() or str(order[0].get(k) or "").strip()
                          or str(order[1].get(k) or "").strip())
        classes.document(doc_id(target)).set(payload, merge=True)

    for cid, name, target in plan:
        classes.document(cid).delete()
        out["students"][target] += move_students(name, target)
        out["retargeted"] += rename_targets(name, target)
        out["merged"][target] += 1

    # 2) 반에 들어 있지 않던 미사고 · 하남고 · 풍산고 2학년(국어 수강)도 올패스 B 로
    students = db.collection("students")
    for d in students.stream():
        data = d.to_dict() or {}
        if is_withdrawn(data) or not takes_korean(data):
            continue
        school = _compact(data.get("school"))
        if not any(school.startswith(s) for s in B_SCHOOLS) or not grade_is_2(data.get("grade")):
            continue
        if "올패스" in korean_class_of(data):
            continue
        d.reference.set(assign_fields(data, "korean", B), merge=True)
        out["by_school"] += 1
        out["students"][B] += 1

    # 3) 따로 지정한 학생
    for sid, target in (named or {}).items():
        snap = students.document(doc_id(sid)).get()
        data = snap.to_dict() if getattr(snap, "exists", False) else None
        if data is None or is_withdrawn(data):
            out["named_missing"] += 1
            continue
        if korean_class_of(data) != target:
            snap.reference.set(assign_fields(data, "korean", target), merge=True)
        out["named_moved"] += 1
    return out
