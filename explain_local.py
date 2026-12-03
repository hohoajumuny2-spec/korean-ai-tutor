"""해설지 PDF 를 AI 없이 바로 읽기 (2026-12-03 원장님: 시험지를 올리면 정답이 알아서 채워지던 것이 느려졌다).

문제 공장에서 뽑은 시험지처럼 정답 · 해설이 일정한 모양이면 프로그램이 직접 읽는다. 1초 안에 끝나고 돈이 들지 않는다.

    정답 및 해설
    1 ④ 2 ② 3 ⑤ …            ← 정답표(있으면 해설의 정답과 맞춰 본다)
    1. 정답 ④
    [개념 혼동] 해설 글 …      ← [유형]은 있을 때만

예전에는 이 글 전체(30문항이면 8천 자쯤)를 AI 가 한 글자씩 다시 써서 돌려주느라 1~2분이 걸렸고,
AI 가 느린 날은 시간 제한에 걸려 실패했다. 모양이 맞지 않거나 스캔 PDF 이면 빈 결과를 돌려주고, 그때는 예전처럼 AI 가 읽는다.
"""
import re
from typing import Dict, List, Optional

CIRCLED = "①②③④⑤"
HEAD_RE = re.compile(r"정\s*답\s*(?:과|및|와|·|&)?\s*해\s*설|빠른\s*정답|해\s*설\s*편")
# '3. 정답 ④' 한 줄, 또는 '3.' 다음 줄에 '정답 ④'
ONE_LINE_RE = re.compile(r"^(\d{1,3})\s*[.)]\s*정답\s*[:：]?\s*(\S.*)$")
NUM_ONLY_RE = re.compile(r"^(\d{1,3})\s*[.)]$")
ANS_ONLY_RE = re.compile(r"^정답\s*[:：]?\s*(\S.*)$")
TAG_RE = re.compile(r"^\[([^\]\n]{1,30})\]\s*")
HEADER_ZONE, FOOTER_ZONE = 0.085, 0.925       # 쪽 위 · 아래 여백(머리글 · 쪽 번호 · 문구)은 읽지 않는다
MIN_ITEMS = 3
SUMMARY_MAX, DETAIL_MAX, TAG_MAX = 200, 2000, 30
# ── 줄 잇기(붙일지 띌지)에 쓰는 우리말 단서 ──
# 낱말이 끝났다고 볼 수 있는 끝 글자(조사 · 어미). 줄이 여기서 끝나면 대개 다음 줄과 띄어 쓴다.
WORD_END = set("은는이가을를의에도로와과며고서다요만든지게면나")
ALWAYS_END = set("은는을를")                       # 이 글자로 끝나면 거의 언제나 낱말 끝('건네는' / '이')
ENDING_END = set("까러던해")                       # '달아날까 / 싶어' · '장사하러 / 다니는' · '염려해 / 이튿날'
# 조사가 겹쳐 끝난 낱말('집터에나' / '가 보려') — 낱말이 끝난 것으로 본다
COMPOUND_END_RE = re.compile(r"(에나|에서|에게|으로|까지|부터|처럼|에도|에는|이나|라고|이라|해서)$")
# 조사 · 어미 뒤에 또 붙을 수 있는 것: 에+서, 이+다, 는+다 …
STACK = {"에": "서 서는 서도 는 도 의 만 게 게는", "이": "다 며 고 나 라 지", "로": "는 도 서 써 의", "와": "의 는",
         "과": "의 는", "서": "는 도 의", "고": "는 도", "다": "는 고 며 가", "지": "는 도 만", "게": "는 도",
         "면": "서", "만": "이 을 은 의", "는": "다 데 지", "은": "데 지"}
STACK = {k: set(v.split()) for k, v in STACK.items()}
# 낱말 첫머리에 올 수 없는 꼬리(어미 · 조사) — 앞 줄에 붙여 쓴다
TAIL_RE = re.compile(r"^(므로|지만|으며|으나|으면|으니|습니다|니다|었|았|였|겠|는데|은데|라고|라는|라며|라도|려고|려는|도록|면서"
                     r"|어서|아서|어도|아도|거나|든지|더니|어야|아야|에서|에게|으로|까지|부터|처럼|이다|이며|이라|이나|이고|이지"
                     r"|에는|에도|과의|와의|들의|들이|들은|들을|들과|서는|서도|자고)")
