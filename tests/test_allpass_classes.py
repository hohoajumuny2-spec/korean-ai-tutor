"""고2 국어반을 올패스 A · B · C 로 정리하는 한 번짜리 작업 (2026-12-21).

원장님: 미사고 · 하남고 · 풍산고 2학년 → 올패스 B, 미강고 2학년 토요일반 → 올패스 A, 일요일반 → 올패스 C,
김주아 → 올패스 B, 박예선 → 올패스 C.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import allpass_classes as ap                       # noqa: E402
from student_classes import class_assignment_fields  # noqa: E402

A, B, C = ap.A, ap.B, ap.C


class _Snap:
    def __init__(self, coll, id_):
        self.coll, self.id = coll, id_
        self.reference = self

    @property
    def exists(self):
        return self.id in self.coll.rows

    def get(self):
        return self

    def to_dict(self):
        return dict(self.coll.rows[self.id]) if self.exists else None

    def set(self, data, merge=False):
        if merge and self.exists:
            row = self.coll.rows[self.id]
            for k, v in data.items():
                if isinstance(v, dict) and isinstance(row.get(k), dict):
                    row[k] = {**row[k], **v}
                else:
                    row[k] = v
        else:
            self.coll.rows[self.id] = dict(data)

    def delete(self):
        self.coll.rows.pop(self.id, None)


class _Coll:
    def __init__(self, rows=None):
        self.rows = dict(rows or {})

    def document(self, id_):
        return _Snap(self, id_)

    def stream(self):
        return [_Snap(self, k) for k in list(self.rows)]


class _DB:
    def __init__(self, classes, students):
        self.colls = {"classes": _Coll(classes), "students": _Coll(students)}

    def collection(self, name):
        return self.colls[name]


def go(db, named=None):
    students = db.collection("students")

    def move(old, new):
        n = 0
        for sid, row in students.rows.items():
            hit = False
            if row.get("class_name") == old:
                row["class_name"] = new
                hit = True
            names = row.get("class_names") or {}
            for k, v in list(names.items()):
                if v == old:
                    names[k] = new
                    hit = True
            n += hit
        return n

    renamed = []
    out = ap.run(db, doc_id=lambda s: s.strip(), move_students=move,
                 rename_targets=lambda o, n: renamed.append((o, n)) or 1,
                 assign_fields=class_assignment_fields,
                 is_withdrawn=lambda d: bool((d or {}).get("withdrawn")),
                 named=named if named is not None else {"김주아": B, "박예선": C})
    return out, renamed


def sample():
    classes = {
        "고2 하남고": {"name": "고2 하남고", "days": "월", "start_time": "16:00", "end_time": "19:00"},
        "고2 미사고": {"name": "고2 미사고", "days": "수"},
        "풍산고 2학년": {"name": "풍산고 2학년", "days": ""},
        "고2 미강고 토": {"name": "고2 미강고 토", "days": "토", "start_time": "15:00", "end_time": "18:00"},
        "미강고 2학년 일요일반": {"name": "미강고 2학년 일요일반", "days": "", "start_time": "10:00", "end_time": "13:00"},
        "고1 하남고": {"name": "고1 하남고", "days": "수"},
        "고2 수학": {"name": "고2 수학", "days": "화,목"},
        "고2 하남고 영어": {"name": "고2 하남고 영어", "days": "금"},
        "중3 미강중 화": {"name": "중3 미강중 화", "days": "화"},
    }
    students = {
        "가": {"school": "하남고", "grade": "2학년", "class_name": "고2 하남고"},
        "나": {"school": "미사고", "grade": "2학년", "class_names": {"korean": "고2 미사고", "math": "고2 수학"},
              "class_name": "고2 미사고", "subjects": ["korean", "math"]},
        "다": {"school": "풍산고", "grade": "2학년", "class_name": ""},                  # 반 미배정 → B
        "라": {"school": "하남고", "grade": "2학년", "class_name": "", "withdrawn": True},  # 퇴원 → 그대로
        "마": {"school": "하남고", "grade": "2학년", "subjects": ["math"],
              "class_names": {"math": "고2 수학"}},                                       # 수학만 → 그대로
        "바": {"school": "하남고", "grade": "1학년", "class_name": "고1 하남고"},
        "김주아": {"school": "미강고", "grade": "2학년", "class_name": "고2 미강고 토"},
        "박예선": {"school": "미강고", "grade": "2학년", "class_name": "고2 미강고 토"},
        "사": {"school": "미강고", "grade": "2학년", "class_name": "고2 미강고 토"},
        "아": {"school": "미강고", "grade": "2학년", "class_name": "미강고 2학년 일요일반"},
        "자": {"school": "미강중", "grade": "2학년", "class_name": ""},
    }
    return _DB(classes, students)


class TargetTest(unittest.TestCase):
    def test_which_class_goes_where(self):
        t = ap.target_for_class
        self.assertEqual(t("고2 하남고"), B)
        self.assertEqual(t("미사고 2학년"), B)
        self.assertEqual(t("고2 풍산고 국어"), B)
        self.assertEqual(t("고2 미강고 토"), A)
        self.assertEqual(t("미강고 2학년 토요일반"), A)
        self.assertEqual(t("미강고 2학년 일요일반"), C)       # '토요일' 의 '일' 에 속지 않는다
        self.assertEqual(t("고2 미강고 일"), C)
        self.assertEqual(t("고2 미강고", "토"), A)            # 이름에 없으면 요일 칸을 본다
        self.assertEqual(t("고2 미강고", "일"), C)

    def test_leaves_other_classes_alone(self):
        t = ap.target_for_class
        for name in ("고1 하남고", "고3 영어", "중2 수학", "중3 미강중 화", "고2 하남고 수학", "고2 미강고 영어 토",
                     "올패스 B", "하남고 1학년", "미강중 2학년"):
            self.assertEqual(t(name), "", name)

    def test_unclear_migang_class_is_not_guessed(self):
        self.assertEqual(ap.target_for_class("고2 미강고"), "?")
        self.assertEqual(ap.target_for_class("고2 미강고", "토,일"), "?")
        self.assertEqual(ap.target_for_class("고2 미강고 토일"), "?")


class RunTest(unittest.TestCase):
    def test_moves_classes_and_students(self):
        db = sample()
        out, renamed = go(db)
        cls, st = db.collection("classes").rows, db.collection("students").rows
        self.assertEqual(sorted(cls), sorted([A, B, C, "고1 하남고", "고2 수학", "고2 하남고 영어", "중3 미강중 화"]))
        self.assertEqual(st["가"]["class_name"], B)
        self.assertEqual(st["나"]["class_names"], {"korean": B, "math": "고2 수학"})   # 수학반은 그대로
        self.assertEqual(st["다"]["class_name"], B)
        self.assertEqual(st["다"]["class_names"]["korean"], B)
        self.assertEqual(st["라"]["class_name"], "")
        self.assertNotIn("korean", st["마"]["class_names"])
        self.assertEqual(st["바"]["class_name"], "고1 하남고")
        self.assertEqual(st["사"]["class_name"], A)
        self.assertEqual(st["아"]["class_name"], C)
        self.assertEqual(st["자"]["class_name"], "")
        self.assertEqual(st["김주아"]["class_name"], B)                              # 토요일반이지만 지정대로 B
        self.assertEqual(st["박예선"]["class_name"], C)
        self.assertEqual(st["박예선"]["class_names"]["korean"], C)
        self.assertEqual(out["merged"], {A: 1, B: 3, C: 1})
        self.assertEqual(out["by_school"], 1)
        self.assertEqual((out["named_moved"], out["named_missing"], out["unclear_classes"]), (2, 0, 0))
        self.assertEqual(len(renamed), 5)                                            # 과제 · 시험 대상 반도 같이
        self.assertIn(("고2 하남고", B), renamed)

    def test_class_times(self):
        db = sample()
        go(db)
        cls = db.collection("classes").rows
        self.assertEqual((cls[B]["days"], cls[B]["start_time"], cls[B]["end_time"]), ("토", "19:00", "22:00"))
        self.assertEqual((cls[A]["days"], cls[A]["start_time"], cls[A]["end_time"]), ("토", "15:00", "18:00"))
        self.assertEqual((cls[C]["days"], cls[C]["start_time"], cls[C]["end_time"]), ("일", "10:00", "13:00"))

    def test_keeps_times_the_director_already_saved(self):
        db = sample()
        db.collection("classes").rows[A] = {"name": A, "days": "토", "start_time": "14:00", "end_time": "17:00",
                                            "memo": "원장님 메모"}
        db.collection("classes").rows[B] = {"name": B, "days": "토", "start_time": "18:30", "end_time": "21:30"}
        go(db)
        cls = db.collection("classes").rows
        self.assertEqual((cls[A]["start_time"], cls[A]["end_time"], cls[A]["memo"]), ("14:00", "17:00", "원장님 메모"))
        self.assertEqual((cls[B]["start_time"], cls[B]["end_time"]), ("18:30", "21:30"))

    def test_second_run_changes_nothing(self):
        db = sample()
        go(db)
        import copy
        before = copy.deepcopy((db.collection("classes").rows, db.collection("students").rows))
        out, renamed = go(db)
        self.assertEqual(before, (db.collection("classes").rows, db.collection("students").rows))
        self.assertEqual(out["merged"], {A: 0, B: 0, C: 0})
        self.assertEqual(renamed, [])

    def test_unclear_class_and_missing_student_are_skipped(self):
        db = _DB({"고2 미강고": {"name": "고2 미강고", "days": "토,일"}},
                 {"사": {"school": "미강고", "grade": "2학년", "class_name": "고2 미강고"},
                  "박예선": {"school": "미강고", "grade": "2학년", "class_name": "고2 미강고", "withdrawn": True}})
        out, _ = go(db)
        cls, st = db.collection("classes").rows, db.collection("students").rows
        self.assertIn("고2 미강고", cls)                       # 요일을 모르면 건드리지 않는다
        self.assertEqual(st["사"]["class_name"], "고2 미강고")
        self.assertEqual(st["박예선"]["class_name"], "고2 미강고")   # 퇴원생은 옮기지 않는다
        self.assertEqual((out["unclear_classes"], out["named_moved"], out["named_missing"]), (1, 0, 2))
        self.assertEqual(sorted(cls), sorted([A, B, C, "고2 미강고"]))   # 올패스 반 자체는 만들어 둔다


if __name__ == "__main__":
    unittest.main()
