"""매일 올리기: 주제 줄 세우기 · 시각에 맞춰 쓰고 올리기."""
import time
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from sns_maker import schedule
from sns_maker.ai import FakeAI
from sns_maker.app import create_app
from sns_maker.storage import KST, Store
from sns_maker.tests.test_instagram import FakeIG

URL = "https://school.example/sns"


def app_with(tmp_path, ig=None, url=URL, ai=None):
    app = create_app(ai=ai or FakeAI(), store=Store(str(tmp_path / "s.db")), public_url=url, instagram=ig,
                     searcher=None, scheduler=False)
    return app, TestClient(app)


def at(day, hh, mm=0):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=KST)


def items(c):
    return c.get("/api/schedule").json()["items"]


def test_add_topics_fill_free_days():
    sch = schedule.load(None)
    now = datetime(2026, 12, 7, 10, 0, tzinfo=KST)      # 21시에 올리니 18시 전이면 오늘부터
    added = schedule.add_topics(sch, "1. 겨울방학 특강\n\n- 입시 설명회\n학생별 맞춤 수업", "국어", "", now)
    assert [i["date"] for i in added] == ["2026-12-07", "2026-12-08", "2026-12-09"]
    assert [i["topic"] for i in added] == ["겨울방학 특강", "입시 설명회", "학생별 맞춤 수업"]
    assert all(i["subject"] == "국어" and i["kind"] == schedule.DEFAULT_KIND for i in added)
    late = datetime(2026, 12, 7, 19, 0, tzinfo=KST)    # 쓸 시각이 지났으면 내일부터, 빈 날을 찾아 넣는다
    more = schedule.add_topics(sch, "스마트 클리닉", "", "", late)
    assert more[0]["date"] == "2026-12-10"
    sch["items"][1]["status"] = "missed"                # 놓친 날은 다시 쓸 수 있다 (지난 날은 빼고)
    again = schedule.add_topics(sch, "새 주제", "", "2026-12-08", now)
    assert again[0]["date"] == "2026-12-08"
    assert schedule.clean_time("7:5") == "21:00" and schedule.clean_time("7:05") == "07:05"


def test_schedule_api(tmp_path):
    app, c = app_with(tmp_path)
    view = c.get("/api/schedule").json()
    assert view["enabled"] is True and view["time"] == "21:00" and view["items"] == []
    assert c.post("/api/schedule/items", json={"text": "  \n"}).status_code == 400
    tomorrow = (datetime.now(KST).date() + timedelta(days=1)).isoformat()
    r = c.post("/api/schedule/items", json={"text": "겨울방학 특강\n입시 설명회", "start_date": tomorrow}).json()
    assert r["added"] == 2 and r["items"][0]["date"] == tomorrow
    a, b = r["items"]
    assert c.patch(f"/api/schedule/items/{b['id']}", json={"date": tomorrow}).status_code == 409
    assert c.patch(f"/api/schedule/items/{b['id']}", json={"date": "2000-01-01"}).status_code == 400
    v = c.patch(f"/api/schedule/items/{a['id']}", json={"topic": "겨울방학 국어 특강", "subject": "국어"}).json()
    assert v["items"][0]["topic"] == "겨울방학 국어 특강" and v["items"][0]["subject"] == "국어"
    v = c.put("/api/schedule", json={"enabled": False, "time": "08:30"}).json()
    assert v["enabled"] is False and v["time"] == "08:30"
    assert len(c.delete(f"/api/schedule/items/{b['id']}").json()["items"]) == 1


