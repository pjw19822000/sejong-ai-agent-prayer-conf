"""12~13주차 추가 기능 테스트 (항상 오프라인 모드: 키·비용 없이 재현).

- 12주차 2교시: 셔틀 좌석 예약 함수 호출 (확인 → 예약 → 마감 → 취소, 정보 부족 시 되묻기)
- 12주차 3교시: 언어 감지(문자 체계), 언어별 템플릿, 외국어 문의 오프라인 처리
- 13주차 2교시: LangGraph 그래프의 조건부 분기 (필터·무관 메시지 종료)
- 13주차 3교시: 재시도·폴백(장애 시뮬레이션), 지어낸 예약번호 품질 검사
"""
from datetime import datetime

import pytest

import prayer_agent.outbox as ob
import prayer_agent.tools as tl
from prayer_agent import multilang, resilience
from prayer_agent.agents.inquiry import InquiryAgent
from prayer_agent.orchestrator import Orchestrator

NOW = datetime(2027, 7, 26, 10)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """발송함·예약 DB 를 임시 폴더로 돌리고, 장애 시뮬레이션은 매번 끕니다."""
    monkeypatch.setattr(ob, "OUTBOX_PATH", tmp_path / "o.jsonl")
    monkeypatch.setattr(tl, "BOOKING_PATH", tmp_path / "b.json")
    resilience.clear_faults()
    yield
    resilience.clear_faults()


# ---------- 12주차 2교시: 예약 함수 3종 ----------
def test_booking_tools_check_reserve_full_cancel():
    assert "예약 가능" in tl.check_shuttle_seats.invoke({"day": "화요일", "time": "오전 9시", "seats": 2})
    r = tl.reserve_shuttle_seat.invoke({"day": "8/3", "time": "09:00", "seats": 2, "name": "김은혜"})
    rid = r.split("예약 확정(모의): ")[1].split()[0]
    assert tl.booking_exists(rid)
    # 04:10 편은 미리 44석이 차 있어(가상) 2석 예약은 마감
    assert "마감" in tl.reserve_shuttle_seat.invoke({"day": "8/3", "time": "04:10", "seats": 2, "name": "박하늘"})
    assert "없습니다" in tl.check_shuttle_seats.invoke({"day": "8/2", "time": "16:30"})  # 수시 운행일
    assert "취소" in tl.cancel_shuttle_reservation.invoke({"reservation_id": rid})
    assert not tl.booking_exists(rid)


def test_offline_booking_asks_missing_then_books():
    a = InquiryAgent()
    r1 = a.respond("셔틀 좌석 예약하고 싶어요", "b1", NOW)
    assert "이름" in r1.body and r1.tools_used == ["ask_missing_info"]
    r2 = a.respond("8월 3일 오전 9시 셔틀 2명 예약할게요. 이름은 김은혜입니다", "b1", NOW)
    assert r2.tools_used == ["reserve_shuttle_seat"] and "김은혜님" in r2.body


# ---------- 12주차 3교시: 다국어 ----------
@pytest.mark.parametrize("text,lang", [
    ("셔틀 몇 시예요?", "ko"), ("シャトルは何時ですか？", "ja"), ("外部宿舍多少钱？", "zh"),
    ("Hello, how much is the room?", "en"),  # 오프라인에서는 라틴 문자 → 영어로 가정
])
def test_detect_language(text, lang):
    assert multilang.detect_language(text).language == lang


def test_localized_wrap_and_script_check():
    r = multilang.wrap_localized("Registration is free.", "en", answered=True, first_reply=True, closing=False)
    assert r.startswith("Blessings") and r.endswith("help you with?")
    assert multilang.script_matches("登録は無料です。", "ja") and not multilang.script_matches("등록비는 무료입니다", "ja")


def test_foreign_inquiry_offline_goes_to_staff():
    r = Orchestrator().handle_incoming("kakao", "010-0000-7777", "外部宿舍多少钱？", now=NOW)
    assert r["status"] == "replied" and r["language"]["language"] == "zh"
    assert r["reply"] == multilang.TEMPLATES["zh"]["foreign_offline"]
    assert any("외국어" in str(t["result"]) for t in r["trace"] if t["step"].startswith("4"))


