"""해설 영상: 줄 나누기 · 선지 찾기 · Gemini 음성 · 영상 만들기."""
import base64
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import explain_video as ev  # noqa: E402


def fake_tts(text):
    """글자 수에 비례하는 길이의 조용한 소리 (네트워크 없이 시험)."""
    return ev._silence(0.05 * len(text) + 0.2)


class WrapTests(unittest.TestCase):
    def test_positions_point_back_into_text(self):
        text = "조선 후기에는 상품 화폐 경제가 발달하면서 사회 구조에 큰 변화가 나타났다.\n둘째 줄입니다."
        lines = ev.wrap(text, ev.font(46), 400)
        self.assertGreater(len(lines), 2)
        for line, start in lines:
            self.assertEqual(text[start:start + len(line)], line)
            self.assertLessEqual(ev.font(46).getlength(line), 400)

    def test_long_word_is_split_by_char(self):
        lines = ev.wrap("가" * 60, ev.font(46), 300)
        self.assertGreater(len(lines), 1)
        self.assertEqual("".join(l for l, _ in lines), "가" * 60)


class OptionRefTests(unittest.TestCase):
    def test_refs(self):
        self.assertEqual(ev.option_refs("정답은 ③번입니다."), [3])
        self.assertEqual(ev.option_refs("2번 선지와 ⑤는 틀렸어요."), [2, 5])
        self.assertEqual(ev.option_refs("3번 문항 해설입니다."), [])
        self.assertEqual(ev.option_refs("12번은 아니에요"), [])

    def test_speech_text(self):
        self.assertEqual(ev.speech_text("정답은 ③입니다. **중요**"), "정답은 3번 입니다. 중요")


class GeminiTTSTests(unittest.TestCase):
    def _resp(self, status, payload=None, text=""):
        r = mock.Mock()
        r.status_code = status
        r.text = text
        r.json.return_value = payload or {}
        return r

    def test_parse_audio(self):
        pcm = b"\x01\x00" * 100
        data = {"candidates": [{"content": {"parts": [{"inlineData": {
            "mimeType": "audio/L16;codec=pcm;rate=24000", "data": base64.b64encode(pcm).decode()}}]}}]}
        self.assertEqual(ev.pcm_from_gemini_response(data), pcm)
        self.assertEqual(ev.pcm_from_gemini_response({"candidates": []}), b"")

    def test_next_model_when_not_found(self):
        pcm = b"\x02\x00" * 10
        ok = {"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(pcm).decode()}}]}}]}
        calls = []

        def post(url, **kw):
            calls.append(url)
            self.assertEqual(kw["headers"]["x-goog-api-key"], "k")
            return self._resp(404) if len(calls) == 1 else self._resp(200, ok)

        with mock.patch.dict(os.environ, {"GOOGLE_API_KEY": "k", "VIDEO_TTS_MODEL": "a-tts,b-tts"}), \
                mock.patch.object(ev.requests, "post", side_effect=post):
            self.assertEqual(ev.gemini_tts("안녕"), pcm)
        self.assertIn("a-tts", calls[0])
        self.assertIn("b-tts", calls[1])

    def test_falls_back_to_gtts_for_every_line(self):
        env = {k: v for k, v in os.environ.items() if k not in ("GOOGLE_API_KEY", "GEMINI_API_KEY")}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ev, "gtts_tts", side_effect=lambda t: b"\x00\x00" * 5) as g:
            pcms, voice = ev._voice_all(["하나", "둘"])
        self.assertEqual(voice, "gtts")
        self.assertEqual(len(pcms), 2)
        self.assertEqual(g.call_count, 2)


def _tone(sec, amp=6000):
    import numpy as np
    t = np.arange(int(sec * ev.SAMPLE_RATE)) / ev.SAMPLE_RATE
    return (np.sin(2 * np.pi * 220 * t) * amp).astype(np.int16).tobytes()