QUOTE_TAIL_RE = re.compile(r"^(라|이라|하며|하고|고 |며 )")     # 따옴표 뒤에 붙는 말: “…”라며
# 조사 한 글자: 앞 글자에 받침이 있어야 하는 것 / 없어야 하는 것 / 상관없는 것
JOSA_BATCHIM, JOSA_OPEN, JOSA_ANY = set("은을과이"), set("는를와가"), set("의에도만로며고서다여지")
HADA_RE = re.compile(r"^(하|한|할|함|합|했|해|되|된|될|됨|됩|됐|돼)")
UNITS = set("년월일시분초명개번회쪽점세살권장냥리척편문")
SOLO = set("밖속뒤앞위안것수때곳등중뿐채듯")       # 한 글자로도 낱말인 것
# 낱말 첫머리로 흔한 것 — 다음 줄이 이렇게 시작하면 띄어 쓴다
HEAD_RE_B = re.compile(r"^(때문|위해|위한|대한|대해|통해|통한|따라|따른|관한|관해|의해|의한|같은|같이|있|없|않|못)")


class Line:
    __slots__ = ("text", "x1", "right")

    def __init__(self, text: str, x1: float = 0.0, right: float = 0.0):
        self.text, self.x1, self.right = text, x1, right


def pdf_lines(raw: bytes, fitz_mod, first_page: int = 0) -> Optional[List[List[Line]]]:
    """쪽마다 본문 줄(머리글 · 꼬리글 빼고, 읽는 순서대로). 못 열면 None."""
    try:
        doc = fitz_mod.open(stream=raw, filetype="pdf")
    except Exception:
        return None
    try:
        pages, margin = [], set()
        for i, page in enumerate(doc):
            h = page.rect.height or 1
            rows = []
            for b in page.get_text("dict").get("blocks", []):
                if b.get("type") != 0:
                    continue
                y0, y1 = b["bbox"][1], b["bbox"][3]
                lines = b.get("lines") or []
                texts = ["".join(s.get("text", "") for s in ln.get("spans", [])).strip() for ln in lines]
                if y1 / h < HEADER_ZONE or y0 / h > FOOTER_ZONE:
                    margin.update(t for t in texts if len(t) >= 4)
                    continue
                right = max((ln["bbox"][2] for ln in lines), default=0.0)
                for ln, text in zip(lines, texts):
                    if text:
                        rows.append(Line(text, ln["bbox"][2], right))
            pages.append(rows if i >= first_page else [])
        # 머리글 · 꼬리글 문구(학원 이름 등)가 마지막 쪽 한가운데 찍혀 있기도 하다 — 본문에서도 뺀다
        return [[ln for ln in pg if ln.text not in margin] for pg in pages]
    finally:
        doc.close()


def _answer(raw: str):
    """'④' · '4' · '④번' → 4. 객관식(1~5)이 아니면 None."""
    s = re.sub(r"번$", "", str(raw or "").strip())
    if s in CIRCLED:
        return CIRCLED.index(s) + 1
    if s.isdigit() and 1 <= int(s) <= 5:
        return int(s)
    return None


def _core(tok: str, lead: bool) -> str:
    return tok.strip("([<〈《「『’‘”“'\"") if lead else tok.rstrip(".,!?·:;)]>〉》」』’‘”“'\"~")


def _words(lines: List[Line]) -> set:
    """줄 가운데에 있는 낱말(어절) — 줄 끝에서 잘리지 않은 온전한 낱말이다. 줄 잇기에서 사전으로 쓴다."""
    out = set()
    for ln in lines:
        for raw in ln.text.split()[1:-1]:
            t = raw.strip(".,!?·:;()[]<>〈〉《》「」『』’‘”“'\"~")
            # 한 글자는 부호 없이 홀로 쓰인 것만 낱말로 본다('(가)' 의 '가' 는 낱말이 아니다)
            if len(t) >= 2 or (len(t) == 1 and raw == t):
                out.add(t)
    return out


def _starts(words: set) -> set:
    """낱말들의 앞 두 글자 · 세 글자(‘고통을’ → ‘고통’) — 줄 끝에서 잘린 낱말을 알아보는 데 쓴다."""
    out = set()
    for w in words:
        if len(w) >= 2:
            out.add(w[:2])
        if len(w) >= 3:
            out.add(w[:3])
    return out


def _batchim(ch: str) -> Optional[bool]:
    """받침이 있나. 한글 음절이 아니면 None(자음 낱자 · 기호 등)."""
    if "가" <= ch <= "힣":
        return (ord(ch) - 0xAC00) % 28 > 0
    return None


