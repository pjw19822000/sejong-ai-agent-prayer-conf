"""운영 리포트 에이전트: 문의 기록을 통계로 묶고, 요약·FAQ 제안을 만들어 PDF 로 저장합니다.

4주차(Pydantic 보고서 스키마 + ReportLab 한글 PDF)를 운영 데이터에 적용했습니다.
v0 시스템의 '09:00 미답변 요약 문자'가 '목록 나열'이었다면, 이 에이전트는
'무엇이 자주 막히는지 → 지식베이스에 무엇을 추가할지'까지 제안합니다.

설계 결정: 수십 건의 분류는 비용·속도를 위해 규칙 분류로 하고,
LLM 은 통계 전체를 보고 '해석·제안'하는 데만 한 번 씁니다.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import PromptTemplate

from ..config import DATA_DIR, OUTPUT_DIR
from ..llm import get_llm, provider_label
from ..schemas import AgentRequest, AgentResponse, OpsReport
from .base import BaseAgent
from .classifier import classify_by_rules

logger = logging.getLogger("prayer_agent.report")

# 한글 폰트 후보 (리눅스 나눔고딕 → 윈도우 맑은고딕 → 맥 애플고딕 순서로 찾음)
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/truetype/sand-box/google/Nanum Gothic/NanumGothic-Regular.ttf",
    "C:/Windows/Fonts/malgun.ttf",
    "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
]


def load_logs(path: Path = DATA_DIR / "sample_inquiries.json") -> List[dict]:
    """예시 문의 기록(data/sample_inquiries.json)을 읽습니다. 운영 연동 시 DB 조회로 바꾸는 자리입니다."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)["logs"]


def compute_stats(logs: List[dict]) -> dict:
    """문의 기록에서 통계를 계산합니다 (LLM 없이 항상 같은 값이 나오는 부분)."""
    # 1) 광고·인증번호처럼 필터에서 걸러진 기록은 '문의' 통계에서 뺍니다.
    considered = [l for l in logs if not l.get("skipped")]
    # 2) 각 문의에 분야·긴급도·감정 라벨을 붙입니다 (규칙 분류: 비용 0, 결과 재현 가능).
    rows = []
    for l in considered:
        c = classify_by_rules(l["message"])
        rows.append({**l, "category": c.category, "urgency": c.urgency, "sentiment": c.sentiment,
                     "needs_human": c.needs_human})
    # 3) 집계. Counter.most_common() 은 (분야, 건수)를 많은 순서로 돌려줍니다.
    answered = sum(1 for r in rows if r["answered"])
    return {
        "period": f"{min(l['time'] for l in logs)[:10]} ~ {max(l['time'] for l in logs)[:10]}",
        "total_received": len(logs),
        "filtered_out": len(logs) - len(considered),
        "inquiries": len(rows),
        "answered": answered,
        # 답변율 = 자동 답변 수 / 실제 문의 수 × 100 (필터에서 걸러진 광고 등은 분모에서 제외)
        "answer_rate": round(answered / max(len(rows), 1) * 100, 1),
        "by_category": Counter(r["category"] for r in rows).most_common(),
        "by_channel": Counter(r["channel"] for r in rows).most_common(),
        # 아래 세 목록은 LLM 이 'FAQ 제안'과 '오늘 할 일'을 쓸 때 근거로 삼는 원문입니다.
        "urgent": [r["message"] for r in rows if r["urgency"] == "높음"],
        "negative": [r["message"] for r in rows if r["sentiment"] == "부정"],
        "unanswered": [r["message"] for r in rows if not r["answered"]],
        "needs_human": sum(1 for r in rows if r["needs_human"]),
    }


