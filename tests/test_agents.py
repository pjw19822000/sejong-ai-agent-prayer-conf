"""핵심 동작 회귀 테스트 (pytest). 트러블슈팅에서 고친 버그가 다시 생기지 않는지 확인합니다."""

from datetime import datetime

import pytest

from prayer_agent.agents.classifier import classify_by_rules
from prayer_agent.agents.inquiry import InquiryAgent
from prayer_agent.agents.reminder import ReminderAgent
from prayer_agent.agents.report import compute_stats, load_logs
from prayer_agent.guard import check_message
from prayer_agent.knowledge import get_line_index
from prayer_agent.orchestrator import Orchestrator
from prayer_agent.tools import calc_lodging_fee, get_shuttle_schedule


# ---------- 필터 ----------
@pytest.mark.parametrize("msg,reason", [
    ("[광고] 여름 특가", "광고 문자"),
    ("[Web발신] 인증번호 482913 를 입력해주세요", "인증번호 문자"),
    ("사랑하고 축복합니다! 기도 컨퍼런스를 신청해주시어 감사합니다^^ ...", "자기 응답(루프 방지)"),
])
def test_guard_skips(msg, reason):
    r = check_message(msg)
    assert not r.allowed and r.skip_reason == reason


def test_guard_allows_normal_question():
    assert check_message("주차 가능한가요?").allowed


# ---------- 분류 ----------
def test_classify_urgent_shuttle():
    c = classify_by_rules("지금 목원대 정문인데 셔틀이 안 보여요 급해요")
    assert c.category == "일정·셔틀" and c.urgency == "높음" and c.needs_human


def test_classify_closing_and_unrelated():
    assert classify_by_rules("감사합니다~").is_closing
    assert not classify_by_rules("엄마 오늘 저녁 뭐 먹어?").is_relevant


# ---------- 검색·도구 ----------
def test_wifi_bug_regression():
    """'이' 조사 제거 때문에 '와이파이'가 깨지던 버그 회귀 테스트."""
    top = get_line_index().search("와이파이 비번 알려주세요", k=1)[0]
    assert "와이파이" in top[3]


def test_tools():
    assert "180,000원" in calc_lodging_fee.invoke({"room_type": "4인실 4명"})
    assert "04:10" in get_shuttle_schedule.invoke({"day": "화요일"})
    assert "셔틀 없음" in get_shuttle_schedule.invoke({"day": "8월 4일"})


# ---------- 응대 ----------
def test_inquiry_answers_from_kb_and_wraps_template():
    a = InquiryAgent()
    r = a.respond("등록비 있나요?", "t1", datetime(2027, 7, 26, 10))
    assert r.answered and "무료" in r.body
    assert r.reply.startswith("사랑하고 축복합니다") and r.reply.endswith("더 궁금하신 내용 있으신가요? ^^")
    # 60분 안의 두 번째 답장에는 첫 인사가 붙지 않아야 합니다.
    r2 = a.respond("교재 가격은요?", "t1", datetime(2027, 7, 26, 10, 5))
    assert not r2.reply.startswith("사랑하고")


def test_inquiry_unknown_goes_to_office():
    r = InquiryAgent().respond("반려견 데려가도 되나요?", "t2")
    assert not r.answered and "042-535-4245" in r.reply


# ---------- 오케스트레이터 ----------
def test_pipeline_escalates_urgent(tmp_path, monkeypatch):
    import prayer_agent.outbox as ob
    monkeypatch.setattr(ob, "OUTBOX_PATH", tmp_path / "o.jsonl")
    o = Orchestrator()
    r = o.handle_incoming("sms", "010-0000-9999", "가방을 잃어버렸어요 급해요", now=datetime(2027, 8, 3, 10))
    assert r["status"] == "replied"
    assert any("긴급" in str(t["result"]) for t in r["trace"])


def test_plan_by_rules_order():
    plan = Orchestrator().plan_by_rules("이번 주 리포트 만들고 리마인더 보내줘")
    assert [t.agent for t in plan.tasks] == ["report", "reminder"]


# ---------- 리마인더·리포트 ----------
def test_reminder_conditions():
    agent = ReminderAgent()
    d1 = agent.plan(datetime(2027, 8, 1, 10))
    rules = {(r.attendee_id, r.rule_id) for r in d1}
    assert ("A01", "d1_external") in rules and ("A03", "d1_kids") in rules and ("A02", "d1_car") in rules
    assert agent.plan(datetime(2027, 8, 1, 23)) == []  # 밤 11시는 발송 금지


def test_report_stats():
    s = compute_stats(load_logs())
    assert s["total_received"] == 32 and s["filtered_out"] == 3


def test_clean_keeps_masked_phone():
    """Claude 실측 중 발견: '**' 제거 규칙이 마스킹 번호 010-****-1428 의 별표까지 지우던 버그 회귀 테스트."""
    from prayer_agent.agents.inquiry import InquiryAgent

    out = InquiryAgent.clean("**외부숙소** 담당 010-****-1428 로 연락하세요")
    assert out == "외부숙소 담당 010-****-1428 로 연락하세요"
