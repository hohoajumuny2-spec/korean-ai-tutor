"""'문제지 만들기'로 만든 교재를 과제로 내기 (2026-12-19, 원장님 요청).

원장님 워크북은 '문제지 만들기'로 직접 만든다. 그 글에는 이미 '정답:' · '해설:' 줄이 들어 있으므로
과제를 낼 때마다 정답을 다시 적고 해설을 하나씩 붙일 필요가 없다.

  ① 과제 배포 화면에서 '문제지 만들기' 파일(.json · .txt)을 고르거나 글을 붙여 넣는다.
  ② 여기서 clinic.parse_maker_text(문제지 만들기와 같은 규칙)로 읽는다 — AI 안 씀, 0원.
  ③ 교재 하나에 Day가 여러 개면(번호가 1번부터 다시 시작하거나 'Day 3' · '3일차' 같은 제목 줄)
     부분별로 나눠 돌려준다. 원장님은 오늘 낼 부분만 고르면 정답표 · 해설이 채워진다.
  ④ 해설이 비어 있는 문항만 원장님이 누르면 AI가 초안을 쓴다(확인 필요 표시).
"""
import json
import re
from typing import Dict, List, Optional

from fastapi import Depends, File, Form, UploadFile
from pydantic import BaseModel

import clinic

H: dict = {}

MAX_EXPL = 2000      # main.EXPLANATION_MAX_CHARS 와 같게
# 'Day 3' · 'DAY 03' · '3일차' · '3회차' · '제3강' · '3주차' 같은 짧은 제목 줄 (뒤에 짧은 제목이 붙어도 됨)
RE_HEAD = re.compile(
    r"^\s*(?:#+\s*)?[\[【(]?\s*("
    r"(?:day|데이)\s*\d{1,3}"
    r"|\d{1,3}\s*(?:일차|회차|주차|단원)"
    r"|제\s*\d{1,3}\s*(?:강|과|회|장|단원)"
    r")\s*[\]】)]?\s*(.{0,30})$", re.I)
# '3강' · '12회' 처럼 숫자+한 글자는 그 줄에 그것만 있을 때만 제목으로 본다 ('2과 3의 합' 같은 글 줄과 헷갈리지 않게)
RE_HEAD_BARE = re.compile(r"^\s*(?:#+\s*)?[\[【(]?\s*(\d{1,3}\s*(?:강|과|회))\s*[\]】)]?\s*()$")


def text_from_upload(raw: bytes, name: str = "") -> tuple:
    """(글, 제목). 문제지 만들기 '파일로 내보내기'(.json)면 그 안의 글과 제목을, 아니면 글 그대로."""
    if (name or "").lower().endswith(".json") or (raw or b"")[:1] in (b"{", b"\xef"):
        t, title = clinic._text_from_json(raw)
        if t:
            return t, title
    try:
        return raw.decode("utf-8-sig"), ""
    except UnicodeDecodeError:
        return raw.decode("cp949", "ignore"), ""


def _heads_per_question(text: str) -> tuple:
    """(문항 번호 줄마다 그 앞에 마지막으로 나온 'Day' 제목 줄, 제목 줄을 지운 글).
    제목 줄을 지워야 'Day 2'가 앞 문항의 마지막 선택지나 지문에 붙지 않는다. 줄 수는 그대로 둔다."""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    numbered = any(clinic.RE_Q.match(l) or clinic.RE_SQ.match(l) for l in lines)
    if not numbered:
        return [], text
    out, head, in_box, kept = [], "", False, list(lines)
    for i, l in enumerate(lines):
        if clinic.RE_BACK.match(l):
            break
        if clinic.RE_BOX.match(l) or clinic.RE_SUM.match(l):
            in_box = True
            continue
        if clinic.RE_BOXEND.match(l):
            in_box = False
            continue
        if in_box:
            continue
        m = RE_HEAD.match(l) or RE_HEAD_BARE.match(l)
        if m and not clinic.RE_Q.match(l):
            head = re.sub(r"\s+", " ", (m.group(1) + " " + m.group(2)).strip())
            kept[i] = ""
            continue
        if clinic.RE_SQ.match(l) or clinic.RE_Q.match(l):
            out.append(head)
    return out, "\n".join(kept)