def report_by_rules(stats: dict) -> OpsReport:
    """LLM 없이 통계만으로 리포트 문장을 채웁니다 (오프라인 경로).

    LLM 리포트와 같은 OpsReport 스키마를 쓰기 때문에, PDF·UI 코드는 어느 경로인지 신경 쓰지 않습니다.
    - FAQ 제안: 미답변 문의를 그대로 '추가 검토' 항목으로
    - 할 일: 긴급·불만 문의를 우선순위 표시와 함께
    """
    # 가장 많이 물은 분야 상위 3개를 '숙소(6건), 등록(5건)…' 형태의 문장 조각으로 만듭니다.
    top = ", ".join(f"{c}({n}건)" for c, n in stats["by_category"][:3])
    return OpsReport(
        title=f"기도 컨퍼런스 문의 운영 리포트 ({stats['period']})",
        summary=(f"기간 중 {stats['total_received']}건이 들어와 광고·인증번호 등 {stats['filtered_out']}건을 걸렀고, "
                 f"문의 {stats['inquiries']}건 중 {stats['answered']}건({stats['answer_rate']}%)에 자동으로 답했습니다. "
                 f"많이 물은 분야는 {top}입니다. 담당자 확인이 필요한 문의는 {stats['needs_human']}건입니다."),
        key_findings=[f"{c}: {n}건" for c, n in stats["by_category"][:5]],
        faq_suggestions=[f"'{m}' → 지식베이스에 답 추가 검토" for m in stats["unanswered"][:5]],
        action_items=[f"[긴급] {m}" for m in stats["urgent"][:3]] + [f"[불만] {m}" for m in stats["negative"][:3]],
    )


# 리포트 프롬프트: 통계(JSON)를 근거로만 쓰게 하고, 숫자를 새로 만들지 말라고 못 박습니다.
REPORT_TEMPLATE = """당신은 '2027 기도 컨퍼런스' 운영팀의 데이터 분석 담당입니다.
아래 문의 통계(JSON)만 근거로 운영 리포트를 작성하세요. 통계에 없는 숫자는 만들지 마세요.

[문의 통계]
{stats}

[작성 규칙]
- summary: 3~4문장, 숫자는 통계 값 그대로
- key_findings: 운영상 의미 있는 발견 3~5개
- faq_suggestions: 미답변 문의를 보고 지식베이스(FAQ)에 추가할 질문과 답 방향 3~5개
- action_items: 긴급·불만 문의를 보고 담당자가 오늘 할 일 3~5개

{format_instructions}
"""


def build_pdf(report: OpsReport, stats: dict, path: Path) -> Path:
    """ReportLab 으로 한글 PDF 를 만듭니다 (4주차 SimpleDocTemplate 방식)."""
    from reportlab.graphics.charts.barcharts import HorizontalBarChart
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    # 1) 한글 폰트 등록 (없으면 Helvetica 로 두되 경고를 남김)
    font = "Helvetica"
    for cand in FONT_CANDIDATES:  # 한글 폰트가 없으면 글자가 네모로 깨지므로 후보를 차례로 찾습니다.
        if Path(cand).exists():
            pdfmetrics.registerFont(TTFont("KFont", cand))
            font = "KFont"
            break
    if font == "Helvetica":
        logger.warning("한글 폰트를 찾지 못했습니다. PDF 한글이 깨질 수 있습니다.")

    # 기본 스타일을 복사해 한글 폰트만 바꿉니다 (4주차: Normal 스타일 폰트 교체가 핵심).
    styles = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=styles["Normal"], fontName=font, fontSize=10, leading=15)
    h1 = ParagraphStyle("h1", parent=body, fontSize=16, leading=22, spaceAfter=6)
    h2 = ParagraphStyle("h2", parent=body, fontSize=12, leading=18, spaceBefore=10, textColor=colors.HexColor("#1f4e79"))
    # story = PDF 에 위에서부터 차례로 쌓을 요소 목록 (제목 → 메타 → 요약 → 그래프 → 표 → 목록)
    story = [Paragraph(report.title, h1),
             Paragraph(f"생성: {datetime.now():%Y-%m-%d %H:%M} · 모드: {provider_label()} · 예시 데이터 기반", body),
             Spacer(1, 4 * mm), Paragraph("요약", h2), Paragraph(report.summary, body)]

    # 2) 분야별 막대그래프 (reportlab.graphics, 많은 순서가 위로 오게 뒤집어서 그림)
    cats = stats["by_category"][:8]
    if cats:
        d = Drawing(170 * mm, 60 * mm)
        chart = HorizontalBarChart()
        chart.x, chart.y, chart.width, chart.height = 30 * mm, 5 * mm, 130 * mm, 50 * mm
        # ReportLab 가로 막대는 아래에서 위로 그려서, 많은 분야가 맨 위에 오도록 순서를 뒤집습니다.
        chart.data = [[n for _, n in reversed(cats)]]
        chart.categoryAxis.categoryNames = [c for c, _ in reversed(cats)]
        chart.categoryAxis.labels.fontName = font
        chart.valueAxis.valueMin = 0
        chart.bars[0].fillColor = colors.HexColor("#5b9bd5")
        d.add(chart)
        story += [Paragraph("분야별 문의 수", h2), d]

    # 핵심 지표 표: 첫 줄은 머리글이라 배경색을 다르게 줍니다.
    table = Table([["항목", "값"], ["전체 수신", stats["total_received"]], ["필터 제외(광고 등)", stats["filtered_out"]],
                   ["문의", stats["inquiries"]], ["자동 답변", f"{stats['answered']} ({stats['answer_rate']}%)"],
                   ["담당자 확인 필요", stats["needs_human"]]], colWidths=[60 * mm, 60 * mm])
    table.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), font), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#ddebf7"))]))
    story += [Paragraph("핵심 지표", h2), table]
    # 3) 목록 섹션 세 개를 같은 모양으로 반복 출력
    for title, items in (("핵심 발견", report.key_findings), ("FAQ 추가 제안", report.faq_suggestions),
                         ("오늘 할 일", report.action_items)):
        story.append(Paragraph(title, h2))
        story += [Paragraph(f"• {i}", body) for i in items] or [Paragraph("없음", body)]

    # 4) A4 문서로 저장
    path.parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm).build(story)
    logger.info("리포트 PDF 저장: %s", path)
    return path


