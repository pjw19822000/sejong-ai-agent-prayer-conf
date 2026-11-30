"""문의 응대 에이전트: RAG(지식 검색) + 도구 호출로 답변을 만들고 v0 템플릿을 입힙니다.

12장 Agent12 의 '지식 질문은 RAG, 행동 요청은 도구' 구조를 하나의 도구 호출 에이전트로 합쳤습니다.
- 온라인: `create_agent(llm, tools, system_prompt=...)` 가 필요한 도구(검색·셔틀·요금·연락처)를 스스로 고름
- 오프라인: 키워드로 도구를 고르고, 지식 검색 결과에서 질문과 가장 겹치는 줄을 '발췌'해 답함
  (오프라인 답변은 문장을 새로 만들지 않고 지식베이스 원문 줄을 그대로 보여 줍니다 → 환각 없음)
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from typing import List, Optional, Tuple

from langchain_core.messages import AIMessage, HumanMessage

from ..config import Settings
from ..knowledge import get_line_index
from ..llm import get_llm, message_text
from ..memory import OPENING_WINDOW, ConversationStore
from ..schemas import AgentRequest, AgentResponse, InquiryAnswer
from ..resilience import maybe_fail
from ..tools import (ALL_TOOLS, calc_lodging_fee, cancel_shuttle_reservation, days_until_event, get_contact,
                     get_shuttle_schedule, reserve_shuttle_seat)
from .base import BaseAgent

logger = logging.getLogger("prayer_agent.inquiry")

UNKNOWN_MARK = "[모름]"
APOLOGY = "불편을 드려 죄송합니다. 말씀하신 내용은 담당자에게 바로 전달했고, 확인 후 직접 연락드리겠습니다."

# 문의 응대 시스템 프롬프트. v0 운영에서 문제가 됐던 '인사 중복·문의처 반복·추측 답변'을 규칙으로 막습니다.
SYSTEM_PROMPT = f"""당신은 '2027 기도 컨퍼런스' 문의 응대 에이전트입니다.
문자/카카오톡 답장으로 그대로 나가므로 아래 규칙을 반드시 지키세요.

[답변 규칙]
1. 사실(날짜·시간·금액·장소·연락처)은 반드시 도구(search_knowledge, get_shuttle_schedule,
   calc_lodging_fee, get_contact, get_event_overview, days_until_event)로 확인한 내용만 씁니다.
2. 도구 결과에 없는 내용은 추측하지 말고 답변 전체를 정확히 '{UNKNOWN_MARK}' 한 단어로만 출력합니다.
3. 인사말·자기소개·맺음말·'더 궁금하신 점' 같은 문장은 쓰지 않습니다 (시스템이 템플릿으로 붙입니다).
4. 3문장 이내, 존댓말, 이모지 없이 간결하게. 필요하면 '- ' 목록 2~4줄.
   문의자가 불편·불만을 말하면 첫 문장에서 먼저 공감하고 사과한 뒤 확인된 사실만 안내합니다.
5. 문자로 읽기 쉽도록 마크다운 굵게(**) 표시는 쓰지 않습니다.
6. 셔틀 좌석 예약·취소 요청(12주차 함수 호출)은 check_shuttle_seats → reserve_shuttle_seat 순서로 도구를 씁니다.
   이름·날짜·출발 시간·인원 중 빠진 것이 있으면 '{UNKNOWN_MARK}' 대신 빠진 정보만 묻는 한 문장으로 답합니다.
   예약번호는 reserve_shuttle_seat 결과에 나온 번호만 그대로 씁니다 (절대 지어내지 않음).
