"""GPT 검사 (2026-12-12): OpenAI는 부르지 않고 가짜 답으로 확인한다."""
import json

import pytest
from fastapi.testclient import TestClient

from question_maker import gpt_check
from question_maker.app import create_app

SHEET = "[1~1] 다음의 지문을 읽고 물음에 답하시오.\n[지문]\n봄이 오면 꽃이 핀다.\n[/지문]\n1. 윗글의 내용으로 적절한 것은?\n① 봄에 꽃이 핀다.\n② 겨울에 꽃이 핀다.\n정답: 1\n"


class Resp:
    def __init__(self, status, body):
        self.status_code, self._b = status, body

    def json(self):
        return self._b


def ok(content, model="gpt-x"):
    return Resp(200, {"model": model, "choices": [{"message": {"content": content}}]})


def test_check_reads_issues_and_sorts(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    seen = {}

    def post(url, **kw):
        seen.update(kw)
        return ok(json.dumps({"summary": "1번 정답 확인 필요", "issues": [
            {"num": "1", "level": "사소", "what": "띄어쓰기"},
            {"num": "1", "level": "오류", "what": "정답이 둘", "why": "근거", "fix": "②를 바꿈"},
            {"num": "2", "level": "의심", "what": ""}]}, ensure_ascii=False))

    out = gpt_check.check(SHEET, post=post)
    assert [i["level"] for i in out["issues"]] == ["오류", "사소"]       # 빈 항목은 버리고, 오류가 먼저
    assert out["errors"] == 1 and out["doubts"] == 0 and out["model"] == "gpt-x"
    assert seen["headers"]["Authorization"] == "Bearer sk-test"
    assert SHEET.strip() in seen["json"]["messages"][0]["content"]


def test_missing_model_moves_to_next(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("OPENAI_MODEL", "my-model")
    tried = []

    def post(url, json=None, **kw):
        tried.append(json["model"])
        if len(tried) == 1:
            return Resp(404, {"error": {"code": "model_not_found", "message": "The model does not exist"}})
        return ok('```json\n{"summary": "문제 없음", "issues": []}\n```')

    out = gpt_check.check(SHEET, post=post)
    assert tried[0] == "my-model" and len(tried) == 2 and out["issues"] == []


def test_friendly_errors(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(gpt_check.GptCheckError, match="OPENAI_API_KEY"):
        gpt_check.check(SHEET, post=lambda *a, **k: None)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    with pytest.raises(gpt_check.GptCheckError, match="결제"):
        gpt_check.check(SHEET, post=lambda *a, **k: Resp(429, {"error": {"code": "insufficient_quota", "message": "quota"}}))
    with pytest.raises(gpt_check.GptCheckError, match="열쇠"):
        gpt_check.check(SHEET, post=lambda *a, **k: Resp(401, {"error": {"code": "invalid_api_key", "message": "bad"}}))


def test_endpoint(tmp_path, monkeypatch):
    monkeypatch.delenv("QM_PASSWORD", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    c = TestClient(create_app(str(tmp_path / "t.db"), ai=None, start_scheduler=False))
    assert c.get("/api/gpt-check").json() == {"ready": False}
    r = c.post("/api/gpt-check", json={"text": SHEET})
    assert r.status_code == 400 and "OPENAI_API_KEY" in r.json()["detail"]
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(gpt_check.requests, "post", lambda *a, **k: ok('{"summary": "좋음", "issues": []}'))
    d = c.post("/api/gpt-check", json={"text": SHEET}).json()
    assert d["summary"] == "좋음" and d["errors"] == 0
