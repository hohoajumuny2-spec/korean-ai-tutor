"""블로그 본문을 짧게 끊어 쓰기 (2026-12-07 원장님: 블로그에는 길게 이어 쓰지 않고 중간중간 띄어서 쓴다).

AI 가 긴 문단으로 이어 써 오면 그대로 붙여 넣기 어렵다. 휴대폰에서 읽기 좋게
- 한 줄이 길면 뜻이 끊기는 곳(쉼표 · '~고 / ~면 / ~지만' 같은 이음말 뒤)에서 줄을 바꾸고,
- 한 문단에 문장이 여럿이면 두 문장마다(줄이 세 줄 넘게 이어졌으면 그 문장 끝에서) 빈 줄을 넣는다.
이미 짧게 끊어 쓴 줄은 건드리지 않는다(여러 번 돌려도 같은 결과).
"""
import re

MAX_LINE = 28        # 한 줄에 이만큼(글자)까지
TARGET = 21          # 되도록 이 길이쯤에서 끊는다
MIN_LINE = 9         # 이보다 짧게는 끊지 않는다
GROUP = 2            # 긴 문단은 이만큼 문장마다 빈 줄
BLOCK_LINES = 3      # 줄이 이만큼 이어졌으면 문장이 끝난 곳에서 빈 줄

# 문장 끝: . ! ? … 뒤에 띄어쓰기(닫는 따옴표 · 괄호 · 이모지가 붙어 있어도 된다)
_SENT_END = re.compile(r"(?<=[.!?…])([\"'”’)\]]*)\s+(?=\S)")
# 뜻이 끊기는 곳으로 보는 낱말 끝(이 뒤에서 줄을 바꾸면 자연스럽다)
_SOFT_END = re.compile(r"(고|며|면|서|지만|는데|은데|니까|므로|도록|려고|거나|든지|다가|면서|때|만큼|처럼|위해|통해|대해|에는|에서는|에게는|으로|"
                       r"하고|이고|하며|이며|하면|이면|해서|돼서|하니|인데|한데)$")
_LIST_HEAD = re.compile(r"^\s*(?:[-•·▪■□✔✅☑▶▷★☆※]|\d{1,2}[.)]|[①-⑳]|[가-힣][.)])\s")


# 낱말 뒤에 붙는 말(조사) — 그 뒤에서 끊어도 어색하지 않다
_PARTICLE_END = re.compile(r"(을|를|이|가|은|는|에|에서|에게|도|로|으로|와|과|까지|부터|만|보다|께|한테|마다|라도|이나)$")
# 뒤 낱말을 꾸미는 말('틀리는 / 문제' · '중요한 / 내용' · '학원의 / 수업') — 그 뒤에서는 끊지 않는 편이 좋다
_MODIFIER_END = re.compile(r"(하는|되는|있는|없는|리는|지는|가는|오는|주는|보는|쓰는|읽는|같은|많은|좋은|높은|낮은|작은|"
                           r"한|운|된|던|인|할|될|의|및|더|가장|매우|아주|많이|꼭|잘|안|못)$")


def _break_cost(token: str) -> float:
    """이 낱말 뒤에서 줄을 바꾸는 값(작을수록 좋다): 쉼표 0 · 이음말 0.6 · 조사 1.4 · 그 밖 3 · 꾸미는 말 5.5."""
    if token[-1:] in ",，、:;":
        return 0.0
    core = token.rstrip("\"'”’)]")
    if _MODIFIER_END.search(core):
        return 5.5
    if _SOFT_END.search(core):
        return 0.6
    if _PARTICLE_END.search(core):
        return 1.4
    return 3.0


