"""들어온 메시지를 LLM 에 보내기 전에 거르는 1차 필터 (v0 시스템의 서버 필터를 파이썬으로 옮긴 것).

LLM 호출 전에 규칙으로 거를 수 있는 것은 먼저 거릅니다.
→ 비용 절약 + 광고·인증번호 문자에 답장하는 사고 방지.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

# '[광고]', '(광고)', '[Web발신][광고]' 처럼 문자 맨 앞에 광고 표시가 붙은 경우
AD_PATTERN = re.compile(r"^\s*(\[Web발신\]\s*)?\(?\[?광고\]?\)?")
# '인증번호' 같은 단어 뒤 10자 안에 4~8자리 숫자가 나오면 인증 문자로 봅니다.
OTP_PATTERN = re.compile(r"(인증\s*번호|인증코드|verification code|OTP)[^\d]{0,10}\d{4,8}", re.I)
# 우리 자동응답 문구가 그대로 되돌아온 경우(상대도 자동응답기) 답하면 무한 루프가 되므로 거릅니다.
OWN_REPLY_MARKERS = ("기도 컨퍼런스를 신청해주시어 감사합니다^^", "더 궁금하신 내용 있으신가요? ^^", "[미답변요약]")


@dataclass
class GuardResult:
    """필터 결과. allowed=False 면 skip_reason 에 이유가 들어갑니다."""

    allowed: bool
    skip_reason: Optional[str] = None


def check_message(message: str, blocked: bool = False, paused: bool = False) -> GuardResult:
    """메시지를 답장해도 되는지 규칙으로 판단합니다.

    Args:
        message: 들어온 메시지 본문
        blocked: 차단 목록에 있는 발신자인지
        paused: 담당자가 직접 답장 중이라 자동응답을 멈춘 발신자인지
    """
    text = (message or "").strip()
    if not text:
        return GuardResult(False, "빈 메시지")
    # 차단·일시정지는 문구 검사보다 먼저 확인합니다 (운영자의 수동 결정이 우선).
    if blocked:
        return GuardResult(False, "차단된 발신자")
    if paused:
        return GuardResult(False, "담당자 직접 응대 중(일시정지)")
    if AD_PATTERN.match(text):
        return GuardResult(False, "광고 문자")
    if OTP_PATTERN.search(text):
        return GuardResult(False, "인증번호 문자")
    if any(m in text for m in OWN_REPLY_MARKERS):
        # 다른 자동응답기가 우리 답장을 되돌려 보내면 무한 루프가 생깁니다 (v0 의 own_reply 감지).
        return GuardResult(False, "자기 응답(루프 방지)")
    return GuardResult(True)
