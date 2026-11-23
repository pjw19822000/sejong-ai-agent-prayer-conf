"""환경 설정과 로깅 설정을 한곳에서 관리하는 모듈.

- API 키는 코드에 쓰지 않고 `.env` 파일(또는 환경 변수)에서만 읽습니다. (수업 1주차: 환경 변수 분리)
- 로그는 콘솔과 `logs/agent.log` 파일에 동시에 남깁니다. (수업 13장: 헬스 체크 및 로깅)
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

# 프로젝트 루트 = src/prayer_agent/config.py 기준 두 단계 위
# 프로젝트 폴더 기준 경로들 (어디서 실행해도 같은 파일을 찾도록 이 파일 위치에서 계산)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = PROJECT_ROOT / "outputs"
LOG_DIR = PROJECT_ROOT / "logs"

# .env 가 있으면 읽고, 없으면 조용히 넘어갑니다(오프라인 모드로 동작).
# .env 를 읽어 환경 변수로 올립니다. 이미 설정된 환경 변수가 있으면 그 값을 우선합니다(테스트에서 offline 강제).
load_dotenv(PROJECT_ROOT / ".env")

# 행사 기본 정보 (지식베이스 1장 '행사 개요'와 같은 값)
# 행사 기본 날짜. 리마인더(D-day 계산)·셔틀 '오늘' 판단·도구에서 함께 씁니다.
EVENT_NAME = "2027 기도 컨퍼런스"
EVENT_START = date(2027, 8, 2)
EVENT_END = date(2027, 8, 4)
REGISTRATION_DEADLINE = date(2027, 7, 19)


@dataclass
class Settings:
    """실행 설정 묶음.

    Attributes:
        provider: 사용할 LLM 공급자. auto / anthropic / openai / gemini / offline
        anthropic_model: Anthropic Claude 모델 이름 (이 프로젝트의 기본 실행 모델)
        openai_model: OpenAI 모델 이름 (수업 기본값 gpt-4o-mini)
        gemini_model: Gemini 모델 이름
        temperature: 생성 온도 (안내 문구는 정확성이 중요해 0에 가깝게)
        opening_line: 첫 답장에만 붙는 인사 (기존 v0 시스템과 같은 문구)
        closing_line: 일반 답변 끝에 붙는 맺음말
        farewell_line: 마무리 인사 답장의 끝 줄
        fallback_text: 모르는 질문일 때 사무실 안내 문구
    """

    provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "auto").lower())
    anthropic_model: str = field(default_factory=lambda: os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    openai_model: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    gemini_model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
    temperature: float = field(default_factory=lambda: float(os.getenv("LLM_TEMPERATURE", "0")))
    opening_line: str = "사랑하고 축복합니다! 기도 컨퍼런스를 신청해주시어 감사합니다^^"
    closing_line: str = "더 궁금하신 내용 있으신가요? ^^"
    farewell_line: str = "기도 컨퍼런스에서 뵙겠습니다^^"
    fallback_text: str = (
        "문의하신 내용은 정확한 안내를 위해 한빛교회 사무실(042-535-4245, 화~토 09~16시)로 "
        "연락 부탁드립니다."
    )

    def resolved_provider(self) -> str:
        """실제로 쓸 공급자를 결정합니다.

        auto 이면 OPENAI_API_KEY → GOOGLE_API_KEY → ANTHROPIC_API_KEY 순서로 키가 있는 쪽을 고르고,
        모두 없으면 'offline'(규칙 기반)으로 내려갑니다.
        명시적으로 고른 공급자의 키가 없으면 경고를 남기고 offline 으로 내려갑니다.
        """
        p = self.provider
        if p == "auto":
            # auto 순서: 수업 기본 모델(OpenAI) → Gemini → Claude. 이 과제 환경은 .env 에서 anthropic 을 직접 지정합니다.
            if os.getenv("OPENAI_API_KEY"):
                return "openai"
            if os.getenv("GOOGLE_API_KEY"):
                return "gemini"
            if os.getenv("ANTHROPIC_API_KEY"):
                return "anthropic"
            return "offline"
        if p in ("anthropic", "claude"):
            if not os.getenv("ANTHROPIC_API_KEY"):
                logging.getLogger(__name__).warning("ANTHROPIC_API_KEY 없음 → offline 모드로 전환")
                return "offline"
            return "anthropic"
        if p == "openai" and not os.getenv("OPENAI_API_KEY"):
            logging.getLogger(__name__).warning("OPENAI_API_KEY 없음 → offline 모드로 전환")
            return "offline"
        if p == "gemini" and not os.getenv("GOOGLE_API_KEY"):
            logging.getLogger(__name__).warning("GOOGLE_API_KEY 없음 → offline 모드로 전환")
            return "offline"
        return p if p in {"openai", "gemini", "offline"} else "offline"  # 모르는 값은 안전하게 오프라인


_LOGGING_READY = False


def setup_logging(level: int = logging.INFO) -> None:
    """콘솔 + 파일 로깅을 한 번만 설정합니다 (Streamlit 재실행 시 중복 핸들러 방지)."""
    global _LOGGING_READY
    if _LOGGING_READY:
        return
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s - %(message)s")
    # 'prayer_agent' 로 시작하는 모든 모듈 로거가 이 설정(콘솔 + 파일)을 물려받습니다.
    root = logging.getLogger("prayer_agent")
    root.setLevel(level)
    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    file_handler = logging.FileHandler(LOG_DIR / "agent.log", encoding="utf-8")
    file_handler.setFormatter(fmt)
    root.addHandler(stream)
    root.addHandler(file_handler)
    # Streamlit 재실행마다 핸들러가 중복으로 붙어 같은 로그가 여러 번 찍히는 것을 막는 표시
    _LOGGING_READY = True
