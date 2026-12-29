"""단계 클리닉 (2026-12-29 원장님). 이름 · 반 · 정답 · 파일은 모두 지어낸 것이다."""
import io
import os
import sys

import fitz
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import step_clinic as sc  # noqa: E402
from test_lecture_room import DB, helpers  # noqa: E402

ADM = {"x-admin-token": "ok"}
PREVIEW = "원장님(체험)"
KEY1, KEY2 = [1, 2, 3, 4, 5], [5, 4, 3, 2, 1]


def pdf(pages: int) -> bytes:
    doc = fitz.open()
    for i in range(pages):
        doc.new_page(width=200, height=280).insert_text((20, 40), f"p{i}")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def make():
    store, saved, deleted = {}, [], []

    def save_bytes(data, filename, folder, content_type):
        url = f"/uploads/{folder}/u{len(saved) + 1}_{filename}"
        saved.append(url)
        return url

    h = helpers(DB(store))
    h.update({"is_preview": lambda n: n == PREVIEW, "sanitize_doc_id": lambda v: v.replace("/", "_"),
              "save_bytes": save_bytes, "delete_upload": deleted.append})
    app = FastAPI()
    sc.H.clear()
    sc.register(app, h)
    return TestClient(app), store, saved, deleted


def new_clinic(c, **body):
    r = c.post("/api/admin/step_clinic", headers=ADM, json={"title": "가상 클리닉", **body}).json()
    assert r["success"], r
    return r["id"]


def put_stage(c, cid, no, answers="", q=0, a=0, name=""):
    files = {}
    if q:
        files["q_pdf"] = ("q.pdf", pdf(q), "application/pdf")
    if a:
        files["a_pdf"] = ("a.pdf", pdf(a), "application/pdf")
    return c.post("/api/admin/step_clinic/stage", headers=ADM, files=files or None,
                  data={"id": cid, "no": str(no), "name": name, "answers": answers}).json()


def two_stage(c, **body):
    cid = new_clinic(c, **body)
    assert put_stage(c, cid, 1, "1 2 3 4 5", q=6, a=6, name="단서 찾기")["ready"]
    assert put_stage(c, cid, 2, "54321", q=6, a=6, name="의미 읽기")["ready"]
    return cid


def mine(c, name):
    return c.get("/api/step_clinic", params={"student_name": name}).json()["clinics"]


def submit(c, cid, name, stage, answers):
    return c.post("/api/step_clinic/submit", json={"student_name": name, "clinic_id": cid, "stage": stage, "answers": answers}).json()


def test_parse_answers_and_pass_need():
    assert sc.parse_answers("2 5 2 3 5 / 3 2 4 4 3") == [2, 5, 2, 3, 5, 3, 2, 4, 4, 3]
    assert sc.parse_answers("①③⑤") == [1, 3, 5] and sc.parse_answers([1, 5]) == [1, 5] and sc.parse_answers([0, 6]) == []
    assert sc.pass_need({}, 15) == 12 and sc.pass_need({"pass_score": 10}, 15) == 10 and sc.pass_need({"pass_score": 99}, 15) == 15
    assert sc.grade([1, 2, 3], [1, 0, 3]) == (2, [2])


def test_admin_only_and_stage_upload_makes_page_pictures():
    c, store, saved, deleted = make()
    assert c.post("/api/admin/step_clinic", json={"title": "가상"}).status_code == 401
    assert c.get("/api/admin/step_clinics").status_code == 401
    assert not c.post("/api/admin/step_clinic", headers=ADM, json={"title": " "}).json()["success"]
    cid = new_clinic(c, target_classes="가상 A")
    assert not put_stage(c, cid, 0, "12345")["success"] and not put_stage(c, "없는것", 1, "12345")["success"]
    assert not put_stage(c, cid, 1, "가나다")["success"]
    r = put_stage(c, cid, 1, "12345", name="단서 찾기")
    assert r["success"] and not r["ready"]                                  # 문제 그림이 아직 없다
    r = put_stage(c, cid, 1, q=6, a=6)
    assert r["ready"] and r["q_pages"] == 6 and r["a_pages"] == 6 and r["count"] == 5 and not r["note"]
    row = store["step_clinics"][cid]
    assert row["stages"]["1"]["name"] == "단서 찾기" and row["stages"]["1"]["answers"] == KEY1
    assert all(u.startswith("/uploads/step_clinic/") for u in row["stages"]["1"]["q_pages"]) and len(saved) == 12
    r = put_stage(c, cid, 1, q=3)                                           # 문제편만 다시 올리면 옛 그림 6장을 지운다
    assert r["q_pages"] == 3 and r["a_pages"] == 6 and len(deleted) == 6 and "3쪽" in r["note"]
    adm = c.get("/api/admin/step_clinics", headers=ADM).json()["clinics"][0]
    assert adm["target_classes"] == ["가상 A"] and adm["stages"][0]["answers"] == KEY1 and adm["students"] == []


