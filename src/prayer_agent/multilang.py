"""12주차 3교시: 다국어 지원을 통한 글로벌 상담.

수업의 '감지 → 처리 → 응답' 3단계와 하이브리드 전략을 그대로 따랐습니다.
  - 감지: 문자 체계(한글·가나·한자·라틴)로 먼저 판단하고(규칙, 무료·즉시),
          라틴 문자처럼 애매한 경우에만 LLM 으로 Pydantic 구조화 감지 (수업의 LanguageDetection)
  - 처리: 지식베이스가 한국어뿐이라 입력은 한국어로 번역한 뒤 기존 분류·RAG·도구를 그대로 씀 (전략 ①)
  - 응답: 한국어 답을 문화적 맥락(존칭·날짜·통화 표기)을 반영해 원래 언어로 번역 (전략 ①)
          첫 인사·맺음말 템플릿도 언어별로 준비 (번역은 언어 변환이 아니라 문화 변환)
LLM 이 없으면 번역할 수 없으므로, 외국어 문의는 해당 언어의 기본 안내 + 담당자 알림으로 처리합니다.
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import PromptTemplate
from pydantic import BaseModel, Field

from .llm import get_llm, message_text
from .resilience import maybe_fail, with_retry

logger = logging.getLogger("prayer_agent.multilang")

LANG_NAMES = {"ko": "한국어", "en": "영어", "ja": "일본어", "zh": "중국어", "es": "스페인어", "fr": "프랑스어",
              "de": "독일어", "vi": "베트남어"}


class LanguageDetection(BaseModel):
    """언어 감지 결과 (수업의 LanguageDetection 스키마 + 감지 방법)."""
    language: str = Field(description="감지된 언어 코드 (ko, en, ja, zh, es, fr, de, vi 중 하나)")
    language_name: str = Field(description="언어의 한국어 이름 (예: 영어)")
    confidence: float = Field(description="감지 신뢰도 0.0~1.0")
    method: str = Field(default="rule", description="rule(문자 체계) 또는 llm")


# 언어별 템플릿 (v0 한국어 템플릿과 같은 역할). 교회 행사 안내라 정중하고 따뜻한 톤으로 맞췄습니다.
TEMPLATES = {
    "en": {"opening": "Blessings to you! Thank you for registering for the Prayer Conference.",
           "closing": "Is there anything else we can help you with?",
           "farewell": "Thank you for reaching out. We look forward to seeing you at the Prayer Conference!",
           "fallback": "For accurate information, please contact the Hanbit Church office "
                       "(+82-42-535-4245, Tue-Sat 9:00-16:00 KST).",
           "foreign_offline": "Thank you for your message. Our staff will check it and reply to you as soon as possible."},
    "ja": {"opening": "主の祝福がありますように。祈りカンファレンスにお申し込みいただき、ありがとうございます。",
           "closing": "ほかにご不明な点はございますか。",
           "farewell": "ご連絡ありがとうございます。祈りカンファレンスでお会いできるのを楽しみにしております。",
           "fallback": "正確なご案内のため、Hanbit Church(한빛교회)事務室(+82-42-535-4245、火〜土 9:00〜16:00)までお問い合わせください。",
           "foreign_offline": "お問い合わせありがとうございます。担当者が確認のうえ、改めてご連絡いたします。"},
    "zh": {"opening": "愿主赐福！感谢您报名参加祷告大会。",
           "closing": "请问还有其他需要了解的吗？",
           "farewell": "感谢您的联系，期待在祷告大会与您相见！",
           "fallback": "为了给您准确的信息，请联系Hanbit Church(한빛교회)办公室（+82-42-535-4245，周二至周六 9:00-16:00）。",
           "foreign_offline": "感谢您的留言，工作人员确认后会尽快回复您。"},
}

# 문화적 맥락을 반영한 번역 프롬프트 (수업의 cultural_prompt 를 문자 답장용으로 구체화)
CULTURAL_PROMPT = PromptTemplate.from_template("""다음 한국어 안내문을 {target_lang}로 번역하세요.

