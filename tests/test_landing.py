"""첫 화면: 전체 공지만 내보내기, 팝업 고르기, 계절."""
from datetime import date, datetime

import fastapi
from fastapi.testclient import TestClient

import landing as ld
from test_fix_flow import DB

ROWS = [
    {"id": "a", "title": "겨울방학 시간표 안내", "desc": "1월 2일부터 바뀝니다.", "created_at": "2026-12-24 10:00:00",
     "file_urls": ["/uploads/board/x.pdf", "/uploads/board/y.PNG"]},
    {"id": "b", "title": "가상반 보충 안내", "created_at": "2026-12-23 09:00:00", "target_classes": ["가상반"]},
    {"id": "c", "title": "김가상 학생 상담", "created_at": "2026-12-22 09:00:00", "target_students": ["김가상"]},
    {"id": "d", "title": "설문 안내", "created_at": "2026-12-21 09:00:00"},
    {"id": "e", "title": "", "created_at": "2026-12-20 09:00:00"},
    {"id": "f", "title": "휴원 안내", "created_at": "2026-12-19 09:00:00"},
    {"id": "g", "title": "옛 공지", "created_at": "2026-12-01 09:00:00"},
]


def setup():
    ld.H.update({"task_target_classes": lambda r: list(r.get("target_classes") or []),
                 "board_post_files": lambda r: list(r.get("file_urls") or [])})
    ld._cache["data"] = None


def test_only_all_audience_notices_and_three_newest():
    setup()
    out = ld.build(ROWS, "", date(2026, 12, 27))
    assert [n["id"] for n in out["notices"]] == ["a", "d", "f"]
    assert out["notices"][0] == {"id": "a", "title": "겨울방학 시간표 안내", "date": "12.24", "day": "목"}
    assert out["popup"] is None and out["season"] == "winter"


def test_popup_uses_first_image_and_never_a_targeted_notice():
    setup()
    p = ld.build(ROWS, "a", date(2026, 12, 27))["popup"]
    assert p["title"] == "겨울방학 시간표 안내" and p["image"] == "/uploads/board/y.PNG" and p["desc"].startswith("1월 2일")
    assert ld.build(ROWS, "b", date(2026, 12, 27))["popup"] is None       # 반을 고른 공지는 내보내지 않는다
    assert ld.build(ROWS, "없는글", date(2026, 12, 27))["popup"] is None
    assert ld.build(ROWS, "d", date(2026, 12, 27))["popup"]["image"] == ""


def test_season_and_bad_dates():
    assert ld.season(date(2026, 2, 28)) == "winter" and ld.season(date(2026, 3, 1)) == "" and ld.season(date(2026, 7, 1)) == ""
    assert ld.day_parts("") == {"date": "", "day": ""} and ld.day_parts("2026-01-05 09:00:00") == {"date": "1.05", "day": "월"}


def test_endpoints_pick_and_clear_popup():
    setup()
    db = DB()
    db.store["board"] = {r["id"]: {k: v for k, v in r.items() if k != "id"} for r in ROWS}
    app = fastapi.FastAPI()
    ld.register(app, {"verify_admin": lambda: True, "db": lambda: db, "now_kst": lambda: datetime(2026, 12, 27, 12, 0),
                      "task_target_classes": lambda r: list(r.get("target_classes") or []),
                      "board_post_files": lambda r: list(r.get("file_urls") or []), "board_rows": lambda d: ROWS})
    c = TestClient(app)
    assert c.get("/api/landing").json()["popup"] is None
    assert c.post("/api/admin/landing/popup", json={"post_id": "b"}).json()["success"] is False
    assert c.post("/api/admin/landing/popup", json={"post_id": "zz"}).json()["success"] is False
    assert c.post("/api/admin/landing/popup", json={"post_id": "a"}).json() == {"success": True, "post_id": "a"}
    r = c.get("/api/landing").json()                                      # 고르면 바로 보인다(캐시를 비운다)
    assert r["popup"]["id"] == "a" and len(r["notices"]) == 3 and c.get("/api/admin/landing/popup").json()["post_id"] == "a"
    c.post("/api/admin/landing/popup", json={"post_id": ""})
    assert c.get("/api/landing").json()["popup"] is None


