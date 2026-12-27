"""오답 순서대로 고치기 (2026-12-19, 원장님 요청).

채점이 끝나면 틀린 문항을 번호 순서대로 하나씩 고친다. 해설을 바로 보여 주지 않고 단계를 밟는다.

  ① 왜 틀렸는지 고르기 (찍었다 · 둘 중 고민 · 잘못 봤다) — 약점 분석의 '틀린 이유'에도 그대로 남는다
  ② 힌트 1 (어디를 다시 볼지) 보고 다시 풀기 → 맞히면 끝 '힌트 1로 고침'
  ③ 힌트 2 (근거 · 핵심 개념) 보고 다시 풀기 → 맞히면 끝 '힌트 2로 고침'
  ④ 그래도 틀리면 해설을 열고, '왜 그게 답인지' 한 줄을 써야 끝 '해설 보고 이해'
     해설을 봐도 모르면 두 갈래 (2026-12-20 원장님):
       🙋 선생님께 물어보기 — 수업 질문(qna_posts)으로 넘긴다 '선생님께 질문'
       🎬 영상으로 이해하기 — 문항에 해설 영상(qmeta video)이 있으면 보고 한 줄 써서 끝 '영상 보고 이해',
          없으면 선생님께 영상 해설을 부탁한다 '영상 해설 부탁'. 원장님이 질문에 영상 링크로 답하면서
          '과제 해설에도 넣기'를 고르면 그 영상이 문항에 붙어, 다음 학생부터는 바로 영상을 본다.

정답은 화면에 보내지 않고 서버에서만 맞춰 본다. 힌트는 해설 · 문제 글을 바탕으로 AI가 과제 문항마다
한 번만 만들어 fix_hints 에 두고 모든 학생이 같이 쓴다(학생마다 AI를 부르지 않는다).
고치기를 시작한 문항(힌트를 본 문항)은 OMR을 다시 내어 점수를 바꿀 수 없게 잠근다 — 힌트를 보고
답을 고쳐 점수를 올리는 것을 막기 위해서다. 점수는 처음 낸 그대로이고, 고친 과정만 따로 남는다.
나중에 한 번 더 풀어보기(2026-12-27 원장님): 어느 단계에서든 그 문항을 지금 고치지 않고 넘어갈 수 있다.
넘긴 문항은 끝난 것이 아니라 '남은 문항'으로 남고(later 표시), 다른 문항을 다 고친 뒤나 다음에 열었을 때 다시 풀 수 있다.
기록: reports 문서의 fix 칸 {"items": {"3": {stage, reason, tries, result, why, at}}, "done_at"}.
"""
import json
import re
import time
from datetime import datetime
from typing import Dict, List, Optional

from fastapi import Depends
from pydantic import BaseModel

import edit_limits
import study_extras

H: dict = {}
HINTS = "fix_hints"
KIND = "과제 제출"
STAGES = ("reason", "hint1", "hint2", "explain", "done")
RESULTS = {"hint1": "힌트 1로 고침", "hint2": "힌트 2로 고침", "explain": "해설 보고 이해", "ask": "선생님께 질문",
           "video": "영상 보고 이해", "video_ask": "영상 해설 부탁", "fixed": "다시 풀기로 고침"}
ASKED = ("ask", "video_ask")          # 선생님이 답해 줘야 하는 결과
WHY_MIN = 5
_preview: Dict[str, dict] = {}       # 원장님 체험(미리보기 학생)은 저장하지 않는다


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ── 한 문항의 단계 (DB 없이 시험할 수 있게 따로 둔다) ─────────────
def new_item() -> dict:
    return {"stage": "reason", "reason": "", "tries": [], "result": "", "why": "", "at": ""}


