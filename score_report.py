"""학생 성적 리포트 (2026-12-28 원장님).

학생이 [성적 리포트]를 누르면 한 화면에서 본다.
  ① 지금까지 낸 숙제와 점수(안 낸 숙제 포함)  ② 클리닉 결과(클리닉 과제 · 키오스크 클리닉)
  ③ 취약 영역(약점 분석)                      ④ 앞으로의 제언

AI를 쓰지 않는다 — 제언은 기록에서 드러난 숫자와 정해 둔 문장으로만 쓴다(없는 말을 지어내지 않게).
정답 · 해설은 내보내지 않는다. 계산은 DB 없이 돌아가는 build() 에 모아 따로 시험한다.

쓰는 기록
  reports    type "과제 제출"(homework_kind: class · clinic) · "클리닉"(키오스크 클리닉, score 0~100)
  homeworks  과제(마감 · 묶음 · 정답 · 이름표 묶음 · 문항 유형)
"""
import urllib.parse
from datetime import date, timedelta
from typing import Callable, Iterable, List, Optional

import clinic_report
import homework_status as hs

H: dict = {}
HW_KIND = "과제 제출"
KIOSK_KIND = "클리닉"
LIST_MAX = 60           # 화면에 보내는 숙제 · 클리닉 줄 수
ADVICE_MAX = 6
TREND_N = 3             # 최근 n개와 그 앞 n개의 평균을 견준다
FIX_START = "2026-12-19"  # 오답 고치기가 생긴 날 — 그 전에 낸 숙제에는 '오답 고치기 남음'을 붙이지 않는다
TREND_GAP = 5           # 이만큼(점) 넘게 차이 나야 올랐다 · 내렸다고 한다
REASON_ADVICE = {
    "찍음": "몰라서 찍은 문제가 많아요. 개념을 먼저 확인하고, 그래도 모르는 문제는 선생님께 질문하세요.",
    "모름": "'잘 모르겠다'고 표시한 문제가 많아요. 그 문제들의 해설부터 읽고, 그래도 모르면 선생님께 질문하세요.",
    "둘 중 고민": "둘 중에서 고민하다 틀린 문제가 많아요. 두 선지가 어디서 갈리는지 지문에서 근거를 찾아 표시하세요.",
    "잘못 봄": "문제를 잘못 읽어 틀린 문제가 있어요. 발문의 '옳은 것 · 옳지 않은 것'에 표시하고 푸세요.",
}


def _when(r: dict) -> str:
    return str((r or {}).get("updated_at") or (r or {}).get("submitted_at") or "")


def latest_by_title(reports: Iterable[dict], kind: str) -> dict:
    """같은 과제를 여러 번 냈으면 가장 나중 기록."""
    out = {}
    for r in reports or []:
        if (r or {}).get("type") != kind:
            continue
        t = str(r.get("task_name") or "").strip()
        if t and (t not in out or _when(r) >= _when(out[t])):
            out[t] = r
    return out


def _pct(frac) -> Optional[int]:
    return round(100 * frac[0] / frac[1]) if frac and frac[1] else None


def _avg(v: List[int]) -> Optional[int]:
    return round(sum(v) / len(v)) if v else None


def hw_row(hw: dict, rep: Optional[dict], skip: Iterable[int], passed: bool) -> dict:
    """과제 하나 → 화면 한 줄. rep 가 없으면 안 낸 과제."""
    title = str(hw.get("title") or (rep or {}).get("task_name") or "").strip()
    deadline = str(hw.get("deadline") or "").strip()
    row = {"title": title, "group": str(hw.get("group") or ""), "deadline": deadline.replace("T", " ")[:16],
           "kind": "clinic" if (rep or {}).get("homework_kind") == "clinic" or H["normalize_homework_kind"](hw.get("kind")) == "clinic" else "class"}
    st = hs.student_status(rep, passed, bool(deadline))
    row["status"] = st["status"]
    if not rep:
        return row
    row["at"] = str(rep.get("submitted_at") or "")[:10]
    b = clinic_report.build(rep, {**hw, "title": title}, skip)
    if b["last"]:
        row["score"], row["percent"] = list(b["last"]), _pct(b["last"])
    elif st.get("percent") is not None:
        row["percent"] = st["percent"]
    if b["two"] and b["first"]:
        row["first"], row["first_percent"] = list(b["first"]), _pct(b["first"])
    if b["sections"]:
        row["sections"] = [{"name": s["name"], "correct": s["correct"], "total": s["total"]} for s in b["sections"]]
    if b["speed"]:
        row["speed"] = b["speed"]
    if b["fix"]["wrong"] and row["at"] >= FIX_START:
        row["fix"] = {"wrong": b["fix"]["wrong"], "done": b["fix"]["done"], "pending": b["fix"]["pending"]}
    return row


