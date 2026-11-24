"""에이전트들이 주고받는 데이터 형식(Pydantic 스키마) 모음.

수업 4주차(PydanticOutputParser로 구조화 출력)와 13장(AgentRequest/AgentResponse 표준 스키마)을
이 프로젝트에 맞게 확장했습니다. 스키마를 한 파일에 모아 두면 LLM 프롬프트의
format_instructions 와 UI 표시, 테스트가 모두 같은 정의를 보게 됩니다.
"""

from __future__ import annotations

from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field


# ---------- 13장: 에이전트 공통 요청/응답 ----------
# ---------- 13장 표준 스키마: 모든 에이전트가 같은 형식으로 요청을 받고 결과를 돌려줍니다 ----------
class AgentRequest(BaseModel):
    """오케스트레이터가 개별 에이전트에게 보내는 표준 요청."""

    agent_name: str
    action: str = "execute"
    parameters: dict = Field(default_factory=dict)
    context: Optional[dict] = None  # 앞 단계 에이전트 결과를 다음 단계로 넘길 때 사용


class AgentResponse(BaseModel):
    """모든 에이전트가 돌려주는 표준 응답."""

    status: Literal["success", "failed", "skipped"]
    agent_name: str
    data: Any = None
    message: str
    error: Optional[str] = None


# ---------- 4주차·10주차: 문의 분류 ----------
# 문의 분야 목록. '인사·마무리'와 '행사무관'은 답장 여부 판단에 쓰이는 특수 분야입니다.
# ---------- 문의 분류 ----------
# 분야 목록은 분류 프롬프트·규칙 분류·리포트 그래프가 함께 씁니다 (한 곳만 고치면 모두 반영).
CATEGORIES = [
    "등록", "숙소", "일정·셔틀", "교통·주차", "식사", "시설·편의", "환불·입금", "인사·마무리", "기타", "행사무관",
]


class InquiryClassification(BaseModel):
    """들어온 문의 한 건의 분류 결과 (10주차 이메일 분류 스키마를 문의용으로 변형)."""

    category: str = Field(description=f"문의 분류. 다음 중 하나: {', '.join(CATEGORIES)}")
    urgency: Literal["낮음", "보통", "높음"] = Field(description="긴급도. 당일 이동·분실·건강·환불 기한 등은 높음")
    sentiment: Literal["긍정", "중립", "부정"] = Field(description="문의자의 감정 상태")
    is_relevant: bool = Field(description="기도 컨퍼런스와 관련된 문의인지 여부")
    is_closing: bool = Field(description="감사·작별 등 대화를 마무리하는 메시지인지 여부")
    needs_human: bool = Field(description="사람(담당자)이 직접 확인해야 하는지 여부")
    reason: str = Field(description="이렇게 판단한 근거 한 문장")


# ---------- 12장: 문의 응대 결과 ----------
# ---------- 문의 응대 결과 ----------
class InquiryAnswer(BaseModel):
    """문의 응대 에이전트의 최종 결과."""

    answered: bool
    body: str = Field(description="템플릿을 붙이기 전 답변 본문")
    reply: str = Field(description="첫 줄·맺음말까지 붙인 실제 발송 문구")
    sources: List[str] = Field(default_factory=list, description="근거로 쓴 지식베이스 조각(앞부분)")
    tools_used: List[str] = Field(default_factory=list)
    first_reply: bool = Field(default=False, description="첫 인사를 붙인 답장인지 (다국어 템플릿을 다시 입힐 때 사용)")
    closing: bool = Field(default=False, description="마무리 인사 답장인지")
    path: str = Field(default="", description="답을 만든 경로: llm / rules / rules(fallback) / default")


# ---------- 13장: Supervisor 작업 계획 ----------
# Supervisor 출력: LLM 이 이 형식(JSON)으로 계획을 돌려주도록 format_instructions 로 강제합니다.
# ---------- Supervisor 계획 (13장 TaskPlan) ----------
# Field(description=...) 문장은 format_instructions 에 들어가 LLM 이 각 칸의 뜻을 이해하는 데 쓰입니다.
class Task(BaseModel):
    """Supervisor 계획의 작업 한 개."""
    agent: str = Field(description="할당할 에이전트 이름 (inquiry, classifier, report, reminder, promo)")
    task: str = Field(description="에이전트에게 내릴 구체적인 작업 지시")


class TaskPlan(BaseModel):
    """Supervisor 가 만드는 전체 작업 계획 (13장 TaskPlan 과 같은 필드)."""
    reasoning: str = Field(description="이 계획을 세운 판단 근거")
    execution_mode: str = Field(description="'순차 실행' 또는 '병렬 실행 포함'")
    tasks: List[Task] = Field(description="실행 순서대로 나열한 작업 목록")


# ---------- 4주차: 운영 리포트 ----------
# ---------- 운영 리포트 ----------
class OpsReport(BaseModel):
    """문의 통계 리포트 스키마 (4주차 ReportSchema를 운영 리포트로 변형)."""

    title: str = Field(description="리포트 제목")
    summary: str = Field(description="기간 전체 요약 3~4문장")
    key_findings: List[str] = Field(description="핵심 발견 3~5개")
    faq_suggestions: List[str] = Field(description="지식베이스/FAQ에 추가하면 좋을 질문과 답 방향")
    action_items: List[str] = Field(description="운영진이 할 일")


# ---------- 11주차: 참석자 프로필과 리마인더 ----------
# ---------- 리마인더 ----------
# 참석자 정보는 예시(가상) 데이터입니다. 리마인더 규칙은 숙소·입금·차량·자녀 칸을 조건으로 씁니다.
class Attendee(BaseModel):
    """참석자 프로필 (11주차 UserProfile을 참석자용으로 변형). 모두 예시 데이터."""

    attendee_id: str
    name: str
    role: str = "평신도"
    channel: Literal["sms", "kakao"] = "sms"
    lodging: Literal["직접 해결", "내부숙소", "외부숙소"] = "직접 해결"
    room_type: Optional[str] = None
    paid: bool = True
    has_car: bool = False
    with_children: bool = False
    group_name: Optional[str] = None


class Reminder(BaseModel):
    """조건을 통과한 리마인더 한 건."""

    attendee_id: str
    name: str
    channel: str
    rule_id: str
    rule_title: str
    message: str
