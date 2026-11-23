"""참석자 맞춤 리마인더 에이전트: '조건 → 문구 생성 → 발송함' 순서로 먼저 연락합니다.

11주차(모닝콜 에이전트)의 '시간 조건 + 프로필 조건을 AND 로 평가 → 조건 충족 시 실행'을
행사 준비 일정(D-day)에 적용했습니다. v0 시스템은 '들어온 문의에 답만' 했다면,
이 에이전트는 상황을 보고 먼저 알리는 '능동형' 기능입니다.

안전 장치
- 발송 허용 시간(09~21시) 밖이면 아무것도 보내지 않습니다.
- 같은 사람·같은 규칙은 한 번만 보냅니다 (중복 방지 키).
- 실제 발송은 하지 않고 모의 발송함(outbox)에만 넣습니다.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Callable, List, Optional, Set

from langchain_core.prompts import PromptTemplate

from ..config import DATA_DIR, EVENT_START, REGISTRATION_DEADLINE
from ..llm import get_llm, message_text
from ..outbox import queue_message
from ..schemas import AgentRequest, AgentResponse, Attendee, Reminder
from ..tools import event_info
from .base import BaseAgent

logger = logging.getLogger("prayer_agent.reminder")
SEND_WINDOW = (time(9, 0), time(21, 0))  # 이른 아침·밤늦게 문자 보내지 않기


@dataclass
class Rule:
    """리마인더 규칙 하나. when(참석자, 남은 날) 이 True 면 template 으로 문구를 만듭니다."""

    rule_id: str
    title: str
    when: Callable[[Attendee, int, int], bool]  # (참석자, 행사까지 남은 날, 입금 마감까지 남은 날)
    facts: str  # LLM 에게 넘길 '사실' (이 안의 내용만 쓰게 합니다)
    template: str  # 오프라인 문구 (facts 와 같은 내용)


def _fee(a: Attendee) -> str:
    """참석자 객실 유형의 요금을 '180,000원' 형식으로 돌려줍니다."""
    fee = event_info()["lodging_fee"].get(a.room_type or "", None)
    return f"{fee:,}원" if fee else "요금표 확인"


# 규칙 목록. 새 안내가 필요하면 Rule 하나만 추가하면 됩니다 (코드 수정 최소화).
# when 의 세 인자: a=참석자, d=행사까지 남은 날, dl=입금 마감까지 남은 날
RULES: List[Rule] = [
    # [입금 독촉] 외부숙소 신청 + 미입금 + 입금 마감(7/19) 일주일 전부터 마감일까지
    Rule("unpaid", "외부숙소 입금 안내",
         lambda a, d, dl: a.lodging == "외부숙소" and not a.paid and 0 <= dl <= 7,
         "외부숙소는 입금순으로 등록 완료되고 미입금 시 취소됩니다. 환불 신청은 7/19까지입니다.",
         "{name} {role}님, 외부숙소({room}) 입금이 아직 확인되지 않았습니다. 외부숙소는 입금순으로 등록이 완료되며 "
         "미입금 시 취소됩니다. 금액은 {fee}이며 마감은 7/19(월)입니다."),
    # [준비물] 모든 참석자, 행사 7일 전 하루
    Rule("d7_pack", "D-7 준비물 안내",
         lambda a, d, dl: d == 7,
         "침구류는 내부·외부숙소 모두 개인 지참. 집회장소 에어컨이 강해 얇은 긴팔 권장. 교재 '기도학교3' 현장 구입 15,000원.",
         "{name} {role}님, 기도 컨퍼런스가 일주일 남았습니다. 침구류는 개인 지참이고, 집회장소가 추우니 얇은 긴팔을 챙겨 주세요. "
         "교재(기도학교3)는 현장에서 15,000원에 구입하실 수 있습니다."),
    # [입실·셔틀] 외부숙소(목원대) 참석자, 행사 전날
    Rule("d1_external", "D-1 외부숙소 입실·셔틀 안내",
         lambda a, d, dl: d == 1 and a.lodging == "외부숙소",
         "외부숙소 입실은 8/2(월) 오후 3시부터 목원대 W관에서 등록. 8/2 16:30~18:00 목원대 정문에서 교회로 셔틀 수시 운행.",
         "{name} {role}님, 내일 외부숙소(목원대 W관) 입실은 오후 3시부터입니다. 오후 4시 30분~6시에 목원대 정문에서 교회로 가는 "
         "셔틀이 수시로 운행합니다."),
    # [방 배정] 내부숙소(교회) 참석자, 행사 전날
    Rule("d1_internal", "D-1 내부숙소 안내",
         lambda a, d, dl: d == 1 and a.lodging == "내부숙소",
         "내부숙소는 성별로 나눈 뒤 교회별 방 배정, 당일 등록처에서 안내. 침구류 개인 지참. 등록은 8/2 오후 3시부터 본관 2층 로비.",
         "{name} {role}님, 내일 오후 3시부터 본관 2층 로비에서 등록하시면 내부숙소 방을 안내해 드립니다. 침구류는 꼭 챙겨 주세요."),
    # [주차] 차량을 가져오는 참석자, 행사 전날 (주차 혼잡 문의가 많아 미리 알림)
    Rule("d1_car", "D-1 주차 안내",
         lambda a, d, dl: d == 1 and a.has_car,
         "교회 주차가 매우 혼잡. 외부숙소 이용자는 개인 차량 자제·셔틀 이용. 외부숙소 주차는 사전 등록 차량만 주차비 지원.",
         "{name} {role}님, 행사 기간 교회 주차가 매우 혼잡합니다. 가능하면 셔틀을 이용해 주시고, 외부숙소 주차는 사전 등록한 차량만 "
         "주차비가 지원됩니다."),
    # [돌봄방] 자녀 동반 참석자, 행사 전날
    Rule("d1_kids", "D-1 어린이 돌봄방 안내",
         lambda a, d, dl: d == 1 and a.with_children,
         "어린이 돌봄방은 본관 2층 예랑방, 미취학·초등학생 대상, 저녁 강의 시간에만 운영.",
         "{name} {role}님, 자녀와 함께 오시면 저녁 강의 시간에 본관 2층 예랑방(어린이 돌봄방)을 이용하실 수 있습니다."),
    # [체크인] 모든 참석자, 행사 당일 (발송 허용 시간 09시 이후)
    Rule("d0_checkin", "D-day 셀프 체크인 안내",
         lambda a, d, dl: d == 0,
         "등록은 8/2 오후 3시부터. 현장 셀프 체크인(교회등록처/목원대등록처)에서 이름·연락처 입력. 첫 강의 오후 7시.",
         "{name} {role}님, 오늘 오후 3시부터 등록이 시작됩니다. 현장 셀프 체크인에서 이름과 연락처를 입력해 주세요. 첫 강의는 오후 7시입니다."),
]

PERSONALIZE_TEMPLATE = """당신은 '2027 기도 컨퍼런스' 안내 담당입니다. 참석자에게 보낼 문자 한 통을 쓰세요.

