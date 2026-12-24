"""스마트 국어 어휘(vocab_daily): 매일 계획 · 간격 반복 · 틀린 단어장 · 연속 기록 · 숙제 · 엑셀."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import vocab_daily as vd  # noqa: E402


def make_bank(n=8):
    bank = {lv: [] for lv in vd.LEVELS}
    for lv in ("m1", "m2"):
        for i in range(1, n + 1):
            bank[lv].append({"id": f"{lv}-{i:03d}", "level": lv, "word": f"{lv}낱말{i}하다", "hanja": "",
                             "kind": "고유어" if i % 2 else "한자어", "meaning": f"{lv} 뜻 {i}.",
                             "example": f"그는 일을 {{{lv}낱말{i}해서}} 끝냈다."})
    return bank


class PlanTests(unittest.TestCase):
    def test_plan_is_stable_and_takes_new_words_in_order(self):
        b, p = make_bank(), vd.new_progress("m1")
        plan = vd.plan_today(p, b, "2026-12-15", daily_new=3)
        self.assertEqual(plan["new"], ["m1-001", "m1-002", "m1-003"])
        self.assertEqual(plan["review"], [])
        self.assertIs(vd.plan_today(p, b, "2026-12-15", daily_new=10), plan)

    def test_level_up_when_level_is_finished(self):
        b, p = make_bank(4), vd.new_progress("m1")
        for i in range(1, 5):
            p["words"][f"m1-{i:03d}"] = {"box": 3, "due": "2027-01-01"}
        plan = vd.plan_today(p, b, "2026-12-15", daily_new=3)
        self.assertEqual(plan["new"], ["m2-001", "m2-002", "m2-003"])
        self.assertEqual((plan["level_up"], p["level"]), ("m2", "m2"))

    def test_due_reviews_come_back_and_are_capped(self):
        b, p = make_bank(), vd.new_progress("m1")
        p["words"] = {f"m1-{i:03d}": {"box": 2, "due": "2026-12-1" + str(i)} for i in range(1, 8)}
        plan = vd.plan_today(p, b, "2026-12-15", daily_new=3, review_cap=3)
        self.assertEqual(plan["review"], ["m1-001", "m1-002", "m1-003"])
        self.assertEqual(plan["new"], ["m1-008"])

    def test_daily_count_is_clamped(self):
        self.assertEqual(vd.clamp_daily(0), vd.DAILY_NEW_MIN)
        self.assertEqual(vd.clamp_daily(99), vd.DAILY_NEW_MAX)
        self.assertEqual(vd.clamp_daily("x"), vd.DAILY_NEW)

    def test_level_from_grade(self):
        self.assertEqual(vd.level_from_grade("중2"), "m2")
        self.assertEqual(vd.level_from_grade("고3"), "h3")
        self.assertEqual(vd.level_from_grade("재수·N수"), "h3")
        self.assertEqual(vd.level_from_grade("초6"), "m1")


class QuestionTests(unittest.TestCase):
    def test_question_has_four_choices_with_one_answer_and_no_answer_key(self):
        b = make_bank()
        w = b["m1"][0]
        for t in ("mw", "wm", "blank"):
            q = vd.make_question(w, b, "2026-12-15", t)
            self.assertEqual(len(q["choices"]), 4)
            self.assertEqual(len(set(q["choices"])), 4)
            self.assertIn(vd.expected(w, t), q["choices"])
            self.assertNotIn("answer", q)
        q = vd.make_question(w, b, "2026-12-15", "blank")
        self.assertNotIn("{", q["prompt"])
        self.assertNotIn(w["word"][:4], q["prompt"])

    def test_questions_are_deterministic(self):
        b = make_bank()
        self.assertEqual(vd.make_question(b["m1"][2], b, "d"), vd.make_question(b["m1"][2], b, "d"))

    def test_grade(self):
        w = make_bank()["m1"][0]
        self.assertTrue(vd.grade(w, "mw", w["word"]))
        self.assertTrue(vd.grade(w, "wm", w["meaning"]))
        self.assertFalse(vd.grade(w, "wm", w["word"]))


class AnswerTests(unittest.TestCase):
    def setUp(self):
        self.b, self.p = make_bank(), vd.new_progress("m1")
        self.plan = vd.plan_today(self.p, self.b, "2026-12-15", daily_new=3)

    def test_srs_boxes(self):
        w = vd.apply_srs(self.p, "m1-005", True, "2026-12-15")
        self.assertEqual((w["box"], w["due"]), (1, "2026-12-16"))
        vd.apply_srs(self.p, "m1-005", True, "2026-12-16")
        w = vd.apply_srs(self.p, "m1-005", True, "2026-12-18")
        self.assertEqual((w["box"], w["due"]), (3, "2026-12-22"))
        w = vd.apply_srs(self.p, "m1-005", False, "2026-12-22")
        self.assertEqual((w["box"], w["due"], w["miss"]), (1, "2026-12-23", True))

    def test_only_first_answer_counts_and_day_finishes(self):
        r = vd.answer_daily(self.p, "m1-001", False, "2026-12-15")
        self.assertTrue(r["counted"])
        self.assertFalse(vd.answer_daily(self.p, "m1-001", True, "2026-12-15")["counted"])
        self.assertFalse(vd.answer_daily(self.p, "m2-001", True, "2026-12-15")["counted"])   # 오늘 계획에 없음
        vd.answer_daily(self.p, "m1-002", True, "2026-12-15")
        r = vd.answer_daily(self.p, "m1-003", True, "2026-12-15")
        self.assertTrue(r["just_done"])
        self.assertFalse(r["perfect"])
        self.assertEqual(self.p["done_dates"], ["2026-12-15"])
        self.assertEqual(self.p["words"]["m1-001"]["box"], 1)
        self.assertTrue(self.p["words"]["m1-001"]["miss"])

    def test_wrong_list_clears_after_two_right_in_a_row(self):
        vd.answer_daily(self.p, "m1-001", False, "2026-12-15")
        self.assertEqual([r["id"] for r in vd.miss_list(self.p, self.b)], ["m1-001"])
        vd.answer_practice(self.p, "m1-001", True, "2026-12-15")
        vd.answer_practice(self.p, "m1-001", False, "2026-12-15")
        vd.answer_practice(self.p, "m1-001", True, "2026-12-15")
        self.assertEqual(len(vd.miss_list(self.p, self.b)), 1)
        self.assertTrue(vd.answer_practice(self.p, "m1-001", True, "2026-12-15")["cleared"])
        self.assertEqual(vd.miss_list(self.p, self.b), [])
        self.assertEqual(self.p["words"]["m1-001"]["box"], 1)      # 연습은 상자를 옮기지 않는다

    def test_streak_and_badges(self):
        for d in ("2026-12-12", "2026-12-13", "2026-12-14"):
            vd.mark_done(self.p, d)
        self.assertEqual(vd.streak(self.p, "2026-12-15"), 3)        # 오늘 아직 안 해도 이어짐
        self.assertEqual(vd.streak(self.p, "2026-12-16"), 0)
        s = vd.summary(self.p, self.b, "2026-12-15")
        self.assertEqual((s["streak"], s["best_streak"], s["total_days"]), (3, 3, 3))
        self.assertTrue(next(x for x in s["badges"] if x["goal"] == 3 and x["kind"] == "streak")["got"])
        self.assertEqual(s["today_total"], 3)

    def test_old_days_are_pruned(self):
        self.p["days"]["2026-10-01"] = {"plan": {"new": [], "review": []}}
        vd.plan_today(self.p, self.b, "2026-12-16")
        self.assertNotIn("2026-10-01", self.p["days"])


class StarTests(unittest.TestCase):
    """내 단어장(☆) · '잘 모르겠어요' — 찍어서 맞힌 단어가 아는 단어로 넘어가지 않게."""
    T = "2026-12-24"

    def test_star_and_unstar_without_touching_learned_count(self):
        bank = make_bank()
        p = vd.new_progress("m1")
        self.assertEqual(vd.set_star(p, "m1-001", True, self.T), {"on": True, "full": False})
        self.assertEqual(vd.star_ids(p), ["m1-001"])
        self.assertEqual(p["words"], {}, "체크만 했다고 배운 단어가 되지는 않는다")
        s = vd.summary(p, bank, self.T)
        self.assertEqual((s["stars"], s["book"], s["learned"]), (1, 1, 0))
        self.assertEqual([(c["id"], c["star"], c["learned"]) for c in vd.star_list(p, bank)], [("m1-001", True, False)])
        vd.set_star(p, "m1-001", False, self.T)
        self.assertEqual(vd.star_ids(p), [])
        vd.set_star(p, "m1-001", False, self.T)           # 없는 것을 꺼도 괜찮다

    def test_starring_a_learned_word_brings_it_back_tomorrow(self):
        p = vd.new_progress("m1")
        for _ in range(3):
            vd.apply_srs(p, "m1-001", True, self.T)        # 3칸: 4일 뒤 복습
        self.assertEqual(p["words"]["m1-001"]["due"], "2026-12-28")
        vd.set_star(p, "m1-001", True, self.T)
        self.assertEqual((p["words"]["m1-001"]["box"], p["words"]["m1-001"]["due"]), (3, "2026-12-25"))
        vd.set_star(p, "m1-001", True, "2026-12-27")       # 이미 담긴 단어를 또 눌러도 날짜는 그대로
        self.assertEqual(p["stars"]["m1-001"], self.T)

    def test_newest_first_only_bank_words_and_cap(self):
        bank = make_bank()
        p = vd.new_progress("m1")
        vd.set_star(p, "m1-001", True, "2026-12-22")
        vd.set_star(p, "m1-002", True, "2026-12-24")
        vd.set_star(p, "gone", True, "2026-12-23")       # 단어장에서 지워진 단어
        self.assertEqual(vd.star_ids(p), ["m1-002", "gone", "m1-001"])
        self.assertEqual(vd.star_ids(p, vd.index_bank(bank)), ["m1-002", "m1-001"])
        self.assertEqual(vd.summary(p, bank, self.T)["stars"], 2)
        p["stars"] = {f"x{i}": self.T for i in range(vd.STAR_MAX)}
        self.assertEqual(vd.set_star(p, "m1-003", True, self.T), {"on": False, "full": True})
        self.assertEqual(vd.set_star(p, "x0", True, self.T), {"on": True, "full": False})

    def test_unsure_correct_counts_for_the_day_but_does_not_promote(self):
        bank = make_bank()
        p = vd.new_progress("m1")
        plan = vd.plan_today(p, bank, self.T, 2)
        a, b = plan["new"][0], plan["new"][1]
        r = vd.answer_daily(p, a, True, self.T, unsure=True)
        self.assertTrue(r["counted"])
        self.assertTrue(p["days"][self.T]["answered"][a], "점수는 맞은 것으로")
        wa = p["words"][a]
        self.assertEqual((wa["box"], wa["due"], wa.get("right", 0), wa["unsure"]), (1, "2026-12-25", 0, 1))
        self.assertIn(a, p["stars"])
        vd.answer_daily(p, b, True, self.T)
        self.assertNotIn(b, p["stars"])
        # 3칸까지 올라간 단어를 '잘 모르겠어요'로 맞히면 상자는 그대로, 내일 다시
        for _ in range(2):
            vd.apply_srs(p, b, True, self.T)
        self.assertEqual(p["words"][b]["box"], 3)
        vd.apply_unsure(p, b, self.T)
        self.assertEqual((p["words"][b]["box"], p["words"][b]["due"]), (3, "2026-12-25"))

    def test_unsure_wrong_is_a_normal_miss_plus_star(self):
        bank = make_bank()
        p = vd.new_progress("m1")
        a = vd.plan_today(p, bank, self.T, 2)["new"][0]
        vd.answer_daily(p, a, False, self.T, unsure=True)
        self.assertTrue(p["words"][a]["miss"])
        self.assertIn(a, p["stars"])
        self.assertEqual(vd.summary(p, bank, self.T)["book"], 1, "틀린 단어이면서 체크한 단어는 한 번만 센다")
        self.assertTrue(vd.miss_list(p, bank)[0]["star"])

    def test_practice_unsure_does_not_graduate_and_homework_unsure_stars(self):
        p = vd.new_progress("m1")
        vd.apply_srs(p, "m1-001", False, self.T)
        vd.answer_practice(p, "m1-001", True, self.T)
        r = vd.answer_practice(p, "m1-001", True, self.T, unsure=True)
        self.assertEqual((r["cleared"], p["words"]["m1-001"]["miss"], p["words"]["m1-001"]["ok_run"]), (False, True, 0))
        self.assertIn("m1-001", p["stars"])
        vd.answer_practice(p, "m1-009", True, self.T, unsure=True)     # 아직 안 배운 단어도 체크는 된다
        self.assertIn("m1-009", p["stars"])
        self.assertNotIn("m1-009", p["words"])
        # 시험(숙제): 맞혔지만 잘 모르겠다고 한 단어 → 내 단어장 + 내일 복습. 표시 안 한 정답은 그대로.
        vd.answer_homework(p, "m1-002", True, self.T, unsure=True)
        vd.answer_homework(p, "m1-003", True, self.T)
        self.assertEqual((p["words"]["m1-002"]["box"], p["words"]["m1-002"]["due"]), (1, "2026-12-25"))
        self.assertIn("m1-002", p["stars"])
        self.assertNotIn("m1-003", p["stars"])
        vd.answer_homework(p, "m1-004", False, self.T, unsure=True)
        self.assertTrue(p["words"]["m1-004"]["miss"])
        self.assertIn("m1-004", p["stars"])


class HomeworkTests(unittest.TestCase):
    def test_range_and_questions(self):
        b = make_bank()
        hw = {"id": "h1", "level": "m1", "start": 3, "end": 6}
        self.assertEqual(vd.hw_word_ids(hw, b), ["m1-003", "m1-004", "m1-005", "m1-006"])
        self.assertEqual(sorted(q["id"] for q in vd.hw_questions(hw, b, "x")), vd.hw_word_ids(hw, b))

    def test_homework_wrong_words_go_to_review(self):
        p = vd.new_progress("m1")
        vd.answer_homework(p, "m1-001", False, "2026-12-15")
        vd.answer_homework(p, "m1-002", True, "2026-12-15")
        self.assertTrue(p["words"]["m1-001"]["miss"])
        self.assertEqual(p["words"]["m1-002"]["box"], 1)


class ExcelTests(unittest.TestCase):
    def test_parse_rows(self):
        rows = [("레벨", "단어", "한자", "종류", "뜻", "예문"),
                ("고1", "간과하다", "看過", "한자어", "대강 보아 넘기다.", "작은 실수라도 간과해서는 안 된다."),
                ("고4", "아무말", "", "", "뜻.", ""),
                ("중2", "", "", "", "뜻만.", ""),
                (None, None, None, None, None, None)]
        items, errors = vd.parse_rows(rows)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["level"], "h1")
        self.assertEqual(items[0]["example"], "작은 실수라도 {간과해서는} 안 된다.")
        self.assertEqual(len(errors), 2)

    def test_merge_custom_skips_same_word(self):
        b = make_bank(2)
        out = vd.merge_custom(b, [{"id": "c-1", "level": "m1", "word": "m1낱말1하다"},
                                  {"id": "c-2", "level": "m1", "word": "새말", "meaning": "뜻."}])
        self.assertEqual([w["id"] for w in out["m1"]], ["m1-001", "m1-002", "c-2"])


class RealBankTests(unittest.TestCase):
    def test_bank_file_is_valid(self):
        bank = vd.load_bank()
        ids, words = set(), set()
        for lv in vd.LEVELS:
            self.assertGreaterEqual(len(bank[lv]), 60, lv)
            for w in bank[lv]:
                self.assertNotIn(w["id"], ids)
                self.assertNotIn(w["word"], words)
                ids.add(w["id"])
                words.add(w["word"])
                self.assertIn(w["kind"], vd.KINDS)
                spans = re.findall(r"\{([^{}]*)\}", w["example"])
                self.assertEqual(len(spans), 1, w["word"])
                q = vd.make_question(w, bank, "t")
                self.assertEqual(len(set(q["choices"])), 4, w["word"])


if __name__ == "__main__":
    unittest.main()


class AutoPlanTests(unittest.TestCase):
    def test_sequence_review_and_level_flow(self):
        b = {"m1": [{"id": f"m1-{i:03d}", "word": f"가{i}", "kind": "고유어", "meaning": f"뜻{i}",
                     "example": f"{{가{i}}} 예문"} for i in range(1, 13)],
             "m2": [{"id": f"m2-{i:03d}", "word": f"나{i}", "kind": "고유어", "meaning": f"뜻나{i}",
                     "example": f"{{나{i}}} 예문"} for i in range(1, 13)]}
        p = {"id": "P", "level": "m1", "start": 5, "per_day": 4, "start_date": "2026-12-14"}
        mon = vd.auto_test(p, b, "2026-12-14")
        self.assertEqual(mon["ids"], ["m1-005", "m1-006", "m1-007", "m1-008"])
        # 다음 단계로 이어진다
        self.assertEqual(vd.auto_test(p, b, "2026-12-16")["ids"], ["m2-001", "m2-002", "m2-003", "m2-004"])
        self.assertIsNone(vd.auto_test(p, b, "2026-12-13"))     # 시작 전
        self.assertIsNone(vd.auto_test(p, b, "2026-12-20"))     # 일요일
        rv = vd.auto_test(p, b, "2026-12-19")
        self.assertEqual(rv["kind"], "review")
        self.assertEqual(len(rv["ids"]), 20)
        # 다음 주 월요일은 그다음 묶음(주말은 건너뛴다)
        self.assertEqual(vd.auto_daily_index(p, vd._d("2026-12-21")), 5)
        self.assertEqual(vd.split_auto_id("P@2026-12-21"), ("P", "2026-12-21"))
        self.assertEqual(vd.split_auto_id("abc"), ("", ""))
        # 수요일에 만든 계획: 그 주 복습은 수~금 것만
        q = {**p, "start_date": "2026-12-16"}
        self.assertEqual(len(vd.auto_test(q, b, "2026-12-19")["ids"]), 12)


def concept_bank():
    """단어 단계 + 개념어 줄. 시점 넷은 같은 묶음, 의인법 · 활유법은 서로 헷갈리는 짝(also)."""
    b = make_bank(4)
    rows = [("직유법", "표현법", "비유", "호수처럼 잔잔하다.", []), ("은유법", "표현법", "비유", "내 마음은 호수다.", []),
            ("의인법", "표현법", "비유", "바람이 나를 부른다.", ["활유법"]), ("활유법", "표현법", "비유", "성난 파도.", ["의인법"]),
            ("과장법", "표현법", "강조", "백 번을 말했다.", []), ("화자", "시", "시", "", []),
            ("1인칭 주인공 시점", "소설", "시점", "나는 울었다.", []), ("1인칭 관찰자 시점", "소설", "시점", "나는 삼촌을 보았다.", []),
            ("3인칭 관찰자 시점", "소설", "시점", "그는 창밖을 보았다.", []), ("전지적 작가 시점", "소설", "시점", "그는 속으로 떨었다.", [])]
    b[vd.CONCEPT] = [{"id": f"k-{i:03d}", "level": vd.CONCEPT, "word": w, "hanja": "", "kind": "개념어", "cat": c,
                      "grp": g, "meaning": f"{w}의 설명.", "example": ex, "ask": "다음에 해당하는 것을 고르세요." if ex else "",
                      "also": a} for i, (w, c, g, ex, a) in enumerate(rows, 1)]
    return b


class ConceptTests(unittest.TestCase):
    def test_plan_adds_concepts_in_order_beside_words(self):
        b, p = concept_bank(), vd.new_progress("m1")
        plan = vd.plan_today(p, b, "2026-12-19", daily_new=3, daily_concept=2)
        self.assertEqual(plan["new"], ["m1-001", "m1-002", "m1-003", "k-001", "k-002"])
        for wid in plan["new"]:
            vd.answer_daily(p, wid, True, "2026-12-19")
        nxt = vd.plan_today(p, b, "2026-12-20", daily_new=3, daily_concept=2)
        self.assertEqual(nxt["new"][-2:], ["k-003", "k-004"])
        self.assertEqual(p["level"], "m1")          # 개념어 때문에 단계가 바뀌지 않는다

    def test_concept_count_can_be_off_and_is_clamped(self):
        b = concept_bank()
        self.assertEqual(vd.plan_today(vd.new_progress("m1"), b, "2026-12-19", 3, daily_concept=0)["new"],
                         ["m1-001", "m1-002", "m1-003"])
        self.assertEqual(vd.clamp_concept(9), vd.DAILY_CONCEPT_MAX)
        self.assertEqual(vd.clamp_concept("x"), vd.DAILY_CONCEPT)
        self.assertEqual(vd.plan_today(vd.new_progress("m1"), make_bank(4), "2026-12-19", 3)["new"],
                         ["m1-001", "m1-002", "m1-003"])   # 개념어 줄이 없으면 단어만

    def test_new_concept_asks_from_example_and_distractors_are_concepts(self):
        b = concept_bank()
        idx = vd.index_bank(b)
        plan = {"new": ["k-003"], "review": []}
        q = vd.today_questions(plan, b, "2026-12-19")[0]
        self.assertEqual(q["type"], "ex")
        self.assertEqual(q["prompt"], "바람이 나를 부른다.")
        self.assertIn("의인법", q["choices"])
        self.assertNotIn("활유법", q["choices"])        # 함께 맞을 수 있는 개념은 보기에서 뺀다
        concepts = {w["word"] for w in b[vd.CONCEPT]}
        self.assertTrue(set(q["choices"]) <= concepts)
        self.assertTrue(vd.grade(idx["k-003"], "ex", "의인법"))
        self.assertFalse(vd.grade(idx["k-003"], "ex", "직유법"))

    def test_point_of_view_distractors_are_other_points_of_view(self):
        b = concept_bank()
        q = vd.make_question(vd.index_bank(b)["k-008"], b, "t", "ex")
        self.assertEqual(set(q["choices"]), {"1인칭 주인공 시점", "1인칭 관찰자 시점", "3인칭 관찰자 시점", "전지적 작가 시점"})

    def test_concept_without_example_falls_back_and_card_shows_category(self):
        b = concept_bank()
        w = vd.index_bank(b)["k-006"]
        self.assertEqual(vd.make_question(w, b, "t", "ex")["type"], "mw")
        self.assertEqual(vd.today_questions({"new": ["k-006"], "review": []}, b, "d")[0]["type"], "mw")
        c = vd.card(w)
        self.assertTrue(c["concept"])
        self.assertEqual((c["level"], c["kind"]), ("개념어", "시"))
        wm = vd.make_question(w, b, "t", "wm")
        self.assertEqual(wm["ask"], "이 개념의 설명을 고르세요.")
        self.assertIn("화자의 설명.", wm["choices"])

    def test_word_distractors_never_use_concepts(self):
        b = concept_bank()
        concepts = {w["word"] for w in b[vd.CONCEPT]}
        for w in b["m1"]:
            self.assertFalse(set(vd.make_question(w, b, "t", "mw")["choices"]) & concepts)

    def test_homework_auto_and_upload_take_concept_set(self):
        b = concept_bank()
        self.assertEqual(vd.hw_word_ids({"level": vd.CONCEPT, "start": 2, "end": 4}, b), ["k-002", "k-003", "k-004"])
        t = vd.auto_test({"id": "P", "level": vd.CONCEPT, "start": 1, "per_day": 3, "start_date": "2026-12-14"}, b, "2026-12-14")
        self.assertEqual(t["ids"], ["k-001", "k-002", "k-003"])
        self.assertIn("개념어 1~3번", t["title"])
        items, errors = vd.parse_rows([("레벨", "단어", "종류", "뜻", "예문"),
                                       ("개념어", "설의법", "", "의문의 형식으로 나타내는 방법.", "누가 모르겠는가?")])
        self.assertEqual(errors, [])
        self.assertEqual(items[0]["level"], vd.CONCEPT)
        self.assertEqual(items[0]["kind"], "개념어")
        self.assertEqual(items[0]["example"], "누가 모르겠는가?")   # 예시 구절은 { }로 감싸지 않는다

    def test_real_concept_bank(self):
        bank = vd.load_bank()
        rows = bank[vd.CONCEPT]
        self.assertGreaterEqual(len(rows), 100)
        self.assertEqual([w["id"] for w in rows if w["cat"] in ("표현법", "심상", "시", "소설")],
                         [f"k-{i:03d}" for i in range(1, 50)])       # 이미 배운 문학 개념 번호는 그대로
        names = [w["word"] for w in rows]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len({w["id"] for w in rows}), len(rows))
        for w in rows:
            self.assertEqual(w["kind"], "개념어")
            self.assertTrue(w["meaning"].endswith("."), w["word"])
            for a in w.get("also") or []:
                self.assertIn(a, names, w["word"])
            for t in ("mw", "wm", "ex"):
                q = vd.make_question(w, bank, "t", t)
                self.assertEqual(len(set(q["choices"])), len(q["choices"]), (w["word"], t))
                self.assertGreaterEqual(len(q["choices"]), 3, (w["word"], t))
                self.assertEqual(sum(1 for c in q["choices"] if vd.grade(w, q["type"], c)), 1, (w["word"], t))
                if q["type"] in ("ex", "mw"):
                    self.assertFalse(set(q["choices"]) & set(w.get("also") or []), w["word"])

    def test_small_group_stays_in_group(self):
        """높임 셋은 서로만 보기로(다른 묶음의 '현재 시제'가 함께 맞는 보기로 끼지 않게)."""
        bank = vd.load_bank()
        idx = {w["word"]: w for w in bank[vd.CONCEPT]}
        q = vd.make_question(idx["주체 높임"], bank, "t", "ex")
        self.assertEqual(set(q["choices"]), {"주체 높임", "객체 높임", "상대 높임"})
        q = vd.make_question(idx["파생어"], bank, "t", "ex")
        self.assertEqual(set(q["choices"]), {"단일어", "합성어", "파생어"})
        q = vd.make_question(idx["수사"], bank, "t", "ex")
        self.assertEqual(len(q["choices"]), 4)
        self.assertTrue(all(idx[c]["grp"] == "품사" for c in q["choices"]))


def analysis_bank():
    """개념어 줄(문장 성분 · 음운 변동 일부) + 문장 분석 두 문제."""
    b = make_bank(2)
    rows = [("주어", "문장 성분"), ("목적어", "문장 성분"), ("서술어", "문장 성분"), ("부사어", "문장 성분"),
            ("관형어", "문장 성분"), ("음절의 끝소리 규칙", "음운 변동"), ("된소리되기", "음운 변동"),
            ("비음화", "음운 변동"), ("유음화", "음운 변동"), ("구개음화", "음운 변동"), ("'ㄴ' 첨가", "음운 변동")]
    b[vd.CONCEPT] = [{"id": f"k-{i:03d}", "level": vd.CONCEPT, "word": w, "kind": "개념어", "cat": "문법", "grp": g,
                      "meaning": f"{w}의 설명.", "example": "", "also": []} for i, (w, g) in enumerate(rows, 1)]
    b[vd.ANALYSIS] = [
        {"id": "s-001", "level": vd.ANALYSIS, "word": "나는 밥을 먹었다. · '나는'의 문장 성분", "kind": "문장 분석",
         "topic": "문장 성분", "sentence": "나는 밥을 먹었다.", "target": "나는", "prompt": "{나는} 밥을 먹었다.",
         "ask": "'나는'의 문장 성분을 고르세요.", "answer": ["주어"], "multi": False, "meaning": "풀이.", "needs": ["주어"]},
        {"id": "s-002", "level": vd.ANALYSIS, "word": "나는 밥을 먹었다. · '먹었다'의 음운 변동", "kind": "문장 분석",
         "topic": "음운 변동", "sentence": "나는 밥을 먹었다.", "target": "먹었다", "prompt": "나는 밥을 {먹었다}.",
         "ask": "모두 고르세요.", "answer": ["음절의 끝소리 규칙", "된소리되기"], "multi": True, "meaning": "[머걷따]",
         "needs": ["음절의 끝소리 규칙", "된소리되기"]},
    ]
    return b


class AnalysisTests(unittest.TestCase):
    def test_analysis_waits_until_its_concepts_are_learned(self):
        b, p = analysis_bank(), vd.new_progress("m1")
        plan = vd.plan_today(p, b, "2026-12-19", daily_new=3, daily_concept=1, daily_analysis=2)
        self.assertNotIn("s-001", plan["new"])            # '주어'를 아직 안 배웠다
        vd.answer_daily(p, "k-001", True, "2026-12-19")   # 주어를 배움
        plan = vd.plan_today(p, b, "2026-12-20", daily_new=3, daily_concept=1, daily_analysis=2)
        self.assertIn("s-001", plan["new"])
        self.assertNotIn("s-002", plan["new"])            # 음운 변동 둘은 아직
        for k in ("k-006", "k-007"):
            p["words"][k] = {"box": 1}
        self.assertIn("s-002", [w["id"] for w in vd.analysis_ready(p["words"], b)])
        p2 = vd.new_progress("m1")
        p2["words"]["k-001"] = {"box": 1}
        self.assertNotIn("s-001", vd.plan_today(p2, b, "2026-12-19", 3, daily_analysis=0)["new"])
        self.assertEqual(vd.clamp_analysis(9), vd.DAILY_ANALYSIS_MAX)
        self.assertEqual(vd.clamp_analysis(None), vd.DAILY_ANALYSIS)

    def test_single_answer_question(self):
        b = analysis_bank()
        w = vd.index_bank(b)["s-001"]
        q = vd.today_questions({"new": ["s-001"], "review": []}, b, "2026-12-19")[0]
        self.assertEqual(q["type"], "an")
        self.assertFalse(q["multi"])
        self.assertEqual(q["prompt"], "{나는} 밥을 먹었다.")
        self.assertEqual(len(q["choices"]), 4)
        self.assertIn("주어", q["choices"])
        self.assertTrue(all(c in {"주어", "목적어", "서술어", "부사어", "관형어"} for c in q["choices"]))
        self.assertTrue(vd.grade(w, "an", "주어"))
        self.assertFalse(vd.grade(w, "an", "목적어"))
        self.assertTrue(vd.grade(w, "mw", "주어"))          # 복습에서 다른 종류로 와도 같은 문제
        self.assertEqual(vd.make_question(w, b, "x", "wm")["type"], "an")

    def test_multi_answer_needs_all_and_only_answers(self):
        b = analysis_bank()
        w = vd.index_bank(b)["s-002"]
        q = vd.make_question(w, b, "t")
        self.assertTrue(q["multi"])
        self.assertEqual(len(q["choices"]), 5)
        self.assertEqual(len(set(q["choices"])), 5)
        self.assertTrue({"음절의 끝소리 규칙", "된소리되기"} <= set(q["choices"]))
        self.assertTrue(vd.grade(w, "an", "된소리되기|음절의 끝소리 규칙"))      # 순서는 상관없다
        self.assertFalse(vd.grade(w, "an", "된소리되기"))                        # 하나 빠짐
        self.assertFalse(vd.grade(w, "an", "된소리되기|음절의 끝소리 규칙|비음화"))  # 하나 더함
        self.assertFalse(vd.grade(w, "an", ""))
        self.assertEqual(vd.expected(w, "an"), "음절의 끝소리 규칙 · 된소리되기")

    def test_card_and_upload(self):
        b = analysis_bank()
        c = vd.card(vd.index_bank(b)["s-002"])
        self.assertTrue(c["analysis"])
        self.assertEqual(c["level"], "문장 분석")
        self.assertEqual(c["kind"], "음운 변동")
        self.assertEqual(c["example"], "나는 밥을 {먹었다}.")
        self.assertEqual(c["answer"], ["음절의 끝소리 규칙", "된소리되기"])
        items, errors = vd.parse_rows([("레벨", "단어", "뜻"), ("s", "문장", "뜻")])
        self.assertEqual(items, [])
        self.assertIn("문장 분석", errors[0])
        ids = vd.hw_word_ids({"level": vd.ANALYSIS, "start": 1, "end": 2}, b)
        self.assertEqual(ids, ["s-001", "s-002"])

    def test_real_analysis_bank(self):
        bank = vd.load_bank()
        rows = bank[vd.ANALYSIS]
        self.assertGreaterEqual(len(rows), 40)
        self.assertEqual(len({w["id"] for w in rows}), len(rows))
        concepts = {w["word"]: w for w in bank[vd.CONCEPT]}
        for w in rows:
            self.assertTrue(w["answer"], w["id"])
            for a in w["answer"]:
                self.assertEqual(concepts[a]["grp"], w["topic"], (w["id"], a))
            if w["target"]:
                self.assertIn("{" + w["target"] + "}", w["prompt"], w["id"])
            self.assertEqual(w["prompt"].replace("{", "").replace("}", ""), w["sentence"])
            q = vd.make_question(w, bank, "t")
            self.assertEqual(len(set(q["choices"])), len(q["choices"]), w["id"])
            self.assertTrue(set(w["answer"]) <= set(q["choices"]), w["id"])
            self.assertGreaterEqual(len(q["choices"]), 3, w["id"])
            self.assertTrue(vd.grade(w, "an", vd.MULTI_SEP.join(reversed(w["answer"]))), w["id"])
        sample = next(w for w in rows if w["target"] == "먹었다" and w["topic"] == "음운 변동")
        self.assertEqual(set(sample["answer"]), {"음절의 끝소리 규칙", "된소리되기"})


class MeaningLeakTests(unittest.TestCase):
    """뜻풀이에 낱말이 그대로 들어 있어 답이 보이던 문제 (2026-12-21 '비위를 맞추다')."""

    def test_detects_and_masks(self):
        w = {"id": "x", "word": "비위를 맞추다", "meaning": "남의 기분이나 비위를 잘 맞추어 주다."}
        self.assertTrue(vd.meaning_leaks(w))
        self.assertNotIn("비위", vd.masked_meaning(w))
        self.assertNotIn("맞추", vd.masked_meaning(w))
        # 다른 낱말 한가운데 든 것은 새는 것이 아니다 ('원인과'의 '인과')
        self.assertFalse(vd.meaning_leaks({"id": "y", "word": "인과", "meaning": "원인과 그로 인해 생긴 결과."}))

    def test_leaky_word_never_asked_as_meaning_question(self):
        b = make_bank()
        leaky = {"id": "m1-900", "word": "목이 빠지게 기다리다", "kind": "관용 표현", "level": "m1",
                 "meaning": "몹시 안타깝게 기다리다.", "example": "합격 소식을 {목이 빠지게 기다렸}다."}
        no_ex = dict(leaky, id="m1-901", example="")
        b["m1"] += [leaky, no_ex]
        for t in ("", "mw", "wm"):
            for seed in ("a", "b", "c", "d"):
                q = vd.make_question(leaky, b, seed, t)
                self.assertEqual(q["type"], "blank")
                q = vd.make_question(no_ex, b, seed, t)
                self.assertEqual(q["type"], "mw")
                self.assertNotIn("기다리", q["prompt"])
                self.assertIn(no_ex["word"], q["choices"])
                self.assertTrue(vd.grade(no_ex, q["type"], no_ex["word"]))

    def test_bank_has_no_leaky_meanings(self):
        bank = vd.load_bank()
        leaky = [w["word"] for lv in vd.LEVELS for w in bank.get(lv, []) if vd.meaning_leaks(w)]
        self.assertEqual(leaky, [])