def wrap_sentence(sentence: str, max_line: int = MAX_LINE) -> list:
    """한 문장을 여러 줄로. 낱말 가운데서는 끊지 않고, 줄 길이가 고르고 뜻이 끊기는 곳에서 바뀌게 고른다."""
    words = sentence.split()
    if not words:
        return []
    if len(sentence) <= max_line:
        return [" ".join(words)]
    # 쉼표가 있으면 거기서 먼저 나눈다(너무 짧은 토막은 뒤 토막과 붙인다)
    clauses, cur = [], []
    for w in words:
        cur.append(w)
        if w[-1:] in ",，" and len(" ".join(cur)) >= MIN_LINE:
            clauses.append(cur)
            cur = []
    if cur:
        if clauses and len(" ".join(cur)) < MIN_LINE:
            clauses[-1] += cur
        else:
            clauses.append(cur)
    if len(clauses) > 1:
        return [ln for c in clauses for ln in wrap_sentence(" ".join(c), max_line)]
    target = min(TARGET, max_line)
    n = len(words)
    best = [(0.0, 0)] + [(float("inf"), 0)] * n          # best[j] = (값, 앞줄이 끝난 자리)
    for j in range(1, n + 1):
        length = -1
        for i in range(j - 1, -1, -1):
            length += len(words[i]) + 1
            if length > max_line + 3 and i < j - 1:
                break
            if best[i][0] == float("inf"):
                continue
            if length <= target:
                cost = ((target - length) / target) ** 2 * 3
            elif length <= max_line:
                cost = ((length - target) / max(1, max_line - target)) ** 2 * 1.2
            else:
                cost = 1.2 + (length - max_line) * 1.5
            if length < MIN_LINE:
                cost += 4 if j < n else 6                     # 너무 짧은 줄(특히 마지막 한두 낱말)은 피한다
            if j < n:
                cost += _break_cost(words[j - 1])
            total = best[i][0] + cost
            if total < best[j][0]:
                best[j] = (total, i)
    lines, j = [], n
    while j > 0:
        i = best[j][1]
        lines.append(" ".join(words[i:j]))
        j = i
    return lines[::-1]


def split_sentences(text: str) -> list:
    out = []
    for s in _SENT_END.sub(lambda m: m.group(1) + "\n", text).split("\n"):
        s = s.strip()
        if not s:
            continue
        if out and not re.search(r"[가-힣A-Za-z0-9]", s):     # 문장 뒤에 붙은 이모지 · 기호는 앞 문장에 붙인다
            out[-1] += " " + s
        else:
            out.append(s)
    return out


def short_lines(text: str, max_line: int = MAX_LINE) -> str:
    """본문 한 덩어리를 짧게 끊은 글로. 빈 줄 · 목록 줄 · 이미 짧은 줄은 그대로 둔다."""
    out = []
    for raw in str(text or "").replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            if out and out[-1] != "":
                out.append("")
            continue
        if len(line) <= max_line or (_LIST_HEAD.match(line) and len(line) <= max_line + 14):
            out.append(line)
            continue
        sentences = split_sentences(line)
        if len(sentences) > 1 and out and out[-1] != "":
            out.append("")                       # 긴 문단은 앞 글과 띄운다
        block_lines = block_sents = 0            # 빈 줄 없이 이어진 줄 수 · 문장 수
        for s in sentences:
            if block_sents >= GROUP or block_lines >= BLOCK_LINES:
                out.append("")
                block_lines = block_sents = 0
            wrapped = wrap_sentence(s, max_line)
            out.extend(wrapped)
            block_lines += len(wrapped)
            block_sents += 1
        if len(sentences) > 1:
            out.append("")
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out)


def reflow_blog(blog: dict, max_line: int = MAX_LINE) -> dict:
    """블로그 글의 들어가는 말 · 문단 · 맺는 말을 짧게 끊는다(소제목 · 제목 · 사진 설명은 그대로)."""
    if not isinstance(blog, dict):
        return blog
    out = dict(blog)
    out["intro"] = short_lines(blog.get("intro", ""), max_line)
    out["outro"] = short_lines(blog.get("outro", ""), max_line)
    out["sections"] = [dict(s, body=short_lines(s.get("body", ""), max_line)) for s in blog.get("sections") or []]
    return out