"""

# v0 시스템이 그랬듯, 모델이 규칙을 어기고 덧붙인 인사·맺음 문장을 코드에서 한 번 더 지웁니다.
# 굵게 표시(**)만 지우고, 지식베이스의 마스킹 번호(010-****-1234)는 건드리지 않습니다(트러블슈팅 #11).
STRIP_PATTERNS = [r"^안녕하세요[^\n]*\n?", r"더 궁금하신[^\n]*", r"감사합니다\.?\s*$", r"(?<![-*])\*\*(?![-*])"]


# 14주차 시연 준비 중 발견: Claude 답장에서 '외부숙소'가 '外부숙소'처럼 한 글자만 한자로 나오는 일이 반복됨
# (예시 32건 결과·12~13주차 결과에서 같은 위치에 3번). 한글 단어에 붙은 한자 한 글자는 읽는 음으로 바꾸고,
# 그래도 남은 한자는 그래프의 품질 검사가 잡아 규칙 모드로 대체합니다 (트러블슈팅 #20).
HANJA_READING = {"外": "외", "內": "내", "部": "부", "宿": "숙", "所": "소", "室": "실", "人": "인", "名": "명",
                 "日": "일", "時": "시", "分": "분", "金": "금", "原": "원"}
HAN = r"[\u4e00-\u9fff]"


def fix_hanja(text: str) -> str:
    """한글 사이에 섞인 한자 한 글자를 한글 음으로 바꿉니다. 사전에 없는 글자는 그대로 둡니다."""
    return re.sub(rf"{HAN}(?=[가-힣])|(?<=[가-힣]){HAN}", lambda m: HANJA_READING.get(m.group(0), m.group(0)), text)


class InquiryAgent(BaseAgent):
    """문의 응대 에이전트."""

    def __init__(self, store: Optional[ConversationStore] = None):
        # 키워드를 비워 둔 이유: 운영자 명령에 '문의'·'숙소' 같은 말이 흔해서 오라우팅이 잦았습니다.
        # 문의 응대는 오케스트레이터의 '기본(fallback) 에이전트'로만 선택됩니다.
        """Args:
            store: 발신자별 대화 기록. 오케스트레이터와 같은 객체를 공유해야 '첫 인사 생략' 판단이 맞습니다.
        """
        super().__init__("inquiry", "행사 문의 응대 (RAG + 일정·숙소·연락처 도구)", [])
        self.settings = Settings()
        self.store = store or ConversationStore()
        self._agent = None  # LLM 에이전트는 처음 쓸 때 만듭니다 (오프라인이면 끝까지 None)

    # ---------- 공통: 템플릿 ----------
    def wrap(self, body: str, answered: bool, first_reply: bool, closing: bool = False) -> str:
        """v0 시스템과 같은 규칙으로 첫 인사·맺음말을 붙입니다."""
        s = self.settings
        head = f"{s.opening_line}\n\n" if first_reply else ""
        if closing:
            return f"{head}연락 주셔서 감사합니다.\n{s.farewell_line}"
        if not answered:
            return f"{head}{s.fallback_text}"
        return f"{head}{body.strip()}\n\n{s.closing_line}"

    @staticmethod
    def clean(text: str) -> str:
        """모델이 규칙을 어기고 붙인 인사·맺음말·굵게 표시를 지웁니다 (v0 의 안전장치와 같은 역할)."""
        for p in STRIP_PATTERNS:
            text = re.sub(p, "", text.strip(), flags=re.M)
        return fix_hanja(text.strip())

    # ---------- 오프라인 경로 ----------
    def _offline_tools(self, message: str, today: date) -> Tuple[List[str], List[str]]:
        """키워드로 도구를 골라 실행합니다. (결과 텍스트 목록, 사용한 도구 이름 목록)"""
        outputs, used = [], []
        # 12주차 2교시: 셔틀 좌석 예약·취소는 '행동 요청'이라 조회 도구보다 먼저 처리합니다 (수업의 라우터 패턴).
        booking = self._offline_booking(message)
        if booking:
            return [booking[0]], [booking[1]]
        # 질문 하나에 여러 도구가 맞을 수 있어(예: '기숙사 요금이랑 담당자 번호') if 를 나란히 둡니다.
        if re.search(r"셔틀|버스", message):
            day = message
            # '지금/오늘'처럼 날짜가 없는 질문이 행사 기간에 오면 오늘 날짜의 셔틀만 보여 줍니다.
            if re.search(r"지금|오늘|이따", message) and date(2027, 8, 2) <= today <= date(2027, 8, 4):
                day = f"8/{today.day}"
            outputs.append(get_shuttle_schedule.invoke({"day": day})); used.append("get_shuttle_schedule")
        if re.search(r"요금|얼마|비용|가격", message) and re.search(r"숙소|기숙사|인실|방|목원대", message):
            m = re.search(r"([24])\s*인실\s*([1-4])\s*명", message)
            room = f"{m.group(1)}인실 {m.group(2)}명" if m else message
            outputs.append(calc_lodging_fee.invoke({"room_type": room})); used.append("calc_lodging_fee")
        if re.search(r"연락처|전화|번호|담당자|누구한테", message):
            topic = ("외부숙소" if re.search(r"외부|기숙사|목원대", message) else
                     "내부숙소" if re.search(r"내부|교회 숙소", message) else
                     "등록" if re.search(r"등록|신청|수정", message) else "일반")
            outputs.append(get_contact.invoke({"topic": topic})); used.append("get_contact")
        if re.search(r"며칠|디데이|D-|얼마나 남", message):
            outputs.append(days_until_event.invoke({"today": today.isoformat()})); used.append("days_until_event")
        return outputs, used

    @staticmethod
    def _offline_booking(message: str) -> Optional[Tuple[str, str]]:
        """오프라인 예약 경로: 정규식으로 날짜·시간·인원·이름을 뽑아 예약 도구를 직접 호출합니다.
        예약 요청이 아니면 None, 정보가 모자라면 되묻는 문장을 돌려줍니다."""
        if not re.search(r"예약|취소", message) or not re.search(r"셔틀|버스|좌석|S-\d", message, re.I):
            return None
        rid = re.search(r"S-\d{5,6}-\d{3}", message, re.I)
        if "취소" in message:
            if not rid:
                return "취소하실 예약번호(S-로 시작)를 알려 주세요.", "ask_missing_info"
            return cancel_shuttle_reservation.invoke({"reservation_id": rid.group(0)}), "cancel_shuttle_reservation"
        day = re.search(r"8\s*[/월.]\s*[234]\s*일?|[월화수]요일|첫날|둘째\s*날|셋째\s*날|마지막\s*날", message)
        tm = re.search(r"(오전|오후|새벽|저녁|밤)?\s*\d{1,2}\s*(:\s*\d{2}|시(\s*\d{2}\s*분)?)", message)
        seats = re.search(r"(\d)\s*(명|석|자리)", message)
        name = re.search(r"(?:이름은|예약자는?|저는)\s*([가-힣]{2,4}?)(?=입니다|이에요|예요|이고|[\s.,]|$)", message)
        missing = [k for k, v in (("이름", name), ("날짜", day), ("출발 시간", tm), ("인원", seats)) if not v]
        if missing:
            return f"셔틀 좌석 예약을 도와드릴게요. {', '.join(missing)}을(를) 알려 주세요.", "ask_missing_info"
        t = tm.group(0).replace("분", "").replace(" ", "")
        return reserve_shuttle_seat.invoke({"day": day.group(0), "time": t, "seats": int(seats.group(1)),
                                            "name": name.group(1)}), "reserve_shuttle_seat"

    @staticmethod
    def is_confident(score: float, coverage: float) -> bool:
        """오프라인 검색 결과를 믿고 답해도 되는지 판단합니다.

        점수가 아주 높거나(동의어로 찾은 경우), 점수가 적당하고 질문 핵심어가 충분히 겹칠 때만 답합니다.
        애매하면 답하지 않고 사무실 안내로 넘기는 쪽을 택했습니다 (틀린 안내가 더 큰 피해).
        """
        # 기준값은 예시 질문 16개(답이 있는 것·없는 것 섞음)로 맞췄습니다. 숫자를 바꾸면 tests 로 회귀 확인.
        return score >= 8 or (score >= 4 and coverage >= 0.3) or (score >= 3 and coverage >= 0.5)

    def _offline_extract(self, message: str) -> Tuple[bool, str, List[str]]:
        """줄 단위 BM25 로 지식베이스 원문 줄을 1~2개 발췌합니다."""
        # hits 의 각 원소: (BM25 점수, 커버리지, 섹션 제목, 원문 줄)
        hits = get_line_index().search(message, k=3)
        if not hits or not self.is_confident(hits[0][0], hits[0][1]):
            top = hits[0] if hits else (0, 0, "", "")
            logger.info("오프라인: 근거 부족(score=%.1f, cov=%.2f) → 사무실 안내", top[0], top[1])
            return False, "", [f"{h[2]} | {h[3][:40]}" for h in hits]
        top = hits[0][0]
        # 1등 점수의 70% 이상인 줄만 함께 보여 줍니다 → 관련 없는 2등 줄이 섞이는 것을 막음
        picked = [h for h in hits[:2] if h[0] >= 0.7 * top]
        body = "\n".join(f"- {h[3]}" for h in picked)
        return True, body, [f"{h[2]} | {h[3][:40]}" for h in picked]

    @staticmethod
    def merge_booking_followup(message: str, history: Optional[List[dict]]) -> str:
        """오프라인에서 '예약할게요' → (되물음) → '김은혜입니다' 처럼 나눠 말한 예약을 한 문장으로 합칩니다.

        실측(docs/results/week12_13_offline.md)에서 두 번째 턴이 예약으로 이어지지 않아 추가했습니다.
        직전 답장이 예약 되물음일 때만 직전 문의와 합칩니다 (다른 대화에는 영향 없음).
        """
        if not history:
            return message
        text = lambda m: m.get("text") or m.get("content") or ""  # ConversationStore 는 'text' 키를 씀
        last_bot = next((text(m) for m in reversed(history) if m["role"] == "assistant"), "")
        last_user = next((text(m) for m in reversed(history) if m["role"] == "user"), "")
        if "셔틀 좌석 예약을 도와드릴게요" not in last_bot or not last_user:
            return message
        only_name = re.fullmatch(r"\s*(?:제\s*이름은\s*)?([가-힣]{2,4}?)(?:입니다|이에요|예요)?[.!~\s]*", message)
        extra = f"이름은 {only_name.group(1)}입니다" if only_name else message
        return f"{last_user} {extra}"

    def answer_offline(self, message: str, today: date,
                       history: Optional[List[dict]] = None) -> Tuple[bool, str, List[str], List[str]]:
        """오프라인 경로: 도구 키워드가 맞으면 도구 결과, 아니면 지식베이스 발췌."""
        merged = self.merge_booking_followup(message, history)
        if merged != message:
            booking = self._offline_booking(merged)
            if booking:
                return True, booking[0], [], [booking[1]]
        # 요금·셔틀·연락처처럼 '정확한 값' 질문은 지식베이스 발췌보다 도구 결과를 우선합니다.
        tool_out, used = self._offline_tools(message, today)
        if tool_out:
            return True, "\n".join(tool_out), [], used
        ok, body, sources = self._offline_extract(message)
        return ok, body, sources, ["search_knowledge"]

    # ---------- 온라인 경로 ----------
    def _get_agent(self, llm):
        """도구 호출 에이전트를 처음 한 번만 만듭니다 (그래프 컴파일 비용 절약)."""
        if self._agent is None:
            from langchain.agents import create_agent

            # LangChain 1.x create_agent: LLM 이 도구 6개 중 필요한 것을 골라 부르고, 결과를 보고 답을 씁니다 (ReAct 루프).
            self._agent = create_agent(llm, ALL_TOOLS, system_prompt=SYSTEM_PROMPT)
        return self._agent

    def answer_online(self, llm, message: str, history: List[dict], today: date):
        """LLM 도구 호출 에이전트로 답합니다.

        Returns:
            (answered, 본문, 근거 목록, 사용한 도구 이름 목록)
        """
        agent = self._get_agent(llm)
        # 최근 대화를 Human/AI 메시지로 바꿔 넣어 "그럼 2인실은요?" 같은 이어지는 질문을 이해하게 합니다.
        msgs = []
        for m in history[-6:]:  # 최근 대화 6개만 넘겨 토큰을 아낍니다.
            msgs.append(HumanMessage(m["text"]) if m["role"] == "user" else AIMessage(m["text"]))
        # 오늘 날짜를 함께 넘겨야 '지금 셔틀', '환불 아직 되나요' 같은 질문을 기준일에 맞춰 판단합니다.
        msgs.append(HumanMessage(f"(오늘 날짜: {today.isoformat()})\n{message}"))
        result = agent.invoke({"messages": msgs})
        # 어떤 도구를 불렀는지 기록 → UI trace 와 리포트에 보여 줄 근거
        used = [tc["name"] for m in result["messages"] for tc in (getattr(m, "tool_calls", None) or [])]
        text = self.clean(message_text(result["messages"][-1]))  # 사고(thinking) 블록 제외
        # 모델이 '[모름]'을 내면 답하지 못한 것으로 보고, wrap() 이 사무실 안내 문구로 바꿉니다.
        answered = bool(text) and UNKNOWN_MARK not in text
        return answered, text, [], used

    # ---------- 진입점 ----------
    def respond(self, message: str, sender_key: str = "demo", now: Optional[datetime] = None,
                closing: bool = False, upset: bool = False, strict: bool = False,
                force_rules: bool = False) -> InquiryAnswer:
        """문의 한 건에 대한 최종 답장을 만듭니다.

        Args:
            closing: 대화를 끝내는 인사라 마무리 문구로 답할지
            upset: 분류 에이전트가 '부정(불만)'으로 판단했는지. 오프라인에서는 발췌 답변 대신
                   사과 + 담당자 연락 안내로 답합니다 (엉뚱한 발췌가 불만을 키운 사례가 있었음).
            strict: True 면 LLM 오류를 삼키지 않고 그대로 올립니다. LangGraph 파이프라인(13주차)이
                    오류를 받아 '재시도 → 규칙 모드 대체 → 기본 응답' 폴백을 직접 고르기 위해 씁니다.
            force_rules: True 면 LLM 이 있어도 규칙(오프라인) 경로로 답합니다 (폴백 경로).
        """
        now = now or datetime.now()
        # 60분 안에 이미 답장했으면 첫 인사를 생략합니다 (같은 인사가 반복되면 스팸처럼 보임).
        first_reply = not self.store.replied_within(sender_key, OPENING_WINDOW, now)
        # 같은 발신자의 최근 24시간 대화 (이어지는 질문 이해용)
        history = self.store.recent(sender_key, now)
        llm = None if force_rules else get_llm()
        path = "llm" if llm is not None else ("rules(fallback)" if force_rules else "rules")
        if closing:
            answered, body, sources, used = True, "", [], []
        # 오프라인에서 불만 문의는 발췌 대신 정해진 사과 문구 + 담당자 연결 (LLM 모드는 프롬프트 규칙으로 공감 후 답변)
        elif upset and llm is None:
            answered, body, sources, used = True, APOLOGY, [], ["escalate_to_staff"]
        else:
            try:
                if llm is None:
                    answered, body, sources, used = self.answer_offline(message, now.date(), history)
                else:
                    maybe_fail("inquiry")  # 13주차 3교시: 장애 시뮬레이션 스위치가 켜져 있으면 여기서 예외
                    answered, body, sources, used = self.answer_online(llm, message, history, now.date())
            except Exception as exc:  # LLM 오류·시간 초과 → v0 와 같이 사무실 안내로 대체
                if strict:
                    raise
                logger.error("응답 생성 실패 → 사무실 안내로 대체: %s", exc)
                answered, body, sources, used, path = False, "", [], [], "default"
        # 템플릿 적용: (첫 인사) + 본문 또는 사무실 안내 + 맺음말/마무리 인사
        reply = self.wrap(body, answered, first_reply, closing)
        # 문의와 답장을 모두 기억해 다음 질문의 맥락과 '첫 인사 생략' 판단에 씁니다.
        self.store.add(sender_key, "user", message, now)
        self.store.add(sender_key, "assistant", reply, now)
        return InquiryAnswer(answered=answered, body=body, reply=reply, sources=sources, tools_used=used,
                             first_reply=first_reply, closing=closing, path=path)

    def execute(self, request: AgentRequest) -> AgentResponse:
        """운영자 명령 경로의 진입점 (예: '외부숙소 2인실 요금 알려줘')."""
        p = request.parameters
        ans = self.respond(p.get("message") or p.get("query", ""), p.get("sender_key", "operator"))
        return AgentResponse(status="success", agent_name=self.name, data=ans.model_dump(),
                             message=ans.reply if ans.answered else "근거가 없어 사무실 안내로 답했습니다.")