def test_tick_writes_then_posts_once(tmp_path):
    ig = FakeIG()
    app, c = app_with(tmp_path, ig=ig)
    day = datetime.now(KST).date() + timedelta(days=1)
    c.post("/api/schedule/items", json={"text": "겨울방학 특강 안내", "start_date": day.isoformat()})
    tick = app.state.schedule_tick
    tick(at(day, 17, 59))                         # 쓸 시각(18시) 전
    assert items(c)[0]["status"] == "queued"
    tick(at(day, 18, 0))                          # 3시간 전에 미리 쓴다
    it = items(c)[0]
    assert it["status"] == "ready" and it["post_id"]
    post = c.get(f"/api/posts/{it['post_id']}").json()["post"]
    assert post["request"]["channels"] == ["instagram"] and post["request"]["topic"] == "겨울방학 특강 안내"
    tick(at(day, 20, 59))
    assert items(c)[0]["status"] == "ready" and ig.got is None
    tick(at(day, 21, 0))                          # 올릴 시각
    it = items(c)[0]
    assert it["status"] == "posted" and it["permalink"].endswith("/abc/")
    assert ig.got and ig.got[0][0].startswith(f"{URL}/public/cards/{it['post_id']}/")
    ig.got = None
    tick(at(day, 21, 1))                          # 두 번 올리지 않는다
    assert ig.got is None and items(c)[0]["status"] == "posted"


def test_not_connected_keeps_ready_and_missed(tmp_path):
    app, c = app_with(tmp_path, ig=None)
    day = datetime.now(KST).date() + timedelta(days=1)
    c.post("/api/schedule/items", json={"text": "학생별 맞춤 수업\n스마트 클리닉", "start_date": day.isoformat()})
    tick = app.state.schedule_tick
    tick(at(day, 21, 0))                          # 쓸 시각이 지났으면 바로 쓰고, 다음 번에 올릴 차례를 본다
    tick(at(day, 21, 1))
    first, second = items(c)
    assert first["status"] == "ready" and first["error"] == schedule.NOT_CONNECTED
    assert c.get(f"/api/posts/{first['post_id']}/cards.zip").status_code == 200
    tick(at(day + timedelta(days=2), 9, 0))       # 둘째 날 주제를 쓰지 못한 채 날이 지났다
    first, second = items(c)
    assert second["status"] == "missed" and first["status"] == "ready"
    # 놓친 주제는 '지금 쓰기'로 바로 쓸 수 있다
    assert c.post(f"/api/schedule/items/{second['id']}/now").status_code == 200
    end = time.time() + 5
    while items(c)[1]["status"] != "ready" and time.time() < end:
        time.sleep(0.05)
    assert items(c)[1]["status"] == "ready"
    assert c.post(f"/api/schedule/items/{second['id']}/now").status_code == 409


def test_disabled_and_failures(tmp_path):
    ig = FakeIG(fail="게시 한도를 넘었습니다.")
    app, c = app_with(tmp_path, ig=ig)
    day = datetime.now(KST).date() + timedelta(days=1)
    c.post("/api/schedule/items", json={"text": "입시 설명회", "start_date": day.isoformat()})
    c.put("/api/schedule", json={"enabled": False})
    app.state.schedule_tick(at(day, 21, 0))
    assert items(c)[0]["status"] == "queued"      # 꺼 두면 쓰지도 올리지도 않는다
    c.put("/api/schedule", json={"enabled": True})
    app.state.schedule_tick(at(day, 21, 0))
    app.state.schedule_tick(at(day, 21, 1))
    it = items(c)[0]
    assert it["status"] == "failed" and "한도" in it["error"]
    # 만든 글을 지우면 실패로 알린다
    c.patch(f"/api/schedule/items/{it['id']}", json={})
    app.state.schedule_tick(at(day, 21, 2))
    pid = items(c)[0]["post_id"]
    c.delete(f"/api/posts/{pid}")
    assert items(c)[0]["status"] == "failed"


class BrokenAI(FakeAI):
    def generate_json(self, prompt, task, quality=True):
        from sns_maker.ai import AIError
        raise AIError("AI가 답을 하지 않았습니다.")


def test_writing_error_becomes_failed(tmp_path):
    app, c = app_with(tmp_path, ai=BrokenAI())
    day = datetime.now(KST).date() + timedelta(days=1)
    c.post("/api/schedule/items", json={"text": "겨울방학 특강", "start_date": day.isoformat()})
    app.state.schedule_tick(at(day, 18, 30))
    it = items(c)[0]
    assert it["status"] == "failed" and "AI" in it["error"]
