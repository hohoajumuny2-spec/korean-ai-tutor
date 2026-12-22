"""클리닉 결과도 약점 분석에 넣기 (2026-12-20, 원장님 요청).

약점 분석(weakness.analyze)은 '틀린 문항 번호'와 '문항 유형'이 있어야 한다.
클리닉 기록(reports, type "클리닉")에는 둘 다 없었다. 그래서
  · 틀린 문항: 클리닉 진행 기록(clinic_runs)의 1단계 문제 '처음 풀이'에서 틀린 문항을 쓴다
    (다시 풀어 고친 것 · 2단계 문제는 넣지 않는다 — 과제의 '처음 낸 답'과 같은 기준).
  · 틀린 이유: 키오스크에서 고른 이유를 약점 분석의 이유(찍음 · 둘 중 고민 · 잘못 봄)로 옮긴다.
  · 유형: 클리닉 문제지의 문항(발문 · 선택지 · 해설)을 보고 AI가 한 번만 붙여 프로그램 문서에 저장한다.
    과제 · 퀴즈와 같은 유형 이름 목록에서만 고른다(그래야 같은 유형으로 모인다).
"""
import re
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional

KIND = "클리닉"
# 키오스크 이유(clinic.REASONS) → 약점 분석 이유(study_extras.REASONS)
REASON_MAP = {
    "헷갈려서 찍었어요": "guess",
    "개념을 몰랐어요": "guess",
    "지문을 잘못 읽었어요": "misread",
    "선지를 잘못 읽었어요": "misread",
    "실수했어요": "misread",
}
RETRY_AFTER = timedelta(days=1)     # AI가 유형을 못 붙였으면 하루 뒤에 다시 해 본다


def _int(v) -> Optional[int]:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def from_run(run: dict) -> dict:
    """클리닉 진행 기록 → {"wrongs": [..], "reasons": {"3": "guess"}, "program_id": ..}"""
    main = ((run.get("sets") or {}).get("main") or {})
    first = main.get("first") or {}
    wrongs = sorted({n for n in (_int(x) for x in first.get("wrong") or []) if n})
    reasons = {}
    for k, v in (main.get("reasons") or {}).items():
        key = REASON_MAP.get(str(v or "").strip())
        if key and _int(k) in wrongs:
            reasons[str(_int(k))] = key
    return {"wrongs": wrongs, "reasons": reasons, "program_id": run.get("program_id", ""),
            "total": int(first.get("total") or 0)}


def enrich(rows: List[dict], load_run: Callable[[str], dict]) -> List[dict]:
    """클리닉 기록에 틀린 문항 · 이유 · 프로그램 id를 채운다(이미 있으면 그대로). 다른 기록은 그대로."""
    out = []
    for r in rows:
        if r.get("type") != KIND:
            out.append(r)
            continue
        if "wrongs" not in r or not r.get("clinic_program"):
            run = load_run(str(r.get("clinic_run") or "")) if r.get("clinic_run") else {}
            if not run:
                continue                      # 진행 기록이 없으면 무엇을 틀렸는지 알 수 없다
            got = from_run(run)
            r = {**r, "wrongs": got["wrongs"], "reasons": {**got["reasons"], **(r.get("reasons") or {})},
                 "clinic_program": got["program_id"]}
        out.append(r)
    return out


def meta_of(prog: dict) -> Dict[str, dict]:
    """프로그램 1단계 문제의 유형 → {"3": {"tag": "추론"}}"""
    qs = (((prog or {}).get("sets") or {}).get("main") or {}).get("questions") or []
    return {str(q.get("no")): {"tag": q["tag"]} for q in qs if q.get("tag")}


def _has_text(q: dict) -> bool:
    """문제 글이 있어야 유형을 붙일 수 있다(정답만 넣은 '교재로 푸는 클리닉' 문항은 글이 없다)."""
    return bool((q.get("q_text") or "").strip() or q.get("options"))


def need_tags(prog: dict, now: Optional[datetime] = None) -> bool:
    qs = [q for q in ((((prog or {}).get("sets") or {}).get("main") or {}).get("questions") or []) if _has_text(q)]
    if not qs or all(q.get("tag") for q in qs):
        return False
    tried = str((prog or {}).get("tags_tried_at") or "")
    if tried:
        try:
            if (now or datetime.now()) - datetime.strptime(tried[:19], "%Y-%m-%d %H:%M:%S") < RETRY_AFTER:
                return False
        except ValueError:
            pass
    return True


def tag_items(prog: dict) -> List[dict]:
    qs = (((prog or {}).get("sets") or {}).get("main") or {}).get("questions") or []
    items = []
    for q in qs:
        no = _int(q.get("no"))
        if not no or q.get("tag") or not _has_text(q):
            continue
        text = " ".join(x for x in (q.get("q_text"), q.get("bogi")) if x)
        items.append({"no": no, "text": text[:600], "options": q.get("options") or [],
                      "answer": q.get("answer", ""), "explanation": (q.get("explanation") or "")[:600]})
    return items


def apply_tags(prog: dict, tags: Dict[str, str]) -> dict:
    """AI가 고른 유형을 프로그램 1단계 문항에 넣은 sets (원래 것은 바꾸지 않는다)."""
    sets = {k: dict(v or {}) for k, v in ((prog or {}).get("sets") or {}).items()}
    main = sets.get("main") or {}
    main["questions"] = [({**q, "tag": tags[str(_int(q.get("no")))]} if not q.get("tag") and tags.get(str(_int(q.get("no")))) else q)
                         for q in main.get("questions") or []]
    sets["main"] = main
    return sets
