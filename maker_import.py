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

MAX_EXPL = 1200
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
        answer_list, explanations, missing, written, renum = [], {}, [], [], {}
        # 번호를 1번부터 다시 매긴다 (Day 3이 21~30번이어도 과제에서는 1~10번).
        for idx, q in enumerate(items, 1):
            renum[str(q["no"])] = idx
            a, model = _answer_of(q)
            answer_list.append(str(a))
            ex = (q.get("explanation") or "").strip()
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
                         "missing": missing, "written": written,
                         "no_answer": [renum[str(q["no"])] for q in items if q.get("kind") == "choice" and not q.get("answer")]})
    return {"total": len(qs), "sections": sections}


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
            text, title = text_from_upload(raw, file.filename or "")
            if not title:
                title = re.sub(r"\.(json|txt)$", "", file.filename or "", flags=re.I)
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