def step(item: dict, action: str, value: str, key_slot: str, has_expl: bool, matches, has_video: bool = False) -> dict:
    """item 을 한 단계 진행한다. → {"ok": 맞힘 여부(답일 때), "error": 막힌 이유}"""
    st = item.get("stage", "reason")
    value = str(value or "").strip()
    if st == "done":
        return {"error": "이미 끝낸 문항이에요."}
    if action == "later":                 # 이 문제는 나중에 한 번 더 풀어보기 — 단계는 그대로 두고 표시만
        item["later"] = True
        return {"later": True}
    res = _advance(item, st, action, value, key_slot, has_expl, matches, has_video)
    if not res.get("error"):
        item.pop("later", None)           # 다시 손댄 문항은 '나중에' 표시를 뗀다
    return res


def _advance(item: dict, st: str, action: str, value: str, key_slot: str, has_expl: bool, matches, has_video: bool) -> dict:
    if action == "reason":
        if st != "reason":
            return {"error": "이미 이유를 골랐어요."}
        if value not in study_extras.REASONS:
            return {"error": "틀린 이유를 하나 골라 주세요."}
        item["reason"], item["stage"] = value, "hint1"
        return {}
    if action == "answer":
        if st not in ("hint1", "hint2"):
            return {"error": "지금은 답을 낼 차례가 아니에요."}
        if not value:
            return {"error": "답을 골라 주세요."}
        for i, ch in enumerate("①②③④⑤"):
            value = value.replace(ch, str(i + 1))
        ok = value != "?" and bool(matches(value, key_slot))
        item["tries"] = (item.get("tries") or []) + [value[:40]]
        if ok:
            item["result"], item["stage"] = st, "done"
        else:
            item["stage"] = "hint2" if st == "hint1" else "explain"
        return {"ok": ok}
    if action == "why":
        if st != "explain":
            return {"error": "해설을 먼저 봐야 해요."}
        if not has_expl:
            return {"error": "해설이 없는 문항이에요. 선생님께 질문해 주세요."}
        if len(value) < WHY_MIN:
            return {"error": f"왜 그게 답인지 {WHY_MIN}글자 넘게 써 주세요."}
        item["why"], item["result"], item["stage"] = value[:300], "explain", "done"
        return {}
    if action == "video":
        if st != "explain":
            return {"error": "힌트를 다 본 뒤에 영상을 볼 수 있어요."}
        if not has_video:
            return {"error": "이 문항은 아직 해설 영상이 없어요. 선생님께 영상 해설을 부탁해 주세요."}
        if len(value) < WHY_MIN:
            return {"error": f"영상을 보고 왜 그게 답인지 {WHY_MIN}글자 넘게 써 주세요."}
        item["why"], item["result"], item["stage"] = value[:300], "video", "done"
        return {}
    if action in ("ask", "video_ask"):
        if st != "explain":
            return {"error": "힌트를 다 본 뒤에 질문할 수 있어요."}
        item["result"], item["stage"] = action, "done"
        if value:
            item["why"] = value[:300]
        return {}
    return {"error": "알 수 없는 동작이에요."}


def is_later(it: Optional[dict]) -> bool:
    return bool(it) and bool(it.get("later")) and it.get("stage") != "done"


def current_no(items: dict, wrongs: List[int]) -> Optional[int]:
    """지금 고칠 문항: 넘기지 않은 문항 가운데 맨 앞. 남은 것이 모두 '나중에'로 넘긴 문항이면 그 가운데 맨 앞."""
    left = [n for n in wrongs if (items.get(str(n)) or {}).get("stage") != "done"]
    return next((n for n in left if not is_later(items.get(str(n)))), left[0] if left else None)


def may_work_on(items: dict, wrongs: List[int], no: int) -> bool:
    """차례대로 고친다. 넘기지 않은 문항이 남아 있으면 그 맨 앞 문항만, 넘긴 문항만 남았으면 그 가운데 아무거나."""
    cur = current_no(items, wrongs)
    if cur is None or no == cur:
        return cur is not None
    return is_later(items.get(str(cur))) and is_later(items.get(str(no)))