[받는 사람] {name} {role}님 / 숙소: {lodging} / 객실: {room}
[안내 주제] {title}
[사실 - 이 안의 내용만 쓰세요] {facts} (외부숙소 객실 요금: {fee})

[규칙] 2~3문장, 따뜻하고 정중한 존댓말, 이모지 없음, 사실에 없는 날짜·금액·장소는 쓰지 말 것.
문자 본문만 출력하세요."""


class ReminderAgent(BaseAgent):
    """참석자 맞춤 리마인더 에이전트."""

    def __init__(self):
        """sent_keys 는 '참석자:규칙:날짜' 문자열 집합으로, 같은 날 같은 안내를 두 번 보내지 않게 합니다."""
        super().__init__("reminder", "참석자 맞춤 안내·리마인더(조건부 발송)",
                         ["리마인더", "알림", "안내 문자", "안내 보내", "미입금", "공지", "D-", "준비물", "입금 안내"])
        self.sent_keys: Set[str] = set()  # 중복 발송 방지

    @staticmethod
    def load_attendees() -> List[Attendee]:
        """예시 참석자 명단(data/sample_attendees.json)을 Attendee 객체 목록으로 읽습니다."""
        with open(DATA_DIR / "sample_attendees.json", encoding="utf-8") as f:
            return [Attendee(**a) for a in json.load(f)["attendees"]]

    @staticmethod
    def in_send_window(now: datetime) -> bool:
        """11주차 check_time_condition 과 같은 역할: 지금 보내도 되는 시간인지."""
        return SEND_WINDOW[0] <= now.time() <= SEND_WINDOW[1]

    def write_message(self, rule: Rule, a: Attendee) -> str:
        """LLM 으로 개인화 문구를 만들고, 실패하거나 오프라인이면 템플릿을 씁니다."""
        # 프롬프트와 템플릿이 같은 값 묶음을 쓰므로, LLM 실패 시에도 같은 정보가 들어간 문구가 나갑니다.
        values = dict(name=a.name, role=a.role, lodging=a.lodging, room=a.room_type or "-", fee=_fee(a),
                      title=rule.title, facts=rule.facts)
        llm = get_llm()
        if llm is not None:
            try:
                # 사실(facts)을 프롬프트에 넣고 '이 안의 내용만' 쓰게 해서 개인화하되 틀린 정보를 막습니다.
                out = (PromptTemplate.from_template(PERSONALIZE_TEMPLATE) | llm).invoke(values)
                return message_text(out)
            except Exception as exc:
                logger.warning("리마인더 문구 LLM 실패 → 템플릿: %s", exc)
        return rule.template.format(**values)

    def plan(self, now: datetime, attendees: Optional[List[Attendee]] = None) -> List[Reminder]:
        """기준 시각에 조건을 통과한 리마인더 목록을 만듭니다 (발송은 하지 않음)."""
        attendees = attendees or self.load_attendees()
        if not self.in_send_window(now):
            logger.info("발송 허용 시간 밖(%s) → 리마인더 없음", now.time())
            return []
        # 날짜 조건 계산: 행사까지 남은 날(D-day)과 외부숙소 입금 마감까지 남은 날
        days_left = (EVENT_START - now.date()).days
        deadline_left = (REGISTRATION_DEADLINE - now.date()).days
        out = []
        # 모든 (참석자 × 규칙) 조합을 평가해 조건을 통과한 것만 남깁니다 (11주차 AND 조건 평가).
        for a in attendees:
            for rule in RULES:
                # 중복 방지 키: 같은 참석자에게 같은 규칙을 같은 날 두 번 보내지 않습니다.
                key = f"{a.attendee_id}:{rule.rule_id}:{now.date()}"
                if key in self.sent_keys or not rule.when(a, days_left, deadline_left):
                    continue
                out.append(Reminder(attendee_id=a.attendee_id, name=a.name, channel=a.channel,
                                    rule_id=rule.rule_id, rule_title=rule.title, message=self.write_message(rule, a)))
        logger.info("리마인더 계획: D-%d, %d건", days_left, len(out))
        return out

    def send(self, reminders: List[Reminder], now: datetime) -> List[dict]:
        """모의 발송함에 넣고 중복 방지 키를 기록합니다."""
        items = []
        # 발송함에 넣은 뒤 키를 기록해야, 같은 화면에서 버튼을 두 번 눌러도 중복 발송되지 않습니다.
        for r in reminders:
            # 실제 발송 대신 모의 발송함(outputs/outbox.jsonl)에 기록합니다.
            items.append(queue_message(r.name, r.channel, r.message, kind=f"reminder:{r.rule_id}",
                                       meta={"attendee_id": r.attendee_id, "rule": r.rule_title}))
            self.sent_keys.add(f"{r.attendee_id}:{r.rule_id}:{now.date()}")
        return items

    def execute(self, request: AgentRequest) -> AgentResponse:
        """운영자 명령 경로의 진입점. parameters['now'] 가 없으면 D-7(2027-07-26 10:00) 기준으로 계산합니다."""
        now = request.parameters.get("now") or datetime.combine(date(2027, 7, 26), time(10, 0))
        if isinstance(now, str):
            now = datetime.fromisoformat(now)
        reminders = self.plan(now)
        self.send(reminders, now)
        return AgentResponse(status="success", agent_name=self.name,
                             data={"now": now.isoformat(), "reminders": [r.model_dump() for r in reminders]},
                             message=f"{now:%m/%d %H:%M} 기준 리마인더 {len(reminders)}건을 발송함(모의)에 넣었습니다.")
