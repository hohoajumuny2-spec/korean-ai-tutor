"""GPT 검사 (2026-12-12) — 만든 문제지를 OpenAI GPT에게 보내 오류가 있는지 검사한다.

원장님 요청: "네가 만든 문제에 오류가 있는지 아닌지를 자동으로 검사하고 싶어. 검사는 GPT에게."
'문제지 만들기'가 문제지 글(1. ① 정답: 해설: [지문] <보기> | 표 |)을 이 서버의 /qm/api/gpt-check 로 보내면,
GPT가 문항마다 스스로 풀어 보고 정답 · 해설과 맞춰 본 뒤 고칠 곳을 JSON으로 돌려준다.

키: Render 환경 변수 OPENAI_API_KEY (채팅이나 코드에 적지 않는다)
모델: OPENAI_MODEL 이 있으면 그것, 없으면 아래 목록을 차례로 (없는 모델이면 다음 것으로)
"""

import json
import os
import re

import requests

OPENAI_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_MODELS = ["gpt-5.2", "gpt-5.1", "gpt-5", "gpt-4.1", "gpt-4o"]
MAX_CHARS = 60000
TIMEOUT = 300

LEVELS = ("오류", "의심", "사소")

PROMPT = """당신은 한국 고등학교 국어 시험 문제를 검토하는 검수 위원입니다.
아래는 학원에서 만든 문제지 원고입니다. 시험에 내기 전에 잘못된 곳을 찾아 주세요.

[원고 글 모양]
- '[1~3] 다음의 지문을 읽고 물음에 답하시오.' 다음 [지문] … [/지문] 사이가 지문입니다.
- '3. 발문' 다음 ① ~ ⑤ 줄이 선지입니다. '서술형 1.' · '단답형 1.' · '논술형 1.'은 서술형 문항입니다.
- <보기> … [/보기] 는 보기 상자, '| 가 | 나 |' 줄은 표, __밑줄__ 은 밑줄, **굵게** 는 굵은 글입니다.
- '정답:' 과 '해설:' 줄이 있으면 그 문항의 정답과 해설입니다. 맨 뒤에 정답표가 따로 있을 수도 있습니다.
- [그림:…] 은 그림 자리입니다. 그림 내용은 볼 수 없으니 그림 때문에 판단할 수 없는 것은 문제 삼지 마세요.

[검사하는 법]
1. 문항마다 정답 · 해설을 보기 전에 지문만으로 스스로 먼저 풀어 보세요.
2. 내가 푼 답과 원고의 정답이 다르면, 어느 쪽이 맞는지 지문 근거로 따져 보세요.
3. 아래를 살핍니다.
   - 정답이 틀림 / 정답이 둘 이상 / 맞는 답이 없음
   - 해설이 정답과 어긋나거나 지문과 다른 말을 함
   - 발문이 가리키는 ㉠ · ⓐ · [A] · 밑줄 · <보기>가 지문이나 문항에 실제로 없음
   - 지문에 없는 내용을 근거로 삼아야만 풀리는 문항, 지문과 사실이 어긋나는 선지
   - 발문 · 선지의 맞춤법 · 띄어쓰기 · 어색한 문장, 선지 번호나 개수가 이상함
   - 정답 선지만 유난히 길거나 자세해 티가 남
4. 지문 자체의 맞춤법은 원문일 수 있으니 고치라고 하지 마세요.
5. 확실한 잘못은 '오류', 다툼의 여지가 있으면 '의심', 시험에는 지장 없는 다듬을 곳은 '사소'로 적습니다.
6. 잘못이 없는 문항은 적지 않습니다. 억지로 찾아내지 마세요.

[답 모양] 다른 말 없이 JSON 하나만:
{"summary": "전체를 한두 문장으로", "issues": [
  {"num": "3", "level": "오류", "what": "무엇이 잘못됐는지 한 줄", "why": "지문 근거를 들어 짧게", "fix": "이렇게 고치면 됨"}
]}
num 은 문항 번호(서술형은 '서술형 1'처럼), 문항과 상관없는 것이면 "전체"입니다. 모두 한국어로 씁니다.

[문제지 원고]
"""


class GptCheckError(Exception):
    pass


def api_key() -> str:
    return (os.environ.get("OPENAI_API_KEY") or "").strip()


def models() -> list:
    own = [m.strip() for m in (os.environ.get("OPENAI_MODEL") or "").split(",") if m.strip()]
    return own + [m for m in DEFAULT_MODELS if m not in own]