def test_clean_curriculum_drops_empty_steps_and_reads_tags():
    cur = ld.clean_curriculum({"title": " 가상 커리큘럼 ", "intro": "세 단계입니다.", "steps": [
        {"name": "기초", "desc": "기본기", "items": ["가상 교재 1", "[강좌] 가상 특강", "", "   "]},
        {"name": "", "desc": "이름도 교재도 없음", "items": []},
        "엉뚱한 값",
        {"name": "", "items": ["[프로그램] 가상 클리닉"]},
    ]})
    assert cur["title"] == "가상 커리큘럼" and len(cur["steps"]) == 2
    assert cur["steps"][0]["items"] == [{"tag": "", "name": "가상 교재 1"}, {"tag": "강좌", "name": "가상 특강"}]
    assert cur["steps"][1] == {"name": "", "who": "", "desc": "", "items": [{"tag": "프로그램", "name": "가상 클리닉"}]}
    assert ld.clean_curriculum(None) == {"title": "", "intro": "", "mode": "steps", "focus": {"title": "", "desc": "", "items": []}, "steps": []}
    assert ld.clean_curriculum({"mode": "tracks", "steps": [{"name": "가상 과정", "who": " 가상 학년 "}]}) == {
        "title": "", "intro": "", "mode": "tracks", "focus": {"title": "", "desc": "", "items": []},
        "steps": [{"name": "가상 과정", "who": "가상 학년", "desc": "", "items": []}]}
    f = ld.clean_focus({"title": " 가상 강조 ", "desc": "가상 설명", "items": ["[개별 자료] 가상 자료", "", "꼬리표 없는 줄"] + ["넘치는 줄"] * 9})
    assert f["title"] == "가상 강조" and f["items"][:2] == [{"tag": "개별 자료", "name": "가상 자료"}, {"tag": "", "name": "꼬리표 없는 줄"}]
    assert len(f["items"]) == ld.FOCUS_ITEMS and ld.clean_focus("엉뚱한 값") == {"title": "", "desc": "", "items": []}
    assert ld.clean_curriculum({"mode": "엉뚱한 값"})["mode"] == "steps"
    assert len(ld.clean_curriculum({"steps": [{"name": f"{i}단계"} for i in range(30)]})["steps"]) == ld.STEP_MAX


def test_curriculum_endpoints_save_and_show_on_landing():
    setup()
    db = DB()
    app = fastapi.FastAPI()
    ld.register(app, {"verify_admin": lambda: True, "db": lambda: db, "now_kst": lambda: datetime(2026, 12, 27, 12, 0),
                      "task_target_classes": lambda r: [], "board_post_files": lambda r: [], "board_rows": lambda d: []})
    c = TestClient(app)
    assert c.get("/api/landing").json()["curriculum"]["steps"] == []
    r = c.post("/api/admin/landing/curriculum", json={"title": "가상 커리큘럼", "steps": [{"name": "기초", "items": ["[강좌] 가상 특강"]}]}).json()
    assert r["success"] and r["curriculum"]["steps"][0]["items"][0] == {"tag": "강좌", "name": "가상 특강"}
    assert c.get("/api/landing").json()["curriculum"]["title"] == "가상 커리큘럼"     # 저장하면 바로 보인다
    assert c.get("/api/admin/landing/curriculum").json()["curriculum"]["steps"][0]["name"] == "기초"
    c.post("/api/admin/landing/popup", json={"post_id": ""})                           # 팝업을 바꿔도 커리큘럼은 남는다
    assert c.get("/api/landing").json()["curriculum"]["steps"][0]["name"] == "기초"