def join_lines(lines: List[str], words: set, starts: set) -> str:
    """줄 바꿈으로 끊긴 글을 한 문단으로. 한글은 낱말 가운데에서도 줄이 바뀌므로(오랜 기/간) 붙일지 띌지 가린다."""
    out = ""
    for text in lines:
        text = text.strip()
        if not text:
            continue
        if not out:
            out = text
            continue
        out += ("" if glue(out.split()[-1], text.split()[0], words, starts) else " ") + text
    return out


def glue(a: str, b: str, words: set, starts: set) -> bool:
    """앞 줄 끝 조각 a 와 다음 줄 첫 조각 b 를 붙여 쓸까(True) 띄어 쓸까(False).

    한 번에 알 수는 없어 단서를 차례로 본다: 문장 부호 → 문서에 나온 낱말 → 조사 · 어미 → 한 글자 조각."""
    if not a or not b:
        return False
    last, first = a[-1], b[0]
    ac, bc = _core(a, True), _core(b, False)
    if not ac or not bc:
        return False
    # 문장 부호 · 원문자 · 괄호 앞뒤는 띄어 쓴다 ('…이다.' / '① …' / '[유형]')
    if last in "”’」』" and (QUOTE_TAIL_RE.match(bc) or TAIL_RE.match(bc)):
        return True                                        # “…텐데” + 라며
    if first == "(" and ("가" <= last <= "힣"):
        # 괄호 풀이는 앞말에 붙는다: '드러난다' + '(㉯).' — 지문 이름 '(가)' · '(나)' 는 띄어 쓴다: '이므로' + '(가)의'
        return not re.match(r"^\((가|나|다|라|마|바)\)", b)
    if last in ".,!?:;)]〉》」』”’" or first in "①②③④⑤⑥⑦⑧⑨⑩[(〈《「『“‘":
        return False
    if last.isdigit():
        return first in UNITS                              # '1621' + '년'
    josa = len(bc) == 1 and (bc in JOSA_ANY or bc in JOSA_BATCHIM or bc in JOSA_OPEN)
    if not ("가" <= last <= "힣"):
        return josa                                        # 'ㄴ' + '이' · '㉯' + '를' 은 붙이고, 나머지는 띈다
    if not ("가" <= first <= "힣"):
        return False
    if (ac + bc) in words:
        return True                                        # 문서 다른 곳에 온전한 낱말로 나온다
    if len(ac) <= 2 and (ac + bc[:1]) in starts:
        return True                                        # '고' + '통을' → 문서에 '고통…' 이 있다
    if TAIL_RE.match(bc):
        return True                                        # '말이' + '므로' · '아니' + '었다'
    if last in STACK and bc in STACK[last]:
        return True                                        # '집에' + '서' · '것이' + '다'
    if len(ac) >= 2 and (last in ALWAYS_END or (len(ac) >= 3 and COMPOUND_END_RE.search(ac))):
        return False                                       # '건네는' / '이' · '퉁소를' / '불어'
    if josa:
        has = _batchim(last)
        if bc in JOSA_ANY or (bc in JOSA_BATCHIM and has) or (bc in JOSA_OPEN and not has):
            return True                                    # '옥영' + '은' · '경과' + '를' · '드러나' + '는'
    if len(ac) >= 2 and last in WORD_END:
        return False                                       # 조사 · 어미로 끝난 낱말 뒤 ('뒤의' / '일이다')
    if HADA_RE.match(bc) and last not in WORD_END:
        return True                                        # '서술' + '되어' · '행복' + '한'
    if len(ac) == 1:
        return ac not in words                             # 한 글자 조각은 대개 잘린 낱말(문서에 낱말로 나오면 띈다)
    if len(bc) == 1:
        return not (bc in words or bc in SOLO)             # '가슴' / '속' 은 띄고, '명나' + '라' 는 붙인다
    if ac in words and bc in words:
        return False
    if bc[:2] in starts or bc in words or HEAD_RE_B.match(bc):
        return False                                       # 다음 줄이 낱말 첫머리처럼 보인다 ('때문에' · '중국인')
    if last in ENDING_END:
        return False
    return ac not in words


