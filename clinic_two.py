"""클리닉 1차 · 2차 답 함께 입력 (2026-12-22, 원장님 요청).

클리닉 교재는 ① 제한 시간 안에 한 번 풀고(1차) ② 채점하기 전에 시간 제한 없이 다시 푼다(2차).
키오스크는 두 답을 한 번에 받아 채점하고, 문항을 셋으로 가른다.

  · time  — 1차 틀림 · 2차 맞음: 시간이 모자랐던 문제 (시간만 더 있으면 맞힌다)
  · read  — 1차 틀림 · 2차 틀림: 시간을 줘도 틀린 문제 (읽기 · 개념을 다시 봐야 한다)
  · shaky — 1차 맞음 · 2차 틀림: 고쳐서 틀린 문제 (처음 판단이 맞았는데 흔들렸다)

점수 · 약점 분석 · 다음 레벨은 예전처럼 1차(처음 풀이)로 정한다.
이유 고르기 · 주목할 점 · 다시 풀기 · 쌍둥이는 '2차에서도 틀린 문제'(read + shaky)만 한다.
시간이 모자랐던 문제는 이유를 묻지 않고 '시간이 부족했어요'로 적는다.

계산만 한다(DB 없음). clinic.py 가 부른다.
"""
import re
from typing import Dict, List, Optional

KINDS = ("time", "read", "shaky")
KIND_LABEL = {"time": "시간이 모자랐던 문제", "read": "시간을 줘도 틀린 문제", "shaky": "고쳐서 틀린 문제"}
TIME_REASON = "시간이 부족했어요"
_CIRC = "①②③④⑤"


def _score(correct: int, total: int) -> int:
    return round(correct / total * 100) if total else 0


def grade(questions: List[dict], a1: Dict[str, str], a2: Dict[str, str], at: str = "") -> dict:
    """문항(no · answer) + 1차 답 + 2차 답 → {"first", "pass2", "kinds", "work", "reasons"}"""
    nos = [str(q["no"]) for q in questions]
    key = {str(q["no"]): str(q.get("answer", "")) for q in questions}
    w1 = [n for n in nos if (a1.get(n) or "") != key[n]]
    w2 = [n for n in nos if (a2.get(n) or "") != key[n]]
    s1, s2 = set(w1), set(w2)
    kinds = {"time": [n for n in nos if n in s1 and n not in s2],
             "read": [n for n in nos if n in s1 and n in s2],
             "shaky": [n for n in nos if n not in s1 and n in s2]}
    total = len(nos)

    def part(ans, wrong):
        return {"answers": {n: (ans.get(n) or "") for n in nos}, "wrong": wrong, "correct": total - len(wrong),
                "total": total, "score": _score(total - len(wrong), total), "at": at}

    return {"first": part(a1, w1), "pass2": part(a2, w2), "kinds": kinds, "work": w2,
            "reasons": {n: TIME_REASON for n in kinds["time"]}}


def work_nos(st: dict) -> list:
    """이유 고르기 · 다시 풀기 · 쌍둥이를 할 문항. 1차 · 2차를 함께 받은 문제지는 2차에서도 틀린 것, 아니면 처음 틀린 것."""
    if isinstance((st or {}).get("work"), list):
        return st["work"]
    return ((st or {}).get("first") or {}).get("wrong", []) or []


def view(st: dict) -> Optional[dict]:
    """학생 · 원장님 화면에 보낼 1차 · 2차 결과(답은 보내지 않는다). 함께 받지 않은 문제지는 None."""
    p2 = (st or {}).get("pass2")
    if not p2:
        return None
    kinds = st.get("kinds") or {}
    return {"score": p2.get("score", 0), "correct": p2.get("correct", 0), "total": p2.get("total", 0),
            "wrong": p2.get("wrong", []), "kinds": {k: kinds.get(k, []) for k in KINDS}}


def summary(label: str, st: dict) -> str:
    """요약 한 토막: '1단계 문제 1차 60점 → 2차 80점 — 시간이 모자랐던 문제 1 · 시간을 줘도 틀린 문제 1'"""
    f, p2, kinds = st.get("first") or {}, st.get("pass2") or {}, st.get("kinds") or {}
    t = f"{label} 1차 {f.get('score', 0)}점 → 2차 {p2.get('score', 0)}점"
    bits = [f"{KIND_LABEL[k]} {len(kinds[k])}" for k in KINDS if kinds.get(k)]
    return t + (" — " + " · ".join(bits) if bits else "")


def answers_only(text: str) -> Optional[List[str]]:
    """정답만 적은 글이면 정답 목록(문항 순서대로 '1'~'5'), 아니면 None.

    교재로 푸는 클리닉은 문제 글 없이 정답만 넣는다: '정답 ②②①③' · '2 2 1 3' · '1번 ② 2번 ② 3번 ①'
    """
    t = (text or "").strip()
    if not t or len(t) > 400:
        return None
    t = re.sub(r"^\s*\[?\s*(빠른\s*)?정답(표)?\s*\]?\s*[:：]?", "", t)
    pairs = re.findall(r"(\d{1,2})\s*(?:번|[.)])\s*([①-⑤]|[1-5])(?!\d)", t)
    if pairs and not re.sub(r"(\d{1,2})\s*(?:번|[.)])\s*([①-⑤]|[1-5])(?!\d)|[\s,·/]", "", t):
        if [int(n) for n, _ in pairs] != list(range(1, len(pairs) + 1)):
            return None
        return [str(_CIRC.index(a) + 1) if a in _CIRC else a for _, a in pairs]
    if re.sub(r"[①-⑤1-5\s,·/]", "", t):
        return None
    got = re.findall(r"[①-⑤]|[1-5]", t)
    return [str(_CIRC.index(a) + 1) if a in _CIRC else a for a in got] or None


BOOK_HINT = "교재의 작품 · 지문으로 돌아가, 선지의 말이 어느 줄에 있는지 짚어 보세요. 줄이 없거나 풀이가 다르면 그 선지는 틀린 말이에요."


def answer_set(answers: List[str]) -> dict:
    """정답만으로 만든 문제지(문제 글 없음) — clinic.build_set 과 같은 모양."""
    qs = [{"no": str(i + 1), "answer": a, "q_text": "", "bogi": "", "options": [], "explanation": "", "hint": BOOK_HINT}
          for i, a in enumerate(answers)]
    return {"questions": qs, "total": len(qs), "written": [], "no_answer": []}