def _answer_of(q: dict) -> tuple:
    """(정답표 칸, 해설 앞에 붙일 모범 답안). 객관식은 번호, 짧은 단답형은 글, 서술형은 '-'(채점 안 함)."""
    if q.get("kind") == "choice":
        return (q.get("answer") or "-"), ""
    t = re.sub(r"\s+", " ", q.get("answer_text") or "").strip()
    if not t:
        return "-", ""
    if len(t) <= 20 and "," not in t and t.count(" ") <= 2:
        return t, ""
    return "-", t     # 긴 답은 자동 채점이 안 되니 해설에 '모범 답안'으로만 남긴다


def _brief(q: dict) -> dict:
    """AI 해설 초안에 넘길 문항 내용 (관리자 화면에서만 오간다)."""
    return {"no": q["no"], "passage": (q.get("passage") or "")[:2500], "q_text": (q.get("q_text") or "")[:600],
            "bogi": (q.get("bogi") or "")[:800], "options": [(o or "")[:300] for o in (q.get("options") or [])][:5],
            "answer": q.get("answer") or q.get("answer_text") or ""}


def split_sections(text: str) -> dict:
    """→ {"total": 문항 수, "sections": [{title, first, last, answer_list, explanations, missing, written}]}"""
    heads, body = _heads_per_question(text)
    qs = clinic.parse_maker_text(body)["questions"]
    use_heads = len(heads) == len(qs) and any(heads)
    groups, prev_no, prev_head = [], None, None
    for i, q in enumerate(qs):
        no = int(q["no"]) if str(q["no"]).isdigit() else None
        head = heads[i] if use_heads else ""
        restart = no is not None and prev_no is not None and no <= prev_no
        if not groups or restart or (use_heads and head != prev_head):
            groups.append({"head": head, "qs": []})
        groups[-1]["qs"].append(q)
        prev_no, prev_head = (no if no is not None else prev_no), head
    sections = []
    for k, g in enumerate(groups, 1):
        items = g["qs"]
        nums = [int(q["no"]) for q in items if str(q["no"]).isdigit()]
        first, last = (min(nums), max(nums)) if nums else (1, len(items))
        answer_list, explanations, missing, written, renum, qmeta = [], {}, [], [], {}, {}
        # 번호를 1번부터 다시 매긴다 (Day 3이 21~30번이어도 과제에서는 1~10번).
        for idx, q in enumerate(items, 1):
            renum[str(q["no"])] = idx
            a, model = _answer_of(q)
            answer_list.append(str(a))
            ex, tag, src = split_tag((q.get("explanation") or "").strip())
            if tag:
                qmeta[str(idx)] = {"tag": tag}
            if model:
                ex = f"모범 답안: {model}" + (f"\n\n{ex}" if ex else "")
            if ex:
                explanations[str(idx)] = ex[:MAX_EXPL]
            elif q.get("kind") == "choice" and q.get("answer"):
                missing.append({**_brief(q), "no": str(idx)})
            if a == "-":
                written.append(idx)
        title = g["head"] or (f"{k}부분" if len(groups) > 1 else "")
        sections.append({"title": title, "first": first, "last": last, "count": len(items),
                         "renumbered": first != 1, "answer_list": answer_list, "explanations": explanations,
                         "missing": missing, "written": written, "qmeta": qmeta,
                         "no_answer": [renum[str(q["no"])] for q in items if q.get("kind") == "choice" and not q.get("answer")]})
    return {"total": len(qs), "sections": sections}


# ── 해설 끝의 '(유형) 내용 이해·일치 · (원본) 교재 이름 p.29 31번' 줄 ─────────────
RE_TAG_SRC = re.compile(r"\(유형\)\s*(.+?)\s+·\s+\(원본\)\s*([\s\S]*?\d+\s*번)")
RE_TAG_ONLY = re.compile(r"\(유형\)\s*([^\n]+)")
RE_SRC_ONLY = re.compile(r"\(원본\)\s*([^\n]+(?:\n[^\n(]*?\d+\s*번)?)")


def split_tag(expl: str) -> tuple:
    """(해설, 유형, 원본 글). 유형은 약점 분석에 쓰고, 원본 줄은 해설에서 지운다."""
    t = expl or ""
    tag = src = ""
    m = RE_TAG_SRC.search(t)
    if m:
        tag, src = m.group(1), m.group(2)
        t = t[:m.start()] + t[m.end():]
    else:
        m = RE_TAG_ONLY.search(t)
        if m:
            tag = m.group(1)
            t = t[:m.start()] + t[m.end():]
        m = RE_SRC_ONLY.search(t)
        if m:
            src = m.group(1)
            t = t[:m.start()] + t[m.end():]
    tag = re.sub(r"\s+", " ", tag).strip()[:30]
    return t.strip(), tag, re.sub(r"\s+", " ", src).strip()