class JoinedReadingTests(unittest.TestCase):
    """AI 음성: 여러 문장을 한 번에 이어 읽힌 뒤 문장별로 자르기."""

    def test_split_follows_sentence_lengths_not_comma_pauses(self):
        lines = ["가나다라마바사아자차.", "가나다라마, 바사아자차카타파하가나다라마바.", "가나다라마."]
        # 둘째 문장 안에 쉼표 쉼(0.2초)이 있다 — 문장 끝 쉼(0.5초)에서만 잘라야 한다
        take = (ev._silence(0.3) + _tone(1.0) + ev._silence(0.5) + _tone(0.5) + ev._silence(0.2) + _tone(1.5)
                + ev._silence(0.5) + _tone(0.5) + ev._silence(0.4))
        parts = ev.split_takes(take, lines)
        self.assertEqual(len(parts), 3)
        for part, want in zip(parts, (1.0, 2.2, 0.5)):
            self.assertAlmostEqual(ev._pcm_seconds(ev.tidy_pcm(part)), want, delta=0.15)

    def test_split_gives_up_when_unsure(self):
        lines = ["가나다라마바사.", "가나다라마바사.", "가나다라마바사."]
        self.assertIsNone(ev.split_takes(_tone(3.0), lines))                      # 쉼이 아예 없다
        lopsided = _tone(0.2) + ev._silence(0.5) + _tone(0.2) + ev._silence(0.5) + _tone(5.0)
        self.assertIsNone(ev.split_takes(lopsided, lines))                         # 어림과 너무 다르다

    def test_many_sentences_take_few_requests(self):
        calls = []

        def tts(text, joined=False):
            calls.append((text, joined))
            n = text.count("\n") + 1
            return b"".join(_tone(1.0) + ev._silence(0.5) for _ in range(n))

        lines = [f"문장 {i}번입니다" for i in range(14)]
        with mock.patch.object(ev, "gemini_tts", side_effect=tts):
            pcms = ev.gemini_tts_many(lines)
        self.assertEqual(len(pcms), 14)
        self.assertEqual(len(calls), 2)                    # 14문장 → 10 + 4, 두 번만 부른다
        self.assertTrue(all(j for _, j in calls))
        self.assertTrue(calls[0][0].startswith("문장 0번입니다.\n"))   # 마침표를 붙여 문장을 끊어 준다

    def test_falls_back_to_one_by_one_when_split_fails(self):
        calls = []

        def tts(text, joined=False):
            calls.append(joined)
            return _tone(2.0)                              # 쉼이 없어 못 자른다

        with mock.patch.object(ev, "gemini_tts", side_effect=tts):
            pcms = ev.gemini_tts_many(["하나입니다.", "둘입니다.", "셋입니다."])
        self.assertEqual(len(pcms), 3)
        self.assertEqual(calls, [True, False, False, False])

    def test_can_be_switched_off(self):
        with mock.patch.dict(os.environ, {"VIDEO_TTS_JOIN": "0"}), \
                mock.patch.object(ev, "gemini_tts", side_effect=lambda t: _tone(0.3)) as g:
            self.assertEqual(len(ev.gemini_tts_many(["하나", "둘"])), 2)
        self.assertEqual(g.call_count, 2)

    def test_ai_voice_failure_reason_is_kept(self):
        notes = []
        env = {k: v for k, v in os.environ.items() if not k.startswith("ELEVENLABS")}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ev, "gemini_tts_many", side_effect=ev.TTSError("m: 429 quota")), \
                mock.patch.object(ev, "gtts_tts", side_effect=lambda t: ev._silence(0.2)):
            _, voice = ev._voice_all(["하나"], notes=notes)
        self.assertEqual(voice, "gtts")
        self.assertIn("429", notes[0])

    def test_wav_for_preview(self):
        wav = ev.pcm_to_wav(_tone(0.2))
        self.assertEqual(wav[:4], b"RIFF")


