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