class ReportAgent(BaseAgent):
    """운영 리포트 에이전트."""

    def __init__(self):
        """리포트 스키마 파서를 준비합니다."""
        super().__init__("report", "문의 통계·미답변 요약 리포트(PDF)", ["리포트", "보고서", "통계", "요약", "미답변", "현황"])
        self.parser = PydanticOutputParser(pydantic_object=OpsReport)

    def make_report(self, logs: Optional[List[dict]] = None, pdf: bool = True) -> dict:
        """통계 → (LLM 또는 규칙) 리포트 → PDF 순서로 실행합니다.

        Args:
            logs: 문의 기록 목록 (None 이면 예시 데이터)
            pdf: PDF 파일도 만들지 여부
        Returns:
            {'report': dict, 'stats': dict, 'pdf_path': str|None}
        """
        logs = logs or load_logs()
        stats = compute_stats(logs)  # 숫자는 항상 코드가 계산합니다 (LLM 이 숫자를 지어내지 않도록).
        llm = get_llm()
        report = None
        if llm is not None:
            # LLM 에는 통계 JSON 만 넘기고 '해석·제안' 문장을 Pydantic 스키마로 받습니다.
            try:
                prompt = PromptTemplate.from_template(
                    REPORT_TEMPLATE, partial_variables={"format_instructions": self.parser.get_format_instructions()})
                # LCEL 체인: 프롬프트 → Claude(또는 다른 LLM) → Pydantic 파서. 형식이 틀리면 예외 → 아래에서 규칙 리포트로 대체
                report = (prompt | llm | self.parser).invoke({"stats": json.dumps(stats, ensure_ascii=False)})
            except Exception as exc:
                logger.warning("LLM 리포트 실패 → 규칙 리포트: %s", exc)
        report = report or report_by_rules(stats)  # 오프라인·실패 시 규칙 리포트로 대체
        pdf_path = None
        if pdf:
            try:
                pdf_path = str(build_pdf(report, stats, OUTPUT_DIR / f"ops_report_{datetime.now():%Y%m%d_%H%M%S}.pdf"))
            except Exception as exc:  # PDF 가 실패해도 리포트 내용은 돌려줍니다.
                logger.error("PDF 생성 실패: %s", exc)
        return {"report": report.model_dump(), "stats": stats, "pdf_path": pdf_path}

    def execute(self, request: AgentRequest) -> AgentResponse:
        """운영자 명령 경로의 진입점."""
        result = self.make_report()
        return AgentResponse(status="success", agent_name=self.name, data=result,
                             message=f"리포트 작성 완료: {result['report']['summary'][:80]}…")
