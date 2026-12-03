"""문제와 해설이 한 PDF 에 같이 있을 때, AI 에게 해설 쪽만 읽히기 (2026-12-03 원장님).

원장님은 시험지를 '문제 + 해설지' 한 파일로 올린다. 예전에는 해설을 찾으려고 문제 쪽까지 전부 AI 에게
보여 줘서, 쪽수만큼 오래 걸렸다(해설지 읽는 중… 1분이 넘음). PDF 에 글자가 들어 있으면(스캔이 아니면)
'정답과 해설' 같은 머리글이 처음 나오는 쪽을 찾아, 그 쪽부터만 읽힌다. 찾지 못하면 예전처럼 전부 읽힌다.
"""
import re
from typing import List, Optional

# 해설 부분이 시작되는 머리글: 정답과 해설 · 정답 및 해설 · 빠른 정답 · 해설편 · [해설] …
HEAD_RE = re.compile(r"정\s*답\s*(?:과|및|와|·|&)?\s*해\s*설|빠른\s*정답|해\s*설\s*편|\[\s*해\s*설\s*\]|정답\s*·\s*해설")
MIN_TEXT = 40          # 한 쪽에 이만큼 글자가 있어야 '글자가 있는 쪽'으로 본다


def start_page(pages: List[str]) -> int:
    """해설이 시작되는 쪽(0부터). 못 찾거나 첫 쪽이면 0(= 전부 읽기).
    쪽 위쪽(앞 400자)에 머리글이 처음 나오는 쪽을 본다. 그 쪽 '앞'(문제 쪽)만 빼고 나머지는 모두 읽힌다."""
    texts = [p or "" for p in pages]
    if len(texts) < 2 or sum(1 for t in texts if len(t.strip()) >= MIN_TEXT) < len(texts) // 2:
        return 0                     # 스캔 PDF(글자 없음) — 어디가 해설인지 모른다
    for i, t in enumerate(texts):
        if i == 0:
            continue                 # 첫 쪽에서 찾으면 뺄 쪽이 없다
        if HEAD_RE.search(t[:400]):  # 머리글은 쪽 위쪽에 있다
            return i
    return 0


def pdf_page_texts(raw: bytes, fitz_mod) -> Optional[List[str]]:
    """쪽마다 글자. 못 열면 None."""
    try:
        doc = fitz_mod.open(stream=raw, filetype="pdf")
    except Exception:
        return None
    try:
        return [p.get_text() or "" for p in doc]
    finally:
        doc.close()
