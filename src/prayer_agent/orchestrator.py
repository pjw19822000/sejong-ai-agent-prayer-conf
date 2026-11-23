"""오케스트레이터: 레지스트리에 등록된 전문 에이전트들을 묶어 두 가지 흐름을 처리합니다.

1) handle_incoming()  - 문자/카톡 문의가 들어왔을 때 (자동 응대 파이프라인)
     필터(guard) → 분류(classifier) → 응대(inquiry, RAG+도구) → 담당자 알림(필요 시) → 발송함
2) run()              - 운영자가 자연어로 일을 시킬 때 (Supervisor 계획 → 순차 실행 → 요약)
     예: "이번 주 문의 리포트 만들고, 외부숙소 미입금자에게 안내 보내줘"

13장 Agent13 의 Orchestrator / Supervisor(TaskPlan) 구조를 따랐고,
LLM 이 없으면 키워드 기반 계획으로 내려갑니다 (같은 TaskPlan 스키마).
※ 12~13주차 남은 강의 내용(예: 병렬 실행, 고급 Supervisor)은 이 파일의 plan()/run() 만 바꾸면
   나머지 에이전트를 건드리지 않고 반영할 수 있게 나눠 두었습니다.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import PromptTemplate

from .agents.base import AgentRegistry
from .agents.classifier import ClassifierAgent
from .agents.inquiry import InquiryAgent
from .agents.promo import PromoAgent
from .agents.reminder import ReminderAgent
from .agents.report import ReportAgent
from .config import setup_logging
from .guard import check_message
from .llm import get_llm
from .memory import ConversationStore, sender_key
from .outbox import queue_message
from .schemas import AgentRequest, AgentResponse, Task, TaskPlan

logger = logging.getLogger("prayer_agent.orchestrator")

# Supervisor 프롬프트 (13장 supervisor_prompt 를 운영 업무에 맞게 수정)
SUPERVISOR_TEMPLATE = """당신은 '2027 기도 컨퍼런스' 운영 에이전트 팀의 Supervisor 입니다.
운영자의 요청을 분석해 어떤 에이전트에게 어떤 작업을 맡길지 계획하세요.

[사용 가능한 에이전트]
{agents}

[운영자 요청]
{query}

[규칙]
- 꼭 필요한 에이전트만, 의존성 순서대로 나열하세요 (예: 리포트를 보고 안내문을 쓰면 report → reminder)
- 참석자의 질문 자체에 답하는 일은 inquiry 에게 맡기세요
- 처리할 수 없는 요청이면 tasks 를 비워 두고 reasoning 에 이유를 쓰세요

