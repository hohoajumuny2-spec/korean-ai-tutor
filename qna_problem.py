"""학생 질문 옆에 그 문제(지문 · 발문 · 선지)를 보여 주기 (2026-12-02 원장님 요청).

학생이 '어느 과제 몇 번'을 골라 질문하면, 원장님이 답할 때 그 문제가 보여야 한다.
문제 글은 두 곳 중 하나에 있다.
- 문제 공장에서 낸 과제: homework_papers 의 문제 세트(sets) — 지문과 문항이 나뉘어 있다.
- 파일 · 붙여 넣기로 낸 과제: 문제 보관함(questions) 글 — '[1~3] 다음 글을 읽고' 같은 묶음 머리로 지문을 찾는다.
글을 꺼낼 수 없는 과제(사진 · 예전 한글)는 원본 파일을 화면 안에서 보여 준다(내려받기 아님).
"""
import re
from typing import Dict, Iterable, List, Optional

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"
MAX_NUMS = 10
PROBLEM_RE = re.compile(r"^(\d{1,2})\.\s+", re.M)
# [1~3] · [4-6] · [7 ∼ 9] 다음 글을 읽고 …  /  [10] 다음 글을 읽고 …
GROUP_RE = re.compile(r"^\s*\[\s*(\d{1,2})\s*(?:[~∼～\-–]\s*(\d{1,2})\s*)?\]", re.M)
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif")   # 서버가 화면 안에서(inline) 보내 주는 사진만


def _nums(raw: Iterable) -> List[int]:
    out = []
    for x in raw or []:
        try:
            n = int(str(x).strip())
        except ValueError:
            continue
        if 0 < n < 1000 and n not in out:
            out.append(n)
    return sorted(out)[:MAX_NUMS]


def _answer_label(v) -> str:
    s = str(v if v is not None else "").strip()
    if re.fullmatch(r"\d", s) and 1 <= int(s) <= len(CIRCLED):
        return CIRCLED[int(s) - 1]
    return s


# ── 문제 공장 문제지 ─────────────────────────────────────
def _paper_problem(q: dict, no: int) -> str:
    lines = [f"{no}. {str(q.get('stem') or '').strip()}"]
    if q.get("box"):
        lines.append("<보기>\n" + str(q["box"]).strip())
    if q.get("kind") == "mcq":
        lines += [f"{CIRCLED[i] if i < len(CIRCLED) else i + 1} {c}" for i, c in enumerate(q.get("choices") or [])]
    elif q.get("kind") == "ox":
        lines.append("( O / X )")
    return "\n".join(lines)


def from_paper(sets: list, nums: Iterable) -> Dict[int, dict]:
    """sets: [{"data": {"intro", "passage", "questions": [...]}}] — 번호는 세트를 이어서 1번부터."""
    want = set(_nums(nums))
    out, no = {}, 0
    for s in sets or []:
        data = (s or {}).get("data") or {}
        qs = data.get("questions") or []
        if not qs:
            continue
        first, last = no + 1, no + len(qs)
        intro = re.sub(r"^※\s*", "", str(data.get("intro") or "다음 글을 읽고 물음에 답하시오.")).strip()
        head = f"[{first}~{last}] " if len(qs) > 1 else f"[{first}] "
        passage = str(data.get("passage") or "").strip()
        for q in qs:
            no += 1
            if no not in want:
                continue
            q = q or {}
            ans = q.get("answer")
            if q.get("kind") == "mcq":
                ans = _answer_label(ans)
            out[no] = {"no": no, "intro": head + intro, "passage": passage, "problem": _paper_problem(q, no),
                       "answer": str(ans if ans is not None else ""), "explanation": str(q.get("explanation") or "").strip()}
    return out


# ── 문제 보관함 글 ───────────────────────────────────────
def split_bank(content: str) -> dict:
    """보관함 글 → 문항 · 지문 묶음 · 해설 · 정답.
    groups: [{"first", "last", "intro", "passage"}]  ('[1~3] 다음 글을 읽고 …' 부터 그 묶음 첫 문항 앞까지)"""
    body = content or ""
    table = ""
    if "[정답표]" in body:
        body, table = body.rsplit("[정답표]", 1)
    expl_text = ""
    if "[정답 및 해설]" in body:
        body, expl_text = body.split("[정답 및 해설]", 1)

    probs = list(PROBLEM_RE.finditer(body))
    heads = list(GROUP_RE.finditer(body))
    cuts = sorted([m.start() for m in probs] + [h.start() for h in heads] + [len(body)])

    def until_next(pos: int) -> int:
        return next(c for c in cuts if c > pos)

    problems = {}
    for m in probs:
        n = int(m.group(1))
        if n not in problems:
            problems[n] = body[m.start():until_next(m.start())].strip()

    groups = []
    for h in heads:
        first = int(h.group(1))
        last = int(h.group(2) or h.group(1))
        if last < first:
            first, last = last, first
        # 묶음 머리부터 그 묶음 첫 문항(번호 first) 앞까지가 안내문 + 지문
        start_q = next((m.start() for m in probs if m.start() > h.start() and int(m.group(1)) == first), None)
        end = start_q if start_q is not None else until_next(h.start())
        block = body[h.end():end].strip()
        intro, _, passage = block.partition("\n")
        groups.append({"first": first, "last": last, "intro": f"[{h.group(0).strip()[1:-1]}] {intro.strip()}".strip(),
                       "passage": passage.strip()})

    preamble = body[:cuts[0]].strip() if cuts else ""

    explanations = {}
    em = list(PROBLEM_RE.finditer(expl_text))
    for i, m in enumerate(em):
        end = em[i + 1].start() if i + 1 < len(em) else len(expl_text)
        explanations.setdefault(int(m.group(1)), expl_text[m.end():end].strip())

    answers = {}
    for line in table.splitlines():
        am = re.match(r"\s*(\d{1,2})\s*(?:번|[.\)])\s*(.+)", line)
        if am:
            answers[int(am.group(1))] = am.group(2).strip()
    return {"preamble": preamble, "problems": problems, "groups": groups,
            "explanations": explanations, "answers": answers}


