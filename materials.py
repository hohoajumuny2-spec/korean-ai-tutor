"""재원생 자료실 (materials.py)

2026-12-28 원장님: (재원생 메뉴 사진 — 현강생 · 성적 리포트 · 현강생 자료실) "이걸 우리 프로그램에도 넣고 싶어."
  · 원장님이 관리자 화면에서 파일(PDF 등)을 올리고 묶음과 받을 반을 고른다. 반을 비우면 재원생 모두가 본다.
  · 학생은 로그인한 뒤 자기 반 자료만 본다. 이름 없이(로그인 전) 부르면 아무것도 주지 않는다 — 첫 화면은 누구나 보기 때문.
  · 퇴원한 학생 · 명단에 없는 이름에게는 주지 않는다.

저장: materials/{id} = {title, desc, group, target_classes, files: [{name, url, size}], created_at}
파일은 다른 올린 파일과 같은 곳(/uploads/materials/…)에 둔다. 로그에는 파일 이름 · 학생 이름을 남기지 않는다.
"""
import json
import re
from typing import List, Optional

from fastapi import Depends, File, Form, HTTPException, UploadFile

H: dict = {}
COL, FOLDER = "materials", "materials"
TITLE_MAX, DESC_MAX, GROUP_MAX, FILE_MAX = 80, 300, 40, 10


def _text(v, n: int) -> str:
    return re.sub(r"[ \t]+", " ", str(v or "")).strip()[:n]


def clean_files(raw) -> list:
    out = []
    for f in (raw if isinstance(raw, list) else []):
        if not isinstance(f, dict):
            continue
        url = str(f.get("url") or "")
        if not re.match(r"^/uploads/materials/(?!\.)[^/?#]+$", url):      # 자료실에 올린 파일만
            continue
        try:
            size = max(0, int(f.get("size") or 0))
        except (TypeError, ValueError):
            size = 0
        out.append({"name": _text(f.get("name"), 120) or "파일", "url": url, "size": size})
    return out[:FILE_MAX]


def shown(doc_id: str, row: dict) -> dict:
    return {"id": doc_id, "title": str(row.get("title") or ""), "desc": str(row.get("desc") or ""),
            "group": str(row.get("group") or ""), "target_classes": H["task_target_classes"](row),
            "files": clean_files(row.get("files")), "created_at": str(row.get("created_at") or "")}


def visible_rows(rows: list, name: str) -> list:
    """이 학생이 볼 수 있는 자료: 자기 반 것만. 이름이 없거나 명단에 없으면 없음."""
    name = str(name or "").strip()
    if not name:
        return []
    if H["is_preview"](name):                      # 원장님 체험 신분은 점검하려고 전부 본다
        return rows
    info = H["student_targeting_info"](name)
    if info is None or info.get("withdrawn"):      # 명단에 없는 이름 · 퇴원한 학생
        return []
    return [r for r in rows if H["task_visible_to_student"]("", r["target_classes"], name, info)]


def register(app, helpers: dict):
    H.update(helpers)
    verify_admin = H["verify_admin"]

    def _all(db) -> list:
        rows = [shown(d.id, d.to_dict() or {}) for d in db.collection(COL).stream()]
        rows.sort(key=lambda r: r["created_at"], reverse=True)
        return rows

    @app.get("/api/materials")
    def get_materials(student_name: str = ""):
        db = H["db"]()
        if db is None:
            return {"success": False, "materials": []}
        if not str(student_name or "").strip():
            return {"success": True, "materials": []}
        rows = visible_rows(_all(db), student_name)
        # 학생에게는 받는 반 목록을 내보내지 않는다
        return {"success": True, "materials": [{k: v for k, v in r.items() if k != "target_classes"} for r in rows]}

    @app.get("/api/admin/materials", dependencies=[Depends(verify_admin)])
    def admin_materials():
        db = H["db"]()
        if db is None:
            return {"success": False, "materials": []}
        return {"success": True, "materials": _all(db)}

    @app.post("/api/admin/material", dependencies=[Depends(verify_admin)])
    async def save_material(
        title: str = Form(""), desc: str = Form(""), group: str = Form(""), target_classes: str = Form(""),
        id: str = Form(""), keep: str = Form(""),
        files: Optional[List[UploadFile]] = File(None),
    ):
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        t = _text(title, TITLE_MAX)
        if not t:
            return {"success": False, "detail": "자료 제목을 적어 주세요."}
        mid = str(id or "").strip()
        prev = {}
        if mid:
            snap = db.collection(COL).document(mid).get()
            if not snap.exists:
                return {"success": False, "detail": "그 자료를 찾지 못했습니다(이미 지웠을 수 있습니다)."}
            prev = snap.to_dict() or {}
        old = clean_files(prev.get("files"))
        try:                                            # 고칠 때: 남길 파일 주소 목록(없으면 모두 남긴다)
            keep_urls = set(json.loads(keep)) if keep.strip() else None
        except (ValueError, TypeError):
            keep_urls = None
        kept = [f for f in old if keep_urls is None or f["url"] in keep_urls]
        uploads = [f for f in (files or []) if f is not None and getattr(f, "filename", "")]
        if len(kept) + len(uploads) > FILE_MAX:
            return {"success": False, "detail": f"자료 하나에 파일은 {FILE_MAX}개까지 올릴 수 있어요."}
        if not kept and not uploads:
            return {"success": False, "detail": "파일을 하나 이상 골라 주세요."}
        added = []
        for f in uploads:
            data = await f.read()
            if not data:
                continue
            try:
                url = H["save_bytes"](data, f.filename, FOLDER, f.content_type or "")
            except HTTPException as e:
                for a in added:                         # 하나라도 막히면 방금 올린 것도 거둔다
                    H["delete_upload"](a["url"])
                return {"success": False, "detail": str(e.detail)}
            added.append({"name": _text(f.filename, 120) or "파일", "url": url, "size": len(data)})
        if not kept and not added:
            return {"success": False, "detail": "빈 파일입니다. 다시 골라 주세요."}
        row = {"title": t, "desc": _text(desc, DESC_MAX), "group": _text(group, GROUP_MAX),
               "target_classes": H["normalize_target_classes"](target_classes), "files": kept + added}
        if mid:
            db.collection(COL).document(mid).set(row, merge=True)      # 올린 때(created_at)는 그대로 둔다
            for f in old:
                if f not in kept:
                    H["delete_upload"](f["url"])
            return {"success": True, "id": mid, "files": len(row["files"])}
        row["created_at"] = H["now_kst"]().strftime("%Y-%m-%d %H:%M:%S")
        db.collection(COL).add(row)
        return {"success": True, "files": len(row["files"])}

    @app.delete("/api/admin/material/{material_id}", dependencies=[Depends(verify_admin)])
    def delete_material(material_id: str):
        db = H["db"]()
        if db is None:
            return {"success": False, "detail": "DB 연결 오류"}
        ref = db.collection(COL).document(material_id)
        snap = ref.get()
        if snap.exists:
            for f in clean_files((snap.to_dict() or {}).get("files")):
                H["delete_upload"](f["url"])
            ref.delete()
        return {"success": True}
