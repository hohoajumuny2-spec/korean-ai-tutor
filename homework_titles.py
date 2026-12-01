"""같은 제목의 과제를 반마다 따로 내기 (2026-12-01 원장님 요청).

과제는 제목을 문서 이름으로 저장한다. 그래서 같은 제목을 다른 반에 새로 올리면 앞 과제를 덮어써
한 반의 과제가 사라졌다. 새로 올릴 때 같은 제목이 이미 있고 받는 반 · 학생이 다르면,
제목 뒤에 반 이름을 붙여 따로 저장한다. 같은 반에 다시 올리면 지금처럼 그 과제를 고친다.
"""
from typing import Callable, Iterable, Optional

MAX_TRIES = 50


def _names(v) -> list:
    if isinstance(v, str):
        v = v.replace("|", ",").replace("\n", ",").split(",")
    if not isinstance(v, (list, tuple, set)):
        return []
    out = []
    for x in v:
        s = str(x or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def doc_targets(doc: Optional[dict]) -> tuple:
    """저장된 과제의 (반 목록, 학생 목록). 예전 한 칸짜리 target_class 도 읽는다."""
    doc = doc or {}
    classes = _names(doc.get("target_classes"))
    if not classes and str(doc.get("target_class") or "").strip():
        classes = [str(doc["target_class"]).strip()]
    return classes, _names(doc.get("target_students"))


def same_target(doc: Optional[dict], classes: Iterable, students: Iterable) -> bool:
    """저장된 과제와 받는 반 · 학생이 같은가(순서는 보지 않는다)."""
    c, s = doc_targets(doc)
    return set(c) == set(_names(list(classes))) and set(s) == set(_names(list(students)))


def target_label(classes: Iterable, students: Iterable) -> str:
    """제목 뒤에 붙일 말: '고2 A반' · '고2 A반·고2 B반 외 1' · '김지수 외 2명'."""
    c, s = _names(list(classes)), _names(list(students))
    if c:
        return "·".join(c[:2]) + (f" 외 {len(c) - 2}" if len(c) > 2 else "")
    if s:
        return s[0] + (f" 외 {len(s) - 1}명" if len(s) > 1 else "")
    return "전체"


def pick_title(title: str, classes: Iterable, students: Iterable,
               lookup: Callable[[str], Optional[dict]]) -> str:
    """새로 올리는 과제의 저장 제목.

    lookup(제목) 은 그 제목으로 저장된 과제(dict)나 None 을 돌려준다.
    - 같은 제목이 없거나 받는 반 · 학생이 같으면 그 제목 그대로(같은 반이면 고치기).
    - 다른 반의 과제가 있으면 '제목 (반 이름)' — 그것도 다른 반 것이면 '제목 (반 이름) 2', 3 …
    """
    classes, students = _names(list(classes)), _names(list(students))
    first = lookup(title)
    if first is None or same_target(first, classes, students):
        return title
    base = f"{title} ({target_label(classes, students)})"
    cand = base
    for n in range(2, MAX_TRIES + 2):
        got = lookup(cand)
        if got is None or same_target(got, classes, students):
            return cand
        cand = f"{base} {n}"
    return cand
