"""채점 직후 피드백 — 상위 몇 % · 맞혔어야 할 문제 (2026-12-19, 원장님 요청).

"몇 명 중 몇 등"이 아니라 "이 점수면 상위 약 ○%"를 보여 주고,
점수를 올리려면 맞혔어야 할 문제(틀린 것 중 다른 학생들이 많이 맞힌 것)를 알려 준다.

같은 과제를 낸 우리 학원 학생들의 '처음 낸 기록'(first_*)으로 센다 — 답을 고쳐 다시 낸 점수로 세면
다들 높아져 비교가 흐려지니까. 낸 학생이 MIN_PEERS 명보다 적으면 %는 보여 주지 않는다(정확하지 않아서).
계산만 한다(DB 없이 시험할 수 있게). 기록 읽기는 main.py 가 한다.
"""
import math
from typing import Dict, Iterable, List, Optional

MIN_PEERS = 5          # 나 말고 이만큼은 내야 상위 % · 정답률을 보여 준다
SHOULD_RATE = 50       # 다른 학생 이 % 넘게 맞힌 문제만 '맞혔어야 할 문제'로
SHOULD_MAX = 3


def _nums(v) -> List[int]:
    out = []
    for x in list(v or []):
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            pass
    return out


def peer_rows(reports: Iterable[dict], me: str, skip=lambda n: False) -> List[dict]:
    """같은 과제 '과제 제출' 기록들 → [{percent, wrongs}] (나 · 체험 계정 빼고, 처음 낸 기록 기준)."""
    rows = []
    seen = set()
    for r in reports:
        n = str(r.get("student_name") or "").strip()
        if not n or n == me or n in seen or skip(n) or r.get("type") != "과제 제출":
            continue
        has_first = "first_percent" in r and r.get("first_percent") not in ("", None)
        try:
            p = float(r.get("first_percent") if has_first else r.get("percent"))
        except (TypeError, ValueError):
            continue
        seen.add(n)
        rows.append({"percent": p, "wrongs": set(_nums(r.get("first_wrongs") if "first_wrongs" in r else r.get("wrongs")))})
    return rows


def top_percent(mine: float, peers: List[float]) -> Optional[int]:
    """나보다 점수가 높은 사람 수로 '상위 약 ○%'. 5% 단위로 올림(1~100). 비교할 사람이 적으면 None."""
    if len(peers) < MIN_PEERS:
        return None
    better = sum(1 for p in peers if p > mine)
    raw = (better + 1) / (len(peers) + 1) * 100
    return max(1, min(100, int(math.ceil(raw / 5.0) * 5)))


def build(scored: List[int], wrongs: List[int], peers: List[dict]) -> Dict:
    """scored: 채점한 문항 번호들 · wrongs: 내가 틀린 번호 · peers: peer_rows 결과."""
    total = len(scored)
    wrongs = [n for n in _nums(wrongs) if n in set(scored)]
    mine = round((total - len(wrongs)) / total * 100) if total else 0
    out = {"peers": len(peers), "min_peers": MIN_PEERS, "top": None, "rates": {}, "should": [],
           "if_percent": None, "if_top": None}
    if len(peers) < MIN_PEERS or not total:
        return out
    pp = [r["percent"] for r in peers]
    out["top"] = top_percent(mine, pp)
    rates = {n: round(sum(1 for r in peers if n not in r["wrongs"]) / len(peers) * 100) for n in wrongs}
    out["rates"] = {str(n): v for n, v in rates.items()}
    should = sorted([n for n in wrongs if rates[n] >= SHOULD_RATE], key=lambda n: (-rates[n], n))[:SHOULD_MAX]
    out["should"] = [{"n": n, "rate": rates[n]} for n in should]
    if should:
        better = round((total - len(wrongs) + len(should)) / total * 100)
        out["if_percent"] = better
        out["if_top"] = top_percent(better, pp)
    return out


def hint_prompt(question: str, guide: str = "") -> str:
    """틀린 문제 힌트 — 정답은 말하지 않고 어디를 다시 볼지만. 학생 이름은 넣지 않는다."""
    return f"""너는 로지에듀 국어 학원의 다정한 선생님이다. 학생이 이 문제를 틀렸다.
정답(몇 번인지 · 답 단어)은 절대 말하지 말고, 지문이나 보기에서 어디를 다시 읽어야 하는지,
무엇을 따져 보면 되는지 힌트만 2~4줄로 준다. 말투는 다정한 반말(~해, ~봐).
사진만 있고 문제가 여러 개 보이면 어느 문제인지 먼저 물어본다.

[원장님 답변 원칙]
{guide or '(없음)'}

[문제]
{question or '(문제 글이 없다 — 함께 보낸 사진 속 문제를 본다)'}"""
