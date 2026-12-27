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


# ── 영역별 해설지 PDF: [정답 모아보기] + '독서 1 정답 ④ 교재 · 번호' (2026-12-24) ──
FOOT = "\n가상학원\n가상 국어\n"
AREA_PAGES = [
    "[정답 모아보기]\n영역\n1\n2\n독서\n④\n②\n문학\n①\n⑤\n문법\n③\n"
    "독서 1 정답 ④가상 교재 독서 · 00000-0001\n세부 내용 파악\n{정답이 정답인 이유}\n"
    "④ 2문단에서 가상 장치는 물을 데운다고 했다. 그러므로 물이 식는다는 설명은 맞지\n않는다.\n"
    "{오답이 오답인 이유}\n① 1문단에서 가상 장치는 두 부분으로 이\n루어져 있다고 했다." + FOOT + "가상 클리닉 1회 해설\n오늘의 한마디\n",
    "독서 2 정답 ②가상 교재 독서 · 00000-0002\n생략된 내용 추론\n{해결 전략}\n앞뒤 문장을 먼저 읽어야 해.\n"
    "② 3문단의 내용과 같다.\n{오답 분석}\n③을 고른 학생은 조건을 놓쳤을 거야." + FOOT + "다른 한마디\n",
    "문학 1 정답 ①가상 교재 문학 · 00000-0003\n표현상의 특징 파악\n{정답이 정답인 이유}\n① 같은 문장 구조를\n되풀이한다." + FOOT,
    "문학 2 정답 ⑤가상 교재 문학 · 00000-0004\n표현상의 특징 파악\n{정답이 정답인 이유}\n⑤ 계절이 드러난다." + FOOT,
    "문법 1 정답 ③가상 교재 문법 · 00000-0005\n국어의 음운 변동\n{정답이 정답인 이유}\n'가상말[가상말]'에서는 교체가 일어난다." + FOOT,
]


def test_pdf_area_key_reads_areas_answers_tags_and_drops_footer():
    assert mi.parse_pdf_workbook(AREA_PAGES)["total"] == 0          # 예전 모양('정답 및 해설')이 아니다
    out = mi.parse_pdf_area_key(AREA_PAGES)
    assert out["total"] == 5
    secs = out["sections"]
    assert [(x["title"], x["first"], x["last"], x["count"], x["answer_list"]) for x in secs] == [
        ("독서", 1, 2, 2, ["4", "2"]), ("문학", 3, 4, 2, ["1", "5"]), ("문법", 5, 5, 1, ["3"])]
    assert all(x["own_numbers"] and not x["renumbered"] and not x["no_answer"] for x in secs)
    assert secs[0]["qmeta"] == {"1": {"tag": "세부 내용 파악"}, "2": {"tag": "생략된 내용 추론"}}
    e1 = secs[0]["explanations"]["1"]
    assert e1.startswith("정답 ④\n(정답이 정답인 이유)\n④ 2문단에서")
    assert "맞지 않는다." in e1 and "이루어져 있다고" in e1         # 낱말 사이는 띄우고, 낱말 가운데는 붙인다
    assert "(오답이 오답인 이유)\n① 1문단" in e1
    everything = "\n".join(v for x in secs for v in x["explanations"].values())
    for gone in ("가상학원", "가상 국어", "한마디", "가상 교재", "00000", "{", "클리닉 1회 해설"):
        assert gone not in everything, gone                           # 바닥글 · 교재 이름 · 번호는 해설에 남지 않는다
    assert "(해결 전략)\n앞뒤 문장을" in secs[0]["explanations"]["2"] and "(오답 분석)" in secs[0]["explanations"]["2"]
    assert secs[1]["explanations"]["1"].endswith("같은 문장 구조를 되풀이한다.")
    assert mi.parse_pdf_area_key(["그냥 글", "독서 1 정답 ④"])["total"] == 0     # 정답 줄이 셋은 있어야 해설지로 본다


