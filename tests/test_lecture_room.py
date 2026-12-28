"""수업 영상 (2026-12-28 원장님): 묶음 · 받는 반 · 짧은 영상. 주소와 이름은 모두 지어낸 것이다."""
import os
import sys
import unittest
from datetime import datetime

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import lecture_room  # noqa: E402

VID = "abcdefghijk"


class Snap:
    def __init__(self, id_, row):
        self.id, self._row, self.exists = id_, row, row is not None

    def to_dict(self):
        return dict(self._row or {})


class Ref:
    def __init__(self, rows, id_):
        self.rows, self.id = rows, id_

    def get(self):
        return Snap(self.id, self.rows.get(self.id))

    def set(self, data, merge=False):
        self.rows[self.id] = {**(self.rows.get(self.id) or {}), **data} if merge else dict(data)

    def delete(self):
        self.rows.pop(self.id, None)


class Col:
    def __init__(self, rows):
        self.rows = rows

    def stream(self):
        return [Snap(k, v) for k, v in self.rows.items()]

    def add(self, row):
        self.rows["new%d" % (len(self.rows) + 1)] = dict(row)

    def document(self, id_):
        return Ref(self.rows, id_)


class DB:
    def __init__(self, store):
        self.store = store

    def collection(self, name):
        return Col(self.store.setdefault(name, {}))


CLASS_OF = {"김가상": ["가상 A"], "이가상": ["가상 B"], "퇴원생": None}


def helpers(db):
    def admin(x_admin_token: str = Header(None)):
        if x_admin_token != "ok":
            raise HTTPException(status_code=401)

    def norm(v, legacy=""):
        if isinstance(v, str):
            v = v.split(",")
        return [str(c).strip() for c in (v or []) if str(c).strip()]

    def visible(subject, targets, name, info):
        if info is not None and info.get("withdrawn"):
            return False
        return not targets or info is None or any(c in targets for c in info["all_classes"])

    def info(name):
        if name not in CLASS_OF:
            return None
        c = CLASS_OF[name]
        return {"all_classes": c or [], "withdrawn": c is None}

    return {"db": lambda: db, "verify_admin": admin, "now_kst": lambda: datetime(2026, 12, 28, 15, 0, 0),
            "normalize_target_classes": norm, "task_target_classes": lambda r: norm(r.get("target_classes")),
            "task_visible_to_student": visible, "student_targeting_info": info}


