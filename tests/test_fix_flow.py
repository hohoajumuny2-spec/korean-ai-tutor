import fastapi
from fastapi.testclient import TestClient

import fix_flow as ff


def m(a, b):
    return str(a).strip() == str(b).strip()


def test_step_order_hint1_fix():
    it = ff.new_item()
    assert ff.step(it, "answer", "3", "3", True, m)["error"]        # 이유부터
    assert not ff.step(it, "reason", "two", "3", True, m).get("error")
    assert it["stage"] == "hint1"
    assert ff.step(it, "answer", "③", "3", True, m) == {"ok": True}
    assert it["stage"] == "done" and it["result"] == "hint1"


def test_step_to_explain_then_why_or_ask():
    it = ff.new_item()
    ff.step(it, "reason", "guess", "3", True, m)
    assert ff.step(it, "answer", "1", "3", True, m) == {"ok": False} and it["stage"] == "hint2"
    assert ff.step(it, "answer", "?", "3", True, m) == {"ok": False} and it["stage"] == "explain"
    assert ff.step(it, "why", "몰라", "3", True, m)["error"]          # 너무 짧다
    assert not ff.step(it, "why", "2문단에 근거가 있어서", "3", True, m).get("error")
    assert it["result"] == "explain" and it["tries"] == ["1", "?"]
    it2 = {"stage": "explain", "tries": []}
    assert ff.step(it2, "why", "해설이 없는데 씀", "3", False, m)["error"]
    assert not ff.step(it2, "ask", "", "3", False, m).get("error") and it2["result"] == "ask"


def test_clean_hint_hides_answer():
    assert "③" not in ff.clean_hint("정답은 ③번이다. 3문단을 봐.")
    assert ff.clean_hint("훈민정음을 떠올려 봐", "훈민정음") == "○○을 떠올려 봐"
    fb = ff.fallback_hints("정답은 ②번이다. 2문단에서 필자는 반대한다.")
    assert "②" not in fb["hint2"]


def test_view_reveals_step_by_step():
    state = {"items": {"2": {"stage": "hint1", "reason": "two"}, "5": {"stage": "done", "result": "hint1"}}}
    hints = {"2": {"hint1": "A", "hint2": "B"}, "5": {"hint1": "C", "hint2": "D"}}
    ff.H["slot_kind"] = lambda s: "choice"
    v = ff.view(state, [2, 5, 7], ["1", "3", "1", "1", "2", "1", "4"], {"2": "해설2", "5": "해설5"}, ["1", "1"], hints, {})
    a, b, c = v["items"]
    assert a["hint1"] == "A" and "hint2" not in a and "explanation" not in a
    assert b["explanation"] == "해설5" and "hint2" not in b         # 힌트 1로 고쳤으면 힌트 2는 안 보여도 된다
    assert c["stage"] == "reason" and "hint1" not in c
    assert v["current"] == 2 and v["done"] == 1 and not v["finished"]
    assert "answer" not in str(v)                                     # 정답은 보내지 않는다


# ── 엔드포인트 (가짜 DB) ─────────────────────────────────
class Snap:
    def __init__(self, d): self._d = d; self.exists = d is not None
    def to_dict(self): return dict(self._d or {})


class Doc:
    def __init__(self, store, col, id): self.s, self.c, self.id = store, col, id
    def get(self): return Snap(self.s.setdefault(self.c, {}).get(self.id))
    def set(self, d, merge=False):
        cur = self.s.setdefault(self.c, {}).get(self.id) or {}
        self.s[self.c][self.id] = {**cur, **d} if merge else d
    def update(self, d): self.s[self.c][self.id].update(d)


class Col:
    def __init__(self, store, name): self.s, self.n = store, name
    def document(self, id): return Doc(self.s, self.n, id)


class DB:
    def __init__(self): self.store = {}
    def collection(self, n): return Col(self.store, n)