# ── 힌트 ─────────────────────────────────────────────────
HINT_PROMPT = """아래는 학생이 틀린 국어 문항들입니다. 학생은 곧 혼자 다시 풉니다. 문항마다 힌트 두 개를 쓰세요.
- hint1: 어디를 다시 볼지. 1문장, 60자 이내. (예: "3문단에서 필자가 '그러나' 뒤에 한 말을 다시 읽어 봐.")
- hint2: 답을 고르는 근거나 핵심 개념. 1~2문장, 100자 이내. hint1보다 더 구체적으로.
- 두 힌트 모두 정답 번호, 정답 선택지의 문장, '정답은'이라는 말을 절대 쓰지 마세요. 학생에게 말하듯 반말로.
- 해설이 있으면 해설의 근거를 바탕으로 쓰세요. 없는 내용을 지어내지 마세요.
오직 JSON 배열만 출력하세요: [{{"no": "1", "hint1": "...", "hint2": "..."}}, ...]

[문항]
{content}"""

GENERIC = ("발문이 무엇을 묻는지 다시 읽고, 지문에서 그 내용이 나오는 곳을 찾아 밑줄을 그어 봐.",
           "선택지를 하나씩 지문의 문장과 맞대어 보고, 지문에 근거가 없는 말이 들어간 선택지를 지워 봐.")


def clean_hint(t: str, answer: str = "") -> str:
    t = re.sub(r"정답\s*(은|는|이|:)?\s*[①-⑩\d]+\s*(번)?[^.!?\n]*[.!?]?", "", str(t or ""))
    t = re.sub(r"[①-⑩]", "", t)
    a = str(answer or "").strip()
    if a and not re.fullmatch(r"[\d/+|]+", a) and len(a) >= 2:
        t = t.replace(a, "○○")          # 단답형 정답 글자가 그대로 들어가면 가린다
    return re.sub(r"\s+", " ", t).strip()[:200]


def fallback_hints(expl: str) -> dict:
    """AI가 실패했을 때: 힌트 1은 일반 안내, 힌트 2는 해설 첫 문장에서 정답 표시를 지운 것."""
    first = re.split(r"(?<=[.!?다])\s+", clean_hint(expl))[0] if expl else ""
    return {"hint1": GENERIC[0], "hint2": first[:120] if len(first) >= 10 else GENERIC[1]}


def make_hints(rows: List[dict]) -> Dict[str, dict]:
    """rows: [{no, problem, answer, explanation}] → {no: {hint1, hint2}}. 한 번에 한 번만 AI를 부른다."""
    if not rows:
        return {}
    blocks = [f"### {r['no']}번\n[문제] {str(r.get('problem') or '(문제 글 없음)')[:2500]}\n[정답] {r.get('answer', '')}\n"
              f"[해설] {str(r.get('explanation') or '(해설 없음)')[:1500]}" for r in rows]
    resp = H["safe_generate"]([HINT_PROMPT.format(content="\n\n".join(blocks)[:60000])], False, False, 90)
    m = re.search(r"\[.*\]", getattr(resp, "text", "") or "", re.S)
    got = json.loads(m.group(0)) if m else []
    ans = {str(r["no"]): r.get("answer", "") for r in rows}
    out = {}
    for g in got:
        if not isinstance(g, dict):
            continue
        no = str(g.get("no", "")).strip()
        h1, h2 = clean_hint(g.get("hint1"), ans.get(no)), clean_hint(g.get("hint2"), ans.get(no))
        if no in ans and len(h1) >= 6 and len(h2) >= 6:
            out[no] = {"hint1": h1, "hint2": h2}
    return out


def _db():
    return H["db"]()