{format_instructions}
"""


def build_registry(store: Optional[ConversationStore] = None) -> AgentRegistry:
    """전문 에이전트 5개를 등록한 레지스트리를 만듭니다."""
    registry = AgentRegistry()
    # 등록 순서는 화면 표시 순서일 뿐이고, 라우팅은 키워드 점수/Supervisor 계획으로 정해집니다.
    # 문의 응대 에이전트에만 대화 메모리(store)를 넘깁니다 — 다른 에이전트는 대화 맥락이 필요 없습니다.
    registry.register(InquiryAgent(store))
    registry.register(ClassifierAgent())
    registry.register(ReportAgent())
    registry.register(ReminderAgent())
    registry.register(PromoAgent())
    return registry


class Orchestrator:
    """운영 에이전트 시스템의 중앙 조정자."""

    def __init__(self):
        """로깅을 켜고, 대화 메모리를 공유하는 레지스트리와 Supervisor 파서를 준비합니다."""
        setup_logging()
        # 대화 메모리는 오케스트레이터가 하나만 만들어 응대 에이전트와 공유합니다 (발신자별 24시간 기록).
        self.store = ConversationStore()
        self.registry = build_registry(self.store)
        self.parser = PydanticOutputParser(pydantic_object=TaskPlan)

    # ------------------------------------------------------------------
    # 1) 들어온 문의 자동 응대
    # ------------------------------------------------------------------
    def handle_incoming(self, channel: str, sender: str, message: str, now: Optional[datetime] = None,
                        blocked: bool = False, paused: bool = False) -> Dict:
        """문의 한 건을 처리하고 단계별 기록(trace)을 돌려줍니다. UI 는 이 trace 를 그대로 보여 줍니다."""
        now = now or datetime.now()
        # 발신자 번호는 바로 해시로 바꿔 쓰고, 원래 번호는 어디에도 저장하지 않습니다.
        key = sender_key(channel, sender)
        trace: List[Dict] = []
        start = time.perf_counter()
        logger.info("수신 [%s] %s: %s", channel, key, message[:40])

        # 1단계: 규칙 필터 (LLM 호출 전)
        g = check_message(message, blocked=blocked, paused=paused)
        trace.append({"step": "1. 필터", "result": "통과" if g.allowed else f"건너뜀 - {g.skip_reason}"})
        if not g.allowed:
            return {"status": "skipped", "reason": g.skip_reason, "trace": trace, "reply": None}

        # 2단계: 분류
        cls = self.registry.get("classifier").classify(message)
        trace.append({"step": "2. 분류", "result": cls.model_dump()})
        # 최근 24시간 안에 우리가 답한 적이 있는지 → 마무리 인사에 답할지 판단하는 기준
        recent = self.store.replied_within(key, timedelta(hours=24), now)
        if not cls.is_relevant and not (cls.is_closing and recent):
            trace.append({"step": "3. 응대", "result": "행사와 무관한 메시지라 답장하지 않음"})
            return {"status": "skipped", "reason": "행사무관", "trace": trace, "reply": None}
        if cls.is_closing and not recent:
            # 우리가 답한 적 없는 사람의 '감사합니다'는 다른 대화의 인사일 수 있어 답하지 않습니다 (v0 규칙과 동일).
            trace.append({"step": "3. 응대", "result": "최근 24시간 대화가 없는 인사라 답장하지 않음"})
            return {"status": "skipped", "reason": "이력 없는 인사", "trace": trace, "reply": None}

        # 3단계: 응대 (마무리 인사는 최근 24시간 안에 답장한 대화일 때만 마무리 문구로)
        answer = self.registry.get("inquiry").respond(message, key, now, closing=cls.is_closing and recent,
                                                      upset=cls.sentiment == "부정")
        trace.append({"step": "3. 응대", "result": {"answered": answer.answered, "tools": answer.tools_used,
                                                     "sources": answer.sources}})

        # 4단계: 담당자 알림 (긴급·불만·미답변) - 사람에게 넘길 일을 놓치지 않도록
        if cls.needs_human or not answer.answered:
            # 알림 사유 우선순위: 긴급 > 불만 > 미답변 > 기타 담당자 확인
            why = "긴급" if cls.urgency == "높음" else ("불만" if cls.sentiment == "부정" else
                                                     ("미답변" if not answer.answered else "담당자 확인"))
            queue_message("담당자(운영팀)", "admin", f"[{why}] {key} ({channel}) : {message}", kind="staff_alert",
                          meta={"category": cls.category})
            trace.append({"step": "4. 담당자 알림", "result": f"{why} → 운영팀 알림(모의)"})
        else:
            trace.append({"step": "4. 담당자 알림", "result": "필요 없음"})

        # 5단계: 발송함 (실제 발송은 기존 MacroDroid 파이프라인 담당)
        queue_message(key, channel, answer.reply, kind="auto_reply", meta={"category": cls.category})
        trace.append({"step": "5. 발송", "result": "발송함에 기록(모의) - 실제 발송은 MacroDroid 파이프라인"})
        logger.info("처리 완료 %.2f초", time.perf_counter() - start)
        return {"status": "replied", "reply": answer.reply, "classification": cls.model_dump(),
                "answer": answer.model_dump(), "trace": trace}

    # ------------------------------------------------------------------
    # 2) 운영자 명령 처리 (Supervisor)
    # ------------------------------------------------------------------
    def plan_by_rules(self, query: str) -> TaskPlan:
        """키워드가 질문에 처음 나오는 위치 순서대로 작업을 나열합니다 (오프라인 Supervisor)."""
        # 각 에이전트 키워드가 요청 문장에 처음 나오는 위치를 찾아, 앞에 나온 것부터 실행합니다.
        # 예) "리포트 만들고 리마인더 보내줘" → report(위치 0) → reminder(위치 8)
        hits = []
        for agent in self.registry.agents.values():
            if agent.name == "classifier":
                continue  # 분류는 문의 파이프라인 안에서만 씁니다.
            positions = [query.find(k) for k in agent.keywords if k in query]
            if positions:
                hits.append((min(positions), agent))
        hits.sort(key=lambda x: x[0])
        if not hits:  # 아무 키워드도 없으면 행사 질문으로 보고 문의 응대 에이전트에게 맡깁니다.
            hits = [(0, self.registry.get("inquiry"))]
        return TaskPlan(reasoning="키워드 기반 계획(오프라인 모드): 요청에 나온 순서대로 에이전트를 배정했습니다.",
                        execution_mode="순차 실행",
                        tasks=[Task(agent=a.name, task=query) for _, a in hits])

    def plan(self, query: str) -> TaskPlan:
        """LLM Supervisor 로 계획을 세우고, 실패하면 키워드 계획으로 대체합니다."""
        llm = get_llm()
        if llm is None:
            return self.plan_by_rules(query)
        try:
            # 레지스트리 목록으로 '사용 가능한 에이전트' 칸을 채웁니다 → 에이전트를 추가해도 프롬프트 수정 불필요
            agents = "\n".join(f"- {n}: {d}" for n, d in self.registry.list_agents() if n != "classifier")
            prompt = PromptTemplate.from_template(
                SUPERVISOR_TEMPLATE, partial_variables={"format_instructions": self.parser.get_format_instructions()})
            plan = (prompt | llm | self.parser).invoke({"query": query, "agents": agents})
            # LLM 이 없는 에이전트 이름을 만들어 내는 경우를 걸러 냅니다 (트러블슈팅 #8).
            plan.tasks = [t for t in plan.tasks if self.registry.get(t.agent)]
            return plan if plan.tasks else self.plan_by_rules(query)
        except Exception as exc:
            logger.warning("Supervisor 계획 실패 → 키워드 계획: %s", exc)
            return self.plan_by_rules(query)

    def run(self, query: str, params: Optional[dict] = None) -> Dict:
        """운영자 요청을 계획 → 순차 실행 → 요약까지 처리합니다."""
        params = params or {}
        plan = self.plan(query)
        logger.info("계획: %s", [t.agent for t in plan.tasks])
        results: List[AgentResponse] = []
        context: dict = {}
        # 계획 순서대로 실행하며, 앞 에이전트 결과(data)를 context 로 다음 에이전트에 넘깁니다.
        for t in plan.tasks:
            agent = self.registry.get(t.agent)
            req = AgentRequest(agent_name=t.agent, parameters={"query": t.task, "message": t.task, **params},
                               context=context or None)
            res = agent.run(req)
            results.append(res)
            context[t.agent] = res.data  # 다음 에이전트가 앞 결과를 참고할 수 있게 넘깁니다.
        ok = sum(r.status == "success" for r in results)
        summary = f"{len(results)}개 작업 중 {ok}개 완료: " + " / ".join(f"[{r.agent_name}] {r.message[:60]}" for r in results)
        return {"plan": plan, "results": results, "summary": summary}
