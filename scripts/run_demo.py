"""예시 데이터 전체를 파이프라인에 흘려 결과표(docs/results/*.md)를 만드는 스크립트.

사용법:
    python scripts/run_demo.py            # .env 설정대로 (키가 없으면 오프라인)
    LLM_PROVIDER=offline python scripts/run_demo.py
문서에 넣는 결과는 이 스크립트가 실제로 출력한 값만 씁니다.
"""

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from prayer_agent.llm import provider_label  # noqa: E402
from prayer_agent.orchestrator import Orchestrator  # noqa: E402
from prayer_agent.outbox import clear_outbox  # noqa: E402


def main():
    """예시 문의 32건을 순서대로 처리하고 표·답장 문구를 마크다운으로 저장합니다."""
    clear_outbox()
    o = Orchestrator()
    logs = json.loads((ROOT / "data" / "sample_inquiries.json").read_text(encoding="utf-8"))["logs"]
    mode = provider_label()
    lines = [f"# 예시 문의 일괄 처리 결과", "", f"- 실행 시각: {datetime.now():%Y-%m-%d %H:%M} (KST)",
             f"- LLM 모드: {mode}", "- 데이터: data/sample_inquiries.json (예시·가상 데이터 32건)", "",
             "| # | 문의 | 결과 | 분류 | 긴급도 | 감정 | 도구 | 담당자 알림 |", "|---|---|---|---|---|---|---|---|"]
    counts = {"replied": 0, "answered": 0, "skipped": 0, "escalated": 0}
    details = []
    for l in logs:
        now = datetime.fromisoformat(l["time"])
        r = o.handle_incoming(l["channel"], l["sender"], l["message"], now=now)
        counts[r["status"]] += 1
        if r["status"] == "skipped":
            lines.append(f"| {l['id']} | {l['message']} | 건너뜀({r['reason']}) | - | - | - | - | - |")
            continue
        c, a = r["classification"], r["answer"]
        esc = next(t["result"] for t in r["trace"] if t["step"].startswith("4"))
        counts["answered"] += a["answered"]
        counts["escalated"] += esc != "필요 없음"
        lines.append(f"| {l['id']} | {l['message']} | {'답변' if a['answered'] else '사무실 안내'} | {c['category']} | "
                     f"{c['urgency']} | {c['sentiment']} | {', '.join(a['tools_used']) or '-'} | {esc} |")
        details.append(f"### #{l['id']} {l['message']}\n```\n{r['reply']}\n```")
    lines += ["", f"**요약**: 수신 {len(logs)}건 · 답장 {counts['replied']}건(이 중 사무실 안내가 아닌 답변 {counts['answered']}건) · "
              f"건너뜀 {counts['skipped']}건 · 담당자 알림 {counts['escalated']}건", "", "## 실제 답장 문구", ""] + details
    # --tag graph 처럼 주면 eval_llm_graph.md 로 따로 저장 (이전 결과를 덮어쓰지 않고 회귀 비교)
    tag = sys.argv[sys.argv.index("--tag") + 1] if "--tag" in sys.argv else ""
    out = ROOT / "docs" / "results" / ("eval_" + ("offline" if "오프라인" in mode else "llm") + (f"_{tag}" if tag else "") + ".md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:45]))
    print("saved:", out)


if __name__ == "__main__":
    main()