# ── 문제지 만들기로 뽑은 PDF (글자가 들어 있는 PDF) ─────────────────────
RE_FOOT_PAGE = re.compile(r"^\s*\d{1,3}\s*/\s*\d{1,3}\s*$")
FOOT_LINES = {"L O G Y E D U", "로지에듀 최준용 국어", "국최T"}
# 'N. 정답 ③' — 정답이 빠진 문항은 'N. (지문 해설)'로 시작하기도 한다(그때는 정답 없음)
RE_EXP_HEAD = re.compile(r"(?m)^\s*(\d{1,3})\.\s*\n?\s*(?:정답\s*([①-⑩](?:\s*[,·]?\s*[①-⑩])*)|(?=\(지문 해설\)))")
# 학습 계획표 한 줄: DAY · 날짜 · 내용(줄이 바뀌기도 함) · N문항
RE_PLAN = re.compile(r"(?m)^\s*(\d{1,2})\s*\n\s*(\d{1,2}/\d{1,2}\s*\([^)\n]{1,3}\))\s*\n((?:(?!\d{1,2}/\d{1,2}\s*\()[\s\S]){0,80}?)(\d{1,3})\s*문\s*항")
RE_PASSAGE_NOTE = re.compile(r"\(지문 해설\)[\s\S]*?(?=^\s*\((?:오답|정답|세부|구체|생략|다른|중심|단어|핵심|해결|추론|내용|표현|비평|자료)[^)\n]*\)\s*$|^\s*[①-⑩]\s)", re.M)
_CIRC = "①②③④⑤⑥⑦⑧⑨⑩"


# 원본 교재 쪽에서 같이 복사된 머리글: '2부 / 교재 이름 / Page / 241 / 5강 / 실전 모의고사 5회'
RE_BOOK_HEAD = re.compile(r"(?m)^[ \t]*\d+\s*부[ \t]*\n[^\n]*\n[ \t]*Page[ \t]*\n[ \t]*\d+[ \t]*\n[ \t]*\d+\s*강[ \t]*\n[^\n]*\n?")


# 같은 머리글의 다른 모양: '교재명 / 교재 이름 / Page / 038 / 02부 / 단어 / 02강 / 단어' (2026-12-27 워크북 해설)
RE_BOOK_HEAD2 = re.compile(r"(?m)^[ \t]*교재명[ \t]*\n[^\n]*\n[ \t]*Page[ \t]*\n[ \t]*\d+[ \t]*\n"
                           r"(?:[ \t]*\d+\s*부[ \t]*\n[^\n]*\n)?(?:[ \t]*\d+\s*강[ \t]*\n[^\n]*\n?)?")


def _clean_page(t: str) -> str:
    t = RE_BOOK_HEAD2.sub("", RE_BOOK_HEAD.sub("", t or ""))
    lines = t.split("\n")
    out = []
    for i, l in enumerate(lines):
        s = l.strip()
        if s in FOOT_LINES or RE_FOOT_PAGE.match(s):
            continue
        # 쪽 번호 바로 앞 줄은 쪽 아래 좋은 말(바닥글)이다
        if i + 1 < len(lines) and RE_FOOT_PAGE.match(lines[i + 1].strip()):
            continue
        out.append(l)
    return "\n".join(out)


def _is_hangul(c: str) -> bool:
    return "가" <= c <= "힣"


# 줄이 바뀐 자리가 낱말 사이인지 낱말 가운데인지 PDF에는 적혀 있지 않다. 앞 줄이 조사 · 어미로 끝나고
# 뒷줄이 새 낱말처럼 시작할 때만 띄운다(확실하지 않으면 붙인다 — 낱말 가운데를 띄우는 것보다 낫다).
_END_SURE = set("을를은는에며")
_END_MAYBE = set("이가의도로고지서한게과와만")
_RE_SUFFIX_START = re.compile(r"(?:하|되|된|됐|했|한다|적|성|화|들|에|을|를|은|는|이|가|의|와|과|도|로|만|까지|부터|처럼|보다|라고|라는|으로)")


