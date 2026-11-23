"""문의 응대 외 에이전트(Supervisor·리포트·리마인더·홍보)를 현재 LLM 모드로 한 번씩 실제 실행해
결과를 docs/results/agents_<모드>.md 로 남기는 스크립트.

문서(개발 문서 7장)에 적는 LLM 결과는 이 스크립트가 실제로 출력한 값만 씁니다.
사용량을 아끼려고 각 에이전트를 딱 한 번씩만 부릅니다.
"""

import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from prayer_agent.llm import provider_label  # noqa: E402
from prayer_agent.orchestrator import Orchestrator  # noqa: E402
from prayer_agent.outbox import clear_outbox  # noqa: E402


def timed(fn, *args, **kwargs):
    """함수를 실행하고 (결과, 걸린 초) 를 돌려줍니다."""
    t = time.time()
    out = fn(*args, **kwargs)
    return out, round(time.time() - t, 1)


def main():
    clear_outbox()
    o = Orchestrator()
    mode = provider_label()
    tag = "offline" if "오프라인" in mode else "llm"
    md = [f"# 에이전트별 실제 실행 결과", "", f"- 실행 시각: {datetime.now():%Y-%m-%d %H:%M} (KST)", f"- LLM 모드: {mode}",
          "- 데이터: 예시(가상) 문의 32건 · 예시 참석자 6명", ""]

    # 1) Supervisor: 운영자 자연어 명령 → 계획 → 순차 실행
    query = "이번 주 문의 통계 리포트 만들고 참석자 리마인더도 보내줘"
    res, sec = timed(o.run, query, {"now": "2027-08-01T10:00:00"})
    md += ["## 1. Supervisor (운영자 명령)", "", f"- 명령: {query}", f"- 걸린 시간: {sec}초",
           f"- 판단 근거: {res['plan'].reasoning}", f"- 실행 모드: {res['plan'].execution_mode}", "- 작업 목록:"]
    md += [f"  {i}. [{t.agent}] {t.task}" for i, t in enumerate(res["plan"].tasks, 1)]
    md += [f"- 결과: {r.agent_name} → {r.status} ({r.message})" for r in res["results"]] + [""]

    # 2) 리포트: 숫자는 코드, 해석·제안은 LLM
    rep_agent = o.registry.get("report")
    out, sec = timed(rep_agent.make_report)
    rep = out["report"]
    md += ["## 2. 운영 리포트", "", f"- 걸린 시간: {sec}초 · PDF: {Path(out['pdf_path']).name if out['pdf_path'] else '-'}",
           f"- 제목: {rep['title']}", f"- 요약: {rep['summary']}", "- 핵심 발견:"] + [f"  - {x}" for x in rep["key_findings"]]
    md += ["- FAQ 추가 제안:"] + [f"  - {x}" for x in rep["faq_suggestions"]]
    md += ["- 할 일:"] + [f"  - {x}" for x in rep["action_items"]] + [""]
    if out["pdf_path"]:  # 문서에 첨부할 견본 PDF 를 docs/results 로 복사
        shutil.copy(out["pdf_path"], ROOT / "docs" / "results" / f"sample_ops_report_{tag}.pdf")

    # 3) 리마인더: 행사 전날(8/1 10시) 기준 조건 평가 → 참석자별 문구
    rem = o.registry.get("reminder")
    rem.sent_keys.clear()
    now = datetime(2027, 8, 1, 10, 0)
    plan, sec = timed(rem.plan, now)
    md += ["## 3. 리마인더 (2027-08-01 10:00 기준, D-1)", "", f"- 걸린 시간: {sec}초 · {len(plan)}건", ""]
    md += [f"- **{r.name}** [{r.rule_title}]\n  > {r.message.replace(chr(10), ' ')}" for r in plan] + [""]

    # 4) 홍보 문구
    promo = o.registry.get("promo")
    md += ["## 4. 홍보 문구", ""]
    for ch in ["카카오톡", "문자"]:
        text, sec = timed(promo.write, ch)
        md += [f"### {ch} ({sec}초, {len(text)}자)", "```", text, "```", ""]

    path = ROOT / "docs" / "results" / f"agents_{tag}.md"
    path.write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    print("saved:", path)


if __name__ == "__main__":
    main()