[번역 규칙]
- {target_lang} 사용자의 문화적 예절과 존칭을 반영 (일본어는 です・ます체, 중국어는 您 사용, 영어는 정중한 비즈니스 톤)
- 숫자·시간·금액·전화번호·예약번호는 절대 바꾸지 말고 그대로 옮김. 금액은 원(KRW)을 함께 표기 (예: 180,000원 → KRW 180,000)
- 날짜는 해당 언어의 자연스러운 형식으로 (예: 8/3 → Aug 3 / 8月3日)
- 고유명사는 아래 [용어집] 표기를 언어와 관계없이 그대로 씀 (한자·현지어로 바꾸지 않음 — 현장 표지판과 맞추기 위함)
  [용어집] 목원대 → Mokwon University(목원대) / 한빛교회 → Hanbit Church(한빛교회) / DK세차장 → DK Car Wash(DK세차장) / 기도학교3 → 기도학교3
- 문자 메시지이므로 마크다운 없이, 번역문만 출력

[안내문]
{text}
""")

TO_KOREAN_PROMPT = PromptTemplate.from_template("""다음 문의를 한국어로 자연스럽게 번역하세요.
이름·숫자·날짜·시간·예약번호는 그대로 두고, 번역문만 출력하세요.

[문의]
{text}
""")

DETECT_PROMPT = PromptTemplate.from_template("""다음 텍스트의 언어를 감지하세요.

[텍스트]
{text}

[지원 언어] ko: 한국어, en: 영어, ja: 일본어, zh: 중국어, es: 스페인어, fr: 프랑스어, de: 독일어, vi: 베트남어

