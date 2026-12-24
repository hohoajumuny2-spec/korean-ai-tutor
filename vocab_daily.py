"""스마트 국어 어휘 — 매일 하는 단어 공부 계산 (2026-12-15, 원장님 요청).

DB 없이 돌아가는 계산만 둔다(따로 시험할 수 있게). DB 읽기 · 쓰기는 vocab_api.py 가 한다.

① 단어장: 중1 ~ 고3 여섯 단계(m1 m2 m3 h1 h2 h3). 기본 단어장은 vocab_bank.json,
   선생님이 엑셀로 더 올린 단어는 단계 끝에 붙는다.
② 매일: 오늘 복습할 단어(최대 REVIEW_CAP) + 새 단어(기본 DAILY_NEW개).
   새 단어는 카드로 먼저 보고 바로 퀴즈. 한 단계를 다 배우면 다음 단계로 넘어간다.
   오늘 계획은 처음 열 때 정해 두고, 다시 열어도 같은 단어가 나온다.
③ 간격 반복(라이트너 상자): 맞히면 한 칸 위로, 틀리면 1칸으로(내일 다시).
   상자별 다음 복습: 1→1일, 2→2일, 3→4일, 4→7일, 5→15일, 6→30일. 5칸 이상이면 '외운 단어'.
   하루에 같은 단어는 처음 답만 센다(틀린 문제를 다시 풀어도 기록은 그대로).
④ 틀린 단어장: 틀린 단어는 따로 모으고, 그 뒤 두 번 연달아 맞히면 빠진다.
   내 단어장(2026-12-24, 학생 요청): 학생이 '모르는 단어'라고 ☆ 체크한 단어를 따로 모은다(stars).
   틀리지 않았어도 담을 수 있고, 학생이 ☆를 꺼야 빠진다. 이미 배운 단어를 체크하면 내일 복습에 다시 나온다.
   문제를 풀 때 '잘 모르겠어요'를 켜고 답하면: 맞혀도 점수만 인정하고 상자는 올리지 않으며(내일 다시),
   그 단어는 내 단어장에 담긴다 — 찍어서 맞힌 단어가 '아는 단어'로 넘어가지 않게.
⑤ 연속 기록 · 배지: 오늘 몫을 다 하면 그날이 '한 날'. 배운 단어 수 · 연속 일수로 배지.
⑥ 개념어(2026-12-19, 원장님 요청): 설의법 · 의인법 · 시점 같은 문학 개념과 품사 · 문장 성분 · 음운 변동 같은
   문법 개념(문학 · 문법을 번갈아). 단계와 따로 concept_bank.json
   한 줄(CONCEPT = 'k')로 두고, 매일 새 단어와 함께 기본 DAILY_CONCEPT개씩 쉬운 것부터 나온다.
   문제는 예시 구절을 보고 개념 고르기(ex) · 설명 → 개념(mw) · 개념 → 설명(wm).
   헷갈려도 둘 다 맞을 수 있는 개념(also)은 서로 보기에 넣지 않는다.
⑦ 문장 분석(2026-12-19, 원장님 요청): 문장 하나를 주고 표시한 부분의 문장 성분 · 품사 · 음운 변동 등을 묻는다
   (analysis_bank.json, ANALYSIS = 's'). 음운 변동처럼 답이 여럿이면 '모두 고르기'(다 맞혀야 정답).
   그 문제의 답이 되는 개념어를 모두 배운 뒤에야 하루 기본 DAILY_ANALYSIS개씩 나온다. 카드는 미리 보여 주지 않는다.
"""
import hashlib
import json
import os
import random
import re
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

LEVELS = ["m1", "m2", "m3", "h1", "h2", "h3"]
LEVEL_NAMES = {"m1": "중1", "m2": "중2", "m3": "중3", "h1": "고1", "h2": "고2", "h3": "고3"}
CONCEPT = "k"                      # 개념어 줄(학생 단계와 따로 간다)
ANALYSIS = "s"                     # 문장 분석 줄(개념어를 배운 만큼 열린다)
SETS = LEVELS + [CONCEPT, ANALYSIS]  # 숙제 · 자동 시험 · 단어장 보기에서 고를 수 있는 묶음
LEVEL_NAMES[CONCEPT] = "개념어"
NAME_TO_LEVEL = {v: k for k, v in LEVEL_NAMES.items()}
NAME_TO_LEVEL["개념"] = CONCEPT
LEVEL_NAMES[ANALYSIS] = "문장 분석"   # 엑셀로는 올리지 않으니 NAME_TO_LEVEL 에는 넣지 않는다
KINDS = ["고유어", "한자어", "관용 표현", "사자성어", "개념어"]
DAILY_CONCEPT = 1
DAILY_CONCEPT_MAX = 3
CONCEPT_ASK = "다음에 해당하는 개념을 고르세요."
DAILY_ANALYSIS = 1
DAILY_ANALYSIS_MAX = 3
MULTI_SEP = "|"                    # '모두 고르기' 답을 이어 보내는 표시

INTERVALS = {1: 1, 2: 2, 3: 4, 4: 7, 5: 15, 6: 30}
TOP_BOX = 6
MASTER_BOX = 5
DAILY_NEW = 5
DAILY_NEW_MIN, DAILY_NEW_MAX = 3, 20
REVIEW_CAP = 15
MISS_CLEAR = 2          # 틀린 단어장에서 빠지려면 연달아 맞힐 횟수
STAR_MAX = 300          # 내 단어장(☆)에 담을 수 있는 단어 수
KEEP_DAYS = 40          # 날짜별 계획은 이만큼만 남긴다(연속 기록은 done_dates 로 따로)
DONE_DATES_MAX = 400
XP_DAY = 20             # 오늘 몫을 다 하면
XP_PERFECT = 10         # 오늘 첫 답을 다 맞히면 더
HW_MAX_WORDS = 50

