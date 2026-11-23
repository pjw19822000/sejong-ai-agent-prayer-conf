"""문의 분류 에이전트: 분야 · 긴급도 · 감정 · 사람 확인 필요 여부를 구조화해서 돌려줍니다.

- 온라인: 4주차/10주차 방식 그대로 `프롬프트 | LLM | PydanticOutputParser` 체인
- 오프라인: 키워드 규칙 (같은 InquiryClassification 스키마로 출력)
두 경로가 같은 스키마를 쓰기 때문에 뒤 단계(응대·리포트·알림)는 어느 모드인지 몰라도 됩니다.
"""

from __future__ import annotations

import logging
import re

from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import PromptTemplate

from ..llm import get_llm
from ..schemas import CATEGORIES, AgentRequest, AgentResponse, InquiryClassification
from .base import BaseAgent

logger = logging.getLogger("prayer_agent.classifier")

# 분야별 키워드 (먼저 나온 분야가 우선). 실제 문의 표현을 보고 계속 늘려 가는 사전입니다.
CATEGORY_KEYWORDS = {
    "환불·입금": ["환불", "입금", "계좌", "취소", "돌려"],
    "일정·셔틀": ["셔틀", "버스", "일정", "시간표", "몇 시", "몇시", "첫 강의", "집회"],
    "교통·주차": ["주차", "차량", "차를", "차 가져", "택시", "대전역", "터미널", "길찾기", "오시는"],
    "숙소": ["숙소", "기숙사", "목원대", "방 ", "방을", "방은", "침구", "이불", "동숙", "입실", "퇴실", "자고", "자도"],
    "식사": ["식사", "식권", "밥", "점심", "저녁 먹", "조식", "중식", "석식", "매점", "카페"],
    "등록": ["등록", "신청", "접수", "구글폼", "단체", "체크인", "명단", "수정", "마감"],
    "시설·편의": ["와이파이", "돌봄", "아이", "어린이", "분실", "잃어버", "구급", "굿즈", "텀블러", "교재", "책", "샤워"],
}
# 마무리 인사로 시작하는 말 (v0 의 '마무리 인사' 판단을 규칙으로 옮김)
CLOSING_PATTERNS = re.compile(r"^(네\s*)?(감사|고맙|알겠|확인했|수고|좋은 하루|넵|네네|아멘)")
# 행사와 무관한 개인 문자 단서 (운영자 휴대폰으로 오는 가족·업무 문자에 자동응답하지 않기 위해)
UNRELATED_HINTS = ["택배", "대출", "보험", "투표", "엄마", "아빠", "저녁 뭐", "회식"]
# 지금 바로 사람이 움직여야 하는 상황 단서
URGENT_HINTS = ["급해", "급합", "지금", "당장", "분실", "잃어버", "아파", "응급", "다쳤", "놓쳤", "못 찾", "오늘까지"]
# 불만·답답함 단서 → 감정 '부정'
NEGATIVE_HINTS = ["왜", "답답", "화가", "불편", "실망", "안 되", "안되", "연락이 없", "아직도", "어이"]
# 감사·기대 단서 → 감정 '긍정'
POSITIVE_HINTS = ["감사", "기대", "좋아", "은혜", "축복"]
# 시스템이 확인할 수 없어 담당자에게 넘겨야 하는 요청 단서
HUMAN_HINTS = ["입금했", "변경", "수정", "바꾸", "확인 부탁", "분실", "잃어버", "명단"]


