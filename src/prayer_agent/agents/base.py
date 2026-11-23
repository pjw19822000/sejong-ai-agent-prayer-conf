"""13장 Agent13 의 BaseAgent / AgentRegistry 를 이 프로젝트용으로 옮긴 모듈.

달라진 점
- execute() 를 감싸는 run() 을 두어 모든 에이전트의 예외 처리·소요 시간 로깅을 한곳에서 합니다.
  (각 에이전트마다 try/except 를 반복하지 않기 위해)
- route() 는 키워드가 '가장 많이' 맞는 에이전트를 고릅니다.
  수업 코드처럼 '처음 맞는 것'을 고르면 등록 순서에 따라 결과가 바뀌는 문제가 있었습니다.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Tuple

from ..schemas import AgentRequest, AgentResponse

logger = logging.getLogger("prayer_agent.agents")


class BaseAgent(ABC):
    """모든 전문 에이전트의 부모 클래스."""

    def __init__(self, name: str, description: str, keywords: List[str]):
        """Args:
            name: 레지스트리에서 부를 이름 (예: 'report')
            description: Supervisor 프롬프트와 UI 에 보여 줄 한 줄 설명
            keywords: 오프라인 라우팅에 쓰는 키워드 목록
        """
        self.name = name
        self.description = description
        self.keywords = keywords

    @abstractmethod
    def execute(self, request: AgentRequest) -> AgentResponse:
        """실제 작업. 하위 클래스가 구현합니다."""

    def match_score(self, query: str) -> int:
        """질문에 들어 있는 이 에이전트 키워드 개수 (라우팅 점수)."""
        # 질문에 들어 있는 키워드 개수 = 점수 (오프라인 라우팅·Supervisor 대체 계획에 사용)
        return sum(1 for k in self.keywords if k in query)

    def run(self, request: AgentRequest) -> AgentResponse:
        """execute() 를 안전하게 실행합니다: 예외를 잡아 failed 응답으로 바꾸고 소요 시간을 남깁니다."""
        # perf_counter: 소요 시간 측정용 고정밀 시계 (로그에 에이전트별 처리 시간을 남김)
        start = time.perf_counter()
        try:
            response = self.execute(request)
            logger.info("[%s] 완료 (%.2f초) status=%s", self.name, time.perf_counter() - start, response.status)
            return response
        except Exception as exc:  # 한 에이전트의 오류가 전체 파이프라인을 멈추지 않게 합니다.
            logger.exception("[%s] 실행 오류", self.name)
            return AgentResponse(status="failed", agent_name=self.name, data=None,
                                 message="작업 중 오류가 발생했습니다.", error=str(exc))


class AgentRegistry:
    """에이전트를 이름으로 등록·조회·라우팅하는 레지스트리."""

    def __init__(self):
        """이름 → 에이전트 객체 사전을 만듭니다."""
        self.agents: Dict[str, BaseAgent] = {}

    def register(self, agent: BaseAgent) -> None:
        """에이전트를 등록합니다. 같은 이름이면 새 객체로 교체됩니다."""
        self.agents[agent.name] = agent
        logger.info("등록: %s - %s", agent.name, agent.description)

    def get(self, name: str) -> Optional[BaseAgent]:
        """이름으로 에이전트를 찾습니다. 없으면 None."""
        return self.agents.get(name)

    def route(self, query: str) -> Optional[BaseAgent]:
        """키워드 점수가 가장 높은 에이전트를 고릅니다. 하나도 안 맞으면 None."""
        scored = [(a.match_score(query), a) for a in self.agents.values()]
        # 점수가 같으면 먼저 등록된 에이전트가 선택되고, 0점이면 아무도 맞지 않은 것으로 봅니다.
        best_score, best = max(scored, key=lambda x: x[0], default=(0, None))
        return best if best_score > 0 else None

    def list_agents(self) -> List[Tuple[str, str]]:
        """(이름, 설명) 목록. Supervisor 프롬프트의 '사용 가능한 에이전트' 칸에 들어갑니다."""
        return [(a.name, a.description) for a in self.agents.values()]