WORD_BADGES = [(10, "단어 10개"), (50, "단어 50개"), (100, "단어 100개"), (200, "단어 200개"),
               (300, "단어 300개"), (500, "단어 500개")]
STREAK_BADGES = [(3, "3일 연속"), (7, "일주일 연속"), (14, "2주 연속"), (30, "한 달 연속"),
                 (50, "50일 연속"), (100, "100일 연속")]

WORD_MAX, HANJA_MAX, MEANING_MAX, EXAMPLE_MAX = 30, 20, 120, 120


# ── 단어장 ─────────────────────────────────────────────
def load_bank(path: Optional[str] = None, concept_path: Optional[str] = None,
              analysis_path: Optional[str] = None) -> Dict[str, List[dict]]:
    here = os.path.dirname(os.path.abspath(__file__))
    path = path or os.path.join(here, "vocab_bank.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    try:
        with open(concept_path or os.path.join(here, "concept_bank.json"), encoding="utf-8") as f:
            raw[CONCEPT] = json.load(f)
    except (OSError, ValueError):
        raw[CONCEPT] = []
    try:
        with open(analysis_path or os.path.join(here, "analysis_bank.json"), encoding="utf-8") as f:
            raw[ANALYSIS] = json.load(f)
    except (OSError, ValueError):
        raw[ANALYSIS] = []
    return {lv: [dict(w, level=lv) for w in raw.get(lv, [])] for lv in SETS}


def is_concept(w: dict) -> bool:
    return w.get("level") == CONCEPT or w.get("kind") == "개념어"


def is_analysis(w: dict) -> bool:
    return w.get("level") == ANALYSIS or w.get("kind") == "문장 분석"


def merge_custom(base: Dict[str, List[dict]], custom: List[dict]) -> Dict[str, List[dict]]:
    """기본 단어장 뒤에 선생님이 올린 단어를 붙인다(같은 단계의 같은 낱말은 건너뛴다)."""
    out = {lv: list(base.get(lv, [])) for lv in SETS}
    seen = {lv: {w["word"] for w in out[lv]} for lv in SETS}
    for w in sorted(custom, key=lambda x: (str(x.get("created") or ""), str(x.get("id")))):
        lv = w.get("level")
        if lv in out and w.get("word") and w["word"] not in seen[lv]:
            out[lv].append(w)
            seen[lv].add(w["word"])
    return out


def index_bank(bank: Dict[str, List[dict]]) -> Dict[str, dict]:
    return {w["id"]: w for lv in SETS for w in bank.get(lv, [])}


def level_from_grade(grade_key: str) -> str:
    """'중2' → m2, '고3' · '재수·N수' → h3, 초등 · 모름 → m1."""
    g = str(grade_key or "")
    if "재수" in g or "N수" in g:
        return "h3"
    m = re.match(r"^(중|고)([1-6])$", g)
    if not m:
        return "m1"
    n = min(int(m.group(2)), 3)
    return ("m" if m.group(1) == "중" else "h") + str(n)


def level_label(lv: str) -> str:
    return LEVEL_NAMES.get(lv, lv)


# ── 학생 기록 ──────────────────────────────────────────
def new_progress(level: str) -> dict:
    return {"level": level if level in LEVELS else "m1", "words": {}, "days": {},
            "done_dates": [], "best_streak": 0, "total_days": 0, "last_done": ""}


def _d(s: str) -> date:
    return date.fromisoformat(s)


def _iso(d: date) -> str:
    return d.isoformat()


def plan_today(prog: dict, bank: Dict[str, List[dict]], today: str,
               daily_new: int = DAILY_NEW, review_cap: int = REVIEW_CAP,
               daily_concept: int = DAILY_CONCEPT, daily_analysis: int = DAILY_ANALYSIS) -> dict:
    """오늘 할 단어를 정한다. 이미 정했으면 그대로 돌려준다(prog 를 고친다)."""
    days = prog.setdefault("days", {})
    if today in days and "plan" in days[today]:
        return days[today]["plan"]
    idx = index_bank(bank)
    words = prog.setdefault("words", {})
    due = [(w.get("due") or "", int(w.get("box") or 0), wid) for wid, w in words.items()
           if wid in idx and (w.get("due") or "") <= today]
    review = [wid for _, _, wid in sorted(due)][:max(0, review_cap)]
    level_up = ""
    lv = prog.get("level") if prog.get("level") in LEVELS else "m1"
    i = LEVELS.index(lv)
    want = clamp_daily(daily_new)
    while True:
        fresh = [w["id"] for w in bank.get(LEVELS[i], []) if w["id"] not in words]
        if fresh or i + 1 >= len(LEVELS):
            new = fresh[:want]
            break
        i += 1                       # 이 단계를 다 배웠다 → 다음 단계로
        level_up = LEVELS[i]
    if level_up:
        prog["level"] = level_up
    nc = clamp_concept(daily_concept)
    if nc:                           # 개념어는 단계와 따로, 쉬운 것부터 하루 몇 개씩
        new += [w["id"] for w in bank.get(CONCEPT, []) if w["id"] not in words and w["id"] not in new][:nc]
    na = clamp_analysis(daily_analysis)
    if na:                           # 문장 분석은 답이 되는 개념어를 다 배운 것만
        new += [w["id"] for w in analysis_ready(words, bank) if w["id"] not in new][:na]
    plan = {"new": new, "review": review, "level_up": level_up}
    days[today] = {"plan": plan, "answered": {}, "done": False}
    _prune_days(prog, today)
    return plan


def clamp_daily(n) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = DAILY_NEW
    return max(DAILY_NEW_MIN, min(DAILY_NEW_MAX, n))


def clamp_concept(n) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = DAILY_CONCEPT
    return max(0, min(DAILY_CONCEPT_MAX, n))


def clamp_analysis(n) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = DAILY_ANALYSIS
    return max(0, min(DAILY_ANALYSIS_MAX, n))


def analysis_ready(words: dict, bank: Dict[str, List[dict]]) -> List[dict]:
    """아직 안 푼 문장 분석 가운데, 답이 되는 개념어(needs)를 모두 배운 것(문제집 순서대로)."""
    cid = {w.get("word"): w["id"] for w in bank.get(CONCEPT, [])}
    out = []
    for w in bank.get(ANALYSIS, []):
        need = w.get("needs") or w.get("answer") or []
        if w["id"] not in words and all(cid.get(n) in words for n in need):
            out.append(w)
    return out


def _prune_days(prog: dict, today: str):
    cut = _iso(_d(today) - timedelta(days=KEEP_DAYS))
    for k in [k for k in prog.get("days", {}) if k < cut]:
        del prog["days"][k]


def _seed(*parts) -> int:
    return int(hashlib.md5("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12], 16)


def blank_example(example: str) -> str:
    return re.sub(r"\{[^{}]*\}", "(      )", example or "", count=1)


def plain_example(example: str) -> str:
    return (example or "").replace("{", "").replace("}", "")


def has_blank(w: dict) -> bool:
    return bool(re.search(r"\{[^{}]+\}", w.get("example") or ""))


def has_sample(w: dict) -> bool:
    """개념어의 예시 구절(낱말을 { }로 감싸지 않은 것)이 있나."""
    return is_concept(w) and bool((w.get("example") or "").strip())


def expected(w: dict, qtype: str) -> str:
    if is_analysis(w):
        return " · ".join(w.get("answer") or [])
    return w.get("meaning", "") if qtype == "wm" else w.get("word", "")


def _analysis_question(w: dict, bank: Dict[str, List[dict]], rnd: random.Random) -> dict:
    """문장 분석: 같은 묶음(문장 성분이면 문장 성분끼리)에서 보기를 만든다.
    답이 하나면 보기 4개, 여럿이면(음운 변동) 답 + 3개 이상, 적어도 5개."""
    ans = list(w.get("answer") or [])
    names = [x["word"] for x in bank.get(CONCEPT, []) if x.get("grp") == w.get("topic") and x.get("word") not in ans]
    names = sorted(set(names))
    rnd.shuffle(names)
    multi = bool(w.get("multi")) or len(ans) > 1
    total = max(5, len(ans) + 3) if multi else 4
    choices = ans + names[:max(0, total - len(ans))]
    rnd.shuffle(choices)
    return {"id": w["id"], "type": "an", "choices": choices, "multi": multi,
            "ask": w.get("ask") or "알맞은 것을 고르세요.", "prompt": w.get("prompt") or w.get("sentence", ""),
            "topic": w.get("topic", "")}


def _concept_pools(w: dict, bank: Dict[str, List[dict]]) -> List[List[dict]]:
    """개념어 보기: 같은 묶음(시점끼리, 높임끼리, 품사끼리 …) → 같은 분류 → 모든 개념어. 함께 맞을 수 있는 개념은 뺀다.
    같은 묶음이 둘 이상 있으면 그 묶음 안에서만 고른다(보기가 3개가 되어도). 다른 묶음에서 빌려 오면
    '할머니께서 들어오신다'(주체 높임)에 '현재 시제'가 보기로 나오는 것처럼 둘 다 맞는 보기가 생길 수 있어서."""
    also = set(w.get("also") or [])
    allc = [x for x in bank.get(CONCEPT, []) if x["id"] != w["id"] and x.get("word") not in also
            and w.get("word") not in (x.get("also") or [])]
    grp = [x for x in allc if w.get("grp") and x.get("grp") == w.get("grp")]
    if len(grp) >= 2:
        return [grp]
    return [grp, [x for x in allc if w.get("cat") and x.get("cat") == w.get("cat")], allc]


def _distractors(w: dict, qtype: str, bank: Dict[str, List[dict]], rnd: random.Random, n: int = 3) -> List[str]:
    key = "meaning" if qtype == "wm" else "word"
    right = expected(w, qtype)
    if is_concept(w):
        pools = _concept_pools(w, bank)
    else:
        lv = w.get("level") if w.get("level") in LEVELS else "m1"
        same_level = [x for x in bank.get(lv, []) if x["id"] != w["id"]]
        pools = [[x for x in same_level if x.get("kind") == w.get("kind")], same_level,
                 [x for l in LEVELS for x in bank.get(l, []) if x["id"] != w["id"]]]
    out: List[str] = []
    for pool in pools:
        cand = [x[key] for x in pool if x.get(key) and x[key] != right
                and x.get("meaning") != w.get("meaning") and x.get("word") != w.get("word")]
        cand = sorted(set(cand) - set(out))
        rnd.shuffle(cand)
        out.extend(cand[:n - len(out)])
        if len(out) >= n:
            break
    return out


_JOSA_TAIL = re.compile(r"(으로|에서|을|를|이|가|은|는|에|의|로|도|과|와|하다|되다|다)$")


def _word_keys(word: str) -> List[str]:
    """뜻풀이에 나오면 답이 보이는 낱말 조각: 낱말을 이루는 말(조사 · '-다'를 뗀 두 글자 이상)."""
    keys = []
    for t in re.findall(r"[가-힣]+", word or ""):
        k = _JOSA_TAIL.sub("", t)
        if len(k) >= 2 and k not in keys:
            keys.append(k)
    return keys


def _key_re(k: str):
    # 다른 낱말 한가운데 든 것('원인과'의 '인과')은 빼고, 낱말 첫머리에 나올 때만 본다
    return re.compile(r"(?<![가-힣])" + re.escape(k))


def meaning_leaks(w: dict) -> bool:
    """뜻풀이에 그 낱말이 그대로 들어 있나 ('비위를 맞추다' → '…비위를 잘 맞추어 주다').
    그러면 뜻 ↔ 낱말 문제는 보기만 봐도 답이 보인다 (2026-12-21, 원장님 제보).
    개념어는 같은 묶음 보기가 모두 같은 말('시점', '형태소')을 달고 있어 답이 보이지 않으므로 뺀다."""
    if is_concept(w) or is_analysis(w):
        return False
    m = w.get("meaning") or ""
    return any(_key_re(k).search(m) for k in _word_keys(w.get("word", "")))


def masked_meaning(w: dict) -> str:
    m = w.get("meaning") or ""
    for k in sorted(_word_keys(w.get("word", "")), key=len, reverse=True):
        m = _key_re(k).sub("○" * len(k), m)
    return m


def make_question(w: dict, bank: Dict[str, List[dict]], seed_key: str, qtype: str = "") -> dict:
    """보기 네 개짜리 문제 하나. 답은 넣지 않는다(채점은 서버에서)."""
    rnd = random.Random(_seed(w["id"], seed_key))
    if is_analysis(w):
        return _analysis_question(w, bank, rnd)
    if not qtype:
        if is_concept(w):
            types = ["mw", "wm"] + (["ex", "ex"] if has_sample(w) else [])
        else:
            types = ["mw", "wm"] + (["blank"] if has_blank(w) else [])
        qtype = types[rnd.randrange(len(types))]
    if qtype == "blank" and not has_blank(w):
        qtype = "mw"
    if qtype == "ex" and not has_sample(w):
        qtype = "mw"
    leak = qtype in ("mw", "wm") and meaning_leaks(w)
    if leak:
        # 뜻풀이에 낱말이 들어 있으면: 예문 빈칸 문제로, 예문이 없으면 그 부분을 ○○로 가린 '뜻 → 낱말'로.
        # ('낱말 → 뜻'은 가려도 ○○가 든 보기 하나가 답이라 쓰지 않는다)
        qtype = "blank" if has_blank(w) else "mw"
    choices = _distractors(w, qtype, bank, rnd) + [expected(w, qtype)]
    rnd.shuffle(choices)
    q = {"id": w["id"], "type": qtype, "choices": choices}
    if qtype == "mw":
        q.update(ask="설명에 맞는 개념을 고르세요." if is_concept(w) else "뜻에 맞는 낱말을 고르세요.",
                 prompt=masked_meaning(w) if leak else w.get("meaning", ""))
    elif qtype == "wm":
        q.update(ask="이 개념의 설명을 고르세요." if is_concept(w) else "이 낱말의 뜻을 고르세요.",
                 prompt=w.get("word", ""), hanja=w.get("hanja", ""))
    elif qtype == "ex":
        q.update(ask=w.get("ask") or CONCEPT_ASK, prompt=plain_example(w.get("example", "")))
    else:
        q.update(ask="빈칸에 들어갈 낱말(기본형)을 고르세요.", prompt=blank_example(w.get("example", "")))
    return q


def card(w: dict) -> dict:
    c = {"id": w["id"], "word": w.get("word", ""), "hanja": w.get("hanja", ""), "kind": w.get("kind", ""),
         "meaning": w.get("meaning", ""), "example": w.get("example", ""), "level": level_label(w.get("level", ""))}
    if is_concept(w):
        c.update(concept=True, level="개념어", kind=w.get("cat") or "개념어")
    if is_analysis(w):
        c.update(analysis=True, level="문장 분석", kind=w.get("topic") or "문장 분석",
                 example=w.get("prompt") or w.get("sentence", ""), answer=list(w.get("answer") or []))
    return c


def today_questions(plan: dict, bank: Dict[str, List[dict]], today: str) -> List[dict]:
    """새 단어는 '뜻 → 낱말'이나 '빈칸'으로(방금 카드로 봤으니), 복습은 세 가지를 돌려 가며."""
    idx = index_bank(bank)
    out = []
    for wid in plan.get("new", []):
        w = idx.get(wid)
        if w:
            if is_concept(w):
                t = "ex" if has_sample(w) else "mw"      # 개념어는 예시를 보고 개념 고르기부터
            else:
                t = "blank" if has_blank(w) and _seed(wid, today) % 2 else "mw"
            out.append(make_question(w, bank, today, t))
    rev = [make_question(idx[wid], bank, today) for wid in plan.get("review", []) if wid in idx]
    random.Random(_seed("review", today)).shuffle(rev)
    return out + rev


def grade(w: dict, qtype: str, choice: str) -> bool:
    if is_analysis(w):               # 모두 고르기는 순서와 상관없이, 빠짐도 더함도 없어야 정답
        got = {c.strip() for c in str(choice or "").split(MULTI_SEP) if c.strip()}
        return bool(got) and got == set(w.get("answer") or [])
    return str(choice or "").strip() == expected(w, qtype if qtype in ("mw", "wm", "blank", "ex") else "mw").strip()


# ── 답 반영 ────────────────────────────────────────────
def apply_srs(prog: dict, wid: str, correct: bool, today: str) -> dict:
    """간격 반복 상자를 옮긴다."""
    w = prog.setdefault("words", {}).setdefault(wid, {"box": 0, "right": 0, "wrong": 0})
    box = int(w.get("box") or 0)
    if correct:
        box = min(TOP_BOX, box + 1)
        w["right"] = int(w.get("right") or 0) + 1
        w["ok_run"] = int(w.get("ok_run") or 0) + 1
        if w.get("miss") and w["ok_run"] >= MISS_CLEAR:
            w["miss"] = False
    else:
        box = 1
        w["wrong"] = int(w.get("wrong") or 0) + 1
        w["miss"] = True
        w["ok_run"] = 0
    w["box"] = box
    w["due"] = _iso(_d(today) + timedelta(days=INTERVALS[box]))
    w["last"] = today
    return w


def _pull_tomorrow(w: dict, today: str):
    """복습 날을 내일로 당긴다(이미 내일이거나 더 이르면 그대로). 상자는 건드리지 않는다."""
    tomorrow = _iso(_d(today) + timedelta(days=1))
    if not w.get("due") or w["due"] > tomorrow:
        w["due"] = tomorrow


def apply_unsure(prog: dict, wid: str, today: str) -> dict:
    """'잘 모르겠어요'를 켜고 맞힌 답: 상자는 올리지 않고(처음 보는 단어만 1칸) 내일 다시, 내 단어장에 담는다."""
    w = prog.setdefault("words", {}).setdefault(wid, {"box": 0, "right": 0, "wrong": 0})
    w["box"] = max(1, int(w.get("box") or 0))
    w["due"] = _iso(_d(today) + timedelta(days=1))
    w["last"] = today
    w["unsure"] = int(w.get("unsure") or 0) + 1
    w["ok_run"] = 0
    set_star(prog, wid, True, today)
    return w


def set_star(prog: dict, wid: str, on: bool, today: str) -> dict:
    """내 단어장(☆)에 담거나 뺀다. 이미 배운 단어를 담으면 내일 복습에 다시 나온다. 꽉 차면 full=True."""
    stars = prog.get("stars")
    if not isinstance(stars, dict):
        stars = prog["stars"] = {}
    if not on:
        stars.pop(wid, None)
        return {"on": False, "full": False}
    if wid not in stars:
        if len(stars) >= STAR_MAX:
            return {"on": False, "full": True}
        stars[wid] = today
        w = (prog.get("words") or {}).get(wid)
        if w and int(w.get("box") or 0) >= 1:
            _pull_tomorrow(w, today)
    return {"on": True, "full": False}


def star_ids(prog: dict, idx: Optional[Dict[str, dict]] = None) -> List[str]:
    """☆ 체크한 단어 id — 새로 담은 것부터. idx 를 주면 단어장에 있는 것만."""
    stars = prog.get("stars") if isinstance(prog.get("stars"), dict) else {}
    rows = sorted(stars.items(), key=lambda kv: (str(kv[1] or ""), kv[0]), reverse=True)
    return [wid for wid, _ in rows if idx is None or wid in idx]


def star_list(prog: dict, bank: Dict[str, List[dict]]) -> List[dict]:
    idx = index_bank(bank)
    words = prog.get("words") or {}
    out = []
    for wid in star_ids(prog, idx):
        w = words.get(wid) or {}
        out.append({**card(idx[wid]), "star": True, "wrong": int(w.get("wrong") or 0),
                    "ok_run": int(w.get("ok_run") or 0), "learned": wid in words})
    return out


def answer_daily(prog: dict, wid: str, correct: bool, today: str, unsure: bool = False) -> dict:
    """오늘 계획에 든 단어의 답. 하루 처음 답만 센다. 오늘 몫을 다 하면 just_done=True.
    unsure(잘 모르겠어요)를 켜고 맞히면 맞은 것으로 세되 상자는 올리지 않는다. 틀리면 평소대로 + 내 단어장."""
    day = prog.setdefault("days", {}).get(today)
    if not day:
        return {"counted": False, "just_done": False}
    plan_ids = day["plan"].get("new", []) + day["plan"].get("review", [])
    answered = day.setdefault("answered", {})
    if wid not in plan_ids or wid in answered:
        return {"counted": False, "just_done": False}
    answered[wid] = bool(correct)
    if unsure and correct:
        apply_unsure(prog, wid, today)
    else:
        apply_srs(prog, wid, correct, today)
        if unsure:
            set_star(prog, wid, True, today)
    just_done = False
    if not day.get("done") and all(i in answered for i in plan_ids):
        day["done"] = True
        just_done = True
        mark_done(prog, today)
    return {"counted": True, "just_done": just_done,
            "perfect": just_done and all(answered.get(i) for i in plan_ids)}


def mark_done(prog: dict, today: str):
    dd = prog.setdefault("done_dates", [])
    if today not in dd:
        dd.append(today)
        dd.sort()
        del dd[:-DONE_DATES_MAX]
        prog["total_days"] = int(prog.get("total_days") or 0) + 1
    prog["last_done"] = today
    prog["best_streak"] = max(int(prog.get("best_streak") or 0), streak(prog, today))


def answer_practice(prog: dict, wid: str, correct: bool, today: str, unsure: bool = False) -> dict:
    """내 단어장 연습: 상자는 그대로, 연달아 맞히면 틀린 단어장에서 뺀다(☆는 학생이 꺼야 빠진다).
    '잘 모르겠어요'를 켜고 맞힌 답은 연달아 맞힌 횟수로 세지 않는다."""
    if unsure:
        set_star(prog, wid, True, today)
    w = prog.setdefault("words", {}).get(wid)
    if not w:
        return {"cleared": False}
    if correct and unsure:
        w["ok_run"] = 0
        return {"cleared": False}
    if correct:
        w["ok_run"] = int(w.get("ok_run") or 0) + 1
        if w.get("miss") and w["ok_run"] >= MISS_CLEAR:
            w["miss"] = False
            return {"cleared": True}
    else:
        w["ok_run"] = 0
        w["miss"] = True
    return {"cleared": False}


def answer_homework(prog: dict, wid: str, correct: bool, today: str, unsure: bool = False):
    """숙제에서 틀린 단어는 틀린 단어장 · 내일 복습으로. 맞힌 단어는 처음 보는 것만 1칸에 넣는다.
    '잘 모르겠어요'를 켠 문제는 맞혀도 내 단어장에 담고 내일 다시 나온다."""
    w = prog.setdefault("words", {}).get(wid)
    if not correct:
        apply_srs(prog, wid, False, today)
        if unsure:
            set_star(prog, wid, True, today)
    elif unsure:
        apply_unsure(prog, wid, today)
    elif w is None:
        apply_srs(prog, wid, True, today)


def streak(prog: dict, today: str) -> int:
    """오늘(또는 어제)까지 이어진 연속 일수."""
    dd = set(prog.get("done_dates") or [])
    d = _d(today)
    if _iso(d) not in dd:
        d -= timedelta(days=1)
    n = 0
    while _iso(d) in dd:
        n += 1
        d -= timedelta(days=1)
    return n


def badges(learned: int, best: int) -> List[dict]:
    """배운 단어 수(바로 늘어서 힘이 난다) · 최고 연속 일수로 받는 배지."""
    out = [{"kind": "words", "label": label, "goal": n, "got": learned >= n} for n, label in WORD_BADGES]
    out += [{"kind": "streak", "label": label, "goal": n, "got": best >= n} for n, label in STREAK_BADGES]
    return out


def summary(prog: dict, bank: Dict[str, List[dict]], today: str) -> dict:
    words = prog.get("words") or {}
    idx = index_bank(bank)
    lv = prog.get("level") if prog.get("level") in LEVELS else "m1"
    in_level = [w["id"] for w in bank.get(lv, [])]
    learned_level = sum(1 for i in in_level if i in words)
    mastered = sum(1 for i, w in words.items() if i in idx and int(w.get("box") or 0) >= MASTER_BOX)
    learned = sum(1 for i in words if i in idx)
    cur = streak(prog, today)
    best = max(int(prog.get("best_streak") or 0), cur)
    day = (prog.get("days") or {}).get(today) or {}
    plan = day.get("plan") or {}
    total_today = len(plan.get("new", [])) + len(plan.get("review", []))
    return {
        "level": lv, "level_name": level_label(lv),
        "level_total": len(in_level), "level_learned": learned_level,
        "learned": learned, "mastered": mastered,
        "misses": sum(1 for i, w in words.items() if i in idx and w.get("miss")),
        "stars": len(star_ids(prog, idx)),
        "book": len({i for i, w in words.items() if i in idx and w.get("miss")} | set(star_ids(prog, idx))),
        "streak": cur, "best_streak": best, "total_days": int(prog.get("total_days") or 0),
        "today_done": bool(day.get("done")), "today_total": total_today,
        "today_answered": len(day.get("answered") or {}),
        "week": [{"date": _iso(_d(today) - timedelta(days=k)),
                  "done": _iso(_d(today) - timedelta(days=k)) in set(prog.get("done_dates") or [])}
                 for k in range(6, -1, -1)],
        "badges": badges(learned, best),
    }


def miss_list(prog: dict, bank: Dict[str, List[dict]]) -> List[dict]:
    idx = index_bank(bank)
    rows = [(w.get("last") or "", wid, w) for wid, w in (prog.get("words") or {}).items()
            if w.get("miss") and wid in idx]
    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    stars = prog.get("stars") if isinstance(prog.get("stars"), dict) else {}
    return [{**card(idx[wid]), "wrong": int(w.get("wrong") or 0), "ok_run": int(w.get("ok_run") or 0),
             "star": wid in stars} for _, wid, w in rows]


# ── 숙제 ───────────────────────────────────────────────
def hw_word_ids(hw: dict, bank: Dict[str, List[dict]]) -> List[str]:
    """숙제 범위: 단계의 몇 번째부터 몇 번째 단어까지(1부터 센다). 자동 시험은 단어가 정해져 온다."""
    if hw.get("ids"):
        idx = index_bank(bank)
        return [i for i in hw["ids"] if i in idx][:HW_MAX_WORDS]
    lv = hw.get("level") if hw.get("level") in SETS else "m1"
    words = bank.get(lv, [])
    a = max(1, int(hw.get("start") or 1))
    b = min(len(words), int(hw.get("end") or a), a + HW_MAX_WORDS - 1)
    return [w["id"] for w in words[a - 1:b]]


def hw_questions(hw: dict, bank: Dict[str, List[dict]], seed_key: str) -> List[dict]:
    idx = index_bank(bank)
    qs = [make_question(idx[i], bank, f"hw|{hw.get('id')}|{seed_key}") for i in hw_word_ids(hw, bank)]
    random.Random(_seed("hw", hw.get("id"), seed_key)).shuffle(qs)
    return qs


# ── 엑셀로 올린 단어 ───────────────────────────────────
HEADERS = {"레벨": "level", "단계": "level", "학년": "level", "단어": "word", "낱말": "word", "어휘": "word",
           "한자": "hanja", "종류": "kind", "뜻": "meaning", "의미": "meaning", "예문": "example"}


def wrap_example(example: str, word: str) -> str:
    """예문에 {…} 표시가 없으면 낱말이 들어간 자리를 찾아 감싼다(못 찾으면 그대로)."""
    ex = str(example or "").strip()
    if not ex or "{" in ex:
        return ex
    stem = word[:-1] if word.endswith("다") and len(word) > 2 else word
    for key in (stem, word[:2]):
        if not key:
            continue
        i = ex.find(key)
        if i >= 0:
            j = i + len(key)
            while j < len(ex) and not ex[j].isspace() and ex[j] not in ".,!?\"'”’)":
                j += 1
            return ex[:i] + "{" + ex[i:j] + "}" + ex[j:]
    return ex


def parse_rows(rows: List[Tuple]) -> Tuple[List[dict], List[str]]:
    """첫 줄은 제목 줄(레벨 · 단어 · 한자 · 종류 · 뜻 · 예문). 고친 줄 목록과 건너뛴 이유를 돌려준다."""
    if not rows:
        return [], ["빈 파일입니다."]
    head = [HEADERS.get(re.sub(r"\s+", "", str(c or "")), "") for c in rows[0]]
    if "word" not in head or "meaning" not in head:
        return [], ["첫 줄에 '단어'와 '뜻' 칸이 있어야 합니다."]
    items, errors = [], []
    for n, row in enumerate(rows[1:], start=2):
        v = {k: str(row[i]).strip() if i < len(row) and row[i] is not None else "" for i, k in enumerate(head) if k}
        if not any(v.values()):
            continue
        word, meaning = v.get("word", "")[:WORD_MAX], v.get("meaning", "")[:MEANING_MAX]
        lv_text = re.sub(r"\s+", "", v.get("level", ""))
        lv = NAME_TO_LEVEL.get(lv_text) or (lv_text if lv_text in SETS else "")
        if not word or not meaning:
            errors.append(f"{n}번째 줄: 단어와 뜻을 모두 적어 주세요.")
            continue
        if not lv:
            errors.append(f"{n}번째 줄({word}): 레벨은 중1 ~ 고3 · 개념어 중 하나로 적어 주세요.")
            continue
        kind = v.get("kind", "")
        if lv == ANALYSIS:
            errors.append(f"{n}번째 줄({word}): 문장 분석 문제는 엑셀로 올리지 않습니다.")
            continue
        if lv == CONCEPT:                # 개념어의 예문은 낱말이 안 들어간 예시 구절이라 감싸지 않는다
            items.append({"level": lv, "word": word, "hanja": v.get("hanja", "")[:HANJA_MAX], "kind": "개념어",
                          "meaning": meaning, "example": v.get("example", "")[:EXAMPLE_MAX]})
            continue
        if kind not in KINDS or kind == "개념어":
            kind = "한자어" if v.get("hanja") else "고유어"
        items.append({"level": lv, "word": word, "hanja": v.get("hanja", "")[:HANJA_MAX], "kind": kind,
                      "meaning": meaning, "example": wrap_example(v.get("example", ""), word)[:EXAMPLE_MAX]})
    return items, errors


# ── 주간 자동 시험 ─────────────────────────────────────
#   원장님이 반마다 한 번만 정해 두면(단계 · 시작 번호 · 하루 단어 수 · 요일),
#   그 요일마다 시험이 저절로 나온다. 날마다 다음 단어로 넘어가고,
#   복습 요일에는 그 주에 나온 단어를 모아 한 번 더 본다.
#   시험 자체는 저장하지 않고 계획과 날짜로 매번 똑같이 다시 만든다.
WEEKDAYS = "월화수목금토일"
AUTO_DAYS = [0, 1, 2, 3, 4]      # 월~금
AUTO_REVIEW_DAY = 5              # 토
AUTO_PER_DAY = 10
AUTO_PER_DAY_MAX = 20
AUTO_SEP = "@"
AUTO_REVIEW_MAX = 30           # 복습 시험은 많아도 이만큼만(그 주 단어에서 고르게 뽑는다)


def auto_plan(v: dict) -> dict:
    """저장된 값을 고르게 맞춘다(잘못된 값은 기본값으로)."""
    days = sorted({int(x) for x in (v.get("days") or AUTO_DAYS) if str(x).lstrip("-").isdigit() and 0 <= int(x) <= 6})
    rd = v.get("review_day", AUTO_REVIEW_DAY)
    rd = int(rd) if str(rd).lstrip("-").isdigit() and -1 <= int(rd) <= 6 else AUTO_REVIEW_DAY
    per = int(v.get("per_day") or AUTO_PER_DAY)
    return {**v, "level": v.get("level") if v.get("level") in SETS else "m1",
            "start": max(1, int(v.get("start") or 1)),
            "per_day": max(3, min(AUTO_PER_DAY_MAX, per)),
            "days": [d for d in days if d != rd] or ([0] if rd != 0 else [1]),
            "review_day": rd, "start_date": str(v.get("start_date") or "")[:10]}


def _auto_sequence(plan: dict, bank: Dict[str, List[dict]]) -> List[str]:
    """정한 단계의 시작 번호부터, 다 쓰면 다음 단계로 이어지는 단어 순서."""
    lv = plan["level"]
    seq = [w["id"] for w in bank.get(lv, [])[plan["start"] - 1:]]
    if lv in LEVELS:                 # 개념어 줄은 다음 단계로 잇지 않는다
        for nxt in LEVELS[LEVELS.index(lv) + 1:]:
            seq += [w["id"] for w in bank.get(nxt, [])]
    return seq


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def auto_daily_index(plan: dict, d: date) -> int:
    """start_date 부터 d 전날까지 매일 시험이 몇 번 있었나 = 오늘 시험이 몇 번째 묶음인가."""
    plan = auto_plan(plan)
    s = _d(plan["start_date"]) if plan.get("start_date") else d
    if d <= s:
        return 0
    days = set(plan["days"])
    weeks, rest = divmod((d - s).days, 7)
    n = weeks * len(days)
    n += sum(1 for k in range(rest) if (s + timedelta(days=k)).weekday() in days)
    return n


def auto_test(plan: dict, bank: Dict[str, List[dict]], day: str) -> Optional[dict]:
    """그날 시험(없으면 None). kind 는 daily(새 단어) 또는 review(그 주 복습)."""
    plan = auto_plan(plan)
    d = _d(day)
    if plan.get("start_date") and d < _d(plan["start_date"]):
        return None
    seq = _auto_sequence(plan, bank)
    if not seq:
        return None
    per = plan["per_day"]
    idx = index_bank(bank)

    def chunk(k: int) -> List[str]:
        a = (k * per) % len(seq)
        return (seq + seq)[a:a + min(per, len(seq))]

    wd = d.weekday()
    label = f"{d.month}/{d.day}({WEEKDAYS[wd]})"
    if wd == plan["review_day"]:
        ids: List[str] = []
        mon = _monday(d)
        for k in range((d - mon).days):
            dd = mon + timedelta(days=k)
            if dd.weekday() in plan["days"] and not (plan.get("start_date") and dd < _d(plan["start_date"])):
                ids += [i for i in chunk(auto_daily_index(plan, dd)) if i not in ids]
        if not ids:
            return None
        if len(ids) > AUTO_REVIEW_MAX:
            ids = sorted(random.Random(_seed("auto-review", plan.get("id"), day)).sample(ids, AUTO_REVIEW_MAX),
                         key=ids.index)
        kind, title = "review", f"{label} 이번 주 복습 시험"
    elif wd in plan["days"]:
        ids = chunk(auto_daily_index(plan, d))
        first = idx.get(ids[0], {})
        kind, title = "daily", f"{label} 어휘 시험"
        if first:
            lv = next((k for k in SETS if any(w["id"] == ids[0] for w in bank.get(k, []))), plan["level"])
            nums = [n for n, w in enumerate(bank.get(lv, []), 1) if w["id"] in ids]
            if nums:
                title += f" · {level_label(lv)} {nums[0]}~{nums[-1]}번"
    else:
        return None
    return {"id": f"{plan.get('id', '')}{AUTO_SEP}{day}", "plan_id": plan.get("id", ""), "date": day,
            "kind": kind, "title": title, "ids": ids, "auto": True,
            "target_classes": plan.get("target_classes") or [],
            "pass_score": int(plan.get("pass_score") or 80), "due": day,
            "level": plan["level"], "start": 1, "end": 1, "created": day}


def auto_week(plan: dict, bank: Dict[str, List[dict]], today: str) -> List[dict]:
    """이번 주 월요일부터 오늘까지 나온 시험."""
    t = _d(today)
    out = []
    for k in range(t.weekday() + 1):
        x = auto_test(plan, bank, _iso(_monday(t) + timedelta(days=k)))
        if x:
            out.append(x)
    return out


def auto_schedule(plan: dict, bank: Dict[str, List[dict]], today: str) -> List[dict]:
    """이번 주 월~일 일정(관리자 화면 미리 보기용)."""
    t = _d(today)
    out = []
    for k in range(7):
        day = _iso(_monday(t) + timedelta(days=k))
        x = auto_test(plan, bank, day)
        out.append({"date": day, "weekday": WEEKDAYS[k], "title": x["title"] if x else "",
                    "kind": x["kind"] if x else "", "count": len(x["ids"]) if x else 0,
                    "id": x["id"] if x else ""})
    return out


def split_auto_id(test_id: str) -> Tuple[str, str]:
    """'계획id@2026-12-15' → (계획id, 날짜). 자동 시험이 아니면 ('', '')."""
    if AUTO_SEP not in str(test_id):
        return "", ""
    pid, day = str(test_id).rsplit(AUTO_SEP, 1)
    return (pid, day) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ("", "")