def parse(pages: List[List[Line]], dictionary: Optional[List[List[Line]]] = None) -> Dict[str, dict]:
    """본문 줄 → {"1": {"answer": 4, "tag", "summary", "detail"}}. 모양이 맞지 않으면 {}.

    dictionary: 줄 잇기 사전으로 쓸 줄(문제 쪽까지 포함한 문서 전체). 없으면 pages 만 쓴다."""
    flat = [ln for pg in pages for ln in pg]
    start = next((i for i, ln in enumerate(flat) if HEAD_RE.search(ln.text) and len(ln.text) <= 30), -1)
    lines = flat[start + 1:] if start >= 0 else flat

    # 문항 머리('3. 정답 ④')를 찾아 그 사이 줄을 해설로 묶는다
    heads = []                                           # (줄 번호, 본문 시작 줄 번호, 문항 번호, 정답 글)
    i = 0
    while i < len(lines):
        t = lines[i].text
        m = ONE_LINE_RE.match(t)
        if m:
            heads.append((i, i + 1, int(m.group(1)), m.group(2).strip()))
        else:
            m = NUM_ONLY_RE.match(t)
            m2 = ANS_ONLY_RE.match(lines[i + 1].text) if m and i + 1 < len(lines) else None
            if m and m2:
                heads.append((i, i + 2, int(m.group(1)), m2.group(1).strip()))
                i += 1
        i += 1
    if len(heads) < MIN_ITEMS:
        return {}
    nums = [h[2] for h in heads]
    if nums != sorted(set(nums)) or nums[0] != 1 or nums[-1] > len(nums) * 1.1 + 1:
        return {}                                        # 번호가 1부터 차례로 늘지 않으면 믿지 않는다

    # 정답표(문항 머리 앞): '1 ④ 2 ② …' — 줄마다 떨어져 있든 한 줄에 있든 차례로 읽는다
    table = {}
    toks = " ".join(ln.text for ln in lines[:heads[0][0]]).split()
    want, k = 1, 0
    while k + 1 < len(toks):
        if toks[k] == str(want) and _answer(toks[k + 1]) is not None:
            table[want] = _answer(toks[k + 1])
            want += 1
            k += 2
        else:
            k += 1

    source = [ln for pg in (dictionary or pages) for ln in pg]
    words = _words(source)
    starts = _starts(words)
    out, mismatch = {}, 0
    for idx, (_, body_from, no, ans_raw) in enumerate(heads):
        body_to = heads[idx + 1][0] if idx + 1 < len(heads) else len(lines)
        body = [ln.text for ln in lines[body_from:body_to]]
        # 정답 줄 끝에 [유형]이 붙어 있을 수 있다: '정답 ④ [개념 혼동] …'
        extra = ""
        m = re.match(r"^(\S+)\s+(.+)$", ans_raw)
        if m:
            ans_raw, extra = m.group(1), m.group(2)
        if extra:
            body.insert(0, extra)
        text = join_lines(body, words, starts)
        tag = ""
        m = TAG_RE.match(text)
        if m:
            tag, text = m.group(1).strip(), text[m.end():].strip()
        ans = _answer(ans_raw)
        if ans is not None and no in table and table[no] != ans:
            mismatch += 1
        # 요약 해설: 선지별 풀이(① …) 앞의 정답 근거
        cut = re.search(r"\s[①②③④⑤]\s", " " + text)
        summary = text[:cut.start()].strip() if cut and cut.start() > 10 else ""
        row = {"detail": text[:DETAIL_MAX], "summary": summary[:SUMMARY_MAX] if len(summary) <= SUMMARY_MAX else "",
               "tag": tag[:TAG_MAX]}
        if ans is not None:
            row["answer"] = ans
        elif no in table:
            row["answer"] = table[no]
        if row["detail"] or "answer" in row:
            out[str(no)] = row
    if mismatch > max(1, len(heads) // 20):
        return {}                                        # 정답표와 해설의 정답이 여러 곳 다르면 믿지 않는다
    if sum(1 for r in out.values() if r.get("detail")) < len(heads) * 0.8:
        return {}
    return out


def read_pdf(raw: bytes, fitz_mod, first_page: int = 0) -> Dict[str, dict]:
    """PDF 한 편을 AI 없이 읽는다. 못 읽으면 {} (그때는 AI 가 읽는다)."""
    try:
        everything = pdf_lines(raw, fitz_mod, 0)
        if not everything:
            return {}
        pages = [pg if i >= first_page else [] for i, pg in enumerate(everything)]
        return parse(pages, everything)
    except Exception as e:      # 읽다 탈이 나도 과제 올리기는 그대로 되게 — AI 가 대신 읽는다
        print("[해설지 바로 읽기] 실패:", repr(e))
        return {}
