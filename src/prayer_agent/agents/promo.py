"""홍보 문구 에이전트 (+ 선택: 안내 음성 TTS).

5~6주차(쇼츠 대본·음성) 내용을 행사 홍보에 적용했습니다.
문자·카카오톡 채널·SNS 용 문구를 채널 길이에 맞게 만들고, 원하면 gTTS 로 안내 음성 mp3 를 만듭니다.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from langchain_core.prompts import PromptTemplate

from ..config import OUTPUT_DIR
from ..llm import get_llm, message_text
from ..schemas import AgentRequest, AgentResponse
from ..tools import event_info
from .base import BaseAgent

logger = logging.getLogger("prayer_agent.promo")

CHANNEL_LIMITS = {"문자": 90, "카카오톡": 300, "SNS": 400}  # 문자 90자는 SMS 단문 기준(한글 45자가 아닌 넉넉한 기준)

PROMO_TEMPLATE = """'2027 기도 컨퍼런스' {channel} 홍보 문구를 쓰세요.
[행사 정보 - 이 안의 내용만 사용] {facts}
[대상] {audience}
[규칙] {limit}자 이내, 행사 주제를 살려 따뜻하게, 사실에 없는 혜택·숫자는 쓰지 말 것. 본문만 출력."""


class PromoAgent(BaseAgent):
    """홍보 문구·안내 음성 에이전트."""

    def __init__(self):
        """홍보 에이전트는 상태가 없어 이름·설명·키워드만 등록합니다."""
        super().__init__("promo", "홍보 문구·안내 음성(TTS) 생성", ["홍보", "광고 문구", "포스터", "음성", "TTS", "초대"])

    def write(self, channel: str = "카카오톡", audience: str = "전국 교회 성도") -> str:
        """채널 길이에 맞는 홍보 문구를 만듭니다.

        Args:
            channel: '문자' / '카카오톡' / 'SNS'
            audience: 대상 (프롬프트에 넣어 어조를 맞춤)
        """
        o = event_info()["overview"]
        # 사실 목록을 프롬프트에 직접 넣어 '없는 혜택'을 지어내지 않게 합니다.
        # 행사 정보를 한 줄 '사실 블록'으로 만들어 프롬프트에 넣습니다. 모델은 이 안의 정보만 쓰도록 지시받습니다.
        facts = f"{o['name']} / 주제 {o['theme']} / {o['dates']} / {o['venue']} / {o['fee']} / 단체 신청 마감 7/19"
        # 채널별 글자 수 제한 (모르는 채널은 카카오톡 기준 300자)
        limit = CHANNEL_LIMITS.get(channel, 300)
        # ※ Claude(claude-sonnet-5-5)는 온도를 바꿀 수 없어 이 값이 무시되고, 모델 기본값으로 생성됩니다.
        llm = get_llm(temperature=0.7)  # 홍보 문구는 다양성이 필요해 온도를 높입니다.
        if llm is not None:
            try:
                out = (PromptTemplate.from_template(PROMO_TEMPLATE) | llm).invoke(
                    dict(channel=channel, facts=facts, audience=audience, limit=limit))
                # 모델이 제한을 조금 넘길 수 있어 +40자까지는 허용하고 그 이상은 자릅니다.
                return message_text(out)[: limit + 40]
            except Exception as exc:
                logger.warning("홍보 문구 LLM 실패 → 템플릿: %s", exc)
        # 오프라인 템플릿: 행사명·주제·일시·장소·등록비·마감만 한 줄로 묶습니다.
        # 오프라인 템플릿: 행사 이름·주제·일정·장소·등록비·마감을 한 문장으로
        text = (f"[{o['name']}] \"{o['theme']}\" {o['dates']}, {o['venue'].split(',')[0]}. "
                f"{o['fee']}! 단체 신청은 7/19까지입니다.")
        return text[:limit]

    @staticmethod
    def to_speech(text: str) -> Optional[str]:
        """gTTS 로 mp3 를 만듭니다. 네트워크가 없으면 None."""
        try:
            from gtts import gTTS

            path = OUTPUT_DIR / f"promo_{datetime.now():%Y%m%d_%H%M%S}.mp3"
            path.parent.mkdir(parents=True, exist_ok=True)
            gTTS(text=text, lang="ko").save(str(path))
            return str(path)
        except Exception as exc:
            logger.error("TTS 생성 실패: %s", exc)
            return None

    def execute(self, request: AgentRequest) -> AgentResponse:
        """요청 문장에서 채널과 음성 여부를 읽어 문구(와 mp3)를 만듭니다."""
        q = request.parameters.get("query", "")
        # 운영자 명령 문장에서 채널을 추정합니다 (말이 없으면 카카오톡).
        channel = "문자" if "문자" in q else ("SNS" if "SNS" in q or "인스타" in q else "카카오톡")
        text = self.write(channel)
        audio = self.to_speech(text) if ("음성" in q or "TTS" in q) else None
        return AgentResponse(status="success", agent_name=self.name, data={"channel": channel, "text": text, "audio": audio},
                             message=f"[{channel}] {text}")