class MyVoiceTests(unittest.TestCase):
    """원장님 목소리(ElevenLabs). 실제 서버는 부르지 않고 주고받는 모양만 본다."""
    ENV = {"ELEVENLABS_API_KEY": "sk-test", "ELEVENLABS_VOICE_ID": "Voice123abc"}

    def _resp(self, status, content=b"", detail=None):
        r = mock.Mock()
        r.status_code = status
        r.content = content
        r.text = ""
        r.json.return_value = {"detail": detail} if detail is not None else {}
        return r

    def test_ready_needs_both_key_and_voice(self):
        with mock.patch.dict(os.environ, {"ELEVENLABS_API_KEY": "k", "ELEVENLABS_VOICE_ID": ""}):
            self.assertFalse(ev.my_voice_ready())
        with mock.patch.dict(os.environ, self.ENV):
            self.assertTrue(ev.my_voice_ready())

    def test_request_shape(self):
        seen = {}

        def post(url, **kw):
            seen.update(url=url, **kw)
            return self._resp(200, b"MP3")

        with mock.patch.dict(os.environ, self.ENV), mock.patch.object(ev.requests, "post", side_effect=post):
            self.assertEqual(ev.eleven_mp3("안녕하세요"), b"MP3")
        self.assertEqual(seen["url"], "https://api.elevenlabs.io/v1/text-to-speech/Voice123abc")
        self.assertEqual(seen["headers"]["xi-api-key"], "sk-test")
        self.assertEqual(seen["json"], {"text": "안녕하세요", "model_id": "eleven_multilingual_v2"})
        self.assertEqual(seen["params"], {"output_format": "mp3_44100_128"})

    def test_errors_are_readable_and_never_show_the_key(self):
        cases = [
            (401, {"status": "quota_exceeded", "message": "..."}, "사용량"),
            (401, {"status": "invalid_api_key", "message": "..."}, "API 키"),
            (404, {"status": "voice_not_found", "message": "..."}, "목소리 ID"),
            (402, {"status": "payment_required", "message": "..."}, "요금제"),
        ]
        for status, detail, word in cases:
            with mock.patch.dict(os.environ, self.ENV), mock.patch.object(ev.time, "sleep"), \
                    mock.patch.object(ev.requests, "post", return_value=self._resp(status, detail=detail)) as post:
                with self.assertRaises(ev.TTSError) as cm:
                    ev.eleven_mp3("가")
            self.assertIn(word, str(cm.exception))
            self.assertNotIn("sk-test", str(cm.exception))
            self.assertEqual(post.call_count, 1)         # 다시 해도 같은 오류는 한 번만 부른다

    def test_busy_server_is_retried(self):
        answers = [self._resp(429, detail={"status": "too_many_concurrent_requests", "message": "x"}),
                   self._resp(200, b"MP3")]
        with mock.patch.dict(os.environ, self.ENV), mock.patch.object(ev.time, "sleep"), \
                mock.patch.object(ev.requests, "post", side_effect=answers) as post:
            self.assertEqual(ev.eleven_mp3("가"), b"MP3")
        self.assertEqual(post.call_count, 2)

    def test_odd_voice_id_is_refused_before_any_request(self):
        env = dict(self.ENV, ELEVENLABS_VOICE_ID="../../user")
        with mock.patch.dict(os.environ, env), mock.patch.object(ev.requests, "post") as post:
            with self.assertRaises(ev.TTSError):
                ev.eleven_mp3("가")
        post.assert_not_called()

    def test_my_voice_comes_first(self):
        pcm = ev._silence(0.3)
        with mock.patch.dict(os.environ, self.ENV), \
                mock.patch.object(ev, "eleven_tts", side_effect=lambda t: pcm) as mine, \
                mock.patch.object(ev, "gemini_tts_many") as gem:
            pcms, voice = ev._voice_all(["하나", "둘"])
        self.assertEqual((voice, len(pcms), mine.call_count), ("mine", 2, 2))
        gem.assert_not_called()

    def test_falls_back_and_says_why(self):
        notes = []
        with mock.patch.dict(os.environ, self.ENV), \
                mock.patch.object(ev, "eleven_tts", side_effect=ev.TTSError("ElevenLabs 이번 달 사용량을 다 썼습니다.")), \
                mock.patch.object(ev, "gemini_tts_many", side_effect=lambda ts: [ev._silence(0.3) for _ in ts]):
            pcms, voice = ev._voice_all(["하나", "둘"], notes=notes)
        self.assertEqual(voice, "gemini")
        self.assertEqual(len(pcms), 2)
        self.assertIn("사용량", notes[0])

    def test_can_be_turned_off_per_video(self):
        with mock.patch.dict(os.environ, self.ENV), \
                mock.patch.object(ev, "eleven_tts") as mine, \
                mock.patch.object(ev, "gemini_tts_many", side_effect=lambda ts: [ev._silence(0.3) for _ in ts]):
            _, voice = ev._voice_all(["하나"], mine=False)
        self.assertEqual(voice, "gemini")
        mine.assert_not_called()

    def test_video_keeps_the_reason(self):
        with mock.patch.dict(os.environ, self.ENV), \
                mock.patch.object(ev, "eleven_tts", side_effect=ev.TTSError("API 키가 맞지 않습니다.")), \
                mock.patch.object(ev, "gemini_tts_many", side_effect=lambda ts: [fake_tts(t) for t in ts]):
            res = ev.render_caption_video(["짧은 문장입니다."], title="시험")
        self.assertEqual(res.voice, "gemini")
        self.assertIn("API 키", res.note)
        self.assertGreater(len(res.video), 1000)