def test_word_gap_only_when_it_looks_like_a_new_word():
    gap = mi._word_gap
    assert gap("내용과 일치하지", "않으며, 이유로") and gap("미학이 예술을", "다르게 본") and gap("값이 최솟값이", "아니라 크기")
    for a, b in (("방식으로 해독", "된다고 했다"), ("부분으로 이", "루어져"), ("현실 때문이", "다."), ("이번 3문단에", "서 말한"),
                 ("주제 의", "식을"), ("낮은 저음에서", "보다 훨씬"), ("강한 의지", "하는 마음"), ("서로 있", "다고")):
        assert not gap(a, b), (a, b)


def test_long_explanation_is_cut_at_a_sentence_end():
    long = "가상 문장이다. " * 400
    cut = mi._cut_expl(long)
    assert len(cut) <= mi.MAX_EXPL + 2 and cut.endswith("다. …") and mi._cut_expl("짧다.") == "짧다."


# ── 날짜별 워크북 해설 PDF: 'DAY 1' 아래 '독서 1번 정답 ③' … 날마다 1번부터 (2026-12-27) ──
DAY_PAGES = [
    "가상 워크북 1주차 해설\n[정답 모아보기]\n날짜\n독서\n문학\nDAY 1\n③\n⑤\n④\nDAY 2\n①\n②\n②\n"
    "DAY 1\n독서 1번 정답 ③가상 교재 독서 · 00000-0001\n세부 내용 파악\n{정답이 정답인 이유}\n③ 1문단에서 가상 장치는 물을 데운다고 했다.\n"
    "독서 2번 정답 ⑤가상 교재 독서 · 00000-0002\n구체적 사례 적용\n⑤ 2문단의 내용과 같다.\n",
    "문학 3번 정답 ④가상 교재 문학 · 00000-0003\n표현상의 특징 파악\n{정답이 정답인 이유}\n④ 같은 구조를 되풀이한다.\n"
    "교재명\n가상 문법 교재\nPage\n038\n02부\n단어\n02강\n단어\n"
    "DAY 2\n독서 1번 정답 ①가상 교재 독서 · 00000-0004\n세부 내용 파악\n① 3문단에서 알 수 있다.\n",
    "독서 2번 정답 ②가상 교재 독서 · 00000-0005\n생략된 내용 추론\n② 앞뒤 문장을 보면 된다.\n"
    "문학 3번 정답 ②가상 교재 문학 · 00000-0006\n표현상의 특징 파악\n② 계절이 드러난다.\n",
]


def test_pdf_area_key_splits_by_day_when_numbers_restart_each_day():
    out = mi.read_pdf_pages(DAY_PAGES) if hasattr(mi, "read_pdf_pages") else mi.parse_pdf_area_key(DAY_PAGES)
    assert out["total"] == 6
    secs = out["sections"]
    assert [(x["title"], x["day"], x["first"], x["last"], x["answer_list"]) for x in secs] == [
        ("DAY 1", 1, 1, 3, ["3", "5", "4"]), ("DAY 2", 2, 4, 6, ["1", "2", "2"])]
    assert all(x["own_numbers"] and x["per_day"] and not x["renumbered"] and not x["no_answer"] for x in secs)
    assert secs[0]["qmeta"]["3"] == {"tag": "표현상의 특징 파악"} and secs[1]["qmeta"]["2"] == {"tag": "생략된 내용 추론"}
    assert secs[0]["explanations"]["1"] == "정답 ③\n(정답이 정답인 이유)\n③ 1문단에서 가상 장치는 물을 데운다고 했다."
    assert secs[0]["explanations"]["3"].endswith("④ 같은 구조를 되풀이한다.")    # 다음 'DAY 2' 줄 · 교재 머리글은 붙지 않는다
    everything = "\n".join(v for x in secs for v in x["explanations"].values())
    for gone in ("DAY", "교재명", "Page", "가상 교재", "가상 문법 교재", "00000", "02강"):
        assert gone not in everything, gone
    # 'DAY' 줄이 없으면 예전처럼 영역마다 한 부분
    plain = mi.parse_pdf_area_key([p.replace("DAY 1\n독서", "독서").replace("DAY 2\n독서", "국어") for p in DAY_PAGES])
    assert not any(x.get("per_day") for x in plain["sections"])