def _trend(rows: List[dict]) -> str:
    """새 것부터 놓인 줄에서 최근 n개와 그 앞 n개의 평균을 견준다. 'up' · 'down' · 'same' · ''(견줄 만큼 없음)."""
    p = [r["percent"] for r in rows if r.get("percent") is not None]
    if len(p) < TREND_N * 2:
        return ""
    gap = _avg(p[:TREND_N]) - _avg(p[TREND_N:TREND_N * 2])
    return "up" if gap > TREND_GAP else ("down" if gap < -TREND_GAP else "same")


def fix_left(rows: List[dict], since: str) -> int:
    """남은 오답 고치기 문항 수 — 최근(since 뒤)에 낸 과제만 센다. 오래전 과제까지 세면 끝이 없다."""
    return sum((r.get("fix") or {}).get("pending", 0) for r in rows if str(r.get("at") or "") >= since)


def summary_of(rows: List[dict], since: str = "") -> dict:
    done = [r for r in rows if r["status"] in ("submitted", "late")]
    missing = [r for r in rows if r["status"] == "missing"]
    due = len(done) + len(missing)                      # 마감 전(pending)은 제출률에서 뺀다
    return {"given": len(rows), "submitted": len(done), "late": len([r for r in done if r["status"] == "late"]),
            "missing": len(missing), "pending": len([r for r in rows if r["status"] == "pending"]),
            "rate": round(100 * len(done) / due) if due else None,
            "average": _avg([r["percent"] for r in done if r.get("percent") is not None]),
            "trend": _trend(done), "fix_pending": fix_left(done, since)}


def advice(homework: List[dict], clinic: List[dict], weak: dict, since: str = "") -> List[str]:
    """앞으로의 제언 — 급한 것부터. 기록에서 드러난 것만 정해 둔 문장으로."""
    out = []
    both = homework + [c for c in clinic if c.get("source") == "homework"]
    missing = [r for r in both if r["status"] == "missing"]
    if missing:
        first = missing[-1]["title"]                    # 가장 오래 밀린 것부터
        out.append(f"아직 안 낸 숙제가 {len(missing)}개 있어요. '{first}'부터 내 보세요." if len(missing) > 1
                   else f"'{first}' 숙제를 아직 안 냈어요. 먼저 내 보세요.")
    pend = fix_left(both, since)
    if pend:
        out.append(f"오답 고치기가 {pend}문항 남아 있어요. 틀린 문제를 끝까지 고쳐야 같은 문제를 다시 틀리지 않아요.")
    w = (weak or {}).get("weak") or []
    if w:
        t = w[0]
        rate = f"(정답률 {t['correct_rate']}%)" if t.get("correct_rate") is not None else ""
        tail = {"down": " 요즘 더 틀리고 있으니 가장 먼저 챙기세요.", "new": " 요즘 새로 틀리기 시작했어요.",
                "up": " 나아지고 있으니 조금만 더 하면 돼요."}.get(t.get("trend"), "")
        out.append(f"'{t['tag']}' 유형이 가장 약해요{rate}. 이 유형에서 틀린 문제의 해설을 다시 읽고 한 번 더 풀어 보세요.{tail}")
        if len(w) > 1:
            out.append("그다음으로 " + " · ".join(f"'{x['tag']}'" for x in w[1:3]) + " 유형도 틀린 문제를 다시 봐 두세요.")
    reasons = (weak or {}).get("reasons") or {}
    top = max(reasons.items(), key=lambda kv: kv[1], default=None)
    if top and top[1] >= 2 and top[0] in REASON_ADVICE:
        out.append(REASON_ADVICE[top[0]])
    two = [c for c in clinic if c.get("first_percent") is not None]
    if any(c.get("speed") == "slow" for c in two[:TREND_N]):
        out.append("제한 시간 안에 다 풀지 못한 클리닉 과제가 있어요. 지문 한 세트마다 시간을 정해 두고 푸는 연습을 하세요.")
    tr = _trend([r for r in homework if r["status"] in ("submitted", "late")])
    if tr == "down":
        out.append("최근 숙제 점수가 그 전보다 내려갔어요. 숙제를 내기 전에 틀린 문제를 한 번 더 확인하세요.")
    elif tr == "up":
        out.append("최근 숙제 점수가 그 전보다 올랐어요. 지금 하는 방법을 그대로 이어 가세요.")
    if not out:
        done = [r for r in both if r["status"] in ("submitted", "late")]
        out.append("밀린 숙제도, 남은 오답도 없어요. 지금처럼 이어 가세요." if done
                   else "아직 기록이 없어요. 숙제를 내면 여기에 점수와 약한 부분이 모여요.")
    return out[:ADVICE_MAX]


