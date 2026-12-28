"""홈페이지 관리자 화면에 주는 '스마트 프로그램 소식' (2026-12-28 원장님).

새로 올린 공지 · 과제, 학생이 낸 결과, 반 · 학생 명단을 홈페이지 서버에만 준다.
이름 · 반 · 점수는 모두 지어낸 것이다.
"""
import os
import sys
import unittest
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import site_feed  # noqa: E402


class Snap:
    def __init__(self, id_, row):
        self.id, self._row = id_, row

    def to_dict(self):
        return dict(self._row)


class Col:
    def __init__(self, rows, counter, filters=()):
        self.rows, self.counter, self.filters = rows, counter, list(filters)

    def where(self, field, op, value):
        return Col(self.rows, self.counter, self.filters + [(field, op, value)])

    def stream(self):
        out = []
        for k, v in self.rows.items():
            ok = True
            for f, op, val in self.filters:
                cur = str(v.get(f, ""))
                ok &= (cur > val) if op == ">" else (cur >= val) if op == ">=" else (cur == val)
            if ok:
                out.append(Snap(k, v))
        self.counter["read"] += len(out)
        return out


class DB:
    def __init__(self, store):
        self.store, self.counter = store, {"read": 0}

    def collection(self, name):
        return Col(self.store.setdefault(name, {}), self.counter)


def helpers(db):
    def info(s):
        names = s.get("class_names") or {}
        classes = [c for c in dict.fromkeys([names.get("korean") or s.get("class_name", ""), names.get("math", "")]) if c]
        return {"all_classes": classes, "withdrawn": bool(s.get("withdrawn"))}

    def pct(r):
        raw = str(r.get("score", ""))
        if "/" in raw:
            a, b = raw.split("/")
            return round(int(a) / int(b) * 100)
        return r.get("percent")

    return {"db": lambda: db, "now_kst": lambda: datetime(2026, 12, 28, 14, 0, 0),
            "is_preview": lambda n: n == "원장님(체험)",
            "task_target_classes": lambda row: list(row.get("target_classes") or []),
            "targeting_info_from": info,
            "normalize_homework_kind": lambda v: "clinic" if v == "clinic" else "class",
            "activity_percent": pct}


def store():
    return {
        "board": {
            "b1": {"title": "겨울 특강 안내", "target_classes": [], "target_students": [], "created_at": "2026-12-28 09:00:00"},
            "b2": {"title": "가상반 보충", "target_classes": ["고1 가상반"], "target_students": ["김가상"],
                   "created_at": "2026-12-27 18:30:00"},
            "old": {"title": "지난달 공지", "created_at": "2026-11-30 10:00:00"},
        },
        "homeworks": {
            "워크북 DAY 1": {"title": "워크북 DAY 1", "kind": "class", "group": "워크북 1주차", "deadline": "2026-12-28T23:59",
                         "target_classes": ["가상 A", "가상 B"], "question_count": 9, "created_at": "2026-12-28 13:10:00"},
            "숨긴 과제": {"title": "숨긴 과제", "hidden": True, "created_at": "2026-12-28 13:20:00"},
            "클리닉 1": {"title": "클리닉 1", "kind": "clinic", "target_students": ["김가상", "이가상"],
                      "created_at": "2026-12-26 08:00:00"},
        },
        "reports": {
            "r1": {"student_name": "김가상", "task_name": "워크북 DAY 1", "type": "과제 제출", "score": "7/9",
                   "wrongs": [2, 5], "late": True, "homework_kind": "class", "submitted_at": "2026-12-28 13:40:00"},
            "r2": {"student_name": "이가상", "task_name": "클리닉 · 독서", "type": "클리닉", "score": 80, "percent": 80,
                   "clinic_summary": "1단계 80점", "submitted_at": "2026-12-28 13:50:00"},
            "r3": {"student_name": "김가상", "task_name": "", "type": "로그인", "submitted_at": "2026-12-28 13:55:00"},
            "r4": {"student_name": "박가상", "task_name": "옛 과제", "type": "과제 제출", "score": "1/2",
                   "submitted_at": "2026-12-20 10:00:00"},
        },
        "classes": {"가상 A": {"name": "가상 A", "days": "토", "start_time": "15:00", "end_time": "18:00"},
                    "가상 B": {"name": "가상 B"}},
        "students": {
            "김가상": {"class_names": {"korean": "가상 A"}, "school": "가상고", "grade": "2"},
            "이가상": {"class_name": "가상 B"},
            "박가상": {"class_names": {"korean": "가상 A"}, "withdrawn": True},
            "원장님(체험)": {"class_name": "가상 A"},
        },
    }