class RenderTests(unittest.TestCase):
    def test_question_video(self):
        passage = "앞 문장이다. 근거가 되는 문장이다. 뒤 문장이다."
        quote = "근거가 되는 문장이다."
        i = passage.find(quote)
        opts = ["① 하나", "② 둘", "③ 셋", "④ 넷", "⑤ 다섯"]
        r = ev.render_question_video(1, passage, (i, i + len(quote)), "1. 맞는 것은?", opts, 2,
                                     {"1": "틀림"}, ["근거를 봐요."], ["정답은 ②번.", "①은 틀렸어요."],
                                     tts=fake_tts)
        self.assertEqual(r.video[4:8], b"ftyp")
        self.assertEqual(r.voice, "custom")
        self.assertGreater(r.seconds, 3)

    def test_option_reveal_follows_narration(self):
        sc = ev.OptionsScene(["정답은 ②번.", "④는 반대예요."], "", ["① a", "② b", "③ c", "④ d", "⑤ e"], 2, {})
        sc.setup([(0.0, 1.0), (1.3, 1.0)], 2.6)
        self.assertAlmostEqual(sc.reveal[2], 0.2)
        self.assertAlmostEqual(sc.reveal[4], 1.5)
        self.assertEqual(set(sc.reveal), {1, 2, 3, 4, 5})

    def test_unmentioned_options_wait_and_do_not_take_focus(self):
        """설명하지 않은 선지가 먼저 X 로 찍히고 강조되던 문제 (2026-12-20)."""
        sc = ev.OptionsScene(["3번이 정답이에요.", "1번은 틀렸어요.", "2번도 틀렸어요."], "",
                             ["① a", "② b", "③ c", "④ d", "⑤ e"], 3, {"1": "이유"})
        sc.setup([(0.0, 1.0), (1.3, 1.0), (2.6, 1.0)], 3.9)
        self.assertAlmostEqual(sc.reveal[3], 0.2)
        self.assertAlmostEqual(sc.reveal[1], 1.5)
        self.assertGreater(sc.reveal[4], 3.0)            # 말하지 않은 ④⑤ 는 마지막 문장 끝 무렵
        self.assertEqual(sc._focus(1.6)[0], 1)            # '1번은…'을 읽는 동안 초점은 1번
        self.assertEqual(sc._focus(3.8)[0], 2)            # ④가 찍혀도 초점은 옮기지 않는다
        self.assertEqual(sc._focus(0.5)[0], 3)

    def test_split_narration_by_content(self):
        p, o = ev.split_narration(["지문을 봅시다.", "둘째 문단에 근거가 있어요.", "3번이 정답이에요.", "1번은 틀렸어요."])
        self.assertEqual(p, ["지문을 봅시다.", "둘째 문단에 근거가 있어요."])
        self.assertEqual(o, ["3번이 정답이에요.", "1번은 틀렸어요."])
        p, o = ev.split_narration(["가.", "나.", "다.", "라."])     # 번호가 없으면 예전처럼 반씩
        self.assertEqual((len(p), len(o)), (2, 2))

    def test_speech_text_reads_jamo_and_pages(self):
        self.assertEqual(ev.speech_text("받침 ㄱ이 ㅁ 앞에서 → [궁물]"), "받침 기역이 미음 앞에서, 궁물")
        self.assertEqual(ev.speech_text("p.29 1~3번 ‘이때’"), "29쪽 1에서 3번 이때")

    def test_tidy_pcm_trims_silence_and_levels(self):
        import numpy as np
        quiet = (np.sin(np.arange(ev.SAMPLE_RATE) / 5) * 1500).astype(np.int16)
        pcm = ev._silence(1.0) + quiet.tobytes() + ev._silence(1.0)
        out = np.frombuffer(ev.tidy_pcm(pcm), dtype=np.int16)
        self.assertLess(len(out), ev.SAMPLE_RATE * 1.2)            # 앞뒤 1초씩 빈 소리는 잘린다
        self.assertGreater(np.abs(out).max(), 3000)                # 작은 소리는 키운다

    def test_emoticon_follows_scene(self):
        """원장님 이모티콘: 정답 선지를 말할 때 '바로 그거야!', 오답은 '이거 시험에 나와!'."""
        self.assertIsNotNone(ev.emo_img("good"))                 # video_emo 그림이 들어 있다
        sc = ev.OptionsScene(["3번이 정답이에요.", "1번은 틀렸어요."], "윗글과 일치하는 것은?",
                             ["① a", "② b", "③ c", "④ d", "⑤ e"], 3, {})
        sc.setup([(0.0, 1.0), (1.3, 1.0)], 2.6)
        self.assertEqual(sc.emo_at(0.5)[0], "good")
        self.assertEqual(sc.emo_at(1.6)[0], "exam")
        self.assertEqual(sc.frame_key(1.6)[2][0], "exam")
        neg = ev.OptionsScene(["1번은 맞는 말이에요."], "옳지 않은 것은?", ["① a", "② b", "③ c", "④ d", "⑤ e"], 3, {})
        neg.setup([(0.0, 1.0)], 1.3)
        self.assertEqual(neg.emo_at(0.5)[0], "wrong")
        self.assertEqual(ev.emo_for_line("시험에 자주 나오는 함정이에요."), "exam")
        self.assertIsNone(ev.emo_img("없는그림"))                 # 그림이 없어도 멈추지 않는다

    def test_caption_video(self):
        r = ev.render_caption_video(["첫 문장입니다.", "둘째 문장입니다."], title="제목", tts=fake_tts)
        self.assertEqual(r.video[4:8], b"ftyp")


if __name__ == "__main__":
    unittest.main()
