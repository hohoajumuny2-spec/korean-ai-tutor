import json

import maker_import as mi

WB = """Day 1
1. 다음 중 옳은 것은?
① 가 ② 나 ③ 다 ④ 라 ⑤ 마
정답: ③
해설: 다가 맞다.
2. 빈칸에 들어갈 말은?
정답: 훈민정음
3. 다음 중 옳지 않은 것은?
① 가 ② 나 ③ 다 ④ 라 ⑤ 마
정답: ②

Day 2
1. 윗글의 주제는?
① 가 ② 나 ③ 다 ④ 라 ⑤ 마
정답: ⑤
해설: 마가 주제다.
2. 윗글을 바탕으로 서술하시오.
정답: 화자는 자연 속에서 삶의 의미를 찾고 있다는 점을 들어 서술한다.
"""


def test_split_by_day_heads():
    out = mi.split_sections(WB)
    assert out["total"] == 5
    a, b = out["sections"]
    assert a["title"] == "Day 1" and b["title"] == "Day 2"
    assert a["answer_list"] == ["3", "훈민정음", "2"]
    assert a["explanations"] == {"1": "다가 맞다."}
    assert [m["no"] for m in a["missing"]] == ["3"]          # 해설 없는 객관식만 AI 초안 대상
    assert b["answer_list"] == ["5", "-"]                       # 긴 서술형 답은 채점 안 함
    assert b["explanations"]["2"].startswith("모범 답안: 화자는")
    assert b["written"] == [2]


def test_restart_without_heads():
    txt = WB.replace("Day 1\n", "").replace("Day 2\n", "")
    out = mi.split_sections(txt)
    assert [s["count"] for s in out["sections"]] == [3, 2]
    assert out["sections"][0]["title"] == "1부분"


def test_continuous_numbers_are_renumbered():
    txt = "3일차\n21. 문제\n① 가 ② 나\n정답: ①\n22. 문제\n① 가 ② 나\n정답 ②\n"
    s = mi.split_sections(txt)["sections"][0]
    assert s["title"] == "3일차" and s["first"] == 21 and s["renumbered"]
    assert s["answer_list"] == ["1", "2"]


def test_json_export_is_read():
    raw = json.dumps({"text": WB, "opt": {"title": "고2 워크북"}}, ensure_ascii=False).encode()
    text, title = mi.text_from_upload(raw, "워크북.json")
    assert title == "고2 워크북" and "Day 2" in text


def test_draft_explanations_uses_ai_once():
    calls = []

    class R:
        text = '[{"no": "3", "explanation": "근거는 2문단이다."}]'

    mi.H["safe_generate"] = lambda c, *a: calls.append(c) or R()
    got = mi.draft_explanations([{"no": "3", "q_text": "옳지 않은 것은?", "options": ["가", "나"], "answer": "2"}])
    assert got == {"3": "근거는 2문단이다."} and len(calls) == 1


def test_sentence_like_line_is_not_a_head():
    txt = "1. 문제\n2과 3의 합은 얼마인가\n① 가 ② 나\n정답: ①\n2. 문제\n① 가 ② 나\n정답: ②\n3강\n1. 문제\n① 가 ② 나\n정답: ①\n"
    secs = mi.split_sections(txt)["sections"]
    assert [s["count"] for s in secs] == [2, 1] and secs[1]["title"] == "3강"


