"""🎄 내 트리 꾸미기(xmas_tree): 기간 중 경험치 → 트리 포인트 → 장식 달기 → 완성 → 선물 지급."""
import os
import sys
import unittest
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import xmas_tree as xt  # noqa: E402
from tests.test_nudge_api import DB, Inc  # noqa: E402

NOW = [datetime(2026, 12, 24, 18, 0)]
CFG = xt.clean_config({})


def build(cfg=None):
    NOW[0] = datetime(2026, 12, 24, 18, 0)
    db = DB()
    if cfg is not None:
        db.collection("settings").rows[xt.CONFIG_DOC] = cfg
    hooks = []
    xt.H.clear()
    xt._cache.update(at=0.0, cfg=None)
    xt._gal.update(at=0.0, rows=None)
    xt._preview.clear()
    app = FastAPI()
    xt.register(app, {"db": lambda: db, "sanitize_doc_id": lambda v: v.replace("/", "_"), "now_kst": lambda: NOW[0],
                      "is_preview": lambda n: n == "원장님(체험)", "verify_admin": lambda: True,
                      "increment": Inc, "xp_hooks": hooks})
    return TestClient(app), db, hooks[0]


def tree(c, name="가학생"):
    return c.get("/api/xmas/tree", params={"student_name": name}).json()


def hang(c, slot, kind="red", name="가학생"):
    return c.post("/api/xmas/hang", json={"student_name": name, "slot": slot, "kind": kind})


class RuleTests(unittest.TestCase):
    def test_config_defaults_and_limits(self):
        self.assertEqual(CFG, {"on": True, "start": "2026-12-24", "end": "2026-12-31", "slots": 6, "cost": 40, "gift": "",
                               "gallery": True})
        c = xt.clean_config({"slots": 99, "cost": 0, "start": "2026-12-26", "end": "2026-12-20", "gift": " 붕어빵 \n 한 봉지 ", "on": 0})
        self.assertEqual((c["slots"], c["cost"], c["end"], c["gift"], c["on"]), (12, 5, "2026-12-26", "붕어빵 한 봉지", False))
        self.assertEqual(xt.clean_config({"start": "엉터리", "slots": "많이"})["start"], "2026-12-24")

    def test_period_earning_and_grace(self):
        self.assertFalse(xt.earning(CFG, "2026-12-23"))
        self.assertTrue(xt.earning(CFG, "2026-12-24") and xt.earning(CFG, "2026-12-31"))
        self.assertFalse(xt.earning(CFG, "2027-01-01"))
        self.assertTrue(xt.visible(CFG, "2027-01-07"), "끝난 뒤 일주일은 트리를 보고 선물을 받는다")
        self.assertFalse(xt.visible(CFG, "2027-01-08") or xt.visible(CFG, "2026-12-23"))
        self.assertFalse(xt.visible({**CFG, "on": False}, "2026-12-25"))

    def test_hang_spends_points_and_swap_is_free(self):
        row = {"earned": 90}
        self.assertEqual(xt.state(row, CFG)["need"], 150)
        r = xt.hang(row, CFG, 0, "red", "t1")
        self.assertEqual((r["ok"], r["paid"], r["just_done"]), (True, 40, False))
        self.assertEqual(xt.hang(row, CFG, 0, "bell", "t2")["paid"], 0)          # 이미 단 자리는 모양만 바꾼다
        self.assertTrue(xt.hang(row, CFG, 3, "gift", "t3")["ok"])
        st = xt.state(row, CFG)
        self.assertEqual((st["points"], st["spent"], st["ornaments"], st["count"]), (10, 80, {"0": "bell", "3": "gift"}, 2))
        r = xt.hang(row, CFG, 1, "snow", "t4")
        self.assertFalse(r["ok"])
        self.assertIn("30점 모자라요", r["detail"])
        self.assertFalse(xt.hang(row, CFG, 6, "red", "t")["ok"] or xt.hang(row, CFG, -1, "red", "t")["ok"])
        self.assertFalse(xt.hang(row, CFG, 1, "tank", "t")["ok"])

    def test_done_when_every_slot_filled_and_price_change_keeps_paid(self):
        cfg = {**CFG, "slots": 3}
        row = {"earned": 120}
        for i in range(3):
            r = xt.hang(row, cfg, i, "gold", f"t{i}")
        self.assertTrue(r["just_done"])
        self.assertEqual(row["done_at"], "t2")
        self.assertEqual(xt.state(row, cfg)["points"], 0)
        pricey = {**cfg, "cost": 100}                    # 도중에 값을 올려도 이미 단 장식 값은 그대로
        self.assertEqual((xt.state(row, pricey)["spent"], xt.state(row, pricey)["done"]), (120, True))
        self.assertFalse(xt.state(row, {**cfg, "slots": 4})["done"], "자리를 늘리면 다시 미완성")

    def test_admin_rows_put_students_waiting_for_gift_first(self):
        full = {str(i): {"kind": "red", "cost": 40} for i in range(6)}
        rows = xt.admin_rows([
            {"student_name": "가", "earned": 300, "ornaments": dict(list(full.items())[:2])},
            {"student_name": "나", "earned": 240, "ornaments": full, "given": True, "done_at": "a"},
            {"student_name": "다", "earned": 250, "ornaments": full, "done_at": "b"},
            {"earned": 10}], CFG)
        self.assertEqual([(r["name"], r["done"], r["given"]) for r in rows],
                         [("다", True, False), ("나", True, True), ("가", False, False)])


