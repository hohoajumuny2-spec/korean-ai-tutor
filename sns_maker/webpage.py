"""주소(블로그 · 홈페이지)의 글을 읽어 온다 (2026-12-07 원장님: 주소를 주면 그 글을 보고 우리 학원에 맞게 고쳐 주기).

- 네이버 블로그 주소는 글이 바로 보이는 모바일 주소로 바꿔 읽는다(PC 주소는 틀만 온다).
- 학원 서버 안쪽 주소(127.0.0.1 · 사설망)는 열지 않는다. 3MB 까지만, 주소 옮김(redirect)은 4번까지만 따라간다.
- 글 본문으로 보이는 곳(네이버 se-main-container · 티스토리 · article …)만 뽑고, 없으면 화면 글 전체에서 메뉴 · 꼬리말을 뺀다.
"""
import html as html_lib
import ipaddress
import re
import socket
from html.parser import HTMLParser
from typing import Callable, Optional
from urllib.parse import parse_qs, urljoin, urlparse

MAX_BYTES = 3 * 1024 * 1024
MAX_TEXT = 6000          # AI 에게 줄 글자 수(한 주소)
MIN_TEXT = 150           # 이보다 짧으면 글을 읽지 못한 것으로 본다
MAX_URLS = 3
UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/120.0 Mobile Safari/537.36")
PASTE_HINT = "글을 복사해서 주소 칸 아래 '주소가 안 읽힐 때' 칸에 붙여 넣어 주세요."


class PageError(Exception):
    pass


def split_urls(raw) -> list:
    """칸에 적은 주소들(줄 · 띄어쓰기 · 쉼표로 구분)을 목록으로. 겹치는 것은 뺀다."""
    if isinstance(raw, (list, tuple)):
        raw = "\n".join(str(x) for x in raw)
    out = []
    for piece in re.split(r"[\s,]+", str(raw or "")):
        piece = piece.strip().strip("<>\"'")
        if not piece or "." not in piece:
            continue
        if not re.match(r"^https?://", piece, re.I):
            piece = "https://" + piece
        if piece not in out:
            out.append(piece[:500])
    return out[:MAX_URLS]