def test_student_sees_own_class_only_and_never_the_answers():
    c, store, _, _ = make()
    cid = two_stage(c, target_classes="가상 A")
    assert mine(c, "") == [] and mine(c, "이가상") == [] and mine(c, "퇴원생") == [] and mine(c, "없는이름") == []
    got = mine(c, "김가상")
    assert len(got) == 1 and "answers" not in str(got) and got[0]["total"] == 2 and got[0]["done"] == 0
    s1, s2 = got[0]["stages"]
    assert s1["state"] == "open" and len(s1["q_pages"]) == 6 and s1["a_pages"] == [] and s1["need"] == 4
    assert s2["state"] == "locked" and s2["q_pages"] == [] and s2["a_pages"] == []
    assert len(mine(c, PREVIEW)) == 1
    c.post("/api/admin/step_clinic", headers=ADM, json={"id": cid, "title": "가상 클리닉", "target_classes": "가상 A", "hidden": True})
    assert mine(c, "김가상") == [] and len(mine(c, PREVIEW)) == 1 and store["step_clinics"][cid]["stages"]["1"]["answers"] == KEY1


def test_pass_opens_explanation_and_next_stage():
    c, store, _, _ = make()
    cid = two_stage(c)
    assert not submit(c, cid, "김가상", 2, KEY2)["success"]                  # 앞 단계 먼저
    assert not submit(c, cid, "김가상", 1, [1, 2, 3, 0, 0])["success"]       # 안 고른 문제
    assert not submit(c, cid, "이름없음", 1, KEY1)["success"] and not submit(c, cid, "퇴원생", 1, KEY1)["success"]
    r = submit(c, cid, "김가상", 1, [1, 2, 3, 4, 1])                         # 5개 중 4개 = 통과(80%)
    assert r["success"] and r["passed"] and r["score"] == 4 and r["wrong"] == [] and not r["finished"]
    s1, s2 = r["clinic"]["stages"]
    assert s1["state"] == "done" and len(s1["a_pages"]) == 6 and s2["state"] == "open" and len(s2["q_pages"]) == 6
    assert not submit(c, cid, "김가상", 1, KEY1)["success"]                  # 통과한 단계는 다시 못 낸다
    r = submit(c, cid, "김가상", 2, KEY2)
    assert r["passed"] and r["finished"] and r["clinic"]["done"] == 2
    assert mine(c, "이가상")[0]["stages"][0]["state"] == "open"              # 다른 학생은 자기 단계 그대로
    run = store["step_clinic_runs"][f"{cid}__김가상"]
    assert run["student"] == "김가상" and run["stages"]["1"]["passed"] and len(run["stages"]["1"]["tries"]) == 1


def test_fail_shows_wrong_numbers_only_then_stuck_until_teacher():
    c, _, _, _ = make()
    cid = two_stage(c, max_tries=2)
    r = submit(c, cid, "김가상", 1, [1, 2, 5, 5, 5])
    assert r["success"] and not r["passed"] and r["score"] == 3 and r["wrong"] == [3, 4] and r["tries_left"] == 1
    assert r["clinic"]["stages"][0]["a_pages"] == [] and r["clinic"]["stages"][1]["state"] == "locked"
    r = submit(c, cid, "김가상", 1, [1, 2, 4, 3, 5])
    assert not r["passed"] and r["tries_left"] == 0 and r["clinic"]["stages"][0]["state"] == "stuck"
    assert "선생님" in submit(c, cid, "김가상", 1, KEY1)["detail"]
    st = c.get("/api/admin/step_clinics", headers=ADM).json()["clinics"][0]["students"]
    assert [s["name"] for s in st] == ["김가상"] and st[0]["stages"][0]["state"] == "stuck" and st[0]["stages"][0]["first"] == 3
    fix = lambda **b: c.post("/api/admin/step_clinic/run", headers=ADM, json={"id": cid, "student": "김가상", **b}).json()  # noqa: E731
    assert c.post("/api/admin/step_clinic/run", json={}).status_code == 401 and not fix(stage=1, action="엉뚱")["success"]
    assert fix(stage=1, action="reset")["success"]
    s1 = mine(c, "김가상")[0]["stages"][0]
    assert s1["state"] == "open" and s1["tries"] == 0 and s1["tries_left"] == 2
    assert fix(stage=1, action="pass")["success"]
    s1, s2 = mine(c, "김가상")[0]["stages"]
    assert s1["state"] == "done" and s1["by_teacher"] and len(s1["a_pages"]) == 6 and s2["state"] == "open"
    assert not fix(stage=1, action="reset")["success"]                      # 통과한 단계는 되돌리지 않는다


def test_unready_stage_is_skipped_and_delete_cleans_up():
    c, store, saved, deleted = make()
    cid = two_stage(c)
    put_stage(c, cid, 3, "11111")                                           # 그림이 없는 단계는 학생에게 안 보인다
    assert mine(c, "김가상")[0]["total"] == 2
    submit(c, cid, "김가상", 1, KEY1)
    assert c.delete(f"/api/admin/step_clinic/{cid}").status_code == 401
    assert c.delete(f"/api/admin/step_clinic/{cid}", headers=ADM).json()["success"]
    assert not store["step_clinics"] and not store["step_clinic_runs"] and sorted(deleted) == sorted(saved)
    assert mine(c, "김가상") == []
