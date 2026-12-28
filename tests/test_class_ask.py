"""워크북 '이 문제를 수업 시간에 다뤄주세요!' (2026-12-28 원장님). 이름 · 반 · 과제는 모두 지어낸 것이다."""
import os
import sys
from datetime import datetime

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import class_ask as ca  # noqa: E402


class Snap:
    def __init__(self, rows, id_):
        self.id, self._rows, self.exists = id_, rows, id_ in rows
        self.reference = Ref(rows, id_)

    def to_dict(self):
        return dict(self._rows.get(self.id) or {})


class Ref:
    def __init__(self, rows, id_):
        self.rows, self.id = rows, id_

    def get(self):
        return Snap(self.rows, self.id)

    def set(self, data, merge=False):
        self.rows[self.id] = {**(self.rows.get(self.id) or {}), **data} if merge else dict(data)

    def delete(self):
        self.rows.pop(self.id, None)


class Col:
    def __init__(self, rows, cond=None):
        self.rows, self.cond = rows, cond or []

    def document(self, id_):
        return Ref(self.rows, id_)

    def where(self, f, op, v):
        assert op == "=="
        return Col(self.rows, self.cond + [(f, v)])

    def stream(self):
        return [Snap(self.rows, k) for k, r in list(self.rows.items()) if all(r.get(f) == v for f, v in self.cond)]


class DB:
    def __init__(self):
        self.store = {}

    def collection(self, n):
        return Col(self.store.setdefault(n, {}))


HW = {
    "가상 워크북 DAY 1": {"answers": ["1", "2", "-", "4", "5", "1"], "group": "가상 워크북 1주차", "deadline": "2026-12-29T23:59",
                     "target_classes": ["가상 A", "가상 B"],
                     "sections": [{"name": "독서", "first": 1, "count": 3, "start": 1}, {"name": "문학", "first": 4, "count": 3, "start": 1}]},
    "가상 워크북 DAY 2": {"answers": ["1", "2", "3"], "group": "가상 워크북 1주차", "target_classes": ["가상 A"]},
}
STUDENTS = {"김가상": "가상 A", "이가상": "가상 A", "박가상": "가상 B", "최가상": "가상 C"}
PREVIEW = "원장님(체험)"


def make():
    db = DB()

    def verify_admin(x_admin_token: str = Header(None)):
        if x_admin_token != "ok":
            raise HTTPException(status_code=401)
        return True

    def visible(hw, name):
        return STUDENTS.get(name) in (hw.get("target_classes") or [])

    app = FastAPI()
    ca._preview.clear()
    ca.register(app, {
        "db": lambda: db, "verify_admin": verify_admin, "now_kst": lambda: datetime(2026, 12, 28, 21, 0),
        "sanitize_doc_id": lambda t: str(t).replace("/", "_"), "homework_doc": lambda t: dict(HW.get(t) or {}),
        "parse_answer_list": lambda a: list(a), "is_skip_slot": lambda s: s == "-", "is_preview": lambda n: n == PREVIEW,
        "student_targeting_info": lambda n: {"all_classes": [STUDENTS[n]]} if n in STUDENTS else None,
        "homework_visible_to_student": visible,
    })
    return TestClient(app), db


def press(c, name, title, no, on=True):
    return c.post("/api/homework/class_ask", json={"student_name": name, "title": title, "no": no, "on": on}).json()


def test_helpers():
    assert ca.clean_nos([3, "2", 2, 0, -1, "x", 9], 5) == [2, 3] and ca.clean_nos("엉뚱한 값") == []
    secs = HW["가상 워크북 DAY 1"]["sections"]
    assert ca.label_of(secs, 2) == "독서 2" and ca.label_of(secs, 5) == "문학 2" and ca.label_of(secs, 9) == "9" and ca.label_of(None, 4) == "4"
    assert ca.toggle([1, 3], 2, True) == [1, 2, 3] and ca.toggle([1, 3], 3, False) == [1] and ca.toggle([1], 1, True) == [1]