class SiteFeedTests(unittest.TestCase):
    def setUp(self):
        self.db = DB(store())
        self.app = FastAPI()
        site_feed.H.clear()
        site_feed.register(self.app, helpers(self.db))
        self.client = TestClient(self.app)
        os.environ["NOTIFY_SECRET"] = "test-secret"

    def tearDown(self):
        os.environ.pop("NOTIFY_SECRET", None)

    def get(self, query="", secret="test-secret"):
        return self.client.get("/api/site/feed" + query, headers={"X-Notify-Secret": secret} if secret else {})

    def test_only_the_homepage_server_may_read(self):
        self.assertEqual(self.get(secret="").status_code, 403)
        self.assertEqual(self.get(secret="wrong").status_code, 403)
        os.environ["NOTIFY_SECRET"] = ""
        self.assertEqual(self.get(secret="").status_code, 403)

    def test_first_load_gives_recent_posts_results_and_roster(self):
        d = self.get("?days=3").json()
        self.assertTrue(d["success"])
        self.assertEqual(d["from"], "2026-12-26 00:00:00")
        self.assertEqual([p["title"] for p in d["posts"]], ["워크북 DAY 1", "겨울 특강 안내", "가상반 보충", "클리닉 1"])
        day1 = d["posts"][0]
        self.assertEqual((day1["kind"], day1["group"], day1["deadline"], day1["classes"], day1["questions"]),
                         ("수업 과제", "워크북 1주차", "2026-12-28T23:59", ["가상 A", "가상 B"], 9))
        self.assertEqual(d["posts"][3]["kind"], "클리닉 과제")
        # 따로 고른 학생은 이름이 아니라 몇 명인지만
        self.assertEqual(d["posts"][3]["students"], 2)
        self.assertNotIn("김가상", str(d["posts"]))
        # 앱에 들어온 기록 · 오래된 기록은 뺀다
        self.assertEqual([(r["student_name"], r["type"]) for r in d["results"]], [("이가상", "클리닉"), ("김가상", "과제 제출")])
        hw = d["results"][1]
        self.assertEqual((hw["percent"], hw["wrong_count"], hw["late"], hw["hw_kind"]), (78, 2, True, "class"))
        self.assertEqual(d["results"][0]["summary"], "1단계 80점")
        self.assertEqual([c["name"] for c in d["roster"]["classes"]], ["가상 A", "가상 B"])
        got = {s["name"]: (s["classes"], s["withdrawn"]) for s in d["roster"]["students"]}
        self.assertEqual(got, {"김가상": (["가상 A"], False), "이가상": (["가상 B"], False), "박가상": (["가상 A"], True)})

    def test_today_only(self):
        d = self.get("?days=1").json()
        self.assertEqual(d["from"], "2026-12-28 00:00:00")
        self.assertEqual([p["title"] for p in d["posts"]], ["워크북 DAY 1", "겨울 특강 안내"])

    def test_since_gives_only_rows_from_then_on_and_skips_the_roster(self):
        self.db.counter["read"] = 0
        d = self.get("?since=2026-12-28 13:40:00").json()
        self.assertEqual(d["posts"], [])
        self.assertEqual([r["student_name"] for r in d["results"]], ["이가상", "김가상"])
        self.assertNotIn("roster", d)
        # 그때부터 생긴 문서만 읽는다(결과 3: 과제 · 클리닉 · 앱 접속) — 명단 · 옛 기록은 읽지 않는다
        self.assertEqual(self.db.counter["read"], 3)
        self.assertIn("roster", self.get("?since=2026-12-28 13:40:00&roster=1").json())
        self.assertNotIn("roster", self.get("?days=3&roster=0").json())

    def test_a_strange_since_is_ignored(self):
        d = self.get("?since=yesterday").json()
        self.assertEqual(d["from"], "2026-12-26 00:00:00")
        self.assertEqual(site_feed.clean_since("2026-12-28T13:40"), "2026-12-28 13:40")
        self.assertEqual(site_feed.cutoff(datetime(2026, 12, 28, 1, 0), 99), "2026-12-15 00:00:00")


if __name__ == "__main__":
    unittest.main()