def classify_by_rules(message: str) -> InquiryClassification:
    """키워드 규칙으로 분류합니다 (오프라인 경로 + LLM 실패 시 대체 경로)."""
    text = message.strip()
    # '가방을'에 '방을'이 들어 있어 숙소로 잘못 분류되던 버그(트러블슈팅 #5) → 분류용 텍스트에서 '가방'을 지웁니다.
    cat_text = text.replace("가방", "소지품")
    category = "기타"
    # 사전 순서대로 검사해 처음 맞는 분야를 고릅니다 (환불·입금처럼 급한 분야를 앞에 둠).
    for cat, words in CATEGORY_KEYWORDS.items():
        if any(w in cat_text for w in words):
            category = cat
            break
    # 마무리 인사: 짧고 물음표가 없을 때만 (예: "감사합니다 그런데 주차는요?"는 질문으로 봄)
    is_closing = bool(CLOSING_PATTERNS.match(text)) and len(text) <= 25 and "?" not in text
    if is_closing:
        category = "인사·마무리"
    elif category == "기타" and any(w in text for w in UNRELATED_HINTS):
        category = "행사무관"
    # 긴급도·감정은 단서 단어가 하나라도 있으면 판정합니다 (놓치는 것보다 과하게 알리는 편이 안전).
    urgency = "높음" if any(w in text for w in URGENT_HINTS) else ("낮음" if is_closing else "보통")
    if any(w in text for w in NEGATIVE_HINTS):
        sentiment = "부정"
    elif any(w in text for w in POSITIVE_HINTS):
        sentiment = "긍정"
    else:
        sentiment = "중립"
    # 사람에게 넘길 조건: 긴급 / 불만 / 입금·명단 수정처럼 시스템이 확인할 수 없는 요청
    needs_human = urgency == "높음" or sentiment == "부정" or any(w in text for w in HUMAN_HINTS)
    return InquiryClassification(
        category=category, urgency=urgency, sentiment=sentiment,
        is_relevant=category != "행사무관", is_closing=is_closing, needs_human=needs_human,
        reason="키워드 규칙 기반 판단(오프라인 모드)",
    )


# 분류 프롬프트. {format_instructions} 자리에 PydanticOutputParser 가 JSON 스키마 설명을 넣어 줍니다.
CLASSIFY_TEMPLATE = """당신은 '2027 기도 컨퍼런스' 문의 접수 담당자입니다.
문자/카카오톡으로 들어온 아래 메시지를 분류하세요.

[메시지]
{message}

[분류 기준]
- category: {categories} 중 하나. 행사와 상관없는 개인 문자·광고는 '행사무관'
- urgency: 행사 당일 이동·분실·건강·환불 기한처럼 바로 처리해야 하면 '높음'
- sentiment: 불만·답답함이 보이면 '부정'
- is_closing: '감사합니다', '네 알겠습니다'처럼 대화를 끝내는 말이면 true
- needs_human: 입금 확인, 명단 수정, 분실, 불만처럼 담당자가 직접 확인해야 하면 true
- reason: 판단 근거 한 문장

{format_instructions}
"""


class ClassifierAgent(BaseAgent):
    """문의 분류 에이전트."""

    def __init__(self):
        """분류 체인에 쓸 Pydantic 파서와 프롬프트를 미리 만들어 둡니다.

        format_instructions 를 partial 로 고정해 두면 호출할 때마다 스키마 설명을 다시 만들지 않아도 됩니다.
        """
        super().__init__("classifier", "문의 분류·긴급도·감정 판단(구조화 출력)", ["분류", "긴급", "감정"])
        self.parser = PydanticOutputParser(pydantic_object=InquiryClassification)
        self.prompt = PromptTemplate.from_template(
            CLASSIFY_TEMPLATE,
            partial_variables={"format_instructions": self.parser.get_format_instructions(),
                               "categories": ", ".join(CATEGORIES)},
        )

    def classify(self, message: str) -> InquiryClassification:
        """메시지 하나를 분류합니다. LLM 이 없거나 형식 오류가 나면 규칙 분류로 대체합니다."""
        llm = get_llm()
        if llm is None:
            return classify_by_rules(message)
        try:
            # LCEL 체인: 프롬프트 → LLM → Pydantic 파서 (4주차·10주차와 같은 구성)
            chain = self.prompt | llm | self.parser
            return chain.invoke({"message": message})
        except Exception as exc:  # JSON 형식 오류(OutputParserException)·네트워크 오류 등
            logger.warning("LLM 분류 실패 → 규칙 분류로 대체: %s", exc)
            result = classify_by_rules(message)
            result.reason += " (LLM 분류 실패로 대체)"
            return result

    def execute(self, request: AgentRequest) -> AgentResponse:
        """오케스트레이터용 진입점. parameters['message'] 를 분류해 표준 응답으로 돌려줍니다."""
        message = request.parameters.get("message") or request.parameters.get("query", "")
        result = self.classify(message)
        return AgentResponse(status="success", agent_name=self.name, data=result.model_dump(),
                             message=f"분류: {result.category} / 긴급도 {result.urgency} / 감정 {result.sentiment}")
