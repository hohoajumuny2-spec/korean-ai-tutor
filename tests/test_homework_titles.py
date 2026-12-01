"""같은 제목의 과제를 반마다 따로 내기 (2026-12-01)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import homework_titles as ht  # noqa: E402


def store(**docs):
    return lambda t: docs.get(t)


class PickTitleTests(unittest.TestCase):
    def test_new_title_is_kept(self):
        self.assertEqual(ht.pick_title("문법 1", ["2반"], [], store()), "문법 1")

    def test_same_class_reupload_overwrites(self):
        s = store(**{"문법 1": {"target_classes": ["2반"]}})
        self.assertEqual(ht.pick_title("문법 1", ["2반"], [], s), "문법 1")

    def test_other_class_gets_its_own_title(self):
        s = store(**{"문법 1": {"target_classes": ["1반"]}})
        self.assertEqual(ht.pick_title("문법 1", ["2반"], [], s), "문법 1 (2반)")

    def test_reupload_for_that_class_updates_the_suffixed_one(self):
        s = store(**{"문법 1": {"target_classes": ["1반"]}, "문법 1 (2반)": {"target_classes": ["2반"]}})
        self.assertEqual(ht.pick_title("문법 1", ["2반"], [], s), "문법 1 (2반)")

    def test_suffix_taken_by_other_target_counts_up(self):
        s = store(**{"문법 1": {"target_classes": ["1반"]},
                     "문법 1 (2반)": {"target_classes": ["2반"], "target_students": ["김지수"]}})
        self.assertEqual(ht.pick_title("문법 1", ["2반"], [], s), "문법 1 (2반) 2")

    def test_order_and_legacy_field_do_not_matter(self):
        s = store(**{"문법 1": {"target_class": "1반"}})
        self.assertEqual(ht.pick_title("문법 1", ["1반"], [], s), "문법 1")
        s = store(**{"문법 1": {"target_classes": ["2반", "1반"]}})
        self.assertEqual(ht.pick_title("문법 1", ["1반", "2반"], [], s), "문법 1")

    def test_student_only_label(self):
        s = store(**{"문법 1": {"target_classes": ["1반"]}})
        self.assertEqual(ht.pick_title("문법 1", [], ["김지수", "박서연"], s), "문법 1 (김지수 외 1명)")

    def test_labels(self):
        self.assertEqual(ht.target_label(["1반", "2반", "3반"], []), "1반·2반 외 1")
        self.assertEqual(ht.target_label([], []), "전체")


if __name__ == "__main__":
    unittest.main()