# ── 문제지 만들기로 PDF 저장한 워크북 (2026-12-20) ──
PDF_PAGES = [
    "학습 계획표\nDAY\n날짜\n분량\n1\n12/21 (월)\n독서 1지문 · 2문항\n2\n12/22 (화)\n문학 1지문 · 3문항\n오늘도 한 걸음\n1 / 9\n",
    "1. 다음 중 맞는 것은?\n① 가\n② 나\n",
    "정답 및 해설\n1\n③\n2\n④\n3\n①\n4\n②\n5\n⑤\n"
    "1.\n정답 ③\n(지문 해설)\n이 글은 로크의 주장을 다룬다.\n해제 어쩌고\n(오답 해설)\n① (가)는 라이프\n니츠의 주장이다.\n"
    "(유형) 작품 비교 · (원본) EBS 올림포스 학평 기출 독서(고2) p.29\n31번\n"
    "L O G Y E D U\n"
    "2. 정답 ④\n세부 내용 파악\n맞는 설명이다.\n(유형) 화법(말하기·대화) · (원본) 자체 제작 3번\n"
    "3. 정답 ①\n쉬운 문제.\n4. 정답 ②\n풀이.\n5. 정답 ⑤\n풀이 다섯.\n",
]


def test_pdf_workbook_days_answers_tags():
    out = mi.parse_pdf_workbook(PDF_PAGES)
    assert out["total"] == 5
    s1, s2 = out["sections"]
    assert (s1["first"], s1["last"], s1["date"], s1["day"]) == (1, 2, "12/21", 1)
    assert s1["answer_list"] == ["3", "4"]
    assert s2["answer_list"] == ["1", "2", "5"] and s2["first"] == 3 and s2["renumbered"]
    e1 = s1["explanations"]["1"]
    assert e1.startswith("정답 ③") and "라이프니츠" in e1      # 글자 단위 줄바꿈은 붙인다
    assert "지문 해설" not in e1 and "EBS" not in e1 and "L O G Y" not in e1
    assert s1["qmeta"] == {"1": {"tag": "작품 비교"}, "2": {"tag": "화법(말하기·대화)"}}
    assert "ebs_explanations" not in out                         # EBS 표시는 하지 않는다 (2026-12-20)
    assert s2["explanations"]["1"].startswith("정답 ①")      # Day 안에서는 1번부터 센다


def test_pdf_plan_mismatch_one_section_and_no_answers():
    pages = ["학습 계획표\n1\n12/21 (월)\n독서 · 9문항\n", "정답 및 해설\n1\n②\n2\n③\n"]
    out = mi.parse_pdf_workbook(pages)
    assert out["total"] == 2 and len(out["sections"]) == 1 and out["sections"][0]["answer_list"] == ["2", "3"]
    assert mi.parse_pdf_workbook(["그냥 글"])["total"] == 0


def test_pdf_plan_wrapped_and_answer_missing_in_source():
    # 계획표 내용이 두 줄로 나뉘고('… · 문법\n5문제 · 2문항'), 원본에 정답이 빠진 문항은 'N. (지문 해설)'로 시작한다
    pages = ["학습 계획표\n1\n12/21 (월)\n독서 2지문 · 문법\n5문제 · 2문항\n2\n12/22 (화)\n독서 1지문 · 문법\n5문제 · 1문항\n",
             "정답 및 해설\n1\n②\n3\n④\n1. 정답 ②\n풀이 하나.\n2. (지문 해설)\n해제 글\n(오답 해설)\n① 틀린 까닭.\n3. 정답 ④\n풀이 셋.\n"]
    out = mi.parse_pdf_workbook(pages)
    assert out["total"] == 3 and [s["count"] for s in out["sections"]] == [2, 1]
    s1 = out["sections"][0]
    assert s1["answer_list"] == ["2", "-"] and s1["no_answer"] == [2]
    assert s1["explanations"]["2"].startswith("(오답 해설)")


def test_clean_page_drops_copied_book_header():
    t = "주목했기 때문이다.\n2부\nEBS 2021학년도 수능완성 국어영역 국어\nPage\n241\n5강\n실전 모의고사 5회\n(유형) 감상 · (원본) 교재 p.238 44번\n68. 정답 ⑤"
    out = mi._clean_page(t)
    assert "EBS" not in out and "Page" not in out and "5강" not in out
    assert out.startswith("주목했기 때문이다.\n(유형)") and "68. 정답 ⑤" in out
