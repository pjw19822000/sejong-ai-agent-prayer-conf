"""발신자별 대화 기록(단기 메모리).

v0 시스템이 D1 logs 테이블에서 '같은 발신자의 최근 24시간 대화'를 꺼내 쓰던 것을
12장 ConversationSession 처럼 파이썬 객체로 단순화했습니다.
발신자 번호는 그대로 저장하지 않고 해시 + 끝 4자리만 씁니다 (개인정보 최소화).
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Dict, List, Optional

HISTORY_WINDOW = timedelta(hours=24)  # LLM 에 넘길 대화 범위
OPENING_WINDOW = timedelta(minutes=60)  # 이 시간 안에 답장했으면 첫 인사 생략


def sender_key(channel: str, sender: str) -> str:
    """채널+발신자를 SHA-256 으로 해시해 앞 12자리만 키로 씁니다."""
    # 채널을 함께 넣어 같은 번호라도 문자/카톡 대화를 따로 기억합니다. 끝 4자리는 운영자가 알아보기 위한 최소 정보.
    digest = hashlib.sha256(f"{channel}:{sender}".encode()).hexdigest()[:12]
    return f"{digest}…{sender[-4:]}"


class ConversationStore:
    """메모리 기반 대화 저장소 (시연용; 운영은 DB 로 교체 가능)."""

    def __init__(self):
        """발신자 키 → 메시지 목록 사전."""
        # {발신자 키: [{time, role(user/assistant), text}, ...]} — 메모리에만 두고 파일에는 저장하지 않음
        self._data: Dict[str, List[dict]] = {}

    def add(self, key: str, role: str, text: str, when: Optional[datetime] = None) -> None:
        """메시지 한 개를 기록합니다. role 은 'user' 또는 'assistant'."""
        self._data.setdefault(key, []).append({"time": when or datetime.now(), "role": role, "text": text})

    def recent(self, key: str, now: Optional[datetime] = None) -> List[dict]:
        """최근 24시간 대화만 돌려줍니다."""
        now = now or datetime.now()
        # now 를 인자로 받는 이유: 시뮬레이션 날짜(?date=)와 테스트에서 시간을 마음대로 정하기 위해
        return [m for m in self._data.get(key, []) if now - m["time"] <= HISTORY_WINDOW]

    def last_reply_time(self, key: str) -> Optional[datetime]:
        """이 발신자에게 마지막으로 답장한 시각 (없으면 None)."""
        # 우리가 보낸 답장(assistant)만 봅니다. 상대가 보낸 메시지는 '답장한 적'에 포함되지 않습니다.
        replies = [m["time"] for m in self._data.get(key, []) if m["role"] == "assistant"]
        return max(replies) if replies else None

    def replied_within(self, key: str, window: timedelta, now: Optional[datetime] = None) -> bool:
        """주어진 시간 창 안에 답장한 적이 있는지 (첫 인사 생략·마무리 인사 판단에 사용)."""
        last = self.last_reply_time(key)
        return last is not None and (now or datetime.now()) - last <= window

    def clear(self) -> None:
        """시연 초기화용."""
        self._data.clear()
