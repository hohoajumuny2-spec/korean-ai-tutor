"""반 이름 한 번에 바꾸기(2026-12-28): 이름만 바뀌고 학생 · 시간 · 대상 반이 따라온다. 못 찾은 반은 지어내지 않는다."""
import class_rename_once as cr
from test_class_rename import _Coll, _DB, load


class Ref:
    def __init__(self, rows, id_):
        self.rows, self.id = rows, id_

    def set(self, data, merge=False):
        self.rows[self.id] = {**(self.rows.get(self.id) or {}), **data} if merge else dict(data)

    def delete(self):
        self.rows.pop(self.id, None)


class Classes(_Coll):
    def document(self, id_):
        return Ref(self.rows, id_)


def world():
    classes = Classes({
        "올패스 A": {"name": "올패스 A", "days": "토", "start_time": "15:00", "end_time": "18:00", "memo": "가상 메모"},
        "올패스 B": {"name": "올패스 B", "days": "토", "start_time": "19:00", "end_time": "22:00"},
        "고1 하남고": {"name": "고1  하남고", "days": "수"},                 # 띄어쓰기가 달라도 같은 반
        "중3 금요일": {"name": "중3 금요일", "days": "금"},                  # 원장님이 '중3 금'이라 부른 반
        "중3 미강중": {"name": "중3 미강중", "days": "화", "start_time": "18:00"},
        "통합국어 1학년 A": {"name": "통합국어 1학년 A", "days": "토", "start_time": "12:00", "end_time": "15:00"},   # 이미 만들어 둔 새 반
        "가상 수학반": {"name": "가상 수학반", "days": "월"},
    })
    students = _Coll({
        "김가상": {"class_name": "올패스 A", "class_names": {"korean": "올패스 A"}},
        "이가상": {"class_name": "올패스 B"},
        "박가상": {"class_name": "고1  하남고"},
        "최가상": {"class_name": "중3 금요일"},
        "정가상": {"class_name": "중3 미강중"},
        "한가상": {"class_name": "올패스 C"},                               # 반 문서는 없는데 학생만 옛 이름을 들고 있다
        "오가상": {"class_name": "가상 수학반"},
    })
    hw = _Coll({"h1": {"target_classes": ["올패스 A", "올패스 B", "가상 수학반"]}, "h2": {"target_classes": ["중3 금요일"]}})
    lectures = _Coll({"l1": {"target_classes": ["올패스 A"]}})
    materials = _Coll({"m1": {"target_classes": ["고1  하남고"]}})
    progs = _Coll({"p1": {"class_names": ["올패스 B", "가상 수학반"]}})
    db = _DB({"classes": classes, "students": students, "homeworks": hw, "lectures": lectures, "materials": materials,
              "clinic_programs": progs})
    return db, classes, students, hw, lectures, materials, progs


def move(db):
    def go(old, new):
        n = 0
        for d in db.collection("students").where("class_name", "==", old).stream():
            row = {"class_name": new}
            if (d.to_dict().get("class_names") or {}).get("korean") == old:
                row["class_names"] = {"korean": new}
            d.reference.set(row, merge=True)
            n += 1
        return n
    return go


def run(db):
    return cr.run(db, doc_id=lambda s: s, move_students=move(db), rename_targets=load(db))