def from_bank(content: str, nums: Iterable) -> Dict[int, dict]:
    """보관함 글에서 고른 번호의 문제와 그 문제가 딸린 지문."""
    sp = split_bank(content)
    out = {}
    for n in _nums(nums):
        prob = sp["problems"].get(n)
        if not prob:
            continue
        g = next((g for g in sp["groups"] if g["first"] <= n <= g["last"]), None)
        if g:
            intro, passage = g["intro"], g["passage"]
        else:
            # 묶음 머리가 없는 자료: 1번 앞 글(제목 · 안내 · 지문)을 지문으로 본다
            intro, passage = "", sp["preamble"]
        expl = sp["explanations"].get(n, "")
        ans = sp["answers"].get(n, "")
        m = re.match(r"정답\s*[:：]\s*(\S+)\s*\n?", expl)
        if m:
            ans = ans or m.group(1)
            expl = expl[m.end():].strip()
        out[n] = {"no": n, "intro": intro, "passage": passage, "problem": prob, "answer": ans, "explanation": expl}
    return out


# ── 과제 하나에 대해 ─────────────────────────────────────
def file_view(url: str) -> Optional[dict]:
    """글을 못 꺼낸 과제 파일을 화면에서 볼 수 있으면 {url, kind: image|pdf}.
    올린 파일은 '/uploads/…'(학생 앱 서버 주소에 붙여 쓴다)로 저장돼 있고, PDF · 사진은 내려받지 않고 화면에 열린다."""
    u = str(url or "").split(",")[0].strip()
    if not (re.match(r"^https?://", u) or u.startswith("/uploads/")):
        return None
    path = u.split("?")[0].lower()
    if path.endswith(IMAGE_EXT):
        return {"url": u, "kind": "image"}
    if path.endswith(".pdf"):
        return {"url": u, "kind": "pdf"}
    return None


def lookup(hw: Optional[dict], nums: Iterable, paper: Optional[dict] = None,
           bank: Optional[dict] = None, mine: Optional[list] = None, with_answers: bool = False) -> dict:
    """과제(hw) · 문제지(paper) · 보관함 자료(bank) → 화면에 보일 것.
    with_answers 가 아니면 정답 · 해설 · 학생 답은 뺀다(학생에게 보일 때)."""
    want = _nums(nums)
    if not hw:
        return {"found": False, "detail": "과제를 찾지 못했습니다(지웠거나 이름이 바뀐 과제).", "items": []}
    items: Dict[int, dict] = {}
    source = ""
    if paper and paper.get("sets"):
        items, source = from_paper(paper.get("sets"), want), "paper"
    if not items and bank and str(bank.get("content") or "").strip():
        items, source = from_bank(bank.get("content"), want), "bank"
    # 해설은 과제에 넣은 것이 최신이다(질문 답을 해설에 넣으면 과제 쪽이 바뀐다)
    expl = {str(k): str(v or "").strip() for k, v in (hw.get("explanations") or {}).items()}
    answers = list(hw.get("answers") or [])
    rows = []
    for n in want:
        it = dict(items.get(n) or {"no": n, "intro": "", "passage": "", "problem": "", "answer": "", "explanation": ""})
        if n - 1 < len(answers) and str(answers[n - 1] or "").strip():
            it["answer"] = _answer_label(answers[n - 1])
        if expl.get(str(n)):
            it["explanation"] = expl[str(n)]
        if mine is not None:
            got = mine[n - 1] if n - 1 < len(mine) else ""
            it["mine"] = _answer_label(got) if got not in (None, "", "-") else ""
        if not with_answers:
            for k in ("answer", "explanation", "mine"):
                it.pop(k, None)
        rows.append(it)
    view = None
    if not any(r.get("problem") for r in rows):
        view = file_view((bank or {}).get("file_url") or hw.get("answer_file"))
    return {"found": True, "source": source, "items": rows, "file": view,
            "detail": "" if any(r.get("problem") for r in rows) or view else
            "이 과제에는 문제 글이 없습니다(정답만 올린 과제). 과제 파일을 다시 올리면 보입니다."}