def normalize_url(url: str) -> str:
    """네이버 블로그 PC 주소 → 모바일 주소(글이 바로 온다)."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise PageError("주소는 http:// 나 https:// 로 시작해야 해요.")
    host = u.hostname.lower()
    if host in ("blog.naver.com", "m.blog.naver.com"):
        q = parse_qs(u.query)
        blog_id, log_no = (q.get("blogId") or [""])[0], (q.get("logNo") or [""])[0]
        m = re.match(r"^/([A-Za-z0-9_-]+)/(\d+)", u.path)
        if m:
            blog_id, log_no = m.group(1), m.group(2)
        if blog_id and log_no:
            return f"https://m.blog.naver.com/{blog_id}/{log_no}"
    return url


def check_host(host: str, resolve: Optional[Callable] = None):
    """바깥 인터넷 주소만 연다. 서버 안쪽(자기 자신 · 사설망 · 클라우드 내부 주소)은 막는다."""
    try:
        infos = (resolve or socket.getaddrinfo)(host, None)
    except OSError:
        raise PageError("주소를 찾지 못했어요. 주소를 다시 확인해 주세요.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved
                or ip.is_unspecified):
            raise PageError("열 수 없는 주소예요(학원 서버 안쪽 주소).")


def _http_get(url: str) -> tuple:
    """(바이트, 헤더의 글자 모양, 옮겨 갈 주소). 옮김은 따라가지 않고 돌려준다 — 옮겨 간 주소도 검사해야 해서."""
    import requests
    with requests.get(url, timeout=(6, 15), headers={"User-Agent": UA, "Accept-Language": "ko"},
                      allow_redirects=False, stream=True) as r:
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
            return b"", "", urljoin(url, r.headers["Location"])
        if r.status_code >= 400:
            raise PageError(f"주소가 열리지 않아요({r.status_code}). " + PASTE_HINT)
        ctype = r.headers.get("Content-Type", "")
        if ctype and "html" not in ctype and "text" not in ctype:
            raise PageError("글이 아닌 파일 주소예요(그림 · PDF 등). " + PASTE_HINT)
        data = b""
        for chunk in r.iter_content(65536):
            data += chunk
            if len(data) > MAX_BYTES:
                break
        m = re.search(r"charset=([\w-]+)", ctype, re.I)
        return data[:MAX_BYTES], (m.group(1) if m else ""), ""


def decode(data: bytes, charset: str = "") -> str:
    if not charset:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", data[:4096], re.I)
        charset = m.group(1).decode("ascii", "ignore") if m else ""
    for enc in [charset, "utf-8", "cp949"]:
        if not enc:
            continue
        try:
            return data.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", "replace")


SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "nav", "header", "footer", "aside", "form",
             "button", "select", "iframe", "head"}
VOID_TAGS = {"br", "img", "hr", "meta", "link", "input", "source", "area", "base", "col", "embed", "track", "wbr"}
BLOCK_TAGS = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "blockquote",
              "figcaption", "dt", "dd", "pre"}
# 글 본문이 들어 있는 곳: 네이버 블로그 · 티스토리 · 워드프레스 · 흔한 게시판
MAIN_RE = re.compile(r"se-main-container|postViewArea|post-view|post_ct|tt_article_useless_p_margin|article-view|"
                     r"entry-content|post-content|article-content|contents_style|view_content|board_view|"
                     r"article_body|articleBody|post-body", re.I)
NOISE_RE = re.compile(r"comment|reply|sidebar|related|recommend|share|sns|footer|banner|breadcrumb|pagination", re.I)


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []            # (태그, 건너뛸지, 본문인지)
        self.all, self.main = [], []
        self.title, self.og_title, self._in_title = "", "", False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and (a.get("property") or a.get("name") or "").lower() == "og:title":
            self.og_title = (a.get("content") or "").strip()
        if tag == "title":
            self._in_title = True
        if tag in BLOCK_TAGS:
            self._add("\n")
        if tag in VOID_TAGS:
            return
        mark = f"{a.get('class') or ''} {a.get('id') or ''}"
        parent_skip = self.stack[-1][1] if self.stack else False
        parent_main = self.stack[-1][2] if self.stack else False
        is_main = parent_main or tag == "article" or bool(MAIN_RE.search(mark))
        skip = parent_skip or tag in SKIP_TAGS or (not is_main and bool(NOISE_RE.search(mark)))
        self.stack.append((tag, skip, is_main))

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        for i in range(len(self.stack) - 1, -1, -1):       # 닫는 태그가 어긋난 HTML 도 견딘다
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        if tag in BLOCK_TAGS:
            self._add("\n")

    def _add(self, text):
        if self.stack and self.stack[-1][1]:
            return
        self.all.append(text)
        if self.stack and self.stack[-1][2]:
            self.main.append(text)

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        self._add(data)


def _tidy(parts: list) -> str:
    text = "".join(parts).replace("​", "").replace("\xa0", " ")
    lines, last = [], None
    for ln in text.split("\n"):
        ln = re.sub(r"[ \t\r\f\v]+", " ", ln).strip()
        if not ln:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        if ln == last:
            continue
        lines.append(ln)
        last = ln
    return "\n".join(lines).strip()


def extract(page_html: str) -> dict:
    """HTML → {"title", "text"}. 본문 자리를 찾으면 그곳만, 못 찾으면 화면 글 전체."""
    p = _Text()
    try:
        p.feed(page_html or "")
        p.close()
    except Exception:
        pass
    main, whole = _tidy(p.main), _tidy(p.all)
    text = main if len(main) >= MIN_TEXT else whole
    title = html_lib.unescape(p.og_title or p.title or "").strip()
    title = re.sub(r"\s*[:|\-–]\s*(네이버 ?블로그|Naver ?Blog|티스토리|Tistory)\s*$", "", title, flags=re.I).strip()
    return {"title": title[:120], "text": text}


def read_page(url: str, fetch: Optional[Callable[[str], tuple]] = None,
              resolve: Optional[Callable] = None) -> dict:
    """주소 하나를 읽어 {"url", "title", "text"}. 못 읽으면 PageError(원장님께 보여 줄 말)."""
    url = normalize_url(url)
    get = fetch or _http_get
    for _ in range(5):
        host = urlparse(url).hostname or ""
        if urlparse(url).scheme not in ("http", "https") or not host:
            raise PageError("주소는 http:// 나 https:// 로 시작해야 해요.")
        if urlparse(url).port not in (None, 80, 443):
            raise PageError("열 수 없는 주소예요(포트가 붙은 주소).")
        check_host(host, resolve)
        try:
            data, charset, moved = get(url)
        except PageError:
            raise
        except Exception as e:
            raise PageError(f"주소를 열지 못했어요({type(e).__name__}). " + PASTE_HINT)
        if moved:
            url = normalize_url(moved)
            continue
        got = extract(decode(data, charset) if isinstance(data, bytes) else str(data))
        if len(got["text"]) < MIN_TEXT:
            raise PageError("주소는 열렸지만 글 내용을 읽지 못했어요(로그인이 필요하거나 그림으로 된 글일 수 있어요). " + PASTE_HINT)
        text = got["text"]
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT].rstrip() + "\n…(뒤는 줄임)"
        return {"url": url, "title": got["title"], "text": text}
    raise PageError("주소가 계속 다른 곳으로 옮겨 가서 열지 못했어요. " + PASTE_HINT)