def _word_gap(prev: str, nxt: str) -> bool:
    """한글로 끝난 줄(prev)과 한글로 시작하는 줄(nxt) 사이를 띄울까."""
    a = re.split(r"\s", prev)[-1]
    b = re.split(r"\s", nxt)[0]
    if len(re.findall(r"[가-힣]", a)) < 2 or len(re.findall(r"[가-힣]", b)) < 2:
        return False                       # '이|해', '때문이|다.' — 한 글자짜리는 낱말 조각이다
    if a[-1] in _END_SURE:
        return True
    return a[-1] in _END_MAYBE and not _RE_SUFFIX_START.match(b)


def _join_lines(t: str, smart: bool = False) -> str:
    """PDF는 글자 단위로 줄을 바꾼다('라이프\n니츠'). 한글끼리는 붙이고, 그 밖에는 띄운다.
    '(오답 해설)' 같은 제목 줄과 ①~⑤로 시작하는 줄은 줄바꿈을 살린다.
    smart 면 한글끼리라도 낱말 사이로 보이는 자리는 띄운다."""
    lines = [l.strip() for l in t.split("\n")]
    out = ""
    for l in lines:
        if not l:
            if out and not out.endswith("\n"):
                out += "\n"
            continue
        keep = bool(re.match(r"(?:\([^)]{1,12}\)\s*$|[①-⑩]|\d+문단|\[)", l)) or bool(re.search(r"\)\s*$", out.rsplit("\n", 1)[-1]) and re.match(r"\s*\(", out.rsplit("\n", 1)[-1]))
        if not out or out.endswith("\n"):
            out += l
        elif keep:
            out += "\n" + l
        elif _is_hangul(out[-1]) and _is_hangul(l[0]):
            out += (" " if smart and _word_gap(out.rsplit("\n", 1)[-1], l) else "") + l
        else:
            out += " " + l
    return out.strip()


def _circ_ans(a: str) -> str:
    nums = [str(_CIRC.index(c) + 1) for c in a if c in _CIRC]
    return "/".join(nums) if nums else ""


def parse_pdf_workbook(pages: List[str]) -> dict:
    """문제지 만들기 PDF 글 → {"total", "sections", "plan"} . 못 읽으면 total 0."""
    full = "\n".join(_clean_page(p) for p in pages)
    k = full.find("정답 및 해설")
    if k < 0:
        return {"total": 0, "sections": []}
    back = full[k + len("정답 및 해설"):]
    heads = list(RE_EXP_HEAD.finditer(back))
    table = back[:heads[0].start()] if heads else back[:3000]
    answers = {}
    for m in re.finditer(r"(?m)^\s*(\d{1,3})\s*\n\s*([①-⑩](?:\s*[,·]\s*[①-⑩])*)\s*$", table):
        answers[int(m.group(1))] = _circ_ans(m.group(2))
    expl, tags = {}, {}
    for i, m in enumerate(heads):
        no = int(m.group(1))
        body = back[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(back)]
        if m.group(2):
            answers.setdefault(no, _circ_ans(m.group(2)))
        body = RE_PASSAGE_NOTE.sub("", body)          # 지문 해설(해제 · 주제 · 문단 요약)은 빼고 문항 해설만
        body, tag, src = split_tag(body)
        body = _join_lines(body.strip())
        body = re.sub(r"[ \t]+", " ", body).strip()
        if body:
            expl[no] = ((f"정답 {m.group(2).strip()}\n" if m.group(2) else "") + body)[:MAX_EXPL]
        if tag:
            tags[no] = tag
    if not answers:
        return {"total": 0, "sections": []}
    total = max([max(answers)] + list(expl))
    # 학습 계획표(DAY · 날짜 · 문항 수)로 날짜별로 나눈다. 문항 수 합이 맞을 때만.
    plan = [(int(m.group(1)), re.sub(r"\s+", "", m.group(2)), int(m.group(4))) for m in RE_PLAN.finditer(full[:k])]
    if not plan or sum(c for _, _, c in plan) != total:
        plan = [(0, "", total)]
    sections, start = [], 1
    for day, date_s, cnt in plan:
        first, last = start, start + cnt - 1
        start = last + 1
        ans = [answers.get(n, "") or "-" for n in range(first, last + 1)]
        sec_expl = {str(n - first + 1): expl[n] for n in range(first, last + 1) if expl.get(n)}
        md = re.match(r"(\d{1,2})/(\d{1,2})", date_s)
        sections.append({"title": (f"DAY {day}" + (f" · {date_s}" if date_s else "")) if day else "",
                         "day": day, "date": f"{int(md.group(1))}/{int(md.group(2))}" if md else "",
                         "first": first, "last": last, "count": cnt, "renumbered": first != 1,
                         "answer_list": ans, "explanations": sec_expl, "missing": [], "written": [],
                         "qmeta": {str(n - first + 1): {"tag": tags[n]} for n in range(first, last + 1) if tags.get(n)},
                         "no_answer": [n - first + 1 for n in range(first, last + 1) if not answers.get(n)]})
    return {"total": total, "sections": sections}


