"""14주차(시연 준비) 실측 스크립트 → docs/results/week14_<모드>.md

시연 영상에 나오는 장면을 화면 없이 같은 코드로 돌려, 영상·문서에 쓰는 숫자가 실제 값인지 확인합니다.
1) Supervisor 계획 3건: 정상 요청 / 처리할 수 없는 요청 / 두 가지를 섞은 요청 (계획 시간 포함)
2) 실패-극복 장면 2건: '1번만 실패'(재시도 성공) / '계속 실패'(규칙 모드 폴백) — 처리 시간과 화면에 보일 로그

사용법:
    python scripts/run_week14_eval.py                    # .env 설정대로 (Claude)
    LLM_PROVIDER=offline python scripts/run_week14_eval.py
예시 문의는 모두 가상 데이터이고, 발송은 임시 모의 발송함에만 기록됩니다.
"""

import logging
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import prayer_agent.outbox as ob  # noqa: E402
import prayer_agent.tools as tl  # noqa: E402
from prayer_agent import resilience  # noqa: E402
from prayer_agent.llm import provider_label  # noqa: E402
from prayer_agent.orchestrator import Orchestrator  # noqa: E402

NOW = datetime(2027, 7, 26, 10)
PLANS = ["이번 주 문의 통계 리포트 만들고 참석자 리마인더도 보내줘",
         "제주도 비행기 표 예매해줘",
         "외부숙소 2인실 요금 알려주고 카카오톡 홍보 문구도 써줘"]
FAULTS = [("1번만 실패", 1, "010-0000-4401", "외부숙소 4인실 4명이면 얼마예요?"),
          ("계속 실패", -1, "010-0000-4402", "외부숙소 2인실 2명이면 얼마예요?")]


class Grab(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.lines = []

    def emit(self, r):
        if r.levelno >= logging.WARNING:
            self.lines.append(f"{r.levelname} {r.name.replace('prayer_agent.', '')} - {r.getMessage()}")


def row(*cells):
    return "| " + " | ".join(str(c).replace("\n", " ").replace("|", "/") for c in cells) + " |"


def main():
    tmp = ROOT / "outputs" / "_eval_tmp14"
    tmp.mkdir(parents=True, exist_ok=True)
    ob.OUTBOX_PATH, tl.BOOKING_PATH = tmp / "outbox.jsonl", tmp / "bookings.json"
    resilience.clear_faults()
    mode = provider_label()
    o = Orchestrator()
    out = [f"# 14주차 시연 장면 실측 ({mode})", "",
           f"- 실행 시각: {datetime.now():%Y-%m-%d %H:%M} (KST) · 스크립트: `scripts/run_week14_eval.py`",
           "- 예시 문의는 가상 데이터, 발송은 임시 모의 발송함", "",
           "## 1. Supervisor 계획 (운영자 명령 탭의 '계획 수립 중' 단계)", "",
           row("요청", "계획 시간(초)", "배정 에이전트", "판단 근거"), row("---", "---", "---", "---")]
    for q in PLANS:
        t = time.perf_counter()
        p = o.plan(q)
        sec = time.perf_counter() - t
        out.append(row(q, f"{sec:.1f}", " → ".join(x.agent for x in p.tasks) or "(없음: 처리 불가)", p.reasoning[:120]))
    old = o.plan_by_rules(PLANS[1])
    out += ["", f"- 고치기 전 동작(빈 계획을 키워드 계획으로 덮어씀) 재현: `{PLANS[1]}` → "
            f"{' → '.join(x.agent for x in old.tasks)} (억지로 문의 응대에 배정)", "",
            "## 2. 실패-극복 장면 (대화형 상담 탭, 사이드바 장애 시뮬레이션)", ""]
    root = logging.getLogger("prayer_agent")
    for label, times, sender, msg in FAULTS:
        resilience.clear_faults()
        resilience.set_fault("inquiry", times)
        g = Grab()
        root.addHandler(g)
        t = time.perf_counter()
        r = o.handle_incoming("kakao", sender, msg, now=NOW)
        sec = time.perf_counter() - t
        root.removeHandler(g)
        out += [f"### {label} — {msg}", "", f"- 처리 시간: {sec:.1f}초 · 경로: `{r.get('path')}`", "- 단계:"]
        out += [f"  - {x['step']}: {str(x['result'])[:110]}" for x in r["trace"] if x["step"].startswith("3")]
        out += ["- 화면에 보일 경고 로그:", "```", *g.lines[-6:], "```", "- 답장:", "```", r.get("reply") or "-", "```", ""]
    resilience.clear_faults()
    # 3) 한자 섞임 점검: 같은 숙소 질문을 5번 보내 모델 원문에 한자가 몇 번 섞였고, 최종 답장에는 남았는지 셉니다.
    import re as _re
    import prayer_agent.agents.inquiry as inq
    raw_hits, final_hits, orig_fix = [], [], inq.fix_hanja

    def counting_fix(text):
        raw_hits.append(bool(_re.search(inq.HAN, text)))
        return orig_fix(text)
    inq.fix_hanja = counting_fix
    n = 5
    for i in range(n):
        r = o.handle_incoming("kakao", f"010-0000-45{i:02d}", "외부숙소 4인실 4명이면 얼마예요?", now=NOW)
        final_hits.append(bool(_re.search(inq.HAN, r.get("reply") or "")))
    inq.fix_hanja = orig_fix
    out += ["## 3. 한자 섞임 점검 ('外부숙소' 문제, 트러블슈팅 #20)", "",
            f"- 같은 질문 '외부숙소 4인실 4명이면 얼마예요?' {n}회 (LLM 경로일 때만 원문 확인 가능)",
            f"- 모델 원문에 한자가 섞인 횟수: {sum(raw_hits)}/{len(raw_hits)}",
            f"- 최종 답장에 한자가 남은 횟수: {sum(final_hits)}/{n}", ""]
    suffix = "llm" if "offline" not in mode.lower() and "오프라인" not in mode else "offline"
    path = ROOT / "docs" / "results" / f"week14_{suffix}.md"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    print("saved", path)


if __name__ == "__main__":
    main()