class ApiTests(unittest.TestCase):
    def test_xp_in_period_becomes_points_then_decorate_and_finish(self):
        c, db, on_xp = build({"slots": 3, "cost": 30, "gift": "붕어빵"})
        t = tree(c)
        self.assertEqual((t["on"], t["earning"], t["points"], t["slots"], t["cost"], t["gift"], t["days_left"]),
                         (True, True, 0, 3, 30, "붕어빵", 7))
        self.assertEqual(hang(c, 0).status_code, 400)
        on_xp("가학생", 20)
        on_xp("가학생", 60)
        on_xp("가학생", 0)
        on_xp("", 50)
        self.assertEqual(tree(c)["points"], 80)
        r = hang(c, 0, "bell").json()
        self.assertEqual((r["paid"], r["points"], r["ornaments"], r["done"]), (30, 50, {"0": "bell"}, False))
        self.assertEqual(hang(c, 0, "cane").json()["points"], 50)
        hang(c, 1)
        self.assertEqual(hang(c, 2).status_code, 400)        # 20점뿐
        on_xp("가학생", 10)
        r = hang(c, 2, "gift").json()
        self.assertEqual((r["just_done"], r["done"], r["points"], r["count"]), (True, True, 0, 3))
        row = db.collection(xt.COLL).rows["가학생"]
        self.assertEqual((row["earned"], row["ornaments"]["0"]["kind"], row["done_at"]), (90, "cane", "2026-12-24T18:00:00"))
        self.assertEqual(tree(c, "나학생")["points"], 0)

    def test_no_points_outside_period_but_can_still_decorate_in_grace(self):
        c, db, on_xp = build({"cost": 30})
        on_xp("가학생", 40)
        NOW[0] = datetime(2027, 1, 1, 9, 0)
        on_xp("가학생", 500)
        t = tree(c)
        self.assertEqual((t["on"], t["earning"], t["points"]), (True, False, 40))
        self.assertEqual(hang(c, 0).status_code, 200)
        NOW[0] = datetime(2027, 1, 8, 9, 0)
        self.assertEqual(tree(c), {"success": True, "on": False})
        self.assertEqual(hang(c, 1).status_code, 400)
        NOW[0] = datetime(2026, 12, 23, 23, 0)
        self.assertFalse(tree(c)["on"])

    def test_switched_off_hides_tree_and_stops_points(self):
        c, db, on_xp = build({"on": False})
        on_xp("가학생", 100)
        self.assertEqual(tree(c), {"success": True, "on": False})
        self.assertNotIn("가학생", db.collection(xt.COLL).rows)

    def test_preview_can_try_but_saves_nothing(self):
        c, db, on_xp = build()
        on_xp("원장님(체험)", 100)
        t = tree(c, "원장님(체험)")
        self.assertEqual((t["points"], t["preview"]), (120, True))
        self.assertEqual(hang(c, 0, "snow", "원장님(체험)").json()["points"], 80)
        self.assertEqual(db.collection(xt.COLL).rows, {})

    def test_admin_config_list_and_give(self):
        c, db, on_xp = build()
        r = c.post("/api/admin/xmas/config", json={"on": True, "start": "2026-12-24", "end": "2026-12-31",
                                                   "slots": 3, "cost": 20, "gift": "핫초코 한 잔"}).json()
        self.assertEqual((r["config"]["slots"], r["config"]["gift"]), (3, "핫초코 한 잔"))
        self.assertEqual(tree(c)["cost"], 20, "저장하면 바로 반영")
        on_xp("가학생", 60)
        on_xp("나학생", 20)
        for i in range(3):
            hang(c, i)
        hang(c, 0, "red", "나학생")
        a = c.get("/api/admin/xmas").json()
        self.assertEqual((a["done"], a["to_give"], [s["name"] for s in a["students"]]), (1, 1, ["가학생", "나학생"]))
        self.assertEqual(c.post("/api/admin/xmas/give", json={"student_name": "나학생"}).status_code, 400)
        self.assertEqual(c.post("/api/admin/xmas/give", json={"student_name": "없는학생"}).status_code, 404)
        self.assertTrue(c.post("/api/admin/xmas/give", json={"student_name": "가학생"}).json()["given"])
        self.assertTrue(tree(c)["given"])
        self.assertEqual(c.get("/api/admin/xmas").json()["to_give"], 0)
        c.post("/api/admin/xmas/give", json={"student_name": "가학생", "given": False})
        self.assertFalse(tree(c)["given"])
        self.assertEqual(db.collection(xt.COLL).rows["가학생"]["earned"], 60, "지급 표시가 포인트를 건드리지 않는다")

    def test_gallery_shows_other_students_trees_without_points(self):
        c, db, hook = build()
        for n, xp in (("가학생", 100), ("나학생", 240), ("다학생", 50), ("라학생", 80)):
            hook(n, xp)
        hang(c, 0, "bell")                                   # 가학생 1개
        for i in range(6):
            hang(c, i, "gold", name="나학생")                # 나학생 완성
        hang(c, 2, "heart", name="라학생")
        hang(c, 3, "snow", name="라학생")                    # 라학생 2개, 다학생은 0개
        g = c.get("/api/xmas/gallery", params={"student_name": "가학생"}).json()
        self.assertTrue(g["on"])
        self.assertEqual([t["name"] for t in g["trees"]], ["나학생", "라학생"])      # 나 · 장식 없는 학생은 빠진다
        self.assertEqual((g["slots"], g["done"]), (6, 1))
        self.assertEqual(g["trees"][1]["ornaments"], {"2": "heart", "3": "snow"})
        self.assertTrue(g["trees"][0]["done"])
        self.assertEqual(set(g["trees"][0]), {"name", "ornaments", "count", "done"})  # 포인트 · 지급 여부는 없다
        # 원장님 체험도 구경할 수 있고, 체험 트리는 남에게 보이지 않는다
        self.assertEqual(hang(c, 0, name="원장님(체험)").status_code, 200)
        g = c.get("/api/xmas/gallery", params={"student_name": "원장님(체험)"}).json()
        self.assertEqual([t["name"] for t in g["trees"]], ["나학생", "라학생", "가학생"])

    def test_gallery_can_be_switched_off_and_follows_period(self):
        c, db, hook = build()
        hook("나학생", 50)
        hang(c, 0, name="나학생")
        self.assertTrue(tree(c)["gallery"])
        c.post("/api/admin/xmas/config", json={**xt.DEFAULTS, "gallery": False})
        self.assertFalse(tree(c)["gallery"])
        self.assertEqual(c.get("/api/xmas/gallery", params={"student_name": "가학생"}).json(),
                         {"success": True, "on": False, "trees": []})
        c.post("/api/admin/xmas/config", json={**xt.DEFAULTS, "gallery": True})
        self.assertEqual(len(c.get("/api/xmas/gallery", params={"student_name": "가학생"}).json()["trees"]), 1)
        NOW[0] = datetime(2027, 1, 8, 9, 0)                  # 선물 받는 기간도 끝남
        self.assertFalse(c.get("/api/xmas/gallery", params={"student_name": "가학생"}).json()["on"])
        self.assertEqual(c.get("/api/xmas/gallery").status_code, 400)

    def test_hook_never_raises(self):
        c, db, on_xp = build()
        xt.H["db"] = lambda: (_ for _ in ()).throw(RuntimeError("DB 끊김"))
        xt._cache.update(at=0.0, cfg=None)
        self.assertIsNone(on_xp("가학생", 30))


if __name__ == "__main__":
    unittest.main()