# ── 영역별 해설지 PDF (2026-12-24 원장님: '국최 예비고3 클리닉 1회 해설') ─────────────
#   맨 앞에 [정답 모아보기] 표, 그 뒤로 '독서 1 정답 ④ 교재 이름 · 번호' / 유형 / {정답이 정답인 이유} … 가 이어진다.
#   번호가 영역(독서 · 문학 · 문법)마다 1번부터 다시 시작하므로 영역 하나가 과제 한 부분이 된다.
#   2026-12-27 원장님 '예비고3 워크북 1주차 해설': '독서 1번 정답 ③'처럼 '번'이 붙고, DAY 1 ~ DAY 7 로 나뉘어
#   날마다 1~9번(독서 1~3 · 문학 4~6 · 문법 7~9)이 되풀이된다. 이때는 DAY 하나가 과제 한 부분이 된다.
RE_AREA_HEAD = re.compile(r"(?m)^[ \t]*([가-힣][가-힣 ·/]{0,11}?)[ \t]*(\d{1,3})[ \t]*번?[ \t]*정답[ \t]*([①-⑩](?:[ \t]*[,·]?[ \t]*[①-⑩])*)[ \t]*(.*)$")
RE_DAY_LINE = re.compile(r"(?m)^[ \t]*DAY[ \t]*(\d{1,2})[ \t]*$")
RE_BRACE_TITLE = re.compile(r"(?m)^[ \t]*\{([^{}\n]{1,12})\}[ \t]*$")