def _hw_rows(title: str, hw: dict, nos: List[int]) -> List[dict]:
    import qna_problem
    paper = None
    if hw.get("has_paper"):
        d = _db().collection("homework_papers").document(H["sanitize_doc_id"](title)).get()
        paper = (d.to_dict() or {}) if d.exists else None
    try:
        info = qna_problem.lookup(hw, nos, paper, None, None, with_answers=True)
    except Exception as e:
        print("[오답 고치기] 문제 글 찾기 실패:", e)
        info = {"items": []}
    by = {int(it.get("no", 0) or 0): it for it in info.get("items") or []}
    key = list(hw.get("answers") or [])
    expl = H["parse_explanation_map"](hw.get("explanations"))
    out = []
    for n in nos:
        it = by.get(n) or {}
        text = "\n".join(x for x in (it.get("intro"), it.get("passage"), it.get("problem")) if str(x or "").strip())
        out.append({"no": str(n), "problem": text, "answer": str(key[n - 1]) if n - 1 < len(key) else "",
                    "explanation": expl.get(str(n), "")})
    return out


def hints_for(title: str, hw: dict, nos: List[int]) -> Dict[str, dict]:
    """과제 문항 힌트. 저장해 둔 것이 없는 문항만 한꺼번에 만든다."""
    ref = _db().collection(HINTS).document(H["sanitize_doc_id"](title))
    snap = ref.get()
    have = dict(((snap.to_dict() or {}) if snap.exists else {}).get("items") or {})
    need = [n for n in nos if str(n) not in have][:30]
    if need:
        rows = _hw_rows(title, hw, need)
        try:
            made = make_hints(rows)
        except Exception as e:
            print("[오답 고치기] 힌트 만들기 실패:", e)
            made = {}
        if made:
            have.update(made)
            ref.set({"title": title, "items": have, "updated_at": _now()}, merge=True)
        for r in rows:          # AI가 못 만든 문항은 이번만 대신 힌트 (저장 안 함 — 다음에 다시 만든다)
            have.setdefault(r["no"], fallback_hints(r["explanation"]))
    return have


# ── 학생 화면에 보낼 것 ───────────────────────────────────
def view(state: dict, wrongs: List[int], key: list, expl: dict, mine: list, hints: dict, problems: dict,
         videos: Optional[dict] = None) -> dict:
    items, cur, videos = [], None, videos or {}
    for n in wrongs:
        it = (state.get("items") or {}).get(str(n)) or new_item()
        st = it.get("stage", "reason")
        h = hints.get(str(n)) or {}
        slot = str(key[n - 1]) if n - 1 < len(key) else ""
        row = {"no": n, "stage": st, "reason": it.get("reason", ""), "result": it.get("result", ""),
               "result_label": RESULTS.get(it.get("result", ""), ""), "tries": len(it.get("tries") or []),
               "kind": H["slot_kind"](slot) if slot else "choice",
               "mine": str(mine[n - 1]) if n - 1 < len(mine) and mine[n - 1] not in (None, "") else "",
               "has_explanation": bool(expl.get(str(n))), "problem": problems.get(str(n), ""), "later": is_later(it)}
        if st in ("hint1", "hint2", "explain", "done"):
            row["hint1"] = h.get("hint1", "")
        if st in ("hint2", "explain", "done") and (st != "done" or it.get("result") != "hint1"):
            row["hint2"] = h.get("hint2", "")
        if st in ("explain", "done"):
            row["explanation"] = expl.get(str(n), "")
            row["video"] = videos.get(str(n), "")
        if st == "done":
            row["why"] = it.get("why", "")
        items.append(row)
    cur = current_no(state.get("items") or {}, wrongs)
    done = [r for r in items if r["stage"] == "done"]
    later = [r["no"] for r in items if r["later"]]
    return {"items": items, "current": cur, "done": len(done), "total": len(items), "later": later,
            # 남은 것이 모두 '나중에 한 번 더 풀어보기'로 넘긴 문항이다
            "only_later": bool(later) and len(done) + len(later) == len(items),
            "finished": bool(items) and len(done) == len(items)}


