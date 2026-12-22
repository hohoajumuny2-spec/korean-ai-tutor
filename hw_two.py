"""과제(학생 앱)의 1차 · 2차 답 함께 입력 — 계산만.

클리닉 교재는 제한 시간 안에 한 번(1차), 채점 전에 시간 제한 없이 한 번 더(2차) 푼다.
과제에 '1차 · 2차 답 함께 입력'을 켜면 학생이 처음 낼 때 두 답을 함께 내고, 문항을 셋으로 가른다.

  1차 틀림 · 2차 맞음 → time  (시간이 모자랐던 문제)
  1차 틀림 · 2차 틀림 → read  (시간을 줘도 틀린 문제)
  1차 맞음 · 2차 틀림 → shaky (고쳐서 틀린 문제)

기록(reports)은 과제의 '처음 점수 · 고친 점수' 틀에 그대로 얹는다.
  first_score · first_percent · first_wrongs · first_mine  = 1차
  score · percent · wrongs · unsure · mine                 = 2차 (그 뒤 답을 고쳐 내면 바뀐다)
  two_pass = {"score", "percent", "wrongs", "kinds"}       = 2차로 낸 때의 모습(고쳐 내도 그대로 남는다)
"""
from typing import Dict, List

from clinic_two import KINDS, KIND_LABEL

STALE_APP = "이 과제는 1차 답과 2차 답을 함께 내요. 2차 답 칸이 안 보이면 앱을 새로 고친 뒤 다시 내 주세요."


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


def kinds(wrong1, wrong2) -> Dict[str, List[int]]:
    a, b = set(_nums(wrong1)), set(_nums(wrong2))
    return {"time": sorted(a - b), "read": sorted(a & b), "shaky": sorted(b - a)}


def has_any(answers) -> bool:
    return any(str(a or "").strip() for a in (answers or []))


def record(g1: dict, g2: dict) -> dict:
    """g1 · g2: {"correct", "total", "percent", "wrongs", "unsure", "mine"} → reports 에 넣을 칸."""
    return {
        "score": f"{g2['correct']}/{g2['total']}", "percent": g2["percent"],
        "wrongs": g2["wrongs"], "unsure": g2["unsure"], "mine": g2["mine"],
        "first_score": f"{g1['correct']}/{g1['total']}", "first_percent": g1["percent"],
        "first_wrongs": g1["wrongs"], "first_mine": g1["mine"],
        "two_pass": {"score": f"{g2['correct']}/{g2['total']}", "percent": g2["percent"],
                     "wrongs": g2["wrongs"], "kinds": kinds(g1["wrongs"], g2["wrongs"])},
    }


def view(rep: dict) -> dict:
    """화면에 보낼 1차 · 2차 요약(답은 넣지 않는다). 두 답을 함께 낸 기록이 아니면 {}."""
    tp = (rep or {}).get("two_pass")
    if not isinstance(tp, dict) or "first_score" not in rep:
        return {}
    k = tp.get("kinds") or {}
    return {"first": {"score": rep.get("first_score", ""), "percent": rep.get("first_percent", ""),
                      "wrongs": _nums(rep.get("first_wrongs"))},
            "second": {"score": tp.get("score", ""), "percent": tp.get("percent", ""), "wrongs": _nums(tp.get("wrongs"))},
            "kinds": {x: _nums(k.get(x)) for x in KINDS}}


def line(rep: dict) -> str:
    """'1차 2/5 → 2차 3/5 · 시간이 모자랐던 문제 2 · …' — 두 답을 함께 낸 기록이 아니면 ''."""
    v = view(rep)
    if not v:
        return ""
    parts = [f"{KIND_LABEL[x]} {len(v['kinds'][x])}" for x in KINDS if v["kinds"][x]]
    return f"1차 {v['first']['score']} → 2차 {v['second']['score']}" + (" · " + " · ".join(parts) if parts else "")
