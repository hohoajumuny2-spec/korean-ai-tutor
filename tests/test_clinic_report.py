"""클리닉 과제 학부모 안내문: 속도 · 실수 판단, 안내문 글, 그날 낸 학생만 모으기."""
import fastapi
from fastapi.testclient import TestClient

import clinic_report as cr

HW = {"title": "클리닉 1회", "question_count": 9, "two_pass": True, "time_limit": 30,
      "answers": ["1", "2", "3", "4", "5", "1", "2", "3", "4"],
      "sections": [{"name": "독서", "first": 1, "count": 3, "start": 1}, {"name": "문학", "first": 4, "count": 3, "start": 1},
                   {"name": "문법", "first": 7, "count": 3, "start": 1}],
      "qmeta": {"1": {"tag": "추론"}, "2": {"tag": "추론"}, "3": {"tag": "추론"}, "4": {"tag": "표현"}, "5": {"tag": "표현"},
                "6": {"tag": "표현"}, "7": {"tag": "음운"}, "8": {"tag": "음운"}, "9": {"tag": "음운"}}}


def rep(**more):
    """1차: 2 · 5 · 8 · 9 틀림(9번은 빈칸) → 2차: 2 · 6 틀림. 시간 5 · 8 · 9, 읽기 2, 흔들림 6."""
    r = {"student_name": "김가상", "task_name": "클리닉 1회", "type": "과제 제출", "homework_kind": "clinic",
         "submitted_at": "2026-12-26 16:10:00",
         "first_score": "5/9", "first_wrongs": [2, 5, 8, 9], "first_mine": ["1", "5", "3", "4", "1", "1", "2", "1", ""],
         "score": "7/9", "wrongs": [2, 6], "mine": ["1", "5", "3", "4", "5", "2", "2", "3", "4"],
         "two_pass": {"score": "7/9", "wrongs": [2, 6], "kinds": {"time": [5, 8, 9], "read": [2], "shaky": [6]}},
         "first_minutes": 30, "reasons": {"2": "two"}}
    r.update(more)
    return r


def test_clean_minutes_and_default_limit():
    assert cr.clean_minutes("25") == 25 and cr.clean_minutes(24.6) == 25
    assert cr.clean_minutes("") == 0 and cr.clean_minutes("빨리") == 0 and cr.clean_minutes(-3) == 0 and cr.clean_minutes(9999) == 0
    assert cr.default_limit(3) == 10 and cr.default_limit(30) == 100 and cr.default_limit(10) == 34


def test_speed_levels():
    assert cr.speed(35, 30, 0, 0, 10) == "slow"          # 제한 시간을 넘김
    assert cr.speed(30, 30, 1, 0, 10) == "slow"          # 1차에 비워 둔 문제
    assert cr.speed(30, 30, 0, 2, 10) == "slow"          # 시간을 더 주니 맞힌 문제가 많음
    assert cr.speed(30, 30, 0, 1, 10) == "ok"
    assert cr.speed(20, 30, 0, 0, 10) == "fast"
    assert cr.speed(0, 30, 0, 0, 10) == ""               # 걸린 시간을 안 적었고 다른 신호도 없다


def test_build_reads_two_pass_record():
    b = cr.build(rep(), HW)
    assert b["two"] and b["first"] == (5, 9) and b["last"] == (7, 9)
    assert b["blanks"] == 1 and b["minutes"] == 30 and b["limit"] == 30 and b["speed"] == "slow"
    assert [(s["name"], s["correct"], s["total"]) for s in b["sections"]] == [("독서", 2, 3), ("문학", 2, 3), ("문법", 3, 3)]
    assert b["shaky"] == 1 and b["mistakes"] == 1 and b["mistake_level"] == "some"
    assert [t["tag"] for t in b["weak"]] == ["추론", "표현"]
    assert b["fix"]["wrong"] == 2 and not b["fix"]["started"]


def test_mistakes_count_misread_and_shaky_once_each():
    b = cr.build(rep(reasons={"2": "misread", "6": "misread"}), HW)
    assert b["misread"] == 2 and b["shaky"] == 1 and b["mistakes"] == 2 and b["mistake_level"] == "many"


def test_limit_falls_back_to_3_questions_per_10_minutes_and_skips_dash():
    hw = {**HW, "time_limit": 0}
    b = cr.build(rep(), hw, skip={9})
    assert b["total"] == 8 and b["limit"] == 27 and b["blanks"] == 0
    assert [s["total"] for s in b["sections"]] == [3, 3, 2]