def _strip_running_foot(pages: List[str]) -> List[str]:
    """쪽마다 맨 아래에 되풀이되는 글(학원 이름 · 그날의 한마디)을 지운다.
    절반 넘는 쪽에 똑같이 나오는 줄을 바닥글의 시작으로 보고, 쪽 끝 6줄 안에서 그 줄부터 끝까지 지운다."""
    if len(pages) < 3:
        return pages
    seen: Dict[str, int] = {}
    for t in pages:
        for l in {x.strip() for x in t.split("\n") if x.strip()}:
            seen[l] = seen.get(l, 0) + 1
    need = max(3, (len(pages) * 6 + 9) // 10)
    anchors = {l for l, n in seen.items() if n >= need and len(l) <= 20 and not l.startswith("{")}
    if not anchors:
        return pages
    out = []
    for t in pages:
        lines = t.rstrip().split("\n")
        tail = max(0, len(lines) - 6)
        cut = next((i for i in range(tail, len(lines)) if lines[i].strip() in anchors), None)
        out.append("\n".join(lines[:cut]) if cut is not None else t)
    return out


def _cut_expl(t: str) -> str:
    """상한을 넘는 해설은 문장이 끝나는 자리에서 자른다."""
    if len(t) <= MAX_EXPL:
        return t
    head = t[:MAX_EXPL - 1]
    k = max(head.rfind(". "), head.rfind(".\n"), head.rfind("다."))
    return (head[:k + (2 if head[k:k + 2] == "다." else 1)] if k > MAX_EXPL // 2 else head).rstrip() + " …"


def parse_pdf_area_key(pages: List[str]) -> dict:
    """영역별 해설지 PDF → {"total", "sections"}. 영역마다 한 부분(종이 번호 1번부터). 못 읽으면 total 0."""
    full = "\n".join(_clean_page(p) for p in _strip_running_foot(pages))
    heads = list(RE_AREA_HEAD.finditer(full))
    if len(heads) < 3:
        return {"total": 0, "sections": []}
    # 정답 줄마다 바로 앞에 나온 'DAY n' 줄이 그 문항의 날이다(맨 앞 [정답 모아보기] 표의 DAY 줄은 첫 정답 줄보다 앞이라
    # 가장 가까운 것 하나만 남는다). 정답 줄 모두에 날이 있을 때만 날짜별로 나눈다.
    day_marks = [(d.start(), int(d.group(1))) for d in RE_DAY_LINE.finditer(full)]
    def day_of(pos: int) -> int:
        prev = [n for at, n in day_marks if at < pos]
        return prev[-1] if prev else 0
    days = [day_of(m.start()) for m in heads]
    by_day = bool(day_marks) and all(days) and len(set(days)) > 1
    areas: Dict[str, dict] = {}
    for i, m in enumerate(heads):
        area, no = re.sub(r"\s+", " ", m.group(1)).strip(), int(m.group(2))
        body = full[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(full)].strip("\n")
        body = RE_DAY_LINE.sub("", body).strip("\n")   # 그날 마지막 문항 뒤에 붙은 다음 'DAY n' 줄
        if by_day:
            area = f"DAY {days[i]}"                    # 날마다 한 부분 — 번호는 종이 그대로(1~9번)
        tag = ""
        first, _, rest = body.partition("\n")
        if first.strip() and len(first.strip()) <= 30 and not re.match(r"\s*[{(\[①-⑩]", first):
            tag, body = re.sub(r"\s+", " ", first).strip(), rest     # 정답 줄 바로 아래 한 줄이 유형
        body = RE_BRACE_TITLE.sub(lambda x: f"({x.group(1).strip()})", body)
        body = re.sub(r"[ \t]+", " ", _join_lines(body, smart=True)).strip()
        a = areas.setdefault(area, {"answers": {}, "expl": {}, "tags": {}})
        if no in a["answers"]:
            continue                                   # 같은 번호가 또 나오면 처음 것만 쓴다
        a["answers"][no] = _circ_ans(m.group(3))
        if body:
            a["expl"][no] = _cut_expl(f"정답 {m.group(3).strip()}\n{body}")
        if tag:
            a["tags"][no] = tag
    sections, start = [], 1
    if by_day:
        for area, a in areas.items():
            cnt = max(a["answers"])
            nums = range(1, cnt + 1)
            sections.append({"title": area, "day": int(area.split()[1]), "date": "", "first": start, "last": start + cnt - 1, "count": cnt,
                             "renumbered": False, "own_numbers": True,   # 종이에서도 날마다 1번부터다
                             "per_day": True,                            # 화면은 날마다 과제를 따로 내는 것을 기본으로 한다
                             "answer_list": [a["answers"].get(n, "") or "-" for n in nums],
                             "explanations": {str(n): a["expl"][n] for n in nums if a["expl"].get(n)},
                             "missing": [], "written": [],
                             "qmeta": {str(n): {"tag": a["tags"][n]} for n in nums if a["tags"].get(n)},
                             "no_answer": [n for n in nums if not a["answers"].get(n)]})
            start += cnt
        return {"total": start - 1, "sections": sections, "kind": "area"}
    for area, a in areas.items():
        cnt = max(a["answers"])
        nums = range(1, cnt + 1)
        sections.append({"title": area, "day": 0, "date": "", "first": start, "last": start + cnt - 1, "count": cnt,
                         "renumbered": False, "own_numbers": True,      # 종이에서도 이 영역은 1번부터다
                         "answer_list": [a["answers"].get(n, "") or "-" for n in nums],
                         "explanations": {str(n): a["expl"][n] for n in nums if a["expl"].get(n)},
                         "missing": [], "written": [],
                         "qmeta": {str(n): {"tag": a["tags"][n]} for n in nums if a["tags"].get(n)},
                         "no_answer": [n for n in nums if not a["answers"].get(n)]})
        start += cnt
    return {"total": start - 1, "sections": sections, "kind": "area"}


DRAFT_PROMPT = """아래는 고등학교 국어 객관식 문항과 정답입니다. 문항마다 학생이 채점 뒤 읽을 해설을 쓰세요.
- 3~5문장. 왜 정답이 맞는지 지문 · 보기의 근거를 들어 설명하고, 학생이 많이 고르는 오답이 왜 틀렸는지 한 문장 덧붙이세요.
- 지문에 없는 사실을 지어내지 마세요. 근거가 부족하면 "지문의 ~ 부분을 다시 확인하세요"처럼 쓰세요.
- 정답 번호는 주어진 것을 그대로 따르세요.
오직 JSON 배열만 출력하세요: [{{"no": "1", "explanation": "..."}}, ...]

[문항]
{content}"""


def draft_explanations(items: List[dict]) -> Dict[str, str]:
    """해설이 빈 문항만 AI로 초안을 쓴다. 한 번에 최대 15문항."""
    items = [i for i in (items or []) if isinstance(i, dict) and i.get("no")][:15]
    if not items:
        return {}
    blocks = []
    for q in items:
        opts = "\n".join(f"({i + 1}) {o}" for i, o in enumerate(q.get("options") or []) if o)
        blocks.append(f"### {q['no']}번\n[지문] {str(q.get('passage') or '')[:2500]}\n[발문] {q.get('q_text', '')}\n"
                      + (f"[보기] {q['bogi']}\n" if q.get("bogi") else "")
                      + f"{opts}\n[정답] {q.get('answer', '')}번")
    resp = H["safe_generate"]([DRAFT_PROMPT.format(content="\n\n".join(blocks)[:60000])], False, False, 120)
    m = re.search(r"\[.*\]", getattr(resp, "text", "") or "", re.S)
    rows = json.loads(m.group(0)) if m else []
    return {str(r.get("no")).strip(): str(r.get("explanation") or "").strip()[:MAX_EXPL]
            for r in rows if isinstance(r, dict) and r.get("explanation")}


def read_pdf(raw: bytes) -> dict:
    import fitz
    doc = fitz.open(stream=raw, filetype="pdf")
    try:
        pages = [p.get_text() for p in doc]
    finally:
        doc.close()
    out = parse_pdf_workbook(pages)
    return out if out["total"] else parse_pdf_area_key(pages)


class DraftReq(BaseModel):
    items: List[dict] = []


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]

    @app.post("/api/admin/maker_import")
    async def maker_import(content: str = Form(""), file: Optional[UploadFile] = File(None),
                           _: bool = Depends(verify_admin)):
        text, title = (content or "").strip(), ""
        if file is not None:
            raw = await file.read()
            if len(raw) > 30 * 1024 * 1024:
                return {"success": False, "detail": "파일이 너무 큽니다 (30MB까지)."}
            fname = file.filename or ""
            if fname.lower().endswith(".pdf") or raw[:4] == b"%PDF":
                import asyncio
                out = await asyncio.to_thread(read_pdf, raw)
                if not out["total"]:
                    return {"success": False, "pdf": True,
                            "detail": "이 PDF에서 '정답 및 해설'이나 '독서 1 정답 ④' · '독서 1번 정답 ④' 같은 줄을 찾지 못했습니다. 문제지 만들기에서 PDF로 저장한 파일인지 확인해 주세요. "
                                      "(사진을 찍어 만든 PDF는 아래 '정답표 · 해설지 사진' 칸에 넣으면 AI가 읽습니다)"}
                title = re.sub(r"\.pdf$", "", fname, flags=re.I)
                if out.pop("kind", "") == "area":                            # '…_1회_해설' → '… 1회'
                    title = re.sub(r"\s*해설(?:\s*\(?\d{1,2}\)?)?\s*$", "", title.replace("_", " ")).strip() or title
                return {"success": True, "pdf": True, "title": title, **out}
            text, title = text_from_upload(raw, fname)
            if not title:
                title = re.sub(r"\.(json|txt)$", "", fname, flags=re.I)
        if not text.strip():
            return {"success": False, "detail": "문제지 만들기 파일(.json)을 고르거나 글을 붙여 넣어 주세요."}
        out = split_sections(text)
        if not out["total"]:
            return {"success": False, "detail": "문항을 찾지 못했습니다. '1.' '2.'처럼 번호를 붙인 문제지인지 확인해 주세요."}
        return {"success": True, "title": title, **out}

    @app.post("/api/admin/maker_draft_explanations")
    async def maker_draft(req: DraftReq, _: bool = Depends(verify_admin)):
        import asyncio
        try:
            got = await asyncio.to_thread(draft_explanations, req.items)
        except Exception as e:
            print("해설 초안 만들기 실패:", e)
            return {"success": False, "detail": "AI가 해설을 쓰지 못했습니다. 잠시 뒤 다시 눌러 주세요."}
        return {"success": True, "items": got}
