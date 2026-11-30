"""14주차(포트폴리오 패키징) 테스트 — 시연 장면이 실제로 그렇게 동작하는지, 저장소가 공개해도 되는 상태인지 확인합니다.

- 1교시(시연 영상): '1차 실패 → 재시도 → 성공' 장면, 처리할 수 없는 요청 안내, 계획→실행 단계 분리
- 2교시(README·문서): README 6단 구조(제목 → 데모 → 문제 → 기능 → 아키텍처 → 설치)와 짧은 분량
- 3교시(흔한 실수 5가지): API 키 노출 금지(.env 미추적·키 패턴 없음), 실행 방법·환경 변수 예시 제공
"""
import re
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

import prayer_agent.outbox as ob
import prayer_agent.tools as tl
from prayer_agent import resilience
from prayer_agent.orchestrator import Orchestrator
from prayer_agent.schemas import TaskPlan

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2027, 7, 26, 10)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(ob, "OUTBOX_PATH", tmp_path / "o.jsonl")
    monkeypatch.setattr(tl, "BOOKING_PATH", tmp_path / "b.json")
    resilience.clear_faults()
    yield
    resilience.clear_faults()


def test_fail_once_then_retry_succeeds_without_fallback(monkeypatch):
    """사이드바 '1번만 실패': 1회차 오류 → 재시도(2회차) 성공 → 폴백 없이 LLM 경로로 답해야 합니다."""
    import prayer_agent.agents.inquiry as inq
    monkeypatch.setattr(inq, "get_llm", lambda: object())
    monkeypatch.setattr(inq.InquiryAgent, "answer_online",
                        lambda self, llm, message, history, today: (True, "외부숙소 4인실은 4명 기준 180,000원입니다.", ["요금표"], ["calc_lodging_fee"]))
    resilience.set_fault("inquiry", 1)
    r = Orchestrator().handle_incoming("sms", "010-0000-7777", "외부숙소 4인실 4명이면 얼마예요?", now=NOW)
    steps = [t["step"] for t in r["trace"]]
    assert "3. 응대 (1회차)" in steps and "재시도" in str(r["trace"][steps.index("3. 응대 (1회차)")]["result"])
    assert not any("폴백" in s for s in steps) and r["path"] == "llm" and "180,000원" in r["reply"]


def test_operator_run_reuses_plan_and_reports_impossible_request():
    o = Orchestrator()
    plan = o.plan("외부숙소 2인실 요금 알려줘")
    r = o.run("무시되는 문장", {}, plan=plan)  # 이미 세운 계획을 그대로 실행 (화면의 '계획 → 실행' 단계 분리)
    assert [x.agent_name for x in r["results"]] == [t.agent for t in plan.tasks]
    empty = TaskPlan(reasoning="행사와 무관한 항공권 예매 요청", execution_mode="순차 실행", tasks=[])
    r = o.run("제주도 비행기 표 예매해줘", {}, plan=empty)
    assert r["results"] == [] and r["summary"].startswith("처리할 수 없는 요청")


def test_supervisor_keeps_llm_empty_plan_as_impossible(monkeypatch):
    """LLM Supervisor 가 작업을 비워 두면(처리 불가 판단) 키워드 계획으로 바꾸지 않아야 합니다 (트러블슈팅 #19)."""
    import json
    from langchain_core.runnables import RunnableLambda
    import prayer_agent.orchestrator as orch
    answer = {"reasoning": "행사 운영과 무관한 항공권 예매 요청이라 처리할 수 없습니다.", "execution_mode": "순차 실행", "tasks": []}
    monkeypatch.setattr(orch, "get_llm", lambda: RunnableLambda(lambda _: json.dumps(answer, ensure_ascii=False)))
    plan = Orchestrator().plan("제주도 비행기 표 예매해줘")
    assert plan.tasks == [] and "무관" in plan.reasoning
    bad = {"reasoning": "x", "execution_mode": "순차 실행", "tasks": [{"agent": "flight_booker", "task": "예매"}]}
    monkeypatch.setattr(orch, "get_llm", lambda: RunnableLambda(lambda _: json.dumps(bad)))
    assert [t.agent for t in Orchestrator().plan("리포트 만들어줘").tasks] == ["report"]  # 없는 에이전트 → 키워드 계획


def _readme_sections():
    return [l[3:].strip() for l in (ROOT / "README.md").read_text(encoding="utf-8").splitlines() if l.startswith("## ")]


def test_readme_follows_six_part_story_structure():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    first = text.split("\n## ")[0]
    assert "demo.gif" in first, "데모(GIF)는 제목 바로 아래, 첫 섹션보다 위에 있어야 합니다"
    order = ["왜", "기능", "아키텍처", "설치"]
    idx = [next(i for i, s in enumerate(_readme_sections()) if k in s) for k in order]
    assert idx == sorted(idx), _readme_sections()
    assert "```mermaid" in text and len(text.splitlines()) <= 120, "README 는 1~2 스크롤 분량으로"
    assert (ROOT / "docs" / "demo.gif").exists()


def test_no_secrets_tracked_and_env_example_exists():
    res = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
    if res.returncode == 0:  # git 저장소면 '올라가는 파일'만 검사
        files = res.stdout.split()
        assert ".env" not in files
    else:  # 압축본 등 git 이 아닌 사본: .env·가상환경을 뺀 모든 파일 검사
        files = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*")
                 if p.is_file() and not {".venv", ".git", "__pycache__"} & set(p.parts) and p.name != ".env"]
    assert ".env.example" in files
    key = re.compile(r"(sk-ant-[A-Za-z0-9_\-]{10,}|sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_\-]{30,})")
    leaked = []
    for f in files:
        p = ROOT / f
        if p.suffix in {".py", ".md", ".txt", ".json", ".toml", ".yml", ".yaml", ".example", ".mmd", ".srt"} and p.exists():
            if key.search(p.read_text(encoding="utf-8", errors="ignore")):
                leaked.append(f)
    assert not leaked, leaked
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "ANTHROPIC_API_KEY=" in example and not key.search(example)


def test_hanja_mixed_into_korean_is_fixed_or_blocked(monkeypatch):
    """'外부숙소' 처럼 한자가 섞인 답장: 아는 글자는 고치고, 모르는 글자는 품질 검사에서 막습니다 (트러블슈팅 #20)."""
    from prayer_agent.agents.inquiry import InquiryAgent, fix_hanja
    from prayer_agent.schemas import InquiryAnswer
    assert fix_hanja("外부숙소(목원대 기숙사) 4인실") == "외부숙소(목원대 기숙사) 4인실"
    assert InquiryAgent.clean("外부숙소 요금은 180,000원입니다.") == "외부숙소 요금은 180,000원입니다."
    orig = InquiryAgent.respond

    def fake(self, message, key="demo", now=None, closing=False, upset=False, strict=False, force_rules=False):
        if force_rules:
            return orig(self, message, key, now, closing, upset, strict, force_rules)
        return InquiryAnswer(answered=True, body="4인실은 180,000원 料金입니다.", reply="4인실은 180,000원 料金입니다.", path="llm")
    monkeypatch.setattr(InquiryAgent, "respond", fake)
    r = Orchestrator().handle_incoming("sms", "010-0000-5555", "외부숙소 4인실 4명이면 얼마예요?", now=NOW)
    assert any(t["step"] == "3-2. 품질 검사" and "한자" in str(t["result"]) for t in r["trace"])
    assert "料金" not in r["reply"] and r["path"] == "rules(fallback)"