def test_faq_is_none_until_saved_and_videos_come_from_helper():
    setup()
    db = DB()
    app = fastapi.FastAPI()
    vids = [{"title": "가상 영상", "youtube_id": "abcdefghijk", "kind": "short"}]
    ld.H.pop("public_videos", None)
    ld.register(app, {"verify_admin": lambda: True, "db": lambda: db, "now_kst": lambda: datetime(2026, 12, 28, 12, 0),
                      "task_target_classes": lambda r: [], "board_post_files": lambda r: [], "board_rows": lambda d: [],
                      "public_videos": lambda: vids})
    c = TestClient(app)
    r = c.get("/api/landing").json()
    assert r["faq"] is None and r["videos"] == vids                       # 저장한 적이 없으면 None(앱이 기본 질문을 보여 준다)
    saved = c.post("/api/admin/landing/faq", json={"items": [
        {"q": " 가상 질문 ", "a": "가상 답\n둘째 줄"}, {"q": "답이 없는 질문", "a": ""}, "엉뚱한 값", {"q": "", "a": "질문이 없는 답"}]}).json()
    assert saved["success"] and saved["faq"] == [{"q": "가상 질문", "a": "가상 답\n둘째 줄"}]
    assert c.get("/api/landing").json()["faq"] == saved["faq"]            # 저장하면 바로 보인다
    assert c.get("/api/admin/landing/faq").json()["faq"] == saved["faq"]
    assert c.post("/api/admin/landing/faq", json={"items": []}).json()["faq"] == []   # 비우면 안 보이게(빈 목록)
    assert c.get("/api/landing").json()["faq"] == []
    assert len(ld.clean_faq([{"q": f"질문 {i}", "a": "답"} for i in range(40)])) == ld.FAQ_MAX
    ld.H.pop("public_videos", None)


def test_landing_survives_a_broken_video_helper():
    setup()
    db = DB()
    app = fastapi.FastAPI()

    def boom():
        raise RuntimeError("가상 오류")
    ld.register(app, {"verify_admin": lambda: True, "db": lambda: db, "now_kst": lambda: datetime(2026, 12, 28, 12, 0),
                      "task_target_classes": lambda r: [], "board_post_files": lambda r: [], "board_rows": lambda d: [],
                      "public_videos": boom})
    r = TestClient(app).get("/api/landing").json()
    assert r["success"] and r["videos"] == [] and r["notices"] == []
    ld.H.pop("public_videos", None)


def test_korean_tracks_are_seeded_once_and_never_over_the_directors_own():
    setup()
    seed = ld.clean_curriculum(ld.KOREAN_TRACKS)
    assert seed["mode"] == "tracks" and [s["name"] for s in seed["steps"]] == ["내신", "수능", "문해력"]
    for st in seed["steps"]:                                   # 적은 글이 잘리지 않았고, 과장하는 말이 없다
        assert st["who"] and st["desc"] and len(st["items"]) == 6 and all(i["tag"] and i["name"] for i in st["items"])
        assert [i["tag"] for i in st["items"]] == ["1단계", "2단계", "3단계", "4단계", "개별 자료", "개별 프로그램"]   # 과정마다 개별 자료 · 개별 프로그램
    raw = [i for s in ld.KOREAN_TRACKS["steps"] for i in s["items"]]
    assert [f"[{i['tag']}] {i['name']}" for s in seed["steps"] for i in s["items"]] == raw
    assert seed["focus"]["title"] == ld.KOREAN_TRACKS["focus"]["title"] and seed["focus"]["desc"] == ld.KOREAN_TRACKS["focus"]["desc"]
    assert [f"[{i['tag']}] {i['name']}" for i in seed["focus"]["items"]] == ld.KOREAN_TRACKS["focus"]["items"]
    assert seed["intro"] == ld.KOREAN_TRACKS["intro"] and all(s["desc"] == r["desc"] for s, r in zip(seed["steps"], ld.KOREAN_TRACKS["steps"]))
    text = str(ld.KOREAN_TRACKS)
    assert not any(w in text for w in ("보장", "무조건", "100%", "1등급", "EBS"))

    db = DB()
    assert ld.seed_once(None) == "no-db"
    assert ld.seed_once(db) == "seeded" and ld.seed_once(db) == "done"
    saved = db.collection("settings").document(ld.SETTING).get().to_dict()
    assert saved["curriculum"] == seed

    mine = DB()                                                # 원장님이 적어 둔 커리큘럼은 건드리지 않는다
    mine.collection("settings").document(ld.SETTING).set({"curriculum": {"title": "가상 커리큘럼", "steps": [{"name": "기초"}]}, "popup_post_id": "a"})
    assert ld.seed_once(mine) == "kept" and ld.seed_once(mine) == "done"
    kept = mine.collection("settings").document(ld.SETTING).get().to_dict()
    assert kept["curriculum"]["title"] == "가상 커리큘럼" and kept["popup_post_id"] == "a"

    emptied = DB()                                             # 넣은 뒤 원장님이 비우면 다시 넣지 않는다
    assert ld.seed_once(emptied) == "seeded"
    emptied.collection("settings").document(ld.SETTING).set({"curriculum": ld.clean_curriculum(None)}, merge=True)
    assert ld.seed_once(emptied) == "done"
    assert emptied.collection("settings").document(ld.SETTING).get().to_dict()["curriculum"]["steps"] == []


