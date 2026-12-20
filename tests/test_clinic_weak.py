from datetime import date, datetime

import clinic_weak as cw
import weakness

RUN = {"program_id": "p1", "sets": {
    "main": {"first": {"wrong": ["2", "4"], "total": 5},
             "reasons": {"2": "헷갈려서 찍었어요", "4": "시간이 부족했어요"}},
    "low": {"first": {"wrong": ["1"]}}}}
PROG = {"title": "고2 문학 클리닉", "sets": {"main": {"questions": [
    {"no": "1", "q_text": "윗글의 내용과 일치하는 것은?", "options": ["가", "나"], "answer": "1"},
    {"no": "2", "q_text": "문맥상 의미는?", "options": ["가", "나"], "answer": "2", "tag": "어휘·문맥"},
    {"no": "4", "q_text": "추론한 것은?", "options": ["가", "나"], "answer": "1"}]}}}


def test_from_run_uses_first_try_of_main_set():
    got = cw.from_run(RUN)
    assert got["wrongs"] == [2, 4] and got["program_id"] == "p1"
    assert got["reasons"] == {"2": "guess"}          # '시간 부족'은 약점 이유로 옮기지 않는다


def test_enrich_fills_old_reports_and_skips_unknown():
    rows = [{"type": "클리닉", "task_name": "클리닉 · 고2 문학 클리닉", "clinic_run": "r1"},
            {"type": "클리닉", "task_name": "클리닉 · 옛날"},                 # 진행 기록 없음 → 뺀다
            {"type": "과제 제출", "task_name": "숙제", "wrongs": [1]}]
    out = cw.enrich(rows, lambda rid: RUN if rid == "r1" else {})
    assert len(out) == 2 and out[0]["wrongs"] == [2, 4] and out[0]["clinic_program"] == "p1"
    assert out[1]["task_name"] == "숙제"


def test_tags_needed_once_and_applied():
    assert cw.need_tags(PROG)
    assert [i["no"] for i in cw.tag_items(PROG)] == [1, 4]
    sets = cw.apply_tags(PROG, {"1": "사실적 이해", "4": "추론"})
    prog2 = {**PROG, "sets": sets}
    assert cw.meta_of(prog2) == {"1": {"tag": "사실적 이해"}, "2": {"tag": "어휘·문맥"}, "4": {"tag": "추론"}}
    assert not cw.need_tags(prog2)
    assert "tag" not in PROG["sets"]["main"]["questions"][0]          # 원래 것은 그대로
    tried = {**PROG, "tags_tried_at": "2026-12-20 10:00:00"}
    assert not cw.need_tags(tried, datetime(2026, 12, 20, 20, 0))      # 실패해도 하루는 다시 안 부른다
    assert cw.need_tags(tried, datetime(2026, 12, 21, 11, 0))


def test_weakness_counts_clinic():
    rows = cw.enrich([{"type": "클리닉", "task_name": "클리닉 · 고2 문학 클리닉", "clinic_run": "r1",
                       "submitted_at": "2026-12-19 18:00:00", "student_name": "학생"}], lambda rid: RUN)
    meta = cw.meta_of({**PROG, "sets": cw.apply_tags(PROG, {"1": "사실적 이해", "4": "추론"})})
    res = weakness.analyze(rows, lambda k, t: meta if k == "클리닉" else {}, date(2026, 12, 20))
    tags = {w["tag"]: w for w in res["all"]}
    assert res["tasks"] == 1 and res["wrong_total"] == 2
    assert tags["어휘·문맥"]["wrong"] == 1 and tags["어휘·문맥"]["reasons"] == {"guess": 1}
    assert tags["추론"]["wrong"] == 1 and tags["사실적 이해"]["wrong"] == 0
