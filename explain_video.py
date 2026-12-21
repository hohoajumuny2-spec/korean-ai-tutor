"""해설 영상 만들기 — 사람 같은 목소리 + 움직이는 화면.

main.py 의 /api/admin/generate_video(해설 영상 만들기)가 이 모듈을 부른다.

목소리
  0순위: 원장님 본인 목소리(ElevenLabs 목소리 복제). 서버 환경변수에
         ELEVENLABS_API_KEY · ELEVENLABS_VOICE_ID 두 개가 들어 있을 때만 쓴다.
         💡 키와 목소리 ID는 코드 · 저장소 · 채팅에 적지 않는다. 서버 환경변수에만 넣는다.
         💡 요금: 글자 수만큼 ElevenLabs 크레딧이 든다(한 글자 = 1크레딧 안팎).
         실패하면(키 오류 · 한도 초과 등) 아래 순서로 넘어가고, 왜 실패했는지 결과에 적어 준다.
  1순위: 구글 Gemini 음성(TTS). 이미 쓰고 있는 GOOGLE_API_KEY(또는 GEMINI_API_KEY)를
         그대로 쓰므로 새로 가입하거나 키를 받을 필요가 없다.
         💡 요금: flash 음성 모델은 소리 1초에 약 32토큰, 100만 토큰에 10달러 안팎이라
            영상 1분에 30원 정도다. (해설 영상 하나가 보통 1~3분)
  2순위: 그게 안 되면(키 없음 · 한도 초과 등) 예전처럼 무료 gTTS 로 만든다.
         영상이 아예 안 나오는 것보다는 기계 목소리라도 나오는 편이 낫다.

  💡 AI 음성은 문장마다 따로 읽히지 않고 여러 문장을 한 번에 이어 읽힌 뒤 문장별로 자른다.
     - 문장마다 따로 읽히면 문장이 바뀔 때마다 말투 · 빠르기가 새로 시작돼 어색하다.
     - 부르는 횟수가 1/10 로 줄어 사용 한도에 덜 걸리고(그래서 기계 목소리로 떨어질 일이 준다),
       긴 영상도 만들 수 있다.
     - 자른 자리가 미덥지 않으면 그 덩어리만 예전처럼 문장마다 따로 읽힌다.

  서버 환경변수로 바꿀 수 있다(안 넣으면 기본값).
    VIDEO_TTS_MODEL  쓸 음성 모델. 쉼표로 여러 개 = 앞에서부터 시도
    VIDEO_TTS_VOICE  목소리 이름 (기본 Charon — 차분하고 또렷한 설명조)
    VIDEO_TTS_STYLE  말투 지시문. 빈칸이면 지시 없이 읽는다
    VIDEO_TTS_JOIN   0 이면 문장마다 따로 읽는다(예전 방식). 기본은 여러 문장을 이어 읽기
    ELEVENLABS_MODEL 내 목소리에 쓸 모델 (기본 eleven_multilingual_v2 — 한국어 지원)

화면
  사진 한 장을 소리 길이만큼 띄우던 예전 방식 대신,
    - 읽는 글자를 따라 자막 색이 차오르고
    - 지문 근거 문장에 형광펜이 그어지고
    - 선지마다 해설이 그 선지를 말할 때 O / X 가 찍히고
    - 장면이 바뀔 때 부드럽게 넘어가고, 맨 위에 진행 막대가 찬다.
  💡 같은 그림이 이어지는 동안은 그림을 한 장만 저장하고 '몇 프레임 동안'만 적어 두므로,
     서버가 1초에 30장을 일일이 그리지 않는다(3분 영상도 그림은 몇백 장).
"""
import base64
import os
import re
import shutil
import subprocess
import tempfile
import time
import wave
from concurrent.futures import ThreadPoolExecutor

import requests
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
FPS = 30
SAMPLE_RATE = 24000          # Gemini 음성이 주는 소리 형식(16비트 · 1채널 · 24kHz)
LINE_PAUSE = 0.38            # 문장 사이 쉬는 시간(초) — 앞뒤 빈 소리를 잘라 낸 뒤라 조금 넉넉히
MAX_LINES = 60               # 한 영상에 읽을 문장 수 상한 (요금 · 시간 보호) — 5~7분쯤
JOIN_CHARS = 600             # AI 음성: 한 번에 이어 읽힐 글자 수 (약 1분 30초)
JOIN_LINES = 10              # AI 음성: 한 번에 이어 읽힐 문장 수
FONT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "NotoSansKR.ttf")
BRAND = "로지에듀"
TEACHER = "최준용 국어"

DEFAULT_TTS_MODELS = ["gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"]
DEFAULT_TTS_VOICE = "Charon"
DEFAULT_TTS_STYLE = "고등학생에게 국어 문제를 설명하는 다정하고 차분한 선생님처럼, 또렷한 발음과 자연스러운 억양으로, 너무 빠르지 않게 읽어 주세요:"
TTS_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
ELEVEN_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
DEFAULT_ELEVEN_MODEL = "eleven_multilingual_v2"

# 색
BG_TOP, BG_BOTTOM = (22, 26, 41), (9, 11, 18)
CARD = (31, 36, 54)
CARD_FOCUS = (44, 50, 74)
TEXT = (240, 242, 248)
SOFT = (196, 200, 214)
DIM = (118, 124, 145)
ACCENT = (250, 204, 21)
HILITE_BG = (128, 98, 10)
HILITE_TEXT = (255, 244, 200)
GOOD = (110, 231, 150)
BAD = (248, 113, 113)
BAD_SOFT = (252, 170, 170)
BRAND_COLOR = (196, 176, 255)
TRACK = (44, 49, 68)

# 화면 칸
CONTENT_TOP = 250
SUB_TOP, SUB_BOTTOM = 1480, 1780       # 아래 자막 상자
CONTENT_BOTTOM = SUB_TOP - 50
MARGIN = 80

OPTION_MARKERS = "①②③④⑤"
PROBLEM_NUM = re.compile(r"^\s*\d{1,3}\s*[.)]\s*")


class TTSError(Exception):
    pass


class VideoResult:
    def __init__(self, video: bytes, voice: str, seconds: float, note: str = ""):
        self.video = video
        self.voice = voice          # "mine"(내 목소리) / "gemini" / "gtts" / "custom"
        self.seconds = seconds
        self.note = note            # 내 목소리로 못 만들었을 때 그 까닭 (없으면 빈칸)


# ─────────────────────────────────────────────────────────
# 목소리
# ─────────────────────────────────────────────────────────
def _api_key() -> str:
    key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY") or ""
    return key.strip().replace('"', "").replace("'", "")


def _tts_models() -> list:
    raw = os.environ.get("VIDEO_TTS_MODEL", "")
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models or list(DEFAULT_TTS_MODELS)


JAMO_NAMES = {"ㄱ": "기역", "ㄲ": "쌍기역", "ㄴ": "니은", "ㄷ": "디귿", "ㄸ": "쌍디귿", "ㄹ": "리을", "ㅁ": "미음",
              "ㅂ": "비읍", "ㅃ": "쌍비읍", "ㅅ": "시옷", "ㅆ": "쌍시옷", "ㅇ": "이응", "ㅈ": "지읒", "ㅉ": "쌍지읒",
              "ㅊ": "치읓", "ㅋ": "키읔", "ㅌ": "티읕", "ㅍ": "피읖", "ㅎ": "히읗",
              "ㅏ": "아", "ㅐ": "애", "ㅑ": "야", "ㅓ": "어", "ㅔ": "에", "ㅕ": "여", "ㅗ": "오", "ㅘ": "와", "ㅚ": "외",
              "ㅛ": "요", "ㅜ": "우", "ㅝ": "워", "ㅟ": "위", "ㅠ": "유", "ㅡ": "으", "ㅢ": "의", "ㅣ": "이"}