def test_hero_video_takes_only_youtube_or_https_video_files():
    setup()
    yt = "abcdefghijk"
    assert ld.clean_hero_video(f"https://youtu.be/{yt}?si=x") == {"url": f"https://youtu.be/{yt}?si=x", "youtube_id": yt}
    assert ld.clean_hero_video(f"www.youtube.com/watch?v={yt}")["youtube_id"] == yt          # https:// 를 빼고 붙여도
    assert ld.clean_hero_video(f"https://www.youtube.com/shorts/{yt}")["youtube_id"] == yt
    assert ld.clean_hero_video("https://files.invalid/a/intro.MP4?x=1")["src"] == "https://files.invalid/a/intro.MP4?x=1"
    for bad in ["", None, "https://www.youtube.com/", "http://files.invalid/intro.mp4", "https://files.invalid/intro.exe",
                "javascript:alert(1)//.mp4", 'https://files.invalid/a".mp4', "https://files.invalid/a b.mp4",
                f"https://evil.invalid/?u=youtube.com/watch?v={yt}", "https://files.invalid/" + "a" * 600 + ".mp4"]:
        assert ld.clean_hero_video(bad) is None, bad

    db = DB()
    app = fastapi.FastAPI()
    ld.register(app, {"verify_admin": lambda: True, "db": lambda: db, "now_kst": lambda: datetime(2026, 12, 28, 12, 0),
                      "task_target_classes": lambda r: [], "board_post_files": lambda r: [], "board_rows": lambda d: []})
    c = TestClient(app)
    assert c.get("/api/landing").json()["hero_video"] is None                # 넣은 적이 없으면 없다
    assert c.get("/api/admin/landing/hero_video").json()["hero_video"] is None
    bad = c.post("/api/admin/landing/hero_video", json={"url": "https://files.invalid/page.html"}).json()
    assert not bad["success"] and c.get("/api/landing").json()["hero_video"] is None
    ok = c.post("/api/admin/landing/hero_video", json={"url": f" https://youtu.be/{yt} "}).json()
    assert ok["success"] and ok["hero_video"]["youtube_id"] == yt
    assert c.get("/api/landing").json()["hero_video"] == {"youtube_id": yt}   # 저장하면 바로 · 틀 때 필요한 것만
    assert c.get("/api/admin/landing/hero_video").json()["hero_video"]["url"] == f"https://youtu.be/{yt}"
    assert c.post("/api/admin/landing/hero_video", json={"url": ""}).json() == {"success": True, "hero_video": None}
    assert c.get("/api/landing").json()["hero_video"] is None                # 비우면 꺼진다
    assert db.collection("settings").document(ld.SETTING).get().to_dict().get("curriculum") is None   # 다른 설정은 건드리지 않는다


def test_hero_video_is_seeded_once_and_never_over_the_directors_choice():
    setup()
    db = DB()
    assert ld.seed_hero_once(None) == "no-db"
    assert ld.seed_hero_once(db) == "seeded" and ld.seed_hero_once(db) == "done"
    ref = db.collection("settings").document(ld.SETTING)
    assert ld.shown_hero_video(ref.get().to_dict()["hero_video"]) == {"youtube_id": ld.HERO_YOUTUBE.search(ld.HERO_SEED_URL).group(1)}
    ref.set({"hero_video": None}, merge=True)                                  # 원장님이 끈 뒤에는 다시 넣지 않는다
    assert ld.seed_hero_once(db) == "done" and ref.get().to_dict()["hero_video"] is None

    mine = DB()
    own = ld.clean_hero_video("https://youtu.be/abcdefghijk")
    mine.collection("settings").document(ld.SETTING).set({"hero_video": own, "popup_post_id": "a"})
    assert ld.seed_hero_once(mine) == "kept" and ld.seed_hero_once(mine) == "done"
    kept = mine.collection("settings").document(ld.SETTING).get().to_dict()
    assert kept["hero_video"] == own and kept["popup_post_id"] == "a"          # 이미 넣어 둔 영상 · 다른 설정은 그대로
