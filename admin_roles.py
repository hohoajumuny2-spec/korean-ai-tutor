"""관리자 역할: 원장님 · 관리자 · 조교 (2026-12-15, 원장님 개발 요청서 1번).

조교는 설명하지 않고 관리 · 감독만 한다. 그래서 조교 계정은 아래 '여는 메뉴'에 쓰는 주소만 통하고,
나머지 관리자 주소는 서버에서 모두 막는다(목록에 없으면 막힘 — 새 메뉴가 생겨도 저절로 닫혀 있다).

| 조교에게 여는 메뉴              | 조교에게 닫는 메뉴                          |
| 학생 관리 > 한눈에 보기         | 상담 카드, 종합 소견                         |
| 과제 제출 현황, 재촉 현황       | 입결 자료, 대학 라인 기준표                  |
| 퀴즈·모의고사 응시 현황         | 학생 삭제, 퇴원·복귀 처리                    |
| 전체 채점 현황                 | 관리자 계정 관리, 비밀번호 변경              |
| 클리닉 일정과 운영             | AI 답변 원칙 설정, 자료 등록                 |
| 학생 질문 현황 (분류만)         | 공지 등록, 자유 문구 카톡 발송               |
| 시험지 촬영                    | 해설 등록·수정 (해설은 볼 수만 있다)          |
| 수업 진행 순서 · 학생별 할 일   |                                              |
"""
import time
from typing import Callable, Dict, Optional, Tuple

OWNER, ADMIN, ASSISTANT = "owner", "admin", "assistant"
ROLE_LABELS = {OWNER: "원장님", ADMIN: "관리자", ASSISTANT: "조교"}

# (방법, 주소 앞부분). 방법 "*" 는 읽기 · 쓰기 모두.
#   읽기(GET)만: 현황을 보는 메뉴. 쓰기까지: 클리닉 운영 · 질문 분류 · 시험지 촬영.
ASSISTANT_RULES = [
    ("GET", "/api/admin/overview"),            # 학생 관리 > 한눈에 보기
    ("GET", "/api/admin/classes"),             # 반 고르기 칸
    ("GET", "/api/admin/students"),
    ("GET", "/api/admin/homework_grid"),       # 과제 제출 현황
    ("GET", "/api/admin/homework_by_grade"),
    ("GET", "/api/admin/nudge/"),              # 재촉 현황(보기만)
    ("GET", "/api/admin/reports"),             # 퀴즈 · 모의고사 응시 현황, 전체 채점 현황
    ("GET", "/api/admin/task_results"),
    ("GET", "/api/admin/stats/"),
    ("GET", "/api/admin/exam_report/"),
    ("GET", "/api/admin/explanations"),        # 해설은 볼 수만
    ("GET", "/api/admin/schedule_overview"),
    ("GET", "/api/admin/exam_dates"),
    ("*", "/api/admin/clinic/"),               # 클리닉 일정과 운영
    ("*", "/api/admin/clinics"),
    ("*", "/api/admin/clinic_check"),
    ("*", "/api/admin/clinic_checks"),
    ("*", "/api/admin/clinic_poll"),
    ("*", "/api/admin/clinic_polls"),
    ("*", "/api/admin/twin-clinic/"),
    ("*", "/api/admin/assist/"),               # 수업 질문(분류) · 시험지 촬영
    ("*", "/api/admin/lesson/"),               # 수업 진행 순서(교실마다) · 학생별 할 일
    ("*", "/api/admin/talog/"),                # 정규수업 조교 기록(맡은 수업만 — ta_log.py 안에서 한 번 더 막는다)
]

# 조교도 쓰지만 원장님만 할 수 있는 것(assist_api 안에서 한 번 더 막는다)
ASSISTANT_DENY = [
    ("POST", "/api/admin/assist/questions/{id}/answer"),
    ("POST", "/api/admin/assist/config"),
    ("*", "/api/admin/assist/devices"),
]


def normalize_role(doc: Optional[dict]) -> str:
    d = doc or {}
    if d.get("is_owner"):
        return OWNER
    return ASSISTANT if d.get("role") == ASSISTANT else ADMIN


def _match(rule_path: str, path: str) -> bool:
    if "{id}" in rule_path:
        a, b = rule_path.split("{id}", 1)
        return path.startswith(a) and path.endswith(b) and "/" not in path[len(a):len(path) - len(b)]
    return path == rule_path or path.startswith(rule_path) if rule_path.endswith("/") else \
        (path == rule_path or path.startswith(rule_path + "/") or path.startswith(rule_path + "?"))


def assistant_allowed(method: str, path: str) -> bool:
    """조교 계정이 이 주소를 써도 되는지."""
    method = (method or "GET").upper()
    if method == "HEAD":
        method = "GET"
    for m, p in ASSISTANT_DENY:
        if (m == "*" or m == method) and _match(p, path):
            return False
    for m, p in ASSISTANT_RULES:
        if (m == "*" or m == method) and _match(p, path):
            return True
    return False


class RoleCache:
    """관리자 이름 → 역할. 매 요청마다 DB 를 읽지 않게 잠깐(기본 60초) 기억한다."""

    def __init__(self, load: Callable[[str], Optional[dict]], ttl: float = 60.0):
        self.load, self.ttl = load, ttl
        self._m: Dict[str, Tuple[str, float]] = {}

    def get(self, name: str) -> str:
        hit = self._m.get(name)
        now = time.time()
        if hit and now - hit[1] < self.ttl:
            return hit[0]
        try:
            role = normalize_role(self.load(name))
        except Exception:
            role = hit[0] if hit else ADMIN
        self._m[name] = (role, now)
        return role

    def forget(self, name: str = ""):
        if name:
            self._m.pop(name, None)
        else:
            self._m.clear()