{format_instructions}
""")


def detect_by_script(text: str) -> Optional[LanguageDetection]:
    """문자 체계로 언어를 판단합니다. 라틴 문자만 있는 경우처럼 애매하면 None."""
    hangul = len(re.findall(r"[가-힣ㄱ-ㅎ]", text))
    kana = len(re.findall(r"[\u3040-\u30ff]", text))
    han = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    letters = hangul + kana + han + latin
    if letters == 0:  # 이모지·숫자만 있는 메시지는 한국어 흐름(기존 v0)으로 보냄
        return LanguageDetection(language="ko", language_name="한국어", confidence=0.5)
    if hangul / letters >= 0.3:
        return LanguageDetection(language="ko", language_name="한국어", confidence=round(min(1.0, 0.6 + hangul / letters), 2))
    if kana:  # 가나가 하나라도 있으면 일본어 (한자만 있는 중국어와 구분하는 핵심 기준)
        return LanguageDetection(language="ja", language_name="일본어", confidence=0.95)
    if han / letters >= 0.5:
        return LanguageDetection(language="zh", language_name="중국어", confidence=0.9)
    return None  # 라틴 문자: 영어·스페인어·베트남어 등을 문자만으로는 못 가름


def detect_language(text: str) -> LanguageDetection:
    """언어 감지: 규칙으로 정해지면 규칙 결과, 아니면 LLM 구조화 감지, LLM 도 없으면 영어로 가정."""
    rule = detect_by_script(text)
    if rule:
        return rule
    llm = get_llm()
    if llm is None:
        return LanguageDetection(language="en", language_name="영어", confidence=0.6, method="rule(기본값)")
    parser = PydanticOutputParser(pydantic_object=LanguageDetection)
    try:
        chain = DETECT_PROMPT.partial(format_instructions=parser.get_format_instructions()) | llm | parser
        res = with_retry(lambda: chain.invoke({"text": text}), label="언어 감지")
        res.method = "llm"
        res.language = res.language.lower()[:2]
        return res
    except Exception as exc:
        logger.warning("LLM 언어 감지 실패 → 영어로 가정: %s", exc)
        return LanguageDetection(language="en", language_name="영어", confidence=0.5, method="rule(폴백)")


def _llm_text(prompt: PromptTemplate, **kw) -> str:
    """프롬프트 → LLM → 텍스트 (재시도 포함). LLM 이 없으면 예외."""
    llm = get_llm()
    if llm is None:
        raise RuntimeError("LLM 없음")

    def call():
        """번역을 한 번 호출합니다. 장애 시뮬레이션이 켜져 있으면 실패할 수 있습니다."""
        maybe_fail("translate")
        return message_text(llm.invoke(prompt.format(**kw))).strip()
    return with_retry(call, label="번역")


def to_korean(text: str) -> str:
    """외국어 문의 → 한국어 (분류·RAG 검색용)."""
    return _llm_text(TO_KOREAN_PROMPT, text=text)


GLOSSARY = {"목원대": "Mokwon University(목원대)", "한빛교회": "Hanbit Church(한빛교회)",
            "DK세차장": "DK Car Wash(DK세차장)"}


def glossary_missing(src: str, out: str) -> list[str]:
    """원문에 나온 고유명사가 번역문에 용어집 표기(괄호 속 한국어 포함)로 남았는지 코드로 확인합니다."""
    return [ko for ko in GLOSSARY if ko in src and ko not in out]


def cultural_translate(text: str, lang: str) -> str:
    """한국어 답 → 대상 언어 (문화적 맥락 반영).

    프롬프트의 용어집만으로는 가끔 현지어 표기(예: 韩光教会)가 나와서, 코드로 확인해 빠졌으면 한 번 더 요청합니다.
    """
    target = LANG_NAMES.get(lang, lang)
    out = _llm_text(CULTURAL_PROMPT, text=text, target_lang=target)
    missing = glossary_missing(text, out)
    if missing:
        hint = ", ".join(GLOSSARY[m] for m in missing)
        out2 = _llm_text(CULTURAL_PROMPT, text=text + f"\n\n(주의: 다음 표기를 반드시 그대로 쓰세요: {hint})",
                         target_lang=target)
        if not glossary_missing(text, out2):
            out = out2
    return out


def template(lang: str, key: str) -> str:
    """언어별 템플릿 문장. 준비되지 않은 언어는 영어 템플릿을 번역해 씁니다 (실패하면 영어 그대로)."""
    if lang in TEMPLATES:
        return TEMPLATES[lang][key]
    try:
        return cultural_translate(TEMPLATES["en"][key], lang)
    except Exception:
        return TEMPLATES["en"][key]


def wrap_localized(body: str, lang: str, answered: bool, first_reply: bool, closing: bool) -> str:
    """InquiryAgent.wrap() 과 같은 규칙(첫 인사·맺음말·사무실 안내)을 대상 언어로 적용합니다."""
    head = template(lang, "opening") + "\n\n" if first_reply else ""
    if closing:
        return head + template(lang, "farewell")
    if not answered:
        return head + template(lang, "fallback")
    return f"{head}{body.strip()}\n\n{template(lang, 'closing')}"


def script_matches(text: str, lang: str) -> bool:
    """답장이 정말 대상 언어로 쓰였는지 간단히 확인합니다 (품질 검사용)."""
    body = re.sub(r"[\d\s\W_]+", "", text)
    if not body:
        return False
    hangul = len(re.findall(r"[가-힣]", body)) / len(body)
    if lang == "ko":
        return hangul > 0.3
    if lang == "ja":
        return bool(re.search(r"[\u3040-\u30ff]", body)) and hangul < 0.2
    if lang == "zh":
        return len(re.findall(r"[\u4e00-\u9fff]", body)) / len(body) > 0.3 and hangul < 0.2
    return len(re.findall(r"[A-Za-zÀ-ỹ]", body)) / len(body) > 0.5 and hangul < 0.2
