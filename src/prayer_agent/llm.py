"""LLM·임베딩 객체를 만들어 주는 팩토리.

수업 노트북은 `ChatOpenAI(model="gpt-4o-mini", temperature=0)`을 기본으로 썼습니다.
이 프로젝트는 같은 LangChain 인터페이스로 OpenAI와 Gemini를 바꿔 끼울 수 있게 하고,
키가 없거나 호출이 실패하면 None 을 돌려 '오프라인(규칙 기반) 모드'로 내려가게 했습니다.
→ 각 에이전트는 `llm is None` 이면 규칙 기반 경로를 탑니다 (graceful degradation).
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Optional

from .config import Settings

logger = logging.getLogger("prayer_agent.llm")


@lru_cache(maxsize=4)
def get_llm(provider: Optional[str] = None, temperature: Optional[float] = None):
    """채팅 모델을 만들어 돌려줍니다. 오프라인이면 None.

    Args:
        provider: 강제로 쓸 공급자 (None 이면 설정값/자동 판단)
        temperature: 생성 온도 (None 이면 설정값)
    """
    settings = Settings()
    provider = provider or settings.resolved_provider()
    temp = settings.temperature if temperature is None else temperature
    try:
        if provider == "openai":
            from langchain_openai import ChatOpenAI

            logger.info("LLM 준비: OpenAI %s", settings.openai_model)
            return ChatOpenAI(model=settings.openai_model, temperature=temp, timeout=30, max_retries=2)
        if provider == "gemini":
            from langchain_google_genai import ChatGoogleGenerativeAI

            logger.info("LLM 준비: Gemini %s", settings.gemini_model)
            return ChatGoogleGenerativeAI(model=settings.gemini_model, temperature=temp, timeout=30, max_retries=2)
    except Exception as exc:  # 패키지 누락·키 형식 오류 등
        logger.error("LLM 초기화 실패(%s) → 오프라인 모드: %s", provider, exc)
        return None
    logger.info("LLM 없음 → 오프라인(규칙 기반) 모드")
    return None


@lru_cache(maxsize=2)
def get_embeddings(provider: Optional[str] = None):
    """RAG 벡터 저장소용 임베딩 모델. 오프라인이면 None (키워드 검색으로 대체)."""
    provider = provider or Settings().resolved_provider()
    try:
        if provider == "openai":
            from langchain_openai import OpenAIEmbeddings

            return OpenAIEmbeddings(model="text-embedding-3-small")
        if provider == "gemini":
            from langchain_google_genai import GoogleGenerativeAIEmbeddings

            return GoogleGenerativeAIEmbeddings(model="models/text-embedding-004")
    except Exception as exc:
        logger.error("임베딩 초기화 실패 → 키워드 검색 사용: %s", exc)
    return None


def provider_label() -> str:
    """UI·로그에 보여 줄 현재 모드 이름."""
    s = Settings()
    p = s.resolved_provider()
    if p == "openai":
        return f"OpenAI · {s.openai_model}"
    if p == "gemini":
        return f"Google Gemini · {s.gemini_model}"
    return "오프라인(규칙 기반, LLM 미사용)"
