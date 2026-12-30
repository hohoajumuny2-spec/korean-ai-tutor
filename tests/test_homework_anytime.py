"""워크북은 날짜 · 마감과 상관없이 낸다 — 마감이 지나도 '기한 후 제출'로 남기지 않는다."""
import main

PAST, FUTURE = "2020-01-01T23:59", "2099-01-01T23:59"


def test_workbook_is_anytime():
    assert main.homework_anytime({"title": "가상 과제", "workbook": True})
    assert main.homework_anytime({"title": "가상 워크북 DAY 3"})
    assert main.homework_anytime({"title": "DAY 3", "group": "가상 워크북 1주차"})
    assert not main.homework_anytime({"title": "가상 보통 과제", "group": "12월 과제"})
    assert not main.homework_anytime({}) and not main.homework_anytime(None)


def test_workbook_never_recorded_late():
    wb = {"title": "가상 워크북 DAY 1", "workbook": True, "deadline": PAST}
    assert main.homework_late_fields(wb, None) == {}                       # 마감 뒤에 처음 내도
    assert main.homework_late_fields(wb, {"late": False}) == {}            # 마감 뒤에 고쳐 내도
    assert main.homework_late_fields(dict(wb, deadline=FUTURE), None) == {}  # 날짜가 되기 전에 미리 내도


def test_other_homework_still_recorded_late():
    plain = {"title": "가상 보통 과제", "deadline": PAST}
    assert main.homework_late_fields(plain, None) == {"deadline": PAST, "late": True}
    assert main.homework_late_fields(plain, {"late": False}) == {"late_edit": True}
    assert main.homework_late_fields(dict(plain, deadline=FUTURE), None) == {"deadline": FUTURE, "late": False}
    assert main.homework_late_fields({"title": "가상 보통 과제"}, None) == {}