def summarize(name: str, rep: dict) -> dict:
    """원장님 화면 한 줄."""
    wrongs = sorted(int(w) for w in (rep.get("wrongs") or []) if str(w).isdigit())
    items = ((rep.get("fix") or {}).get("items")) or {}
    counts = {k: 0 for k in RESULTS}
    pending, asked, video_asked, later = [], [], [], []
    for n in wrongs:
        it = items.get(str(n)) or {}
        if it.get("stage") == "done":
            counts[it.get("result") or "explain"] = counts.get(it.get("result") or "explain", 0) + 1
            if it.get("result") in ASKED:
                asked.append(n)
            if it.get("result") == "video_ask":
                video_asked.append(n)
        else:
            pending.append(n)
            if is_later(it):
                later.append(n)
    started = any(items.get(str(n)) for n in wrongs)
    return {"name": name, "wrong": len(wrongs), "done": len(wrongs) - len(pending), "pending": pending,
            "asked": asked, "video_asked": video_asked, "later": later, "counts": counts, "started": started,
            "finished": bool(wrongs) and not pending, "done_at": (rep.get("fix") or {}).get("done_at", "")}


class FixReq(BaseModel):
    student_name: str
    title: str
    no: int = 0
    action: str = ""          # reason · answer · why · ask · video · video_ask
    value: str = ""


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]

    def _load(name: str, title: str):
        """→ (report id, report, 과제, 정답표, 해설, 틀린 문항) 또는 오류 글"""
        hw = H["homework_doc"](title)
        if not hw:
            return "그런 과제가 없어요."
        key = H["parse_answer_list"](hw.get("answers") or [])
        if not key:
            return "정답표가 없는 과제라 고치기를 할 수 없어요."
        rid, rep = H["find_report"](name, title, KIND)
        if not rid:
            return "먼저 과제를 내야 고칠 수 있어요."
        if H["is_preview"](name):        # 원장님 체험: 고친 기록은 메모리에만 (리포트는 건드리지 않는다)
            rep, rid = {**rep, "fix": _preview.get(f"{name}|{title}") or {}}, None
        wrongs = sorted({int(w) for w in (rep.get("wrongs") or []) if str(w).isdigit() and 0 < int(w) <= len(key)})
        wrongs = [n for n in wrongs if H["slot_kind"](key[n - 1]) != "none"]
        expl = H["parse_explanation_map"](hw.get("explanations"))
        return rid, rep, hw, key, expl, wrongs

    def _videos(hw: dict) -> dict:
        meta = study_extras.parse_meta_map(hw.get("qmeta"))
        return {k: str(v.get("video") or "") for k, v in meta.items() if str(v.get("video") or "").startswith("http")}

    def _problems(title: str, hw: dict, nos: List[int]) -> dict:
        try:
            import qna_problem
            paper = None
            if hw.get("has_paper"):
                d = _db().collection("homework_papers").document(H["sanitize_doc_id"](title)).get()
                paper = (d.to_dict() or {}) if d.exists else None
            info = qna_problem.lookup(hw, nos, paper, None, None, with_answers=False)
            return {str(it.get("no")): "\n".join(x for x in (it.get("intro"), it.get("passage"), it.get("problem"))
                                                if str(x or "").strip())[:4000] for it in info.get("items") or []}
        except Exception:
            return {}

    def _respond(name, title, rep, hw, key, expl, wrongs, extra=None):
        state = rep.get("fix") or {}
        started = [n for n in wrongs if ((state.get("items") or {}).get(str(n)) or {}).get("stage", "reason") != "reason"]
        # 첫 문항을 시작할 때 그 학생의 틀린 문항 힌트를 한 번에 만든다 (AI 한 번)
        hints = hints_for(title, hw, wrongs) if started else {}
        out = view(state, wrongs, key, expl, rep.get("mine") or [], hints, _problems(title, hw, wrongs), _videos(hw))
        return {"success": True, "title": title, "reasons": study_extras.REASONS, **out, **(extra or {})}

    @app.post("/api/homework/fix")
    async def fix_state(req: FixReq):
        import asyncio
        name, title = req.student_name.strip(), req.title.strip()
        got = await asyncio.to_thread(_load, name, title)
        if isinstance(got, str):
            return {"success": False, "detail": got}
        rid, rep, hw, key, expl, wrongs = got
        if not wrongs:
            return {"success": True, "title": title, "items": [], "total": 0, "done": 0, "finished": True, "current": None}
        return await asyncio.to_thread(_respond, name, title, rep, hw, key, expl, wrongs)

    @app.post("/api/homework/fix/step")
    async def fix_step(req: FixReq):
        import asyncio
        name, title = req.student_name.strip(), req.title.strip()
        got = await asyncio.to_thread(_load, name, title)
        if isinstance(got, str):
            return {"success": False, "detail": got}
        rid, rep, hw, key, expl, wrongs = got
        if req.no not in wrongs:
            return {"success": False, "detail": "고칠 문항이 아니에요."}
        state = dict(rep.get("fix") or {})
        items = dict(state.get("items") or {})
        # 순서대로: 앞 문항을 끝내거나 '나중에'로 넘겨야 다음 문항으로 간다
        first_open = current_no(items, wrongs)
        if first_open is not None and not may_work_on(items, wrongs, req.no):
            # 이름표가 붙은 과제(독서 1~10 · 문학 1~10 …)면 종이 번호로 말한다
            lab = study_extras.section_label(study_extras.clean_sections(hw.get("sections"), len(key)), first_open)
            return {"success": False, "detail": f"{lab or first_open}번부터 차례대로 고쳐요."}
        it = dict(items.get(str(req.no)) or new_item())
        res = step(it, req.action, req.value, str(key[req.no - 1]), bool(expl.get(str(req.no))), H["answer_matches"],
                   has_video=bool(_videos(hw).get(str(req.no))))
        if res.get("error"):
            return {"success": False, "detail": res["error"]}
        it["at"] = _now()
        items[str(req.no)] = it
        state["items"] = items
        if all((items.get(str(n)) or {}).get("stage") == "done" for n in wrongs):
            state.setdefault("done_at", _now())
        rep = {**rep, "fix": state}
        if rid is None:
            _preview[f"{name}|{title}"] = state
        else:
            upd = {"fix": state}
            if req.action == "reason":
                # 힌트를 보기 시작한 문항은 OMR을 다시 내어 점수를 바꿀 수 없게 잠근다 + 틀린 이유는 약점 분석에도
                counts = edit_limits.load_counts(rep)
                counts[req.no] = max(counts.get(req.no, 0), edit_limits.MAX_EDITS)
                upd["q_edits"] = edit_limits.dump_counts(counts)
                upd["reasons"] = {**(rep.get("reasons") or {}), str(req.no): it["reason"]}
            await asyncio.to_thread(lambda: _db().collection("reports").document(rid).update(upd))
        return await asyncio.to_thread(_respond, name, title, rep, hw, key, expl, wrongs, {"last": {"no": req.no, **res}})

    @app.get("/api/admin/homework/fix_status", dependencies=[Depends(verify_admin)])
    def fix_status(title: str):
        rows = []
        for d in (_db().collection("reports").where("task_name", "==", title).limit(400).stream()):
            r = d.to_dict() or {}
            if r.get("type") != KIND:
                continue
            rows.append((str(r.get("submitted_at", "")), r))
        latest = {}
        for at, r in sorted(rows, key=lambda x: x[0]):
            latest[r.get("student_name", "")] = r
        out = [summarize(n, r) for n, r in latest.items() if n]
        out.sort(key=lambda x: (x["finished"], not x["started"], x["name"]))
        return {"success": True, "title": title, "rows": out, "labels": RESULTS}
