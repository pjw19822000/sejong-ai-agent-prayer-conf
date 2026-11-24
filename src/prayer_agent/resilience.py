"""13주차 3교시: 에러 처리와 폴백(Fallback) 전략.

수업의 safe_execute(agent, request, fallback) 를 이 프로젝트에 맞게 세 단계로 나눴습니다.
  1) 재시도(Retry)       : 일시적인 API 오류·시간 초과는 잠깐 쉬었다가 한 번 더
  2) 대체 경로(Fallback) : 그래도 실패하면 LLM 없이 도는 규칙(오프라인) 모드로 답
  3) 기본 응답(Default)  : 규칙 모드도 실패하면 사무실 안내 + 담당자 알림 (사용자는 항상 답을 받음)

장애 시뮬레이션: 실제 서비스에서 5~10% 요청은 실패한다는 수업 내용을 시연·테스트하려고,
스위치를 켜면 지정한 단계에서 일부러 예외를 냅니다 (화면 사이드바 또는 환경 변수 SIMULATE_FAILURE).
"""

from __future__ import annotations

import logging
import os
import time
from typing import Callable, Optional, TypeVar

logger = logging.getLogger("prayer_agent.resilience")
T = TypeVar("T")


class SimulatedFailure(RuntimeError):
    """장애 시뮬레이션이 일부러 낸 오류 (API 타임아웃을 흉내 냄)."""


# 단계 이름 → 남은 실패 횟수. -1 이면 끌 때까지 계속 실패.
_FAULTS: dict = {}


def set_fault(stage: str, times: int = -1) -> None:
    """stage 단계(예: 'inquiry', 'translate')를 times 번 실패하게 만듭니다. times=0 이면 끕니다."""
    if times == 0:
        _FAULTS.pop(stage, None)
    else:
        _FAULTS[stage] = times


def clear_faults() -> None:
    """모든 장애 시뮬레이션을 끕니다."""
    _FAULTS.clear()


def fault_active(stage: str) -> bool:
    """지금 stage 단계에 장애 시뮬레이션이 켜져 있는지."""
    env = os.getenv("SIMULATE_FAILURE", "")
    return stage in _FAULTS or stage in {s.strip() for s in env.split(",") if s.strip()}


def maybe_fail(stage: str) -> None:
    """장애 시뮬레이션이 켜져 있으면 예외를 냅니다. 꺼져 있으면 아무 일도 하지 않습니다."""
    if not fault_active(stage):
        return
    left = _FAULTS.get(stage, -1)
    if left > 0:  # 정해진 횟수만큼만 실패 (예: 1번 실패 → 재시도에서 성공하는 장면)
        _FAULTS[stage] = left - 1
        if _FAULTS[stage] == 0:
            _FAULTS.pop(stage)
    raise SimulatedFailure(f"[장애 시뮬레이션] {stage} 단계 API 시간 초과")


def with_retry(fn: Callable[[], T], attempts: int = 2, backoff: float = 0.8, label: str = "") -> T:
    """fn 을 최대 attempts 번 실행합니다. 마지막 시도도 실패하면 예외를 그대로 올립니다.

    재시도 사이에는 backoff, 2*backoff … 초 쉬어 API 에 부담을 줄입니다(지수 백오프).
    """
    last: Optional[Exception] = None
    for i in range(1, attempts + 1):
        try:
            return fn()
        except Exception as exc:  # 어떤 오류든 재시도 대상 (입력 오류는 호출한 쪽에서 미리 거름)
            last = exc
            logger.warning("%s 실패 (%d/%d): %s", label or getattr(fn, "__name__", "call"), i, attempts, exc)
            if i < attempts:
                time.sleep(backoff * (2 ** (i - 1)))
    raise last  # type: ignore[misc]