def speech_text(text: str) -> str:
    """화면에 보이는 글을 소리 내어 읽기 좋게 바꾼다.
    ③ → '3번', ㄱ → '기역', 'p.29' → '29쪽', '1~3' → '1에서 3', 화살표 · 마크다운 기호 · 따옴표는 뺀다."""
    out = text
    for i, mk in enumerate(OPTION_MARKERS, start=1):
        out = out.replace(mk, f" {i}번 ")
    out = re.sub(r"[ㄱ-ㅣ]", lambda m: JAMO_NAMES.get(m.group(0), m.group(0)), out)
    out = re.sub(r"\bp\.?\s*(\d+)", r"\1쪽", out)
    out = re.sub(r"(\d)\s*[~∼]\s*(\d)", r"\1에서 \2", out)
    out = re.sub(r"[→⇒➝>]+", ", ", out)
    out = re.sub(r"\s*[·ㆍ]\s*", ", ", out)
    out = re.sub(r"[\"“”‘’'「」『』\[\]]", "", out)
    out = re.sub(r"[*#`_~|]", " ", out)
    out = re.sub(r"\s+([,.!?])", r"\1", out)
    out = re.sub(r",\s*,+", ",", out)
    return re.sub(r"\s+", " ", out).strip(" ,")


def _ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        path = shutil.which("ffmpeg")
        if not path:
            raise RuntimeError("ffmpeg 를 찾지 못했습니다.")
        return path