class LectureRoomTests(unittest.TestCase):
    def setUp(self):
        self.store = {"lectures": {
            "old": {"title": "예전 영상", "desc": "", "video_url": "https://example.com/a.mp4", "created_at": "2026-09-01 10:00:00"},
            "a1": {"title": "독서 1강", "video_url": f"https://youtu.be/{VID}", "group": "1주차 독서", "target_classes": ["가상 A"],
                   "kind": "lecture", "created_at": "2026-12-27 10:00:00"},
            "s1": {"title": "30초 어휘", "video_url": f"https://www.youtube.com/shorts/{VID}", "created_at": "2026-12-28 09:00:00"},
        }}
        self.app = FastAPI()
        lecture_room.H.clear()
        lecture_room.register(self.app, helpers(DB(self.store)))
        self.client = TestClient(self.app)

    def post(self, body, token="ok"):
        return self.client.post("/api/admin/lecture", json=body, headers={"X-Admin-Token": token})

    def test_youtube_addresses(self):
        for url in (f"https://youtu.be/{VID}?si=x", f"https://www.youtube.com/watch?v={VID}&t=10s",
                    f"https://m.youtube.com/watch?feature=share&v={VID}", f"https://youtube.com/shorts/{VID}?feature=share",
                    f"https://www.youtube.com/embed/{VID}", f"https://www.youtube.com/live/{VID}"):
            self.assertEqual(lecture_room.youtube_id(url), VID, url)
        self.assertEqual(lecture_room.youtube_id("https://example.com/a.mp4"), "")
        self.assertEqual(lecture_room.clean_url(f"youtu.be/{VID}"), f"https://youtu.be/{VID}")
        self.assertEqual(lecture_room.clean_url("javascript:alert(1)"), "")
        self.assertEqual(lecture_room.clean_url("그냥 글"), "")
        self.assertEqual(lecture_room.kind_of(f"https://youtube.com/shorts/{VID}"), "short")
        self.assertEqual(lecture_room.kind_of(f"https://youtu.be/{VID}"), "lecture")
        self.assertEqual(lecture_room.kind_of(f"https://youtu.be/{VID}", "short"), "short")
        self.assertEqual(lecture_room.kind_of(f"https://youtube.com/shorts/{VID}", "lecture"), "lecture")

    def test_list_is_newest_first_and_old_rows_get_the_same_shape(self):
        rows = self.client.get("/api/lectures").json()["lectures"]
        self.assertEqual([r["id"] for r in rows], ["s1", "a1", "old"])
        self.assertEqual((rows[0]["kind"], rows[0]["youtube_id"], rows[0]["group"], rows[0]["target_classes"]), ("short", VID, "", []))
        self.assertEqual((rows[2]["kind"], rows[2]["youtube_id"]), ("lecture", ""))

    def test_a_student_sees_only_videos_for_their_class(self):
        ids = lambda name: [r["id"] for r in self.client.get("/api/lectures", params={"student_name": name}).json()["lectures"]]
        self.assertEqual(ids("김가상"), ["s1", "a1", "old"])
        self.assertEqual(ids("이가상"), ["s1", "old"])        # 가상 A 반 영상은 안 보인다
        self.assertEqual(ids("퇴원생"), [])
        self.assertEqual(ids("명단에 없는 이름"), ["s1", "a1", "old"])

    def test_only_the_director_saves_and_bad_input_is_explained(self):
        self.assertEqual(self.post({"title": "x", "video_url": f"https://youtu.be/{VID}"}, token="no").status_code, 401)
        self.assertIn("제목", self.post({"title": " ", "video_url": f"https://youtu.be/{VID}"}).json()["detail"])
        self.assertIn("주소", self.post({"title": "문학 1강", "video_url": "유튜브"}).json()["detail"])
        self.assertEqual(len(self.store["lectures"]), 3)

    def test_save_new_edit_and_delete(self):
        r = self.post({"title": "  문학   1강 ", "video_url": f"www.youtube.com/watch?v={VID}", "group": " 1주차  문학 ",
                       "target_classes": ["가상 B"], "kind": "short"})
        self.assertTrue(r.json()["success"])
        new = [v for k, v in self.store["lectures"].items() if k.startswith("new")][0]
        self.assertEqual(new, {"title": "문학 1강", "desc": "", "video_url": f"https://www.youtube.com/watch?v={VID}",
                               "group": "1주차 문학", "target_classes": ["가상 B"], "kind": "short", "featured": False,
                               "created_at": "2026-12-28 15:00:00"})
        # 고치기: 올린 때는 그대로
        r = self.post({"id": "a1", "title": "독서 1강 (고침)", "video_url": f"https://youtu.be/{VID}", "group": "1주차 독서",
                       "target_classes": []})
        self.assertEqual(r.json(), {"success": True, "id": "a1"})
        self.assertEqual(self.store["lectures"]["a1"]["title"], "독서 1강 (고침)")
        self.assertEqual(self.store["lectures"]["a1"]["target_classes"], [])
        self.assertEqual(self.store["lectures"]["a1"]["created_at"], "2026-12-27 10:00:00")
        self.assertIn("찾지 못했습니다", self.post({"id": "none", "title": "x", "video_url": f"https://youtu.be/{VID}"}).json()["detail"])
        self.assertEqual(self.client.delete("/api/admin/lecture/a1").status_code, 401)
        self.assertTrue(self.client.delete("/api/admin/lecture/a1", headers={"X-Admin-Token": "ok"}).json()["success"])
        self.assertNotIn("a1", self.store["lectures"])


    def test_only_videos_the_director_marked_go_to_the_first_screen(self):
        self.assertEqual(lecture_room.public_rows(DB(self.store)), [])            # 아무것도 켜지 않았으면 첫 화면에 없다
        changed = []
        lecture_room.H["on_change"] = lambda: changed.append(1)
        self.assertTrue(self.post({"id": "s1", "title": "30초 어휘", "video_url": f"https://www.youtube.com/shorts/{VID}", "featured": True}).json()["success"])
        self.assertTrue(self.post({"title": "소개 영상", "video_url": f"https://youtu.be/{VID}", "featured": True}).json()["success"])
        self.assertEqual(len(changed), 2)                                          # 첫 화면이 기억해 둔 것을 지운다
        rows = lecture_room.public_rows(DB(self.store))
        self.assertEqual(rows, [{"title": "소개 영상", "youtube_id": VID, "kind": "lecture"},
                                {"title": "30초 어휘", "youtube_id": VID, "kind": "short"}])   # 제목 · 번호 · 종류만
        # 반을 골라 올린 영상 · 유튜브가 아닌 영상은 켤 수 없다
        self.assertIn("반을 골라", self.post({"id": "a1", "title": "독서 1강", "video_url": f"https://youtu.be/{VID}",
                                           "target_classes": ["가상 A"], "featured": True}).json()["detail"])
        self.assertIn("유튜브", self.post({"id": "old", "title": "예전 영상", "video_url": "https://example.com/a.mp4", "featured": True}).json()["detail"])
        # 예전 자료에 featured 와 반이 함께 남아 있어도 내보내지 않는다
        self.store["lectures"]["a1"]["featured"] = True
        self.assertEqual(len(lecture_room.public_rows(DB(self.store))), 2)
        self.assertEqual(lecture_room.public_rows(None), [])


if __name__ == "__main__":
    unittest.main()
