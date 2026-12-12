"""friendly_ai_error 가 구글 오류를 맞는 안내로 바꾸는지 확인한다 (main.py 전체를 불러오지 않는다)."""
import ast
from pathlib import Path

_SRC = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")


def _fn():
    ns = {}
    for n in ast.parse(_SRC).body:
        if isinstance(n, ast.FunctionDef) and n.name == "friendly_ai_error":
            exec(ast.get_source_segment(_SRC, n), ns)
    return ns["friendly_ai_error"]


def test_billing_account_problem_is_not_called_a_key_problem():
    msg = _fn()("403 Your billing account has a payment or verification issue. Check your billing "
                "details at https://aistudio.google.com/billing to restore service. For more information, "
                "see https://ai.google.dev/gemini-api/docs/troubleshooting#project-unavailable.")
    assert "결제 계정" in msg
    assert "API 키가 없거나" not in msg and "열쇠" not in msg


def test_plain_403_still_points_to_key():
    assert "API 키" in _fn()("403 Permission denied: API key not valid.")


def test_credits_message_unchanged():
    assert "크레딧" in _fn()("429 Your prepayment credits are depleted.")
