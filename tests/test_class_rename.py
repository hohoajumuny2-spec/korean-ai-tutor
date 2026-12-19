"""반 이름을 바꾸거나 다른 반으로 합치면 과제 · 시험 · 공지의 '대상 반'도 같이 바뀐다 (2026-12-19).

원장님: 미강고 2학년 토요일반 → 올패스 A, 미사고 · 하남고 · 풍산고 → 올패스 B 처럼 반을 정리할 때,
학생만 새 반으로 옮겨 가고 자료는 옛 반 이름에 남아 학생에게서 과제가 사라지면 안 된다.
"""
import ast
import os
import unittest

_SRC = open(os.path.join(os.path.dirname(__file__), "..", "main.py"), encoding="utf-8").read()


class _Doc:
    def __init__(self, coll, id_):
        self.coll, self.id = coll, id_
        self.reference = self

    def to_dict(self):
        return dict(self.coll.rows[self.id])

    def set(self, data, merge=False):
        if merge:
            self.coll.rows[self.id].update(data)
        else:
            self.coll.rows[self.id] = dict(data)


class _Coll:
    def __init__(self, rows=None, boom=False):
        self.rows, self.boom, self.filters = dict(rows or {}), boom, []

    def where(self, field, op, value):
        q = _Coll(self.rows, self.boom)
        q.rows = self.rows
        q.filters = self.filters + [(field, op, value)]
        return q

    def stream(self):
        if self.boom:
            raise RuntimeError("index")
        out = []
        for k, v in list(self.rows.items()):
            ok = True
            for f, op, val in self.filters:
                cur = v.get(f)
                if op == "array_contains":
                    ok &= isinstance(cur, list) and val in cur
                else:
                    ok &= cur == val
            if ok:
                out.append(_Doc(self, k))
        return out


class _DB:
    def __init__(self, colls):
        self.colls = colls

    def collection(self, name):
        return self.colls.setdefault(name, _Coll())


def load(db):
    ns = {"db": db}
    for n in ast.parse(_SRC).body:
        if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "CLASS_TARGET_COLLECTIONS" for t in n.targets):
            exec(ast.get_source_segment(_SRC, n), ns)
        if isinstance(n, ast.FunctionDef) and n.name == "_rename_class_targets":
            exec(ast.get_source_segment(_SRC, n), ns)
    return ns["_rename_class_targets"]


class RenameTargetsTest(unittest.TestCase):
    def test_renames_and_merges_targets_everywhere(self):
        hw = _Coll({"h1": {"title": "비문학 1", "target_classes": ["미사고 2학년", "중2 문법"]},
                    "h2": {"title": "문법 2", "target_classes": ["미사고 2학년", "올패스 B"]},
                    "h3": {"title": "다른 반", "target_classes": ["중2 문법"]},
                    "h4": {"title": "옛 한 칸", "target_class": "미사고 2학년"}})
        qz = _Coll({"q1": {"target_classes": ["미사고 2학년"]}})
        board = _Coll({"b1": {"target_classes": []}})
        db = _DB({"homeworks": hw, "quizzes": qz, "board": board})
        n = load(db)("미사고 2학년", "올패스 B")
        self.assertEqual(n, 4)
        self.assertEqual(hw.rows["h1"]["target_classes"], ["올패스 B", "중2 문법"])
        self.assertEqual(hw.rows["h2"]["target_classes"], ["올패스 B"])          # 이미 있으면 한 번만(합치기)
        self.assertEqual(hw.rows["h3"]["target_classes"], ["중2 문법"])          # 다른 반 자료는 그대로
        self.assertEqual(hw.rows["h4"]["target_class"], "올패스 B")
        self.assertEqual(qz.rows["q1"]["target_classes"], ["올패스 B"])
        self.assertEqual(board.rows["b1"]["target_classes"], [])                # 전체 공개는 그대로

    def test_one_collection_failing_does_not_stop_others(self):
        hw = _Coll({"h1": {"target_classes": ["미강고 2학년 토요일반"]}})
        db = _DB({"quizzes": _Coll(boom=True), "homeworks": hw})
        self.assertEqual(load(db)("미강고 2학년 토요일반", "올패스 A"), 1)
        self.assertEqual(hw.rows["h1"]["target_classes"], ["올패스 A"])

    def test_wired_into_class_rename(self):
        self.assertIn("retargeted = _rename_class_targets(old_name, name)", _SRC)
        for c in ("homeworks", "quizzes", "exams", "vocab_tests", "board", "kvocab_hw", "kvocab_auto"):
            self.assertIn(f'"{c}"', _SRC.split("CLASS_TARGET_COLLECTIONS = (")[1].split(")")[0])


if __name__ == "__main__":
    unittest.main()