def test_renames_classes_students_and_targets():
    db, classes, students, hw, lectures, materials, progs = world()
    out = run(db)
    by = {p["old"]: p for p in out["pairs"]}
    assert sorted(classes.rows) == sorted(["고3 올패스 A", "고3 올패스 B", "고3 올패스 C", "고2 하남고", "통합국어 1학년 A", "통합국어 1학년 B", "가상 수학반"])
    assert classes.rows["고3 올패스 A"] == {"name": "고3 올패스 A", "days": "토", "start_time": "15:00", "end_time": "18:00", "memo": "가상 메모"}
    assert classes.rows["고2 하남고"]["days"] == "수" and classes.rows["통합국어 1학년 B"]["days"] == "금"
    # 이미 있던 새 반의 시간은 그대로, 옛 반은 없어지고 학생만 옮겨 온다
    assert classes.rows["통합국어 1학년 A"]["start_time"] == "12:00" and classes.rows["통합국어 1학년 A"]["days"] == "토"
    assert students.rows["김가상"] == {"class_name": "고3 올패스 A", "class_names": {"korean": "고3 올패스 A"}}
    assert [students.rows[n]["class_name"] for n in ("이가상", "박가상", "최가상", "정가상", "한가상", "오가상")] == \
        ["고3 올패스 B", "고2 하남고", "통합국어 1학년 B", "통합국어 1학년 A", "고3 올패스 C", "가상 수학반"]
    assert hw.rows["h1"]["target_classes"] == ["고3 올패스 A", "고3 올패스 B", "가상 수학반"] and hw.rows["h2"]["target_classes"] == ["통합국어 1학년 B"]
    assert lectures.rows["l1"]["target_classes"] == ["고3 올패스 A"] and materials.rows["m1"]["target_classes"] == ["고2 하남고"]
    assert progs.rows["p1"]["class_names"] == ["고3 올패스 B", "가상 수학반"]
    assert by["올패스 A"] == {"old": "올패스 A", "new": "고3 올패스 A", "status": "renamed", "students": 1, "retargeted": 2}
    assert by["올패스 C"]["status"] == "renamed" and by["올패스 C"]["students"] == 1        # 반 문서가 없었어도 학생이 있어 새 반을 만든다
    assert by["고1 미강고"]["status"] == "missing" and "고2 미강고" not in classes.rows       # 못 찾은 반은 만들지 않는다
    assert (out["renamed"], out["missing"]) == (6, 1)


def test_second_run_changes_nothing():
    db, classes, students, *_ = world()
    run(db)
    before = (dict(classes.rows), {k: dict(v) for k, v in students.rows.items()})
    out = run(db)
    assert (dict(classes.rows), {k: dict(v) for k, v in students.rows.items()}) == before
    assert [p["status"] for p in out["pairs"]] == ["already"] * 4 + ["missing"] + ["already"] * 2 and out["renamed"] == 0


def test_message_has_class_names_and_numbers_only():
    db, *_ = world()
    msg = cr.message(run(db))
    assert "올패스 A → 고3 올패스 A: 바꿈 (학생 1명 · 자료 2개)" in msg and "고1 미강고 → 고2 미강고: ⚠ 옛 이름의 반을 못 찾음" in msg
    assert "가상" not in msg.replace("가상 수학반", "")          # 학생 이름은 없다
    assert "못 찾은 반은" in msg


def test_wired_to_run_once_after_allpass():
    src = open(__file__.replace("tests/test_class_rename_once.py", "main.py"), encoding="utf-8").read()
    assert "run_allpass_classes_once()          # 순서대로" in src and "run_class_rename_once()" in src
    assert "for marker_id, pairs, aliases in class_rename_once.BATCHES:" in src
    assert '"lectures", "materials")' in src.split("CLASS_TARGET_COLLECTIONS = (")[1][:200]


def test_second_batch_finds_the_tuesday_class():
    """첫 번째에서 못 찾은 '중3 미강중'은 '중3 미강중 화요일'이었다 — 두 번째 묶음이 그 반만 옮긴다."""
    classes = Classes({"중3 미강중 화요일": {"name": "중3 미강중 화요일", "days": "화", "start_time": "18:00"},
                       "고3 올패스 A": {"name": "고3 올패스 A", "days": "토"}})
    students = _Coll({"정가상": {"class_name": "중3 미강중 화요일"}, "김가상": {"class_name": "고3 올패스 A"}})
    hw = _Coll({"h1": {"target_classes": ["중3 미강중 화요일", "고3 올패스 A"]}})
    db = _DB({"classes": classes, "students": students, "homeworks": hw})
    marker, pairs, aliases = cr.BATCHES[1]
    assert marker == "class_rename_20261228b" and cr.BATCHES[0][0] == cr.MARKER
    out = cr.run(db, doc_id=lambda s: s, move_students=move(db), rename_targets=load(db), pairs=pairs, aliases=aliases)
    assert out["pairs"] == [{"old": "중3 미강중 화요일", "new": "통합국어 1학년 A", "status": "renamed", "students": 1, "retargeted": 1}]
    assert classes.rows == {"통합국어 1학년 A": {"name": "통합국어 1학년 A", "days": "화", "start_time": "18:00", "end_time": "", "memo": ""},
                            "고3 올패스 A": {"name": "고3 올패스 A", "days": "토"}}
    assert students.rows["정가상"]["class_name"] == "통합국어 1학년 A" and students.rows["김가상"]["class_name"] == "고3 올패스 A"
    assert hw.rows["h1"]["target_classes"] == ["통합국어 1학년 A", "고3 올패스 A"]
