"""오케스트레이터: 레지스트리에 등록된 전문 에이전트들을 묶어 두 가지 흐름을 처리합니다.

1) handle_incoming()  - 문자/카톡 문의가 들어왔을 때 (자동 응대 파이프라인)
     필터(guard) → 분류(classifier) → 응대(inquiry, RAG+도구) → 담당자 알림(필요 시) → 발송함
2) run()              - 운영자가 자연어로 일을 시킬 때 (Supervisor 계획 → 순차 실행 → 요약)
     예: "이번 주 문의 리포트 만들고, 외부숙소 미입금자에게 안내 보내줘"

13장 Agent13 의 Orchestrator / Supervisor(TaskPlan) 구조를 따랐고,
LLM 이 없으면 키워드 기반 계획으로 내려갑니다 (같은 TaskPlan 스키마).
※ 12~13주차 반영: 1) 의 흐름은 graph.py 의 LangGraph StateGraph(조건부 분기·재시도·폴백·다국어)로 옮겼고,
   2) 는 13장 Supervisor(계획→순차 실행→요약) 구조를 유지합니다.
"""

from __future__ import annotations

import logging
from datetime import datetime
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
from .graph import build_inquiry_graph, run_inquiry_graph
from .llm import get_llm
from .memory import ConversationStore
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
        # 13주차 2교시: 문의 자동응대 흐름을 LangGraph 그래프로 컴파일해 둡니다 (한 번만).
        self.graph = build_inquiry_graph(self)

    # ------------------------------------------------------------------
    # 1) 들어온 문의 자동 응대
    # ------------------------------------------------------------------
    def handle_incoming(self, channel: str, sender: str, message: str, now: Optional[datetime] = None,
                        blocked: bool = False, paused: bool = False) -> Dict:
        """문의 한 건을 처리하고 단계별 기록(trace)을 돌려줍니다. UI 는 이 trace 를 그대로 보여 줍니다.

        13주차 2교시부터는 if 문 대신 LangGraph StateGraph(graph.py)로 실행합니다:
        필터 → 언어 감지 → 분류 → 응대(재시도·폴백) → 품질 검사 → 다국어 응답 → 담당자 알림 → 발송함
        """
        # 발신자 번호는 그래프 안에서 바로 해시로 바꿔 쓰고, 원래 번호는 어디에도 저장하지 않습니다.
        logger.info("수신 [%s] %s", channel, message[:40])
        return run_inquiry_graph(self.graph, self, channel, sender, message, now=now, blocked=blocked, paused=paused)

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
            # LLM 이 처음부터 작업을 비워 두었다면 '처리할 수 없는 요청'이라는 판단이므로 그대로 돌려줍니다.
            # (14주차: 예전에는 이 경우도 키워드 계획으로 바꿔 문의 응대에 억지로 맡겼습니다 → 트러블슈팅 #19)
            if not plan.tasks:
                logger.info("Supervisor: 처리할 수 없는 요청으로 판단 — %s", plan.reasoning)
                return plan
            # LLM 이 없는 에이전트 이름을 만들어 내는 경우를 걸러 냅니다 (트러블슈팅 #8).
            plan.tasks = [t for t in plan.tasks if self.registry.get(t.agent)]
            return plan if plan.tasks else self.plan_by_rules(query)
        except Exception as exc:
            logger.warning("Supervisor 계획 실패 → 키워드 계획: %s", exc)
            return self.plan_by_rules(query)

    def run(self, query: str, params: Optional[dict] = None, plan: Optional[TaskPlan] = None) -> Dict:
        """운영자 요청을 계획 → 순차 실행 → 요약까지 처리합니다.
        plan 을 넘기면 계획을 다시 세우지 않습니다 (화면에서 '계획 수립 중 → 실행 중' 상태를 나눠 보여 줄 때 사용)."""
        params = params or {}
        plan = plan or self.plan(query)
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
        if not plan.tasks:
            return {"plan": plan, "results": [], "summary": "처리할 수 없는 요청이라 실행한 작업이 없습니다. (판단 근거는 위 계획에 있습니다)"}
        summary = f"{len(results)}개 작업 중 {ok}개 완료: " + " / ".join(f"[{r.agent_name}] {r.message[:60]}" for r in results)
        return {"plan": plan, "results": results, "summary": summary}