def _run(args: list, data: bytes = None) -> bytes:
    r = subprocess.run(args, input=data, capture_output=True)
    if r.returncode != 0:
        err = (r.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(err[-1500:] or "ffmpeg 처리 중 알 수 없는 오류")
    return r.stdout


def _to_pcm(args_in: list, data: bytes = None) -> bytes:
    """ffmpeg 로 아무 소리나 → 16비트 · 1채널 · 24kHz 날 PCM."""
    return _run([_ffmpeg(), "-v", "error", *args_in,
                 "-f", "s16le", "-acodec", "pcm_s16le", "-ar", str(SAMPLE_RATE), "-ac", "1", "-"], data)


def pcm_from_gemini_response(data: dict) -> bytes:
    """Gemini 답에서 소리 부분만 꺼내 24kHz PCM 으로 돌려준다. 소리가 없으면 b""."""
    chunks = []
    rate = SAMPLE_RATE
    for cand in (data or {}).get("candidates") or []:
        for part in ((cand.get("content") or {}).get("parts") or []):
            inline = part.get("inlineData") or part.get("inline_data") or {}
            if not inline.get("data"):
                continue
            chunks.append(base64.b64decode(inline["data"]))
            mime = inline.get("mimeType") or inline.get("mime_type") or ""
            m = re.search(r"rate=(\d+)", mime)
            if m:
                rate = int(m.group(1))
        if chunks:
            break
    raw = b"".join(chunks)
    if raw and rate != SAMPLE_RATE:
        raw = _to_pcm(["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "-"], raw)
    return raw


JOIN_STYLE = "여러 문장을 한 사람이 이어서 설명하듯 읽되, 줄이 바뀔 때마다 한 박자 또렷이 쉬어 주세요."


def gemini_tts(text: str, joined: bool = False) -> bytes:
    """joined: 여러 문장(줄바꿈으로 나눔)을 한 번에 이어 읽힐 때."""
    key = _api_key()
    if not key:
        raise TTSError("구글 API 키가 설정되지 않았습니다.")
    style = os.environ.get("VIDEO_TTS_STYLE", DEFAULT_TTS_STYLE).strip()
    if joined:
        style = f"{JOIN_STYLE} {style}".strip() if style else JOIN_STYLE + ":"
    voice = os.environ.get("VIDEO_TTS_VOICE", DEFAULT_TTS_VOICE).strip() or DEFAULT_TTS_VOICE
    body = {
        "contents": [{"parts": [{"text": f"{style}\n{text}" if joined else (f"{style} {text}" if style else text)}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    last = ""
    for model in _tts_models():
        for attempt in range(4):
            try:
                r = requests.post(TTS_URL.format(model=model), json=body, timeout=120,
                                  headers={"x-goog-api-key": key})
            except requests.RequestException as e:
                last = str(e)
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 404:
                last = f"{model}: 모델을 찾지 못함"
                break                                   # 다음 모델로
            if r.status_code in (429, 500, 502, 503, 504):
                last = f"{model}: {r.status_code} {r.text[:200]}"
                time.sleep(min(30, 3 * 2 ** attempt))   # 잠깐 쉬었다 다시
                continue
            if r.status_code != 200:
                last = f"{model}: {r.status_code} {r.text[:300]}"
                break
            pcm = pcm_from_gemini_response(r.json())
            if pcm:
                return pcm
            last = f"{model}: 소리가 비어 있음"
    raise TTSError(last or "음성 생성 실패")


def split_takes(pcm: bytes, sentences: list):
    """여러 문장을 이어 읽은 소리 한 덩어리를 문장별로 자른다. 자신 없으면 None.
    방법: 말이 끊긴 자리(쉼)를 모두 찾고, 문장 글자 수로 어림한 길이에 가장 잘 맞도록
    쉼 n-1 개를 고른다. 쉼표에서 잠깐 쉰 자리보다 문장 끝에서 길게 쉰 자리를 더 쳐준다.
    💡 어림과 너무 다르게 잘리면(한 문장이 절반도 안 되거나 두 배를 넘으면) 믿지 않는다."""
    import numpy as np
    n = len(sentences)
    if n <= 1:
        return [pcm]
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
    hop = SAMPLE_RATE // 100                                # 0.01초 단위로 본다
    frames = a.size // hop
    if frames < n * 25:
        return None
    env = np.sqrt((a[: frames * hop].reshape(frames, hop) ** 2).mean(axis=1))
    quiet = env < max(120.0, 0.08 * float(np.percentile(env, 90)))
    voiced = np.flatnonzero(~quiet)
    if not voiced.size:
        return None
    first, last = int(voiced[0]), int(voiced[-1]) + 1
    gaps, i = [], first                                     # (쉼 시작, 쉼 끝) — 0.16초 넘게 조용한 곳
    while i < last:
        if quiet[i]:
            j = i
            while j < last and quiet[j]:
                j += 1
            if j - i >= 16:
                gaps.append((i, j))
            i = j
        else:
            i += 1
    if len(gaps) < n - 1:
        return None

    weights = [len(re.sub(r"\s", "", s)) + 3 for s in sentences]
    speech = (last - first) - sum(e - b for b, e in gaps)   # 쉼을 뺀, 실제로 말한 시간
    expect = [max(1.0, speech * w / sum(weights)) for w in weights]

    def seg_cost(k, start, end, inner):
        """k번째 문장이 start~end 에 놓일 때 어긋난 정도. inner: 그 사이에 낀 쉼 길이 합."""
        return ((end - start - inner) / expect[k] - 1.0) ** 2

    inner_sum = [0]
    for b, e in gaps:
        inner_sum.append(inner_sum[-1] + (e - b))            # 쉼 길이 누적합
    G, INF = len(gaps), float("inf")
    best = [[INF] * G for _ in range(n - 1)]
    back = [[-1] * G for _ in range(n - 1)]
    for g in range(G):
        bonus = 0.3 * min(gaps[g][1] - gaps[g][0], 120) / 100
        best[0][g] = seg_cost(0, first, gaps[g][0], inner_sum[g]) - bonus
    for k in range(1, n - 1):
        for g in range(k, G):
            bonus = 0.3 * min(gaps[g][1] - gaps[g][0], 120) / 100
            for h in range(k - 1, g):
                if best[k - 1][h] == INF:
                    continue
                c = best[k - 1][h] - bonus + seg_cost(
                    k, gaps[h][1], gaps[g][0], inner_sum[g] - inner_sum[h + 1])
                if c < best[k][g]:
                    best[k][g], back[k][g] = c, h
    end_g, end_cost = -1, INF
    for g in range(n - 2, G):
        if best[n - 2][g] == INF:
            continue
        c = best[n - 2][g] + seg_cost(n - 1, gaps[g][1], last, inner_sum[G] - inner_sum[g + 1])
        if c < end_cost:
            end_g, end_cost = g, c
    if end_g < 0:
        return None
    chosen = [end_g]
    for k in range(n - 2, 0, -1):
        chosen.append(back[k][chosen[-1]])
    chosen.reverse()

    edges = [first] + [(gaps[g][0] + gaps[g][1]) // 2 for g in chosen] + [last]
    bounds = [first] + [x for g in chosen for x in gaps[g]] + [last]   # 문장별 (말 시작, 말 끝)
    for k in range(n):
        start, end = bounds[2 * k], bounds[2 * k + 1]
        lo, hi = (chosen[k - 1] + 1 if k else 0), (chosen[k] if k < n - 1 else G)
        ratio = (end - start - (inner_sum[hi] - inner_sum[lo])) / expect[k]
        if not 0.45 <= ratio <= 2.2:
            return None
    pad = 3
    return [a[max(0, edges[k] - (pad if k == 0 else 0)) * hop: min(frames, edges[k + 1] + (pad if k == n - 1 else 0)) * hop]
            .astype(np.int16).tobytes() for k in range(n)]


def _join_groups(spoken: list) -> list:
    """문장들을 이어 읽힐 덩어리로 묶는다 (글자 수 · 문장 수 상한)."""
    groups, cur, size = [], [], 0
    for s in spoken:
        if cur and (size + len(s) > JOIN_CHARS or len(cur) >= JOIN_LINES):
            groups.append(cur)
            cur, size = [], 0
        cur.append(s)
        size += len(s)
    if cur:
        groups.append(cur)
    return groups


def gemini_tts_many(spoken: list) -> list:
    """문장 목록 → 문장별 PCM 목록. 여러 문장을 한 번에 이어 읽혀 자연스럽게 만든다."""
    if os.environ.get("VIDEO_TTS_JOIN", "1").strip() == "0":
        with ThreadPoolExecutor(max_workers=3) as ex:
            return list(ex.map(gemini_tts, spoken))

    def one(group):
        if len(group) == 1:
            return [gemini_tts(group[0])]
        lines = [s if s[-1:] in ".!?" else s + "." for s in group]
        parts = split_takes(gemini_tts("\n".join(lines), joined=True), lines)
        if parts:
            return parts
        print(f"[해설영상] 이어 읽은 소리를 문장별로 못 잘라 {len(group)}문장을 따로 읽힙니다.")
        return [gemini_tts(s) for s in group]

    out = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        for parts in ex.map(one, _join_groups(spoken)):
            out.extend(parts)
    return out


def pcm_to_wav(pcm: bytes) -> bytes:
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm)
    return buf.getvalue()


def _eleven_conf():
    """(API 키, 목소리 ID). 둘 다 서버 환경변수에서만 읽는다."""
    clean = lambda v: (v or "").strip().replace('"', "").replace("'", "")
    return clean(os.environ.get("ELEVENLABS_API_KEY")), clean(os.environ.get("ELEVENLABS_VOICE_ID"))


def my_voice_ready() -> bool:
    key, voice_id = _eleven_conf()
    return bool(key and voice_id)


def _eleven_error(r) -> str:
    """ElevenLabs 가 준 오류를 원장님이 바로 알아볼 말로 바꾼다. (키 값은 절대 넣지 않는다)"""
    status, msg = "", ""
    try:
        detail = r.json().get("detail")
        if isinstance(detail, dict):
            status, msg = str(detail.get("status") or ""), str(detail.get("message") or "")
        elif detail:
            msg = str(detail)
    except Exception:
        msg = (getattr(r, "text", "") or "")[:200]
    if "quota" in status:
        return "ElevenLabs 이번 달 사용량을 다 썼습니다."
    if "voice_not_found" in status or r.status_code == 404:
        return "목소리 ID를 찾지 못했습니다. 서버 환경변수 ELEVENLABS_VOICE_ID 를 확인해주세요."
    if "invalid_api_key" in status or "missing_api_key" in status:
        return "ElevenLabs API 키가 맞지 않습니다. 서버 환경변수 ELEVENLABS_API_KEY 를 확인해주세요."
    if r.status_code == 402 or "payment" in status or "subscription" in status:
        return "지금 ElevenLabs 요금제로는 이 목소리를 쓸 수 없습니다. 요금제를 확인해주세요."
    return f"ElevenLabs 오류 {r.status_code} {status} {msg[:200]}".strip()


def eleven_mp3(text: str) -> bytes:
    """원장님 목소리(ElevenLabs 에 등록해 둔 목소리)로 읽은 mp3."""
    key, voice_id = _eleven_conf()
    if not (key and voice_id):
        raise TTSError("내 목소리가 설정되지 않았습니다. (ELEVENLABS_API_KEY · ELEVENLABS_VOICE_ID)")
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", voice_id):
        raise TTSError("목소리 ID 모양이 이상합니다. 서버 환경변수 ELEVENLABS_VOICE_ID 를 확인해주세요.")
    model = os.environ.get("ELEVENLABS_MODEL", "").strip() or DEFAULT_ELEVEN_MODEL
    last = ""
    for attempt in range(3):
        try:
            r = requests.post(ELEVEN_URL.format(voice_id=voice_id), timeout=120,
                              params={"output_format": "mp3_44100_128"},
                              headers={"xi-api-key": key, "Accept": "audio/mpeg"},
                              json={"text": text, "model_id": model})
        except requests.RequestException as e:
            last = f"ElevenLabs 연결 실패: {type(e).__name__}"
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 200 and r.content:
            return r.content
        last = _eleven_error(r) if r.status_code != 200 else "ElevenLabs 가 빈 소리를 보냈습니다."
        if r.status_code in (429, 500, 502, 503, 504) and "사용량" not in last:
            time.sleep(min(20, 3 * 2 ** attempt))       # 잠깐 쉬었다 다시
            continue
        break                                           # 키 · 한도 · 목소리 ID 문제는 다시 해도 같다
    raise TTSError(last or "내 목소리 생성 실패")


def eleven_tts(text: str) -> bytes:
    return _to_pcm(["-i", "-"], eleven_mp3(text))


def gtts_tts(text: str) -> bytes:
    from gtts import gTTS
    with tempfile.TemporaryDirectory(prefix="tts_") as d:
        mp3 = os.path.join(d, "a.mp3")
        gTTS(text, lang="ko").save(mp3)
        return _to_pcm(["-i", mp3])


def tidy_pcm(pcm: bytes) -> bytes:
    """한 문장 소리를 다듬는다: 앞뒤 빈 소리를 잘라 문장 사이 쉼을 고르게 하고,
    문장마다 소리 크기를 비슷하게 맞춘다(어떤 문장만 작거나 크게 들리지 않게)."""
    import numpy as np
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
    if a.size < SAMPLE_RATE // 10:
        return pcm
    loud = np.flatnonzero(np.abs(a) > 400)
    if loud.size:
        pad = int(0.05 * SAMPLE_RATE)
        a = a[max(0, loud[0] - pad): min(a.size, loud[-1] + pad)]
    voiced = a[np.abs(a) > 400]
    rms = float(np.sqrt(np.mean(voiced ** 2))) if voiced.size else 0.0
    if rms > 1:
        a = a * min(4.0, 4200.0 / rms)
    a = np.clip(a, -30000, 30000)
    return a.astype(np.int16).tobytes()


def _voice_all(texts: list, tts=None, mine: bool = True, notes: list = None):
    """문장들을 모두 소리로 바꾼다. 돌려주는 값: (PCM 목록, 쓴 목소리 이름).
    순서: 내 목소리(설정돼 있고 mine 이 켜져 있을 때) → Gemini → gTTS.
    💡 한 문장이라도 실패하면 그 목소리는 통째로 버리고 다음 목소리로 전부 다시 만든다 —
       한 영상 안에서 목소리가 바뀌면 듣기 어색하기 때문. 실패한 까닭은 notes 에 적는다."""
    spoken = [speech_text(t) or "." for t in texts]
    if not spoken:
        return [], "none"
    if tts is not None:
        return [tts(t) for t in spoken], "custom"
    if mine and my_voice_ready():
        try:
            with ThreadPoolExecutor(max_workers=2) as ex:      # 요금제마다 동시 요청 수가 적다
                return [tidy_pcm(p) for p in ex.map(eleven_tts, spoken)], "mine"
        except Exception as e:
            print(f"[해설영상] 내 목소리 실패 → AI 음성으로 대신합니다: {e}")
            if notes is not None:
                notes.append(f"내 목소리 실패: {e}"[:200])
    try:
        return [tidy_pcm(p) for p in gemini_tts_many(spoken)], "gemini"
    except Exception as e:
        print(f"[해설영상] Gemini 음성 실패 → gTTS 로 대신합니다: {e}")
        if notes is not None:
            notes.append(f"AI 음성 실패: {e}"[:200])
    with ThreadPoolExecutor(max_workers=3) as ex:
        return [tidy_pcm(p) for p in ex.map(gtts_tts, spoken)], "gtts"


def _silence(sec: float) -> bytes:
    return b"\x00\x00" * int(round(sec * SAMPLE_RATE))


def _pcm_seconds(pcm: bytes) -> float:
    return len(pcm) / (2 * SAMPLE_RATE)


# ─────────────────────────────────────────────────────────
# 글자 · 그리기 도구
# ─────────────────────────────────────────────────────────
_font_cache = {}


def font(size: int, bold: bool = False):
    key = (size, bold)
    f = _font_cache.get(key)
    if f is None:
        f = ImageFont.truetype(FONT_PATH, size)
        if bold:
            try:
                f.set_variation_by_axes([700])
            except Exception:
                pass
        _font_cache[key] = f
    return f


def wrap(text: str, fnt, max_w: float) -> list:
    """어절 단위로 줄을 나누고, 한 어절이 너무 길면 글자 단위로 자른다.
    돌려주는 값: [(줄 글자, 원문에서 그 줄이 시작하는 위치), ...]
    — 위치를 같이 들고 다녀야 자막 색 채우기와 형광펜을 줄마다 정확히 그릴 수 있다."""
    measure = fnt.getlength
    out = []
    pos = 0
    for para in text.split("\n"):
        cur, line_start = "", pos
        for m in re.finditer(r"\S+\s*|\s+", para):
            tok, tok_start = m.group(0), pos + m.start()
            if not cur:
                line_start = tok_start
            if measure((cur + tok).rstrip()) <= max_w:
                cur += tok
                continue
            if cur.strip():
                out.append((cur.rstrip(), line_start))
            cur, line_start = "", tok_start
            if measure(tok.rstrip()) <= max_w:
                cur = tok
                continue
            piece, piece_start = "", tok_start
            for j, ch in enumerate(tok):
                if piece and measure(piece + ch) > max_w:
                    out.append((piece, piece_start))
                    piece, piece_start = "", tok_start + j
                piece += ch
            cur, line_start = piece, piece_start
        out.append((cur.rstrip(), line_start))
        pos += len(para) + 1
    return out


def fit_wrap(text: str, max_w: float, max_h: float, sizes, bold=False, spacing=1.45):
    """정해진 칸에 다 들어가는 가장 큰 글자 크기를 고른다."""
    for size in sizes:
        f = font(size, bold)
        lines = wrap(text, f, max_w)
        if len(lines) * size * spacing <= max_h:
            return f, lines, int(size * spacing)
    f = font(sizes[-1], bold)
    lines = wrap(text, f, max_w)
    keep = max(1, int(max_h // (sizes[-1] * spacing)))
    return f, lines[:keep], int(sizes[-1] * spacing)


def draw_lines(d, lines, fnt, x, y, line_h, fill, *, spoken=None, spoken_fill=TEXT,
               highlight=None, hi_bg=HILITE_BG, hi_fill=HILITE_TEXT, center_w=None):
    """여러 줄을 그린다.
    spoken: 원문 기준 앞에서부터 이만큼은 '읽은 글자'로 밝게 (자막 색 채우기)
    highlight: (시작, 끝) 원문 기준 형광펜 범위
    center_w: 주면 그 폭 안에서 가운데 맞춤"""
    for txt, start in lines:
        lx = x
        if center_w is not None:
            lx = x + (center_w - fnt.getlength(txt)) / 2
        cuts = {0, len(txt)}
        for c in ([spoken] if spoken is not None else []) + (list(highlight) if highlight else []):
            if c is not None and 0 < c - start < len(txt):
                cuts.add(c - start)
        cuts = sorted(cuts)
        segs = []
        for a, b in zip(cuts, cuts[1:]):
            gi = start + a
            hi = bool(highlight and highlight[0] <= gi < highlight[1])
            color = fill
            if spoken is not None and gi < spoken:
                color = spoken_fill
            if hi:
                color = hi_fill
            segs.append((a, b, color, hi))
        for a, b, _, hi in segs:
            if hi:
                x0 = lx + fnt.getlength(txt[:a])
                x1 = lx + fnt.getlength(txt[:b])
                d.rounded_rectangle([x0 - 3, y - 2, x1 + 3, y + fnt.size * 1.3], radius=6, fill=hi_bg)
        for a, b, color, _ in segs:
            d.text((lx + fnt.getlength(txt[:a]), y), txt[a:b], font=fnt, fill=color)
        y += line_h
    return y


def lerp(c1, c2, a: float):
    a = max(0.0, min(1.0, a))
    return tuple(int(round(p + (q - p) * a)) for p, q in zip(c1, c2))


def quant(x: float, steps: int) -> int:
    """0~1 사이 진행도를 몇 단계로 끊는다. 단계가 같으면 같은 그림을 다시 쓴다."""
    return max(0, min(steps, int(x * steps)))


def ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


_bg_cache = {}


def background(chip: str) -> Image.Image:
    """그라데이션 바탕 + 맨 위 상표 + 오른쪽 위 꼬리표(문항 번호 · 제목)."""
    if chip in _bg_cache:
        return _bg_cache[chip].copy()
    from PIL import ImageChops, ImageFilter
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for yy in range(H):
        d.line([(0, yy), (W, yy)], fill=lerp(BG_TOP, BG_BOTTOM, yy / H))
    # 화면이 밋밋하지 않게 구석에 은은한 빛 두 개 (보라 · 노랑)
    glow = Image.new("RGB", (W // 4, H // 4), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([W // 4 - 150, -90, W // 4 + 90, 150], fill=(30, 22, 58))
    gd.ellipse([-110, H // 4 - 170, 120, H // 4 + 40], fill=(34, 26, 4))
    img = ImageChops.add(img, glow.filter(ImageFilter.GaussianBlur(38)).resize((W, H)))
    d = ImageDraw.Draw(img)
    d.text((MARGIN, 88), BRAND, font=font(40, True), fill=BRAND_COLOR)
    d.text((MARGIN + font(40, True).getlength(BRAND) + 18, 94), TEACHER, font=font(34), fill=DIM)
    d.line([(MARGIN, 160), (W - MARGIN, 160)], fill=(40, 45, 64), width=2)
    if chip:
        cf = font(30, True)
        chip_txt = chip if cf.getlength(chip) < 420 else chip[:14] + "…"
        cw = cf.getlength(chip_txt)
        d.rounded_rectangle([W - MARGIN - cw - 40, 86, W - MARGIN, 142], radius=28, outline=ACCENT, width=3)
        d.text((W - MARGIN - cw - 20, 92), chip_txt, font=cf, fill=ACCENT)
    if len(_bg_cache) > 8:
        _bg_cache.clear()
    _bg_cache[chip] = img.copy()
    return img


def draw_progress(img: Image.Image, frac: float):
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([MARGIN, 40, W - MARGIN, 50], radius=5, fill=TRACK)
    x1 = MARGIN + (W - 2 * MARGIN) * max(0.0, min(1.0, frac))
    if x1 > MARGIN + 10:
        d.rounded_rectangle([MARGIN, 40, x1, 50], radius=5, fill=ACCENT)


def draw_badge(d, label: str, y: int = CONTENT_TOP - 72):
    d.rounded_rectangle([MARGIN, y + 8, MARGIN + 14, y + 52], radius=4, fill=ACCENT)
    d.text((MARGIN + 32, y), label, font=font(46, True), fill=ACCENT)


# ── 원장님 이모티콘 (2026-12-20 원장님 요청) ──────────────────
#   rosyedu-web/emo 의 그림을 video_emo 에 복사해 두고 쓴다. 왼쪽 아래에서 원장님 캐릭터가
#   말풍선(자막)으로 설명하고, 장면 · 내용에 따라 표정(이모티콘)이 바뀐다.
EMO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "video_emo")
EMO_SIZE = 330
EMO_POP = 5
_emo_cache = {}


def emo_img(key: str, size: int = EMO_SIZE):
    """이모티콘 그림(RGBA). 파일이 없으면 None — 그림 없이도 영상은 나온다."""
    if not key:
        return None
    ck = (key, size)
    if ck not in _emo_cache:
        path = os.path.join(EMO_DIR, f"{key}.webp")
        try:
            _emo_cache[ck] = Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
        except Exception:
            _emo_cache[ck] = None
    return _emo_cache[ck]


def emo_for_line(text: str) -> str:
    """해설 문장 내용으로 표정을 고른다."""
    t = text or ""
    if re.search(r"정답|맞(아|습니다|는 거)|바로 그", t):
        return "good"
    if re.search(r"시험|함정|헷갈|주의|조심|자주 나", t):
        return "exam"
    if re.search(r"발문|묻고|물어|문제에서", t):
        return "stem"
    if re.search(r"끝까지|마지막|전체", t):
        return "readall"
    return "evidence"


def paste_emo(img: Image.Image, key: str, cx: float, bottom: float, size: int, pop: int = EMO_POP):
    """이모티콘을 (가운데 x, 아래 y)에 붙인다. pop: 바뀔 때 통 튀어나오는 정도(0~EMO_POP)."""
    k = pop / EMO_POP
    scale = (0.7 + 0.3 * ease(k) + 0.08 * (1 - abs(2 * k - 1))) if k < 1 else 1.0
    sz = max(10, int(size * scale))
    pic = emo_img(key, size)
    if pic is None:
        return
    if sz != size:
        pic = pic.resize((sz, sz), Image.BILINEAR)
    img.paste(pic, (int(cx - sz / 2), int(bottom - sz)), pic)


EMO_BOX_X = 40 + EMO_SIZE                 # 이모티콘이 있으면 자막 상자는 그 오른쪽부터


def draw_subtitle(d, text: str, spoken: int, emo: bool = False):
    """아래 자막 상자. 읽은 글자까지 하얗게 차오른다."""
    if not text:
        return
    x0 = EMO_BOX_X if emo else MARGIN - 20
    x1, y0, y1 = W - MARGIN + 20, SUB_TOP, SUB_BOTTOM + (40 if emo else 0)
    d.rounded_rectangle([x0, y0, x1, y1], radius=36, fill=CARD)
    if emo:      # 말풍선 꼬리 — 왼쪽 원장님이 말하는 것처럼
        my = y0 + (y1 - y0) * 0.62
        d.polygon([(x0 + 2, my - 30), (x0 + 2, my + 30), (x0 - 34, my + 12)], fill=CARD)
    inner_w = x1 - x0 - 60
    fnt, lines, lh = fit_wrap(text, inner_w, y1 - y0 - 60, (54, 50, 46, 42, 40, 38, 36, 34, 32), bold=True, spacing=1.4)
    y = y0 + (y1 - y0 - lh * len(lines)) / 2 + 4
    draw_lines(d, lines, fnt, x0 + 30, y, lh, DIM, spoken=spoken, spoken_fill=TEXT, center_w=inner_w)


# ─────────────────────────────────────────────────────────
# 장면
# ─────────────────────────────────────────────────────────
class Scene:
    """한 장면. lines 는 이 장면에서 읽을 문장들(없으면 fixed 초 동안 조용히 보여준다)."""
    subtitles = True
    fade = True

    def __init__(self, lines=None, fixed: float = 0.0):
        self.lines = [s for s in (lines or []) if s.strip()][:MAX_LINES]
        self.fixed = fixed
        self.times = []        # [(시작, 길이), ...] 문장마다 — 장면 안 기준 초
        self.duration = fixed

    def setup(self, times: list, duration: float):
        self.times = times
        self.duration = duration
        self.prepare()

    def prepare(self):
        pass

    def current(self, t: float):
        """지금 읽는 문장 번호와, 그 문장에서 몇 글자째까지 읽었는지."""
        idx = -1
        for i, (st, _) in enumerate(self.times):
            if t >= st:
                idx = i
        if idx < 0:
            return -1, 0
        st, dur = self.times[idx]
        p = (t - st) / dur if dur > 0 else 1
        return idx, int(round(len(self.lines[idx]) * max(0.0, min(1.0, p))))

    def line_start(self, i: int) -> float:
        return self.times[i][0] if 0 <= i < len(self.times) else 0.0

    def state(self, t: float):
        return ()

    def draw(self, img: Image.Image, st, t: float):
        pass

    emo = None            # 고정 표정 (없으면 읽는 문장 내용으로 고른다)

    def emo_at(self, t: float):
        """(이모티콘 이름, 그 표정이 시작된 때). 자막이 있는 장면에서 왼쪽 아래에 나온다."""
        idx, _ = self.current(t)
        if idx < 0:
            return None, 0.0
        if self.emo:
            return self.emo, 0.0
        key = emo_for_line(self.lines[idx])
        since = self.line_start(idx)
        for j in range(idx - 1, -1, -1):          # 같은 표정이 이어지면 새로 튀어나오지 않게
            if emo_for_line(self.lines[j]) != key:
                break
            since = self.line_start(j)
        return key, since

    def frame_key(self, t: float):
        """이 순간 화면을 결정하는 값들. 앞 프레임과 같으면 그림을 새로 그리지 않는다."""
        cur = self.current(t) if self.subtitles else (-1, 0)
        emo = None
        if self.subtitles and cur[0] >= 0:
            key, since = self.emo_at(t)
            if key and emo_img(key) is not None:
                emo = (key, quant((t - since) / 0.28, EMO_POP))
        return (self.state(t), cur, emo)

    def paint(self, base: Image.Image, key, t: float) -> Image.Image:
        st, (idx, spoken), emo = key
        img = base
        self.draw(img, st, t)
        if self.subtitles and idx >= 0:
            draw_subtitle(ImageDraw.Draw(img), self.lines[idx], spoken, emo=bool(emo))
            if emo:
                paste_emo(img, emo[0], 30 + EMO_SIZE / 2, SUB_BOTTOM + 60, EMO_SIZE, emo[1])
        return img


class IntroScene(Scene):
    """상표가 떠오르고, 둘째 문장에서 'N번 문항 해설' 딱지가 튀어나온다."""
    def __init__(self, lines, pill: str, fixed: float = 0.0, sub: str = ""):
        super().__init__(lines, fixed)
        self.pill = pill
        self.sub = (sub or "").strip()      # 문항 영상: 발문을 카드로 같이 보여 준다
        if self.sub:
            self.emo = "stem"

    def state(self, t):
        a = quant(t / 0.7, 14)
        b = quant((t - 0.3) / 0.7, 14)
        pill_at = self.line_start(1) if len(self.times) > 1 else (0.6 if not self.lines else self.line_start(0) + 0.6)
        c = quant((t - pill_at) / 0.35, 7) if t >= pill_at else -1
        return (a, b, c)

    def draw(self, img, st, t):
        a, b, c = st
        d = ImageDraw.Draw(img)
        cy = 700
        ea, eb = ease(a / 14), ease(b / 14)
        bf, tf = font(132, True), font(60, True)
        d.text(((W - bf.getlength(BRAND)) / 2, cy - 160 + (1 - ea) * 60), BRAND, font=bf,
               fill=lerp(BG_TOP, TEXT, ea))
        d.text(((W - tf.getlength(TEACHER)) / 2, cy + 30 + (1 - eb) * 50), TEACHER, font=tf,
               fill=lerp(BG_TOP, BRAND_COLOR, eb))
        half = 160 * eb
        if half > 2:
            d.rounded_rectangle([W / 2 - half, cy + 140, W / 2 + half, cy + 150], radius=5, fill=ACCENT)
        if c >= 0 and self.pill:
            k = c / 7
            scale = 0.6 + 0.4 * ease(k) + 0.08 * (1 - abs(2 * k - 1)) if k < 1 else 1.0
            pf = font(max(20, int(58 * scale)), True)
            pw = pf.getlength(self.pill)
            ph = pf.size * 1.7
            py = cy + 300
            d.rounded_rectangle([W / 2 - pw / 2 - 44, py, W / 2 + pw / 2 + 44, py + ph], radius=int(ph / 2), fill=ACCENT)
            d.text((W / 2 - pw / 2, py + ph * 0.18), self.pill, font=pf, fill=BG_BOTTOM)
            if self.sub:
                e = ease(c / 7)
                sf, sl, slh = fit_wrap(self.sub, W - 2 * MARGIN - 80, 300, (50, 46, 42, 38, 34), bold=True, spacing=1.4)
                top = py + 150 + (1 - e) * 40
                box_h = slh * len(sl) + 80
                d.rounded_rectangle([MARGIN - 10, top, W - MARGIN + 10, top + box_h], radius=30, fill=lerp(BG_TOP, CARD, e))
                draw_lines(d, sl, sf, MARGIN + 30, top + 40, slh, lerp(BG_TOP, TEXT, e), center_w=W - 2 * MARGIN - 80)


class PassageScene(Scene):
    """지문 발췌를 보여주고, 근거 문장에 형광펜을 왼쪽부터 쭉 긋는다."""
    SWEEP = 28
    badge = "지문 근거"
    SIZES = (60, 56, 52, 48, 46, 44, 42, 40, 38, 36, 34, 32, 30)
    CALLOUT_SIZES = (54, 50, 46, 42, 38, 34)

    def __init__(self, lines, excerpt: str, span, callout: bool = False):
        super().__init__(lines)
        self.excerpt = excerpt
        self.span = span
        # 문항 영상: 형광펜을 다 그으면 근거 문장만 아래에 크게 한 번 더 (빈 화면도 채운다)
        self.callout = bool(callout and span and excerpt[span[0]:span[1]].strip())
        self.emo = "evidence"

    def prepare(self):
        area = CONTENT_BOTTOM - CONTENT_TOP
        self.cl = None
        cl_h = 0
        if self.callout:
            q = self.excerpt[self.span[0]:self.span[1]].strip()
            cf, cl, clh = fit_wrap(q, W - 2 * MARGIN - 60, 330, self.CALLOUT_SIZES, bold=True, spacing=1.38)
            self.cl = (cf, cl, clh)
            cl_h = 70 + clh * len(cl) + 60          # '핵심 근거' 머리 + 글 + 여백
        self.fnt, self.wrapped, self.lh = fit_wrap(
            self.excerpt, W - 2 * MARGIN - 40, area - 110 - (cl_h + 40 if cl_h else 0), self.SIZES)
        # 상자는 글 높이에 맞춰 가운데에 (짧은 시구가 큰 빈 상자에 떠 있지 않게)
        text_h = self.lh * len(self.wrapped)
        group = text_h + 110 + (cl_h + 40 if cl_h else 0)
        top = max(CONTENT_TOP, (CONTENT_TOP + CONTENT_BOTTOM - group) / 2 - 30)
        self.box = (MARGIN - 20, top, W - MARGIN + 20, min(CONTENT_BOTTOM, top + text_h + 110))
        self.cbox = (MARGIN - 20, self.box[3] + 40, W - MARGIN + 20, self.box[3] + 40 + cl_h) if cl_h else None
        # 형광펜은 첫 문장을 읽기 시작하고 조금 뒤에 긋는다
        self.sweep_from = 0.6
        self.sweep_len = 1.6

    def state(self, t):
        if not self.span:
            return (0, -1)
        c = quant((t - self.sweep_from - self.sweep_len - 0.2) / 0.4, 6) if self.cbox else -1
        return (quant((t - self.sweep_from) / self.sweep_len, self.SWEEP), c)

    def draw(self, img, st, t):
        d = ImageDraw.Draw(img)
        draw_badge(d, self.badge)
        d.rounded_rectangle(self.box, radius=32, fill=CARD)
        hi = None
        if self.span and st[0] > 0:
            a, b = self.span
            hi = (a, a + int(round((b - a) * st[0] / self.SWEEP)))
        y = self.box[1] + 55
        draw_lines(d, self.wrapped, self.fnt, MARGIN + 10, y, self.lh, SOFT, highlight=hi)
        if self.cbox and len(st) > 1 and st[1] > 0:
            e = ease(st[1] / 6)
            x0, y0, x1, y1 = self.cbox
            dy = (1 - e) * 40
            d.rounded_rectangle([x0, y0 + dy, x1, y1 + dy], radius=30, fill=lerp(BG_TOP, (58, 48, 14), e),
                                outline=lerp(BG_TOP, ACCENT, e), width=4)
            d.text((x0 + 40, y0 + 28 + dy), "핵심 근거", font=font(36, True), fill=lerp(BG_TOP, ACCENT, e))
            cf, cl, clh = self.cl
            draw_lines(d, cl, cf, x0 + 40, y0 + 86 + dy, clh, lerp(BG_TOP, HILITE_TEXT, e))


_OPT_REF_RES = [re.compile(rf"(?:{OPTION_MARKERS[i - 1]}|(?<![\d.]){i}\s*번(?!\s*(?:문항|문제)))") for i in range(1, 6)]


def option_refs(line: str) -> list:
    """해설 문장이 몇 번 선지를 말하는지. '③은', '3번 선지는' 둘 다 잡는다."""
    return [i for i in range(1, 6) if _OPT_REF_RES[i - 1].search(line)]


class OptionsScene(Scene):
    """선지 5개. 해설이 그 선지를 말하는 순간 O / X 가 찍히고, 아래 큰 카드에 그 선지와 이유가 나온다.
    💡 2026-12-20 원장님: 설명하지도 않은 선지에 먼저 X 가 찍히고 강조되던 것을 고쳤다.
       해설이 말한 선지만 그때그때 찍고, 말하지 않은 선지는 마지막 문장 끝 무렵 조용히 함께 찍는다."""
    POP = 6
    LIST_SIZES = (52, 48, 46, 44, 42, 40, 38, 36, 34, 32, 30)
    CARD_MIN = 420                       # 아래 '지금 보는 선지' 카드 자리

    def __init__(self, lines, stem: str, options: list, correct: int, reasons: dict, correct_note: str = ""):
        super().__init__(lines)
        self.stem = stem
        self.options = [re.sub(rf"^[{OPTION_MARKERS}]\s*", "", o).strip() for o in options]
        self.correct = correct
        self.reasons = {int(k): v for k, v in (reasons or {}).items() if str(k).isdigit() and v}
        self.correct_note = (correct_note or "").strip()

    def prepare(self):
        n = len(self.options)
        self.refs = [[o for o in option_refs(line) if o <= n] for line in self.lines]
        reveal = {}
        for li, rs in enumerate(self.refs):
            for o in rs:
                reveal.setdefault(o, self.line_start(li) + 0.2)
        dur = self.duration or 1.0
        self.narrated = bool(reveal)
        if self.narrated:
            st, ln = self.times[-1] if self.times else (0.0, dur)
            late = max(0.0, min(dur - 0.2, st + ln * 0.75))
            for o in range(1, n + 1):
                reveal.setdefault(o, late)
        else:
            if self.correct and self.correct <= n:
                reveal[self.correct] = min(dur * 0.15, 1.0)
            rest = [o for o in range(1, n + 1) if o not in reveal]
            for k, o in enumerate(rest):
                reveal[o] = dur * (0.4 + 0.5 * (k / max(1, len(rest))))
        self.reveal = reveal
        # 글자 크기: 아래 카드 자리를 남기고 목록이 들어가는 가장 큰 크기
        avail = CONTENT_BOTTOM - CONTENT_TOP - self.CARD_MIN - 30
        for size in self.LIST_SIZES:
            layout = self._layout(size)
            if layout[-1] <= avail:
                break
        self.rows, _, self.list_h = layout
        self.card_top = CONTENT_TOP + self.list_h + 30

    def _layout(self, size):
        of, sf = font(size, True), font(int(size * 0.84))
        text_x = MARGIN + int(size * 1.5)
        y = 0
        stem_lines = wrap(self.stem, sf, W - 2 * MARGIN) if self.stem else []
        stem_h = len(stem_lines) * int(sf.size * 1.4) + (26 if stem_lines else 0)
        y += stem_h
        rows = []
        for i, opt in enumerate(self.options, start=1):
            ol = wrap(opt, of, W - MARGIN - text_x)
            h = len(ol) * int(of.size * 1.36) + 20
            rows.append((i, y, h, ol))
            y += h + 6
        self._fonts = (of, sf, text_x, stem_lines)
        return rows, stem_h, y

    def _focus(self, t):
        """(지금 보는 선지, 그 선지를 보기 시작한 때). 해설이 말한 선지를 따라간다."""
        if not self.narrated:
            c = self.correct
            return (c, self.reveal[c]) if c and t >= self.reveal.get(c, 1e9) else (0, 0.0)
        idx, _ = self.current(t)
        for li in range(idx, -1, -1):
            if self.refs[li]:
                return self.refs[li][0], self.line_start(li)
        return 0, 0.0

    def emo_at(self, t):
        """정답 선지를 말할 때 '바로 그거야!', 오답은 '이거 시험에 나와!'
        ('옳지 않은 것'을 묻는 문항이면 오답 설명 때 ''옳지 않은'이잖아!')."""
        focus, since = self._focus(t)
        if not focus:
            return ("wrong" if re.search(r"않은|않는|아닌|틀린", self.stem or "") else "stem"), 0.0
        if focus == self.correct:
            return "good", since
        return ("wrong" if re.search(r"않은|않는|아닌|틀린", self.stem or "") else "exam"), since

    def state(self, t):
        pops = tuple(quant((t - self.reveal[i]) / 0.3, self.POP) if t >= self.reveal[i] else -1
                     for i in range(1, len(self.options) + 1))
        focus, since = self._focus(t)
        enter = quant((t - since) / 0.3, 6) if focus else 0
        return pops + (focus, enter)

    def _mark(self, d, cx, cy, r, ok):
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=GOOD if ok else BAD)
        w = max(3, int(r * 0.22))
        if ok:
            d.line([cx - r * .5, cy + r * .02, cx - r * .12, cy + r * .42, cx + r * .55, cy - r * .4],
                   fill=BG_BOTTOM, width=w, joint="curve")
        else:
            d.line([cx - r * .42, cy - r * .42, cx + r * .42, cy + r * .42], fill=BG_BOTTOM, width=w)
            d.line([cx - r * .42, cy + r * .42, cx + r * .42, cy - r * .42], fill=BG_BOTTOM, width=w)

    def draw(self, img, st, t):
        d = ImageDraw.Draw(img)
        draw_badge(d, "선택지 분석")
        of, sf, text_x, stem_lines = self._fonts
        top = CONTENT_TOP
        y = top
        for line, _ in stem_lines:
            d.text((MARGIN, y), line, font=sf, fill=SOFT)
            y += int(sf.size * 1.4)
        focus, enter = st[-2], st[-1]
        for i, ry, h, ol in self.rows:
            y0 = top + ry
            pop = st[i - 1]
            shown = pop >= 0
            is_ok = i == self.correct
            if shown and i == focus:
                d.rounded_rectangle([MARGIN - 24, y0 - 10, W - MARGIN + 24, y0 + h - 4], radius=22, fill=CARD_FOCUS,
                                    outline=GOOD if is_ok else BAD, width=3)
            # 동그라미 표시 — 체크/엑스는 글꼴에 없어 직접 그린다
            r = of.size * 0.5
            cx, cy = MARGIN + of.size * 0.55, y0 + of.size * 0.68
            if shown:
                k = pop / self.POP
                rr = r * (0.5 + 0.5 * ease(k) + 0.15 * (1 - abs(2 * k - 1))) if k < 1 else r
                self._mark(d, cx, cy, rr, is_ok)
            else:
                d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=DIM, width=3)
                nf = font(int(of.size * 0.62), True)
                d.text((cx - nf.getlength(str(i)) / 2, cy - nf.size * 0.72), str(i), font=nf, fill=DIM)
            yy = y0
            txt_color = TEXT if (shown and (is_ok or i == focus)) else (SOFT if shown else DIM)
            for line, _ in ol:
                d.text((text_x, yy), line, font=of, fill=txt_color)
                yy += int(of.size * 1.36)
        if focus:
            self._draw_card(d, focus, ease(enter / 6))

    def _draw_card(self, d, i, e):
        """지금 설명하는 선지를 아래에 크게: 정답/오답 딱지 + 선지 + 이유."""
        is_ok = i == self.correct
        x0, x1 = MARGIN - 20, W - MARGIN + 20
        y0 = self.card_top + (1 - e) * 50
        y1 = CONTENT_BOTTOM
        tone = GOOD if is_ok else BAD
        d.rounded_rectangle([x0, y0, x1, y1], radius=34, fill=lerp(BG_TOP, CARD, e), outline=lerp(BG_TOP, tone, e), width=4)
        pf = font(40, True)
        label = f"{OPTION_MARKERS[i - 1]}  {'정답' if is_ok else '오답'}"
        pw = pf.getlength(label)
        d.rounded_rectangle([x0 + 36, y0 + 34, x0 + 36 + pw + 56, y0 + 34 + 70], radius=35, fill=lerp(BG_TOP, tone, e))
        d.text((x0 + 64, y0 + 44), label, font=pf, fill=BG_BOTTOM)
        inner = x1 - x0 - 80
        room = y1 - (y0 + 130) - 40
        reason = self.correct_note if is_ok else self.reasons.get(i, "")
        reason = (("지문 근거: " if is_ok else "") + reason) if reason else ""
        of, ol, olh = fit_wrap(self.options[i - 1], inner, room * (0.5 if reason else 1.0),
                               (50, 46, 42, 38, 34, 30), bold=True, spacing=1.36)
        y = y0 + 130
        y = draw_lines(d, ol, of, x0 + 40, y, olh, lerp(BG_TOP, TEXT, e))
        if reason:
            rf, rl, rlh = fit_wrap(reason, inner, max(60, y1 - y - 50),
                                   (46, 44, 42, 40, 38, 36, 34, 32, 30), bold=True, spacing=1.38)
            d.line([(x0 + 40, y + 18), (x1 - 40, y + 18)], fill=lerp(BG_TOP, (60, 66, 88), e), width=2)
            draw_lines(d, rl, rf, x0 + 40, y + 40, rlh, lerp(BG_TOP, HILITE_TEXT if is_ok else BAD_SOFT, e))


class AnswerScene(Scene):
    """끝 정리: 정답 번호를 크게 + 정답 선지 + 근거 한 줄. (말 없이 잠깐)"""
    subtitles = False

    def __init__(self, correct: int, option: str, note: str = "", fixed: float = 2.6):
        super().__init__([], fixed)
        self.correct, self.option, self.note = correct, re.sub(rf"^[{OPTION_MARKERS}]\s*", "", option or "").strip(), note

    def state(self, t):
        return (quant(t / 0.5, 10), quant(max(0.0, t - 0.25) / 0.3, EMO_POP))

    def draw(self, img, st, t):
        d = ImageDraw.Draw(img)
        e = ease(st[0] / 10)
        draw_badge(d, "정답 정리")
        cy, r = 560, 150 * (0.7 + 0.3 * e)
        d.ellipse([W / 2 - r, cy - r, W / 2 + r, cy + r], fill=lerp(BG_TOP, GOOD, e))
        nf = font(int(170 * (0.7 + 0.3 * e)), True)
        num = str(self.correct)
        d.text((W / 2 - nf.getlength(num) / 2, cy - nf.size * 0.68), num, font=nf, fill=BG_BOTTOM)
        inner = W - 2 * MARGIN - 40
        of, ol, olh = fit_wrap(self.option, inner, 260, (56, 52, 48, 44, 40, 36), bold=True, spacing=1.36)
        y = draw_lines(d, ol, of, MARGIN + 20, 800, olh, lerp(BG_TOP, TEXT, e), center_w=inner)
        if self.note:
            nf2, nl, nlh = fit_wrap(self.note, inner - 40, 420, (48, 44, 40, 38, 36, 34, 32), bold=True, spacing=1.4)
            box_h = nlh * len(nl) + 120
            top = y + 60
            d.rounded_rectangle([MARGIN - 10, top, W - MARGIN + 10, top + box_h], radius=30,
                                fill=lerp(BG_TOP, (58, 48, 14), e), outline=lerp(BG_TOP, ACCENT, e), width=3)
            d.text((MARGIN + 30, top + 24), "핵심 근거", font=font(34, True), fill=lerp(BG_TOP, ACCENT, e))
            draw_lines(d, nl, nf2, MARGIN + 30, top + 80, nlh, lerp(BG_TOP, HILITE_TEXT, e))
        # 원장님 이모티콘 '바로 그거야!'
        paste_emo(img, "good", W / 2, H - 120, 440, st[1])


class CaptionScene(Scene):
    """일반 해설: 지금 읽는 문장을 크게, 바로 앞 문장은 위에 흐리게."""
    subtitles = False

    def state(self, t):
        idx, spoken = self.current(t)
        enter = quant((t - self.line_start(idx)) / 0.35, 7) if idx >= 0 else 0
        return (idx, spoken, enter)

    def draw(self, img, st, t):
        idx, spoken, enter = st
        if idx < 0:
            return
        d = ImageDraw.Draw(img)
        n = len(self.lines)
        draw_badge(d, f"{idx + 1} / {n}")
        e = ease(enter / 7)
        inner = W - 2 * MARGIN
        cur_f, cur_l, cur_lh = fit_wrap(self.lines[idx], inner, 900, (66, 62, 58, 54, 50, 46, 42), bold=True)
        block_h = cur_lh * len(cur_l)
        y = 900 - block_h / 2 + (1 - e) * 60
        if idx > 0:
            pf, pl, plh = fit_wrap(self.lines[idx - 1], inner, 420, (40, 36, 32))
            py = max(CONTENT_TOP + 20, y - 80 - plh * len(pl))
            draw_lines(d, pl, pf, MARGIN, py, plh, lerp(SOFT, DIM, e), center_w=inner)
        draw_lines(d, cur_l, cur_f, MARGIN, y, cur_lh, lerp(BG_TOP, DIM, e),
                   spoken=spoken, spoken_fill=lerp(BG_TOP, TEXT, e), center_w=inner)


class OutroScene(Scene):
    subtitles = False

    def state(self, t):
        return (quant(t / 0.3, EMO_POP),)

    def draw(self, img, st, t):
        d = ImageDraw.Draw(img)
        bf, tf = font(110, True), font(54, True)
        has_emo = emo_img("bye", 560) is not None
        by = 1060 if has_emo else 760
        if has_emo:     # 원장님 이모티콘 '오늘도 고생했어!'
            paste_emo(img, "bye", W / 2, 1000, 560, st[0] if st else EMO_POP)
        d.text(((W - bf.getlength(BRAND)) / 2, by), BRAND, font=bf, fill=TEXT)
        d.text(((W - tf.getlength(TEACHER)) / 2, by + 160), TEACHER, font=tf, fill=BRAND_COLOR)


# ─────────────────────────────────────────────────────────
# 장면들 → 영상
# ─────────────────────────────────────────────────────────
FADE_STEPS = 8
FADE_SEC = 0.3


def build_video(scenes: list, chip: str = "", tts=None, mine: bool = True) -> VideoResult:
    """장면 목록을 받아 mp4 를 만든다. (블로킹 — asyncio.to_thread 로 부를 것)"""
    texts = [ln for sc in scenes for ln in sc.lines]
    notes = []
    pcms, voice = _voice_all(texts, tts, mine=mine, notes=notes)

    audio = bytearray()
    starts = []
    k = 0
    for sc in scenes:
        starts.append(_pcm_seconds(audio))
        times, local = [], 0.0
        for _ in sc.lines:
            pcm = pcms[k]
            k += 1
            dur = _pcm_seconds(pcm)
            times.append((local, dur))
            audio += pcm + _silence(LINE_PAUSE)
            local += dur + LINE_PAUSE
        if not sc.lines:
            audio += _silence(sc.fixed)
            local = sc.fixed
        sc.setup(times, local)
    total = _pcm_seconds(audio)
    total_frames = max(1, int(round(total * FPS)))
    scene_frames = [int(round(s * FPS)) for s in starts] + [total_frames]

    with tempfile.TemporaryDirectory(prefix="explain_video_") as work:
        wav_path = os.path.join(work, "audio.wav")
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(bytes(audio))

        entries = []          # [그림 파일, 프레임 수]
        prev_key = None
        prev_last = None       # 앞 장면의 마지막 그림 (넘어갈 때 섞는 용)
        last_img = None
        for si, sc in enumerate(scenes):
            f0, f1 = scene_frames[si], scene_frames[si + 1]
            for fi in range(f0, f1):
                t = (fi - f0) / FPS
                fade = quant(t / FADE_SEC, FADE_STEPS) if (sc.fade and prev_last is not None) else FADE_STEPS
                key = (si, sc.frame_key(t), fade, quant(fi / total_frames, 240))
                if key == prev_key:
                    entries[-1][1] += 1
                    continue
                img = sc.paint(background(chip), key[1], t)
                if fade < FADE_STEPS:
                    img = Image.blend(prev_last, img, ease(fade / FADE_STEPS))
                draw_progress(img, fi / total_frames)
                path = os.path.join(work, f"f{len(entries):05d}.jpg")
                img.save(path, quality=92)
                entries.append([path, 1])
                prev_key = key
                last_img = img
            if last_img is not None:
                prev_last = last_img

        list_path = os.path.join(work, "frames.txt")
        with open(list_path, "w", encoding="utf-8") as f:
            f.write("ffconcat version 1.0\n")
            for path, n in entries:
                f.write(f"file '{path}'\nduration {n / FPS:.6f}\n")
            f.write(f"file '{entries[-1][0]}'\n")   # 마지막 그림 길이가 무시되지 않게 한 번 더

        out_path = os.path.join(work, "final.mp4")
        _run([_ffmpeg(), "-y", "-v", "error",
              "-f", "concat", "-safe", "0", "-i", list_path, "-i", wav_path,
              "-map", "0:v", "-map", "1:a",
              "-vf", f"fps={FPS},format=yuv420p",
              "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
              "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-shortest", out_path])
        with open(out_path, "rb") as f:
            return VideoResult(f.read(), voice, total, note=" / ".join(notes))


def split_narration(lines: list):
    """해설 문장들을 '지문 근거' 장면과 '선택지 분석' 장면으로 나눈다.
    선지 번호나 '정답 · 선택지 · 선지'가 처음 나오는 문장부터 선택지 장면이다.
    (예전에는 반씩 잘라서, 정답 이유가 지문 화면에 나오거나 근거 설명이 선지 화면에 나왔다.)"""
    lines = [s for s in (lines or []) if str(s).strip()]
    for i, ln in enumerate(lines):
        if option_refs(ln) or re.search(r"정답|선택지|선지|오답", ln):
            if i == 0 and len(lines) > 1 and not option_refs(ln) and not option_refs(lines[1]) and "정답" not in ln:
                continue
            return lines[:i], lines[i:]
    half = max(1, len(lines) // 2) if lines else 0
    return lines[:half], lines[half:]


def render_question_video(question_no: int, excerpt: str, span, stem: str, options: list,
                          correct: int, wrong_reasons: dict, passage_lines: list, option_lines: list,
                          extra_scenes=None, tts=None, mine: bool = True) -> VideoResult:
    """문항 하나: 인트로(발문) → 지문 근거(형광펜 + 핵심 근거 카드) → (지문 정리 도표)
    → 선택지 분석(말하는 선지만 O/X + 아래 큰 카드) → 정답 정리 → 끝 화면.
    extra_scenes: video_diagrams 가 만든 도표 장면들 — 지문 근거 다음에 끼운다."""
    quote = excerpt[span[0]:span[1]].strip() if (span and excerpt) else ""
    stem_txt = PROBLEM_NUM.sub("", stem or "", count=1).strip()
    scenes = [IntroScene([f"안녕하세요. {BRAND} {TEACHER}입니다.", f"{question_no}번 문항 해설입니다."],
                         pill=f"{question_no}번 문항 해설", sub=stem_txt)]
    scenes.append(PassageScene(passage_lines or ["지문에서 근거를 먼저 확인해봅시다."], excerpt, span, callout=True))
    scenes.extend(extra_scenes or [])
    if options:
        scenes.append(OptionsScene(option_lines or ["선택지를 하나씩 살펴보겠습니다."],
                                   stem, options, correct, wrong_reasons, correct_note=quote))
        if correct and correct <= len(options):
            scenes.append(AnswerScene(correct, options[correct - 1], quote))
    elif option_lines:
        scenes.append(CaptionScene(option_lines))
    scenes.append(OutroScene(fixed=1.5))
    return build_video(scenes, chip=f"{question_no}번", tts=tts, mine=mine)


def render_caption_video(lines: list, title: str = "", tts=None, mine: bool = True) -> VideoResult:
    """일반 해설: (제목 화면) → 문장마다 크게 → 끝 화면."""
    scenes = []
    if title:
        scenes.append(IntroScene([], pill=title[:20], fixed=1.8))
    scenes.append(CaptionScene(lines))
    scenes.append(OutroScene(fixed=1.5))
    return build_video(scenes, chip=title[:14] if title else "", tts=tts, mine=mine)
