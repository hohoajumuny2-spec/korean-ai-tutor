"""반 이름을 한 번에 바꾸는 한 번짜리 작업 (2026-12-28, 원장님 요청).

  · 올패스 A · B · C        → 고3 올패스 A · B · C
  · 고1 하남고 · 고1 미강고   → 고2 하남고 · 고2 미강고
  · 중3 미강중 · 중3 금      → 통합국어 1학년 A · 통합국어 1학년 B

반 이름만 바꾼다 — 학생은 그 반에 그대로 있고, 요일 · 시간 · 메모도 물려받는다.
과제 · 시험 · 공지 · 영상 · 자료실의 '대상 반'도 같이 바꿔서 학생에게서 자료가 사라지지 않게 한다.
옛 이름의 반을 못 찾으면 아무것도 지어내지 않고 '못 찾음'으로 남긴다. 결과에는 반 이름과 숫자만 남긴다.
"""
import re

MARKER = "class_rename_20261228"
PAIRS = [
    ("올패스 A", "고3 올패스 A"), ("올패스 B", "고3 올패스 B"), ("올패스 C", "고3 올패스 C"),
    ("고1 하남고", "고2 하남고"), ("고1 미강고", "고2 미강고"),
    ("중3 미강중", "통합국어 1학년 A"), ("중3 금", "통합국어 1학년 B"),
]
# 원장님이 줄여 부른 이름 — 반 목록에 이렇게 적혀 있어도 같은 반으로 본다
ALIASES = {"중3 금": ("중3 금요일", "중3 금요일반", "중3 금반")}
KEEP = ("days", "start_time", "end_time", "memo")
# 2026-12-28 두 번째: 첫 번째에서 '중3 미강중'을 못 찾았다 — 반 목록에는 '중3 미강중 화요일'로 적혀 있었다(원장님 확인)
MARKER_B = "class_rename_20261228b"
PAIRS_B = [("중3 미강중 화요일", "통합국어 1학년 A")]
ALIASES_B = {"중3 미강중 화요일": ("중3 미강중 화", "중3 미강중 화요일반", "중3 미강중 화반")}
# 한 번씩만 도는 묶음 — (표시 이름, 바꿀 짝, 같은 반으로 볼 이름)
BATCHES = [(MARKER, PAIRS, ALIASES), (MARKER_B, PAIRS_B, ALIASES_B)]


def _compact(s) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def run(db, *, doc_id, move_students, rename_targets, pairs=None, aliases=None) -> dict:
    """반 · 학생 · 대상 반을 옮기고 결과를 돌려준다. 여러 번 돌려도 결과가 같다.
    → {"pairs": [{"old", "new", "status": renamed|already|missing, "students", "retargeted"}], "renamed", "missing"}"""
    pairs = PAIRS if pairs is None else pairs
    aliases = ALIASES if aliases is None else aliases
    classes = db.collection("classes")
    out = {"pairs": [], "renamed": 0, "missing": 0}
    for old, new in pairs:
        rows = [(d.id, d.to_dict() or {}) for d in classes.stream()]
        named = [(cid, data, str(data.get("name") or cid).strip()) for cid, data in rows]
        wants = {_compact(n) for n in (old,) + tuple(aliases.get(old, ()))}
        hits = [(cid, data, name) for cid, data, name in named if _compact(name) in wants and _compact(name) != _compact(new)]
        cur = next((data for _, data, name in named if _compact(name) == _compact(new)), None)
        students = retargeted = 0
        for old_name in dict.fromkeys([name for _, _, name in hits] + [old]):   # 반 문서가 없어도 학생 · 자료에 남은 옛 이름은 옮긴다
            students += move_students(old_name, new)
            retargeted += rename_targets(old_name, new)
        if hits or (cur is None and students):
            payload = {"name": new}
            for k in KEEP:                               # 새 반에 이미 적힌 값이 먼저, 빈 칸만 옛 반에서 물려받는다
                payload[k] = (str((cur or {}).get(k) or "").strip()
                              or next((str(data.get(k)).strip() for _, data, _ in hits if str(data.get(k) or "").strip()), ""))
            classes.document(doc_id(new)).set(payload, merge=True)
            for cid, _, _ in hits:
                if cid != doc_id(new):
                    classes.document(cid).delete()
        status = "renamed" if hits or students else ("already" if cur is not None else "missing")
        out["pairs"].append({"old": old, "new": new, "status": status, "students": students, "retargeted": retargeted})
        out["renamed"] += status == "renamed"
        out["missing"] += status == "missing"
    return out


def message(result: dict) -> str:
    """원장님 알림 글 — 반 이름과 숫자만."""
    label = {"renamed": "바꿈", "already": "이미 바뀌어 있음", "missing": "⚠ 옛 이름의 반을 못 찾음"}
    lines = [f"· {p['old']} → {p['new']}: {label.get(p['status'], p['status'])}"
             + (f" (학생 {p['students']}명 · 자료 {p['retargeted']}개)" if p["status"] == "renamed" else "")
             for p in result.get("pairs") or []]
    tail = "\n못 찾은 반은 관리자 화면의 반 목록에서 이름을 확인해 주세요." if result.get("missing") else ""
    return "✅ [반 이름 바꾸기]\n" + "\n".join(lines) + tail