def make_app(ai_text):
    db = DB()
    db.store["reports"] = {"r1": {"student_name": "학생", "task_name": "과제", "type": "과제 제출",
                                  "wrongs": [1, 3], "mine": ["2", "1", "5"], "reasons": {}}}
    hw = {"answers": ["1", "1", "4"], "explanations": {"1": "정답은 ①이다. 1문단 근거.", "3": "4가 맞다."}}

    class R:
        text = ai_text
    calls = []
    app = fastapi.FastAPI()
    ff._preview.clear()
    ff.register(app, {
        "verify_admin": lambda: True, "safe_generate": lambda c, *a: calls.append(1) or R(), "db": lambda: db,
        "sanitize_doc_id": lambda s: s, "find_report": lambda n, t, k: ("r1", db.store["reports"]["r1"]) if n == "학생" else (None, {}),
        "homework_doc": lambda t: hw if t == "과제" else {}, "parse_answer_list": list,
        "parse_explanation_map": lambda x: dict(x or {}), "answer_matches": m, "slot_kind": lambda s: "choice",
        "is_preview": lambda n: False,
    })
    return TestClient(app), db, calls


def test_endpoints_full_flow():
    c, db, calls = make_app('[{"no": "1", "hint1": "1문단을 다시 봐.", "hint2": "필자의 주장을 찾아봐."},'
                            '{"no": "3", "hint1": "마지막 문단을 봐.", "hint2": "예시가 무엇인지 봐."}]')
    r = c.post("/api/homework/fix", json={"student_name": "학생", "title": "과제"}).json()
    assert r["total"] == 2 and r["current"] == 1 and not calls          # 시작 전엔 AI를 부르지 않는다
    assert c.post("/api/homework/fix/step", json={"student_name": "학생", "title": "과제", "no": 3, "action": "reason", "value": "two"}).json()["success"] is False
    r = c.post("/api/homework/fix/step", json={"student_name": "학생", "title": "과제", "no": 1, "action": "reason", "value": "two"}).json()
    assert r["items"][0]["hint1"] == "1문단을 다시 봐." and len(calls) == 1
    rep = db.store["reports"]["r1"]
    assert rep["q_edits"] == {"1": 2} and rep["reasons"] == {"1": "two"}  # OMR로 점수 못 바꾸게 잠금
    r = c.post("/api/homework/fix/step", json={"student_name": "학생", "title": "과제", "no": 1, "action": "answer", "value": "1"}).json()
    assert r["last"]["ok"] and r["current"] == 3 and r["items"][0]["explanation"].startswith("정답은")
    c.post("/api/homework/fix/step", json={"student_name": "학생", "title": "과제", "no": 3, "action": "reason", "value": "guess"})
    assert len(calls) == 1                                                # 힌트는 저장해 두고 다시 쓴다
    for v in ("1", "2"):
        r = c.post("/api/homework/fix/step", json={"student_name": "학생", "title": "과제", "no": 3, "action": "answer", "value": v}).json()
    assert r["items"][1]["stage"] == "explain" and r["items"][1]["explanation"] == "4가 맞다."
    r = c.post("/api/homework/fix/step", json={"student_name": "학생", "title": "과제", "no": 3, "action": "why", "value": "예시가 4번 내용이라서"}).json()
    assert r["finished"] and db.store["reports"]["r1"]["fix"]["done_at"]
    s = ff.summarize("학생", db.store["reports"]["r1"])
    assert s["finished"] and s["counts"]["hint1"] == 1 and s["counts"]["explain"] == 1


def test_ai_failure_uses_fallback():
    c, db, calls = make_app("죄송합니다")
    r = c.post("/api/homework/fix/step", json={"student_name": "학생", "title": "과제", "no": 1, "action": "reason", "value": "misread"}).json()
    assert r["items"][0]["hint1"] == ff.GENERIC[0]
    assert "fix_hints" not in db.store or not db.store["fix_hints"]        # 실패한 힌트는 저장하지 않는다