def build(reports: Iterable[dict], homeworks: Iterable[dict], weak: Optional[dict], today: date,
          visible: Callable[[dict], bool], deadline_passed: Callable[[str], bool],
          skip_of: Callable[[dict], Iterable[int]]) -> dict:
    """reports: 그 학생의 기록 전체. homeworks: 과제 전체(정답 포함 — 여기서만 쓰고 내보내지 않는다).
    visible(hw): 그 학생에게 나간 과제인지. → {summary, homework, clinic, weak, advice}"""
    reports = list(reports or [])
    mine = latest_by_title(reports, HW_KIND)
    rows, seen = [], set()
    for hw in homeworks or []:
        title = str((hw or {}).get("title") or "").strip()
        if not title or title in seen:
            continue
        rep = mine.get(title)
        deadline = str(hw.get("deadline") or "").strip()
        if not rep:
            # 안 낸 과제는 지금 그 학생에게 보이는 것만, 그리고 지난 45일 안(또는 마감 전) 것만 센다 — 원장님 제출표와 같은 기준
            anchor = hs.parse_day(deadline) or hs.parse_day(hw.get("created_at"))
            if hw.get("hidden") or not visible(hw) or anchor is None or anchor < today - timedelta(days=hs.STUDENT_DAYS):
                continue
        seen.add(title)
        row = hw_row(hw, rep, skip_of(hw) if rep else (), bool(deadline) and deadline_passed(deadline))
        row["_sort"] = _when(rep) if rep else (deadline or str(hw.get("created_at") or ""))
        rows.append(row)
    for title, rep in mine.items():                      # 과제가 지워졌어도 낸 기록은 남긴다
        if title not in seen:
            row = hw_row({"title": title}, rep, (), False)
            row["_sort"] = _when(rep)
            rows.append(row)
    rows.sort(key=lambda r: str(r.pop("_sort")).replace("T", " "), reverse=True)
    homework = [r for r in rows if r["kind"] == "class"]
    clinic = [{**r, "source": "homework"} for r in rows if r["kind"] == "clinic"]
    for title, rep in latest_by_title(reports, KIOSK_KIND).items():
        try:
            score = max(0, min(100, round(float(rep.get("score")))))
        except (TypeError, ValueError):
            score = None
        clinic.append({"source": "kiosk", "title": title, "status": "submitted", "at": str(rep.get("submitted_at") or "")[:10],
                       "percent": score, "note": str(rep.get("clinic_summary") or "").strip()[:200]})
    clinic.sort(key=lambda r: r.get("at") or r.get("deadline") or "", reverse=True)
    w = weak or {}
    weak_out = {"weak": list(w.get("weak") or [])[:5], "strong": list(w.get("strong") or [])[:3],
                "reasons": dict(w.get("reasons") or {}), "tasks": int(w.get("tasks") or 0)}
    since = (today - timedelta(days=hs.STUDENT_DAYS)).isoformat()
    return {"summary": {"homework": summary_of(homework, since), "clinic": summary_of(clinic, since)},
            "homework": homework[:LIST_MAX], "clinic": clinic[:LIST_MAX],
            "weak": weak_out, "advice": advice(homework, clinic, weak_out, since)}


def weak_view(res: dict) -> dict:
    """약점 분석 결과에서 학생에게 보일 만큼만(유형 · 정답률 · 흐름 · 틀린 이유 수)."""
    import weakness
    v = weakness.student_view(res or {}, top=5)
    return {**v, "reasons": dict((res or {}).get("reasons") or {})}


def register(app, helpers: dict):
    H.update(helpers)

    def _skip(hw: dict) -> set:
        key = H["parse_answer_list"](hw.get("answers") or [])
        return {i + 1 for i, a in enumerate(key) if H["is_skip_slot"](a)}

    @app.get("/api/student/score_report")
    def score_report(student_name: str = ""):
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        name = urllib.parse.unquote(student_name or "").strip()
        if not name:
            return {"success": False, "detail": "학생 정보가 없습니다."}
        today = H["now_kst"]().date()
        if H["is_preview"](name):                        # 원장님 체험: 기록이 없는 새 학생처럼
            return {"success": True, **build([], [], None, today, lambda h: False, H["deadline_passed"], _skip)}
        info = H["student_targeting_info"](name)
        if info is None:
            return {"success": False, "detail": "학생 명단에 없는 이름입니다."}
        reports = [r.to_dict() or {} for r in db.collection("reports").where("student_name", "==", name).stream()][:3000]
        homeworks = [{"title": d.id, **(d.to_dict() or {})} for d in db.collection("homeworks").stream()]
        try:
            weak = weak_view(H["weakness_of"](name, list(reports)))
        except Exception as e:
            print("[성적 리포트] 약점 분석 실패:", type(e).__name__)
            weak = None
        res = build(reports, homeworks, weak, today, lambda h: H["homework_visible_to_student"](h, name, info),
                    H["deadline_passed"], _skip)
        return {"success": True, **res}
