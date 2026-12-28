"""재원생 자료실 (2026-12-28 원장님). 이름 · 반 · 파일은 모두 지어낸 것이다."""
import json
import os
import sys

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import materials as mt  # noqa: E402
from test_lecture_room import DB, helpers  # noqa: E402

ADM = {"x-admin-token": "ok"}
PREVIEW = "원장님(체험)"


def make():
    store, saved, deleted = {}, [], []

    def save_bytes(data, filename, folder, content_type):
        if not filename.lower().endswith((".pdf", ".hwp", ".png")):
            raise HTTPException(status_code=400, detail="허용되지 않는 파일 형식입니다")
        url = f"/uploads/{folder}/u{len(saved) + 1}_{filename}"
        saved.append(url)
        return url

    h = helpers(DB(store))
    h.update({"is_preview": lambda n: n == PREVIEW,
              "save_bytes": save_bytes, "delete_upload": deleted.append})
    app = FastAPI()
    mt.H.clear()
    mt.register(app, h)
    return TestClient(app), store, saved, deleted


def up(c, title="가상 자료", files=(("가상.pdf", b"x" * 10),), **form):
    return c.post("/api/admin/material", headers=ADM, data={"title": title, **form},
                  files=[("files", (n, b, "application/pdf")) for n, b in files]).json()


def titles(c, name="", adm=False):
    r = (c.get("/api/admin/materials", headers=ADM) if adm else c.get("/api/materials", params={"student_name": name})).json()
    return [m["title"] for m in r["materials"]]


def test_upload_needs_admin_title_and_file():
    c, store, saved, _ = make()
    assert c.post("/api/admin/material", data={"title": "가상"}).status_code == 401
    assert not up(c, title=" ")["success"]
    assert not up(c, files=())["success"]                                   # 파일이 없다
    assert not up(c, files=(("가상.exe", b"x"),))["success"]                 # 막힌 형식
    assert not up(c, files=(("빈.pdf", b""),))["success"]                    # 빈 파일
    assert not up(c, files=tuple((f"{i}.pdf", b"x") for i in range(11)))["success"]
    assert not store.get("materials")
    r = up(c, title="  1주차   독서 자료 ", group="1주차", target_classes="가상 A", files=(("가.pdf", b"abc"), ("나.hwp", b"de")))
    assert r["success"] and r["files"] == 2
    row = list(store["materials"].values())[0]
    assert row["title"] == "1주차 독서 자료" and row["group"] == "1주차" and row["target_classes"] == ["가상 A"]
    assert [(f["name"], f["size"]) for f in row["files"]] == [("가.pdf", 3), ("나.hwp", 2)]
    assert all(f["url"].startswith("/uploads/materials/") for f in row["files"]) and row["created_at"]


def test_a_bad_file_rolls_back_the_good_ones():
    c, store, saved, deleted = make()
    assert not up(c, files=(("가.pdf", b"a"), ("나.exe", b"b")))["success"]
    assert deleted == saved and len(saved) == 1 and not store.get("materials")


def test_who_sees_what():
    c, *_ = make()
    up(c, title="A반 자료", target_classes="가상 A")
    up(c, title="B반 자료", target_classes="가상 B")
    up(c, title="모두 자료")
    assert titles(c) == []                                                  # 로그인 전: 아무것도 없다
    assert c.get("/api/materials", headers=ADM).json()["materials"] == []   # 학생용 주소는 이름으로만 준다
    assert c.get("/api/admin/materials").status_code == 401
    assert sorted(titles(c, "김가상")) == ["A반 자료", "모두 자료"]
    assert sorted(titles(c, "이가상")) == ["B반 자료", "모두 자료"]
    assert titles(c, "퇴원생") == [] and titles(c, "명단에 없는 이름") == []
    assert len(titles(c, PREVIEW)) == 3 and len(titles(c, adm=True)) == 3
    mine = c.get("/api/materials", params={"student_name": "김가상"}).json()["materials"][0]
    assert "target_classes" not in mine and mine["files"][0]["url"]
    assert "target_classes" in c.get("/api/admin/materials", headers=ADM).json()["materials"][0]


def test_edit_keeps_or_drops_files_and_delete_removes_them():
    c, store, saved, deleted = make()
    up(c, title="가상 자료", files=(("가.pdf", b"a"), ("나.pdf", b"b")))
    mid, row = list(store["materials"].items())[0]
    first, second = [f["url"] for f in row["files"]]
    when = row["created_at"]
    # 제목만 고치기: 파일은 그대로
    r = c.post("/api/admin/material", headers=ADM, data={"id": mid, "title": "고친 제목"}).json()
    assert r["success"] and r["files"] == 2 and store["materials"][mid]["title"] == "고친 제목" and deleted == []
    # 하나 빼고 하나 더하기
    r = c.post("/api/admin/material", headers=ADM, data={"id": mid, "title": "고친 제목", "keep": json.dumps([second])},
               files=[("files", ("다.pdf", b"ccc", "application/pdf"))]).json()
    assert r["success"] and [f["name"] for f in store["materials"][mid]["files"]] == ["나.pdf", "다.pdf"]
    assert deleted == [first] and store["materials"][mid]["created_at"] == when
    # 다 빼면 안 된다
    assert not c.post("/api/admin/material", headers=ADM, data={"id": mid, "title": "고친 제목", "keep": "[]"}).json()["success"]
    assert not c.post("/api/admin/material", headers=ADM, data={"id": "없는 것", "title": "가"}).json()["success"]
    assert c.delete(f"/api/admin/material/{mid}").status_code == 401
    assert c.delete(f"/api/admin/material/{mid}", headers=ADM).json()["success"]
    assert mid not in store["materials"] and len(deleted) == 3


def test_clean_files_drops_anything_that_is_not_an_upload():
    assert mt.clean_files([{"name": "가", "url": "https://evil.invalid/x.pdf"}, {"name": "나", "url": "/uploads/materials/a.pdf", "size": "7"},
                           "엉뚱한 값", {"url": "/uploads/../secret"}, {"url": "/uploads/materials/..x"}, {"url": "/uploads/board/b.pdf"}]) == [{"name": "나", "url": "/uploads/materials/a.pdf", "size": 7}]
