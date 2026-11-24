"""LLM·임베딩 객체를 만들어 주는 팩토리.

수업 노트북은 `ChatOpenAI(model="gpt-4o-mini", temperature=0)`을 기본으로 썼습니다.
이 프로젝트는 같은 LangChain 인터페이스로 Anthropic Claude(기본 실행 모델)·OpenAI·Gemini 를
바꿔 끼울 수 있게 하고,
키가 없거나 호출이 실패하면 None 을 돌려 '오프라인(규칙 기반) 모드'로 내려가게 했습니다.
→ 각 에이전트는 `llm is None` 이면 규칙 기반 경로를 탑니다 (graceful degradation).
"""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from typing import Optional

from .config import Settings

logger = logging.getLogger("prayer_agent.llm")


# 같은 (공급자, 온도) 조합의 LLM 객체는 한 번만 만들어 재사용합니다 (매 문의마다 새로 만들면 느림).
@lru_cache(maxsize=4)
def get_llm(provider: Optional[str] = None, temperature: Optional[float] = None):
    """채팅 모델을 만들어 돌려줍니다. 오프라인이면 None.

    Args:
        provider: 강제로 쓸 공급자 (None 이면 설정값/자동 판단)
        temperature: 생성 온도 (None 이면 설정값)
    """
    settings = Settings()
    # 공급자 결정 순서: 함수 인자 → .env 의 LLM_PROVIDER → 키 존재 여부(auto)
    provider = provider or settings.resolved_provider()
    temp = settings.temperature if temperature is None else temperature
    try:
        if provider == "anthropic":
            # Claude: 도구 호출·구조화 출력·한국어 존댓말 품질이 좋아 기본 실행 모델로 사용 (개발 문서 5.1)
            # 패키지를 함수 안에서 import: 쓰지 않는 공급자의 패키지가 없어도 앱이 실행되게 합니다.
            from langchain_anthropic import ChatAnthropic

            logger.info("LLM 준비: Anthropic %s", settings.anthropic_model)
            # 주의: claude-sonnet-5-5 는 temperature 를 기본값 외로 바꾸면 오류를 냅니다(트러블슈팅 #9).
            # 그래서 Claude 에는 temperature 를 넘기지 않고, 정확성은 프롬프트 규칙과 도구로 확보합니다.
            # max_tokens 를 1024 로 두었더니 리포트 JSON 이 중간에 잘려 파싱에 실패했습니다(트러블슈팅 #12) → 3000.
            return ChatAnthropic(model=settings.anthropic_model, timeout=90, max_retries=2, max_tokens=3000)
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
    # 여기까지 왔다면 offline 이거나 모르는 공급자 → None 을 돌려 규칙 경로를 쓰게 합니다.
    logger.info("LLM 없음 → 오프라인(규칙 기반) 모드")
    return None


@lru_cache(maxsize=2)
def get_embeddings(provider: Optional[str] = None):
    """RAG 벡터 저장소용 임베딩 모델. 오프라인이면 None (키워드 검색으로 대체).

    Anthropic 은 임베딩 API 를 제공하지 않으므로 Claude 모드에서는 None → BM25 키워드 검색을 씁니다.
    지식베이스가 A4 몇 장 분량이라 키워드 검색으로도 충분하다는 점은 오프라인 실험으로 확인했습니다.
    """
    provider = provider or Settings().resolved_provider()
    try:
        if provider == "openai":
            from langchain_openai import OpenAIEmbeddings

            return OpenAIEmbeddings(model="text-embedding-3-small")
        if provider == "gemini":
            # Gemini 는 text-embedding-004 로 같은 FAISS 파이프라인을 씁니다.
            from langchain_google_genai import GoogleGenerativeAIEmbeddings

            return GoogleGenerativeAIEmbeddings(model="models/text-embedding-004")
    except Exception as exc:
        logger.error("임베딩 초기화 실패 → 키워드 검색 사용: %s", exc)
    return None


def message_text(msg) -> str:
    """AI 메시지에서 '사람에게 보여 줄 글'만 꺼냅니다.

    Claude 는 content 를 문자열이 아니라 블록 목록([{'type': 'thinking', ...}, {'type': 'text', ...}])으로
    돌려줄 때가 있어, 그대로 str() 하면 내부 사고 블록이 답장에 섞여 나갑니다(트러블슈팅 #10).
    그래서 type 이 'text' 인 블록만 이어 붙입니다.
    """
    # AIMessage 가 아니라 문자열이 직접 들어와도 처리할 수 있게 content 가 없으면 그대로 씁니다.
    content = getattr(msg, "content", msg)
    if isinstance(content, str):
        return strip_reasoning_leak(content)
    parts = []
    # 블록 목록 예: [{'type': 'thinking', ...}, {'type': 'text', 'text': '답변'}] → '답변'만 남김
    for block in content or []:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
    return strip_reasoning_leak("".join(parts))


# 12~13주차 실측에서 중국어 번역문 맨 앞에 'thinking.>' 같은 조각이 한 번 섞여 나왔습니다(트러블슈팅 #17).
# 블록 분리(message_text)로는 못 잡는 '텍스트 안의 사고 흔적'이라, 앞부분 표식과 <thinking> 태그만 지웁니다.
_LEAK_TAG = re.compile(r"<thinking>.*?</thinking>", re.S | re.I)
_LEAK_HEAD = re.compile(r"^\s*(?:</?thinking[^>\n]*>|thinking[.:]?\s*>)\s*", re.I | re.M)


def strip_reasoning_leak(text: str) -> str:
    """답장 글에 섞인 사고 흔적('<thinking>…</thinking>', 줄 맨 앞 'thinking.>')을 지웁니다."""
    text = _LEAK_TAG.sub("", text or "")
    return _LEAK_HEAD.sub("", text).strip()


def provider_label() -> str:
    """UI·로그에 보여 줄 현재 모드 이름."""
    # 사이드바·리포트 PDF·결과표에 같은 이름이 찍히도록 표시 문자열을 한곳에서 만듭니다.
    s = Settings()
    p = s.resolved_provider()
    if p == "anthropic":
        return f"Anthropic Claude · {s.anthropic_model}"
    if p == "openai":
        return f"OpenAI · {s.openai_model}"
    if p == "gemini":
        return f"Google Gemini · {s.gemini_model}"
    return "오프라인(규칙 기반, LLM 미사용)"