def test_student_presses_and_cancels():
    c, db = make()
    d1 = "가상 워크북 DAY 1"
    assert press(c, "김가상", d1, 5)["nos"] == [5] and press(c, "김가상", d1, 2)["nos"] == [2, 5]
    assert press(c, "김가상", d1, 2)["nos"] == [2, 5]                       # 두 번 눌러도 한 번
    assert press(c, "김가상", d1, 2, on=False)["nos"] == [5]                # 취소
    assert c.get("/api/homework/class_asks", params={"student_name": "김가상"}).json()["asks"] == {d1: [5]}
    assert c.get("/api/homework/class_asks", params={"student_name": "이가상"}).json()["asks"] == {}
    # 막는 것: 없는 과제 · 없는 문항 · 답을 안 내는 문항 · 과제를 안 받은 학생 · 명단에 없는 이름
    assert not press(c, "김가상", "없는 과제", 1)["success"]
    assert not press(c, "김가상", d1, 7)["success"] and not press(c, "김가상", d1, 0)["success"]
    assert not press(c, "김가상", d1, 3)["success"]
    assert not press(c, "최가상", d1, 1)["success"] and not press(c, "명단에 없는 이름", d1, 1)["success"]
    assert not press(c, "박가상", "가상 워크북 DAY 2", 1)["success"]        # 그 반에 낸 과제가 아니다
    assert len(db.store["class_asks"]) == 1


def test_preview_is_not_saved():
    c, db = make()
    assert press(c, PREVIEW, "가상 워크북 DAY 1", 4)["nos"] == [4]
    assert c.get("/api/homework/class_asks", params={"student_name": PREVIEW}).json()["asks"] == {"가상 워크북 DAY 1": [4]}
    assert not db.store.get("class_asks")
    assert c.get("/api/admin/class_asks", headers={"x-admin-token": "ok"}).json()["homeworks"] == []


def test_director_sees_them_sorted_and_marks_done():
    c, db = make()
    d1, d2 = "가상 워크북 DAY 1", "가상 워크북 DAY 2"
    for name, no in [("김가상", 5), ("이가상", 5), ("박가상", 5), ("김가상", 2), ("박가상", 2), ("이가상", 6)]:
        assert press(c, name, d1, no)["success"]
    assert press(c, "김가상", d2, 1)["success"]
    assert c.get("/api/admin/class_asks").status_code == 401
    adm = {"x-admin-token": "ok"}
    r = c.get("/api/admin/class_asks", headers=adm).json()
    assert r["open"] == 4 and {h["title"] for h in r["homeworks"]} == {d1, d2}
    h = next(x for x in r["homeworks"] if x["title"] == d1)
    assert h["group"] == "가상 워크북 1주차" and h["students"] == 3 and h["open"] == 3
    assert [(q["label"], q["count"]) for q in h["questions"]] == [("문학 2", 3), ("독서 2", 2), ("문학 3", 1)]   # 많이 눌린 것부터
    top = h["questions"][0]
    assert top["names"] == ["김가상", "박가상", "이가상"]
    assert top["classes"] == [{"name": "가상 A", "names": ["김가상", "이가상"]}, {"name": "가상 B", "names": ["박가상"]}]
    # 수업에서 다룬 문항은 아래로
    assert c.post("/api/admin/class_ask/done", json={"title": d1, "no": 5}).status_code == 401
    assert c.post("/api/admin/class_ask/done", headers=adm, json={"title": d1, "no": 5}).json()["nos"] == [5]
    r = c.get("/api/admin/class_asks", headers=adm).json()
    h = next(x for x in r["homeworks"] if x["title"] == d1)
    assert r["open"] == 3 and [(q["no"], q["done"]) for q in h["questions"]] == [(2, False), (6, False), (5, True)]
    assert c.post("/api/admin/class_ask/done", headers=adm, json={"title": d1, "no": 5, "done": False}).json()["nos"] == []
    # 다 다룬 과제는 남은 과제 아래로
    c.post("/api/admin/class_ask/done", headers=adm, json={"title": d2, "no": 1})
    r = c.get("/api/admin/class_asks", headers=adm).json()
    assert [x["title"] for x in r["homeworks"]] == [d1, d2] and r["homeworks"][1]["open"] == 0
    # 한 과제 표시 모두 지우기
    assert c.post("/api/admin/class_ask/clear", headers=adm, json={"title": d1, "no": 0}).json()["removed"] == 3
    r = c.get("/api/admin/class_asks", headers=adm).json()
    assert [x["title"] for x in r["homeworks"]] == [d2]
    assert c.get("/api/homework/class_asks", params={"student_name": "김가상"}).json()["asks"] == {d2: [1]}


def test_nothing_personal_in_summary_beyond_names_and_class():
    c, _ = make()
    press(c, "김가상", "가상 워크북 DAY 1", 1)
    h = c.get("/api/admin/class_asks", headers={"x-admin-token": "ok"}).json()["homeworks"][0]
    assert set(h) == {"title", "group", "deadline", "missing", "students", "open", "questions", "last"}
    assert set(h["questions"][0]) == {"no", "label", "count", "names", "classes", "done"}