# ---------- 13주차 2교시: LangGraph 조건부 분기 ----------
def test_graph_skips_ad_and_unrelated():
    o = Orchestrator()
    assert o.handle_incoming("sms", "010-0000-1", "[광고] 특가", now=NOW)["status"] == "skipped"
    r = o.handle_incoming("sms", "010-0000-2", "엄마 오늘 저녁 뭐 먹어?", now=NOW)
    assert r["status"] == "skipped" and r["reason"] == "행사무관"


# ---------- 13주차 3교시: 재시도·폴백 ----------
def test_with_retry_recovers_after_one_failure():
    resilience.set_fault("x", 1)

    def call():
        resilience.maybe_fail("x")
        return "ok"
    assert resilience.with_retry(call, attempts=2, backoff=0) == "ok"


def test_graph_falls_back_to_rules_when_llm_fails(monkeypatch):
    """LLM 이 있는 척하고(가짜 객체) 응대 단계를 계속 실패시키면 → 2회 시도 후 규칙 모드로 답해야 합니다."""
    import prayer_agent.agents.inquiry as inq
    monkeypatch.setattr(inq, "get_llm", lambda: object())
    resilience.set_fault("inquiry", -1)
    r = Orchestrator().handle_incoming("sms", "010-0000-8888", "외부숙소 4인실 4명이면 얼마예요?", now=NOW)
    steps = [t["step"] for t in r["trace"]]
    assert "3. 응대 (1회차)" in steps and "3. 응대 (2회차)" in steps and "3-1. 폴백" in steps
    assert r["path"] == "rules(fallback)" and "180,000원" in r["reply"]


def test_quality_check_catches_invented_reservation_id(monkeypatch):
    """응대 결과에 예약 DB 에 없는 예약번호가 있으면 품질 검사가 막고 규칙 모드로 대체합니다."""
    from prayer_agent.schemas import InquiryAnswer
    orig = InquiryAgent.respond

    def fake(self, message, key="demo", now=None, closing=False, upset=False, strict=False, force_rules=False):
        if force_rules:
            return orig(self, message, key, now, closing, upset, strict, force_rules)
        return InquiryAnswer(answered=True, body="예약 확정: S-830900-999", reply="예약 확정: S-830900-999", path="llm")
    monkeypatch.setattr(InquiryAgent, "respond", fake)
    r = Orchestrator().handle_incoming("sms", "010-0000-6666", "셔틀 예약됐나요?", now=NOW)
    assert any(t["step"] == "3-2. 품질 검사" and "예약 DB 에 없는" in str(t["result"]) for t in r["trace"])
    assert "S-830900-999" not in r["reply"]


def test_reasoning_leak_is_stripped():
    from prayer_agent.llm import message_text
    assert message_text("thinking.>是的，需要自备。") == "是的，需要自备。"
    assert message_text([{"type": "text", "text": "<thinking>x</thinking>Hello"}]) == "Hello"
    assert message_text("일반 답장입니다") == "일반 답장입니다"


def test_glossary_check_and_templates():
    from prayer_agent.multilang import TEMPLATES, glossary_missing
    assert glossary_missing("한빛교회 사무실", "请联系韩光教会办公室") == ["한빛교회"]
    assert glossary_missing("한빛교회 사무실", "Hanbit Church(한빛교회)") == []
    for lang in ("en", "ja", "zh"):
        assert "Hanbit Church" in TEMPLATES[lang]["fallback"]


def test_offline_booking_followup_turn(tmp_path, monkeypatch):
    """오프라인: 이름이 빠진 예약 → 되물음 → '김은혜입니다' 로 이어서 예약이 완료돼야 합니다."""
    from datetime import datetime
    from prayer_agent import tools
    from prayer_agent.agents.inquiry import InquiryAgent
    monkeypatch.setattr(tools, "BOOKING_PATH", tmp_path / "b.json")
    hist = [{"role": "user", "text": "8월 3일 아침 9시 셔틀 2자리 예약하고 싶어요", "time": datetime(2027, 7, 26)},
            {"role": "assistant", "text": "셔틀 좌석 예약을 도와드릴게요. 이름을(를) 알려 주세요.", "time": datetime(2027, 7, 26)}]
    assert "이름은 김은혜입니다" in InquiryAgent.merge_booking_followup("김은혜입니다", hist)
    assert InquiryAgent.merge_booking_followup("김은혜입니다", []) == "김은혜입니다"
    agent = InquiryAgent.__new__(InquiryAgent)
    ok, body, _, used = agent.answer_offline("김은혜입니다", datetime(2027, 7, 26).date(), hist)
    assert ok and used == ["reserve_shuttle_seat"] and "S-830900-" in body