def friendly(status: int, body: dict) -> str:
    err = (body or {}).get("error") or {}
    code, msg = str(err.get("code") or ""), str(err.get("message") or "")
    low = (code + " " + msg).lower()
    if status == 401 or "invalid_api_key" in low:
        return "GPT 열쇠(OPENAI_API_KEY)가 틀렸거나 지워졌습니다. Render 설정에서 확인해 주세요."
    if "insufficient_quota" in low or "billing" in low:
        return ("OpenAI 결제(크레딧)가 없거나 떨어졌습니다. platform.openai.com 의 Billing에서 충전해 주세요. "
                "(ChatGPT 구독과 API 사용료는 따로입니다)")
    if status == 429:
        return "GPT 요청이 잠깐 너무 많습니다. 1분쯤 뒤 다시 해 주세요."
    if status == 403:
        return "이 GPT 열쇠로는 쓸 수 없는 모델이거나 권한이 없습니다. (원래 오류: %s)" % msg[:200]
    return "GPT 검사가 실패했습니다 (%s). %s" % (status, msg[:200])


def _model_missing(status: int, body: dict) -> bool:
    err = (body or {}).get("error") or {}
    low = (str(err.get("code") or "") + " " + str(err.get("message") or "")).lower()
    return status in (400, 404) and ("model_not_found" in low or "does not exist" in low
                                     or "unsupported model" in low or "invalid model" in low)


def parse_reply(text: str) -> dict:
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    data = None
    try:
        data = json.loads(raw)
    except ValueError:
        a, b = raw.find("{"), raw.rfind("}")
        if a != -1 and b > a:
            try:
                data = json.loads(raw[a:b + 1])
            except ValueError:
                data = None
    if not isinstance(data, dict):
        raise GptCheckError("GPT 답을 읽지 못했습니다(형식이 깨짐). 한 번 더 해 주세요.")
    issues = []
    for it in data.get("issues") or []:
        if not isinstance(it, dict):
            continue
        level = str(it.get("level") or "의심").strip()
        if level not in LEVELS:
            level = "오류" if "오류" in level or "틀" in level else "사소" if "사소" in level else "의심"
        what = str(it.get("what") or "").strip()
        if not what:
            continue
        issues.append({"num": str(it.get("num") or "전체").strip() or "전체", "level": level, "what": what,
                       "why": str(it.get("why") or "").strip(), "fix": str(it.get("fix") or "").strip()})
    order = {k: i for i, k in enumerate(LEVELS)}
    issues.sort(key=lambda x: order[x["level"]])
    return {"summary": str(data.get("summary") or "").strip(), "issues": issues}


def check(text: str, post=None) -> dict:
    """문제지 글 → {"summary", "issues":[{num, level, what, why, fix}], "model", "errors", "doubts"}"""
    text = (text or "").strip()
    if len(text) < 20:
        raise GptCheckError("검사할 문제가 없습니다.")
    if len(text) > MAX_CHARS:
        raise GptCheckError("문제지가 너무 깁니다(%d자 넘음). 나눠서 검사해 주세요." % MAX_CHARS)
    key = api_key()
    if not key:
        raise GptCheckError("서버에 GPT 열쇠가 없습니다. Render 설정(Environment)에 OPENAI_API_KEY를 넣어 주세요.")
    post = post or requests.post
    last = ""
    for model in models():
        try:
            r = post(OPENAI_URL, timeout=TIMEOUT,
                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                     json={"model": model, "response_format": {"type": "json_object"},
                           "messages": [{"role": "user", "content": PROMPT + text}]})
        except requests.RequestException as e:
            raise GptCheckError("GPT에 연결하지 못했습니다. 잠시 뒤 다시 해 주세요. (%s)" % type(e).__name__)
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code == 200:
            try:
                reply = body["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError):
                raise GptCheckError("GPT 답이 비어 있습니다. 한 번 더 해 주세요.")
            out = parse_reply(reply)
            out["model"] = body.get("model") or model
            out["errors"] = sum(1 for i in out["issues"] if i["level"] == "오류")
            out["doubts"] = sum(1 for i in out["issues"] if i["level"] == "의심")
            return out
        if _model_missing(r.status_code, body):
            last = model
            continue
        raise GptCheckError(friendly(r.status_code, body))
    raise GptCheckError("쓸 수 있는 GPT 모델을 찾지 못했습니다 (마지막으로 해 본 것: %s). "
                        "Render 설정에 OPENAI_MODEL을 넣어 주세요." % last)