def test_text_has_every_part_and_no_answers():
    r = rep(fix={"items": {"2": {"stage": "done", "result": "hint1"}}})
    t = cr.text("김가상", "2026-12-26", [cr.build(r, HW)], "오늘 집중을 잘했습니다.")
    assert t.startswith("[로지에듀 클리닉 안내] 김가상 학생 · 12월 26일(토)")
    for part in ("1차(제한 시간 안에) 5/9 → 2차(시간 제한 없이 다시) 7/9", "영역별: 독서 2/3 · 문학 2/3 · 문법 3/3",
                 "■ 푸는 속도: 느린 편", "제한 시간 30분 중 30분 사용", "1차에 비워 둔 문제 1문항", "시간을 더 주니 맞힌 문제 3문항",
                 "■ 실수: 조금 있음", "맞았던 답을 고쳐서 틀린 문제 1문항", "추론(3문항 중 1문항 틀림)",
                 "틀린 2문항 중 1문항을 고쳤습니다 (스스로 고침 1). 1문항이 남았습니다.",
                 "■ 보완할 점", "- 시간을 재고 푸는 연습", "오답 고치기가 1문항 남아", "■ 선생님 한마디", "오늘 집중을 잘했습니다."):
        assert part in t, part
    assert "보장" not in t and "정답" not in t


def test_plain_clinic_homework_without_two_pass():
    r = {"student_name": "이가상", "task_name": "클리닉 1회", "type": "과제 제출", "score": "8/9", "wrongs": [2],
         "first_score": "6/9", "first_wrongs": [2, 5, 8], "edit_count": 1, "reasons": {"2": "guess"}}
    b = cr.build(r, HW)
    t = cr.text("이가상", "2026-12-26", [b])
    assert not b["two"] and b["speed"] == "" and "■ 푸는 속도" not in t
    assert "처음 6/9 → 고친 뒤 8/9" in t and "'추론' 유형에서 3문항 중 1문항을 틀렸습니다" in t


def test_all_correct_says_so():
    r = rep(first_score="9/9", first_wrongs=[], first_mine=list("123451234"), score="9/9", wrongs=[],
            two_pass={"score": "9/9", "wrongs": [], "kinds": {"time": [], "read": [], "shaky": []}}, first_minutes=20, reasons={})
    t = cr.text("김가상", "2026-12-26", [cr.build(r, HW)])
    assert "■ 푸는 속도: 빠른 편" in t and "■ 실수: 거의 없음" in t and "오늘은 틀린 문제가 없었습니다." in t and "■ 약한 부분" not in t


# ── 엔드포인트 (가짜 DB) ─────────────────────────────────
class Snap:
    def __init__(self, d): self._d = d
    def to_dict(self): return dict(self._d)


class Q:
    def __init__(self, rows, f=None): self.rows, self.f = rows, f or (lambda r: True)
    def where(self, k, op, v):
        ok = {"==": lambda a: a == v, ">=": lambda a: str(a or "") >= str(v)}[op]
        return Q(self.rows, lambda r, f=self.f: f(r) and ok(r.get(k)))
    def stream(self): return [Snap(r) for r in self.rows if self.f(r)]


class DB:
    def __init__(self, **c): self.c = c
    def collection(self, n): return Q(self.c.get(n, []))


def test_endpoint_collects_that_days_clinic_reports_only():
    from datetime import datetime
    db = DB(reports=[rep(), rep(student_name="박가상", submitted_at="2026-12-25 16:00:00"),
                     rep(student_name="최가상", homework_kind="class"), rep(student_name="원장님(체험)"),
                     rep(student_name="김가상", task_name="없는 과제")],
            clinic_checks=[{"date": "2026-12-26", "student_name": "김가상", "attended": True, "memo": "졸려 함"},
                           {"date": "2026-12-26", "student_name": "정가상", "attended": True}])
    app = fastapi.FastAPI()
    cr.register(app, {"verify_admin": lambda: True, "db": lambda: db, "now_kst": lambda: datetime(2026, 12, 26, 18, 0),
                      "homework_doc": lambda t: HW if t == "클리닉 1회" else {}, "parse_answer_list": list,
                      "is_skip_slot": lambda a: a == "-", "is_preview": lambda n: n == "원장님(체험)"})
    d = TestClient(app).get("/api/admin/clinic_report").json()
    assert d["date"] == "2026-12-26" and [r["student_name"] for r in d["rows"]] == ["김가상"]
    row = d["rows"][0]
    assert row["memo"] == "졸려 함" and "졸려 함" not in row["text"]          # 원장님 메모는 안내문에 저절로 들어가지 않는다
    assert "1차(제한 시간 안에) 5/9" in row["text"] and d["missing"] == ["정가상"]
    assert TestClient(app).get("/api/admin/clinic_report?date=어제").json()["success"] is False
