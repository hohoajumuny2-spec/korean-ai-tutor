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


def test_step_two_tracks_video_or_ask():
    """해설을 봐도 모르면: 🎬 영상 보고 한 줄 쓰기 / 영상이 없으면 영상 해설 부탁 / 🙋 선생님께 질문."""
    it = {"stage": "explain", "tries": []}
    assert "없어요" in ff.step(it, "video", "영상 보고 이해함", "3", True, m)["error"]   # 영상이 없는 문항
    assert ff.step(it, "video", "응", "3", True, m, has_video=True)["error"]            # 한 줄은 써야 한다
    assert not ff.step(it, "video", "3문단 예시가 근거라서", "3", True, m, has_video=True).get("error")
    assert it["result"] == "video" and it["stage"] == "done"
    it2 = {"stage": "explain", "tries": []}
    assert not ff.step(it2, "video_ask", "2문단이 어려워요", "3", False, m).get("error")
    assert it2["result"] == "video_ask" and it2["why"] == "2문단이 어려워요"
    assert ff.step({"stage": "hint1"}, "video_ask", "", "3", True, m)["error"]           # 힌트를 다 본 뒤에만
    s = ff.summarize("학생", {"wrongs": [1, 2, 3], "fix": {"items": {"1": it, "2": it2, "3": {"stage": "done", "result": "ask"}}}})
    assert s["asked"] == [2, 3] and s["video_asked"] == [2] and s["counts"]["video"] == 1 and s["finished"]


def test_endpoint_video_track_uses_homework_video():
    c, db, calls = make_app("[]")
    doc = ff.H["homework_doc"]("과제")          # make_app 안의 과제 문서에 해설 영상을 붙인다
    doc["qmeta"] = {"1": {"tag": "추론", "video": "https://youtu.be/abcdefghijk"}}
    base = {"student_name": "학생", "title": "과제", "no": 1}
    c.post("/api/homework/fix/step", json={**base, "action": "reason", "value": "two"})
    for v in ("2", "3"):
        r = c.post("/api/homework/fix/step", json={**base, "action": "answer", "value": v}).json()
    assert r["items"][0]["stage"] == "explain" and r["items"][0]["video"] == "https://youtu.be/abcdefghijk"
    assert r["items"][1].get("video") is None                                            # 아직 시작 안 한 문항
    r = c.post("/api/homework/fix/step", json={**base, "action": "video", "value": "1문단 근거를 영상에서 봤어요"}).json()
    assert r["success"] and r["items"][0]["result"] == "video" and r["items"][0]["result_label"] == "영상 보고 이해"
    r = c.post("/api/homework/fix/step", json={**base, "no": 3, "action": "reason", "value": "guess"}).json()
    for v in ("1", "2"):
        c.post("/api/homework/fix/step", json={**base, "no": 3, "action": "answer", "value": v})
    r = c.post("/api/homework/fix/step", json={**base, "no": 3, "action": "video", "value": "영상이 없는데 씀"}).json()
    assert r["success"] is False                                                          # 3번엔 영상이 없다
    r = c.post("/api/homework/fix/step", json={**base, "no": 3, "action": "video_ask", "value": ""}).json()
    assert r["finished"] and db.store["reports"]["r1"]["fix"]["items"]["3"]["result"] == "video_ask"


def test_later_keeps_stage_and_moves_on():
    """이 문제는 나중에 한 번 더 풀어보기: 단계는 그대로, 끝난 것으로 치지 않는다. 다시 손대면 표시가 떨어진다."""
    it = {"stage": "hint1", "reason": "two", "tries": []}
    assert ff.step(it, "later", "", "3", True, m) == {"later": True} and it["stage"] == "hint1" and it["later"]
    assert ff.step(it, "answer", "3", "3", True, m)["ok"] and "later" not in it
    assert ff.step({"stage": "done"}, "later", "", "3", True, m)["error"]
    items = {"1": {"stage": "reason", "later": True}, "3": {"stage": "reason"}, "5": {"stage": "done", "later": True}}
    assert ff.current_no(items, [1, 3, 5]) == 3
    assert ff.may_work_on(items, [1, 3, 5], 3) and not ff.may_work_on(items, [1, 3, 5], 1)
    items["3"]["later"] = True                                  # 넘긴 문항만 남으면 그 가운데 아무거나
    assert ff.current_no(items, [1, 3, 5]) == 1 and ff.may_work_on(items, [1, 3, 5], 3) and not ff.may_work_on(items, [1, 3, 5], 5)


def test_endpoint_later_then_come_back():
    c, db, calls = make_app("[]")
    post = lambda no, action, value="": c.post("/api/homework/fix/step", json={"student_name": "학생", "title": "과제", "no": no, "action": action, "value": value}).json()
    r = post(1, "later")
    assert r["success"] and r["current"] == 3 and r["later"] == [1] and not r["only_later"] and not r["finished"]
    assert "q_edits" not in db.store["reports"]["r1"] and not calls       # 힌트를 안 봤으니 잠그지도, AI를 부르지도 않는다
    assert post(1, "reason", "two")["success"] is False                    # 넘긴 문항은 3번을 끝내거나 넘긴 뒤에
    r = post(3, "later")
    assert r["only_later"] and r["later"] == [1, 3] and r["current"] == 1
    s = ff.summarize("학생", db.store["reports"]["r1"])
    assert s["later"] == [1, 3] and s["pending"] == [1, 3] and not s["finished"] and s["started"]
    r = post(3, "reason", "guess")                                         # 넘긴 문항만 남았으면 아무거나 다시 풀 수 있다
    assert r["success"] and r["later"] == [1] and r["items"][1]["stage"] == "hint1"
    post(3, "answer", "4")
    r = post(1, "reason", "two")
    r = post(1, "answer", "1")
    assert r["finished"] and r["later"] == [] and db.store["reports"]["r1"]["fix"]["done_at"]
