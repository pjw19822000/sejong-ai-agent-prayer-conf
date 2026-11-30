"""발표 PPT(최종 프로젝트 제출용) 생성: docs/presentation.pptx

과제 안내의 PPT 구성(제목 · 프로젝트 개요 · 구현 내용 · 동영상 · 회고/Future work)을 따릅니다.
슬라이드는 PptxGenJS(Node)로 만들고, 이미지 비율은 이 스크립트가 계산해 넘깁니다.
영상·GitHub 주소는 docs/images/qr_*.txt (scripts/make_qr.py 가 만듦)가 있으면 자동으로 들어갑니다.
사용: python scripts/build_pptx.py
"""
import json
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
IMG = ROOT / "docs" / "images"
OUT = ROOT / "docs" / "presentation.pptx"


def url(name, fallback):
    f = IMG / f"qr_{name}.txt"
    return f.read_text(encoding="utf-8").strip() if f.exists() else fallback


def fit(name, x, y, w, h):
    """이미지를 (x,y,w,h) 상자 안에 비율을 지켜 가운데 배치한 좌표."""
    p = IMG / name
    iw, ih = Image.open(p).size
    s = min(w / iw, h / ih)
    fw, fh = iw * s, ih * s
    return {"path": str(p), "x": round(x + (w - fw) / 2, 3), "y": round(y + (h - fh) / 2, 3), "w": round(fw, 3), "h": round(fh, 3)}


def opt_img(name, *box):
    return fit(name, *box) if (IMG / name).exists() else None


DATA = {
    "out": str(OUT),
    "github": url("github", "GitHub 주소: (Public 저장소 업로드 후 추가)"),
    "video": url("video", "YouTube 주소: ('공개' 또는 '일부 공개' 업로드 후 추가)"),
    "qr_github": str(IMG / "qr_github.png") if (IMG / "qr_github.png").exists() else None,
    "qr_video": str(IMG / "qr_video.png") if (IMG / "qr_video.png").exists() else None,
    "growth": fit("diagram_growth.png", 6.9, 1.35, 5.9, 5.4),
    "arch": fit("diagram_architecture.png", 0.6, 1.3, 7.6, 5.7),
    "graph": fit("diagram_langgraph_flow.png", 8.6, 1.3, 4.2, 5.7),
    "fee": fit("02_inquiry_fee.png", 5.6, 1.35, 7.2, 4.6),
    "booking": fit("11_chat_booking.png", 0.6, 2.35, 6.0, 3.9),
    "multi": fit("12_chat_multilang.png", 6.75, 2.35, 6.0, 3.9),
    "recovery": opt_img("14_recovery_panel.png", 0.6, 1.35, 7.4, 5.5) or fit("13_chat_fallback.png", 0.6, 1.35, 7.4, 5.5),
    "operator": opt_img("15_operator_impossible.png", 5.9, 1.35, 6.9, 4.4) or fit("06_supervisor.png", 5.9, 1.35, 6.9, 4.4),
}

JS = r"""
const pptxgen = require("pptxgenjs");
const D = JSON.parse(process.argv[2]);
const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE";
pres.title = "기도 컨퍼런스 운영 에이전트";
// 발표 PC(Windows)에 기본으로 있는 맑은 고딕을 씁니다. (이 상자에서 미리보기할 때는 다른 한글 글꼴로 대체됨)
const F = "Malgun Gothic", FB = "Malgun Gothic";
const INK = "1F2933", MUTED = "52606D", ACC = "3B5BDB", LINE = "D9DEE5", BG = "FFFFFF";
const X = 0.6, W = 12.1;
let n = 0;
function base(title, kicker) {
  const s = pres.addSlide();
  s.background = { color: BG };
  s.addShape(pres.shapes.RECTANGLE, { x: 0, y: 0, w: 13.33, h: 0.09, fill: { color: ACC }, line: { color: ACC } });
  if (kicker) s.addText(kicker, { x: X, y: 0.3, w: W, h: 0.3, fontFace: F, fontSize: 12, color: ACC, bold: true, margin: 0 });
  s.addText(title, { x: X, y: 0.64, w: W, h: 0.6, fontFace: FB, fontSize: 28, bold: true, color: INK, margin: 0 });
  n += 1;
  s.addText(String(n), { x: 12.3, y: 7.05, w: 0.5, h: 0.3, fontFace: F, fontSize: 10, color: MUTED, align: "right", margin: 0 });
  return s;
}
function bullets(s, items, x, y, w, h, size) {
  s.addText(items.map((t, i) => ({ text: t, options: { bullet: true, breakLine: i < items.length - 1 } })),
    { x, y, w, h, fontFace: F, fontSize: size || 15, color: INK, paraSpaceAfter: 8, valign: "top", margin: 0 });
}
function img(s, b) { if (b) s.addImage({ path: b.path, x: b.x, y: b.y, w: b.w, h: b.h, line: { color: LINE, width: 0.75 } }); }
function qr(s, path, x, y, label) {
  if (path) s.addImage({ path, x, y, w: 1.6, h: 1.6 });
  else {
    s.addShape(pres.shapes.RECTANGLE, { x, y, w: 1.6, h: 1.6, fill: { color: "F5F7FA" }, line: { color: "9AA5B1", width: 1, dashType: "dash" } });
    s.addText("주소 확정 후\nQR 삽입", { x, y, w: 1.6, h: 1.6, fontFace: F, fontSize: 11, color: MUTED, align: "center", valign: "middle", margin: 0 });
  }
  s.addText(label, { x: x - 0.2, y: y + 1.65, w: 2.0, h: 0.3, fontFace: F, fontSize: 11, color: INK, bold: true, align: "center", margin: 0 });
}

// 1. 제목
{
  const s = pres.addSlide(); s.background = { color: BG };
  s.addShape(pres.shapes.RECTANGLE, { x: 0, y: 0, w: 0.35, h: 7.5, fill: { color: ACC }, line: { color: ACC } });
  s.addText("AI에이전트서비스개발 · 최종 프로젝트", { x: 1.0, y: 1.4, w: 11, h: 0.4, fontFace: F, fontSize: 16, color: ACC, bold: true, margin: 0 });
  s.addText("기도 컨퍼런스 운영 에이전트", { x: 1.0, y: 1.95, w: 11, h: 1.0, fontFace: FB, fontSize: 44, bold: true, color: INK, margin: 0 });
  s.addText("참석자 문자·카톡 문의를 분류 → 근거 검색 → 답장 → 담당자 알림까지, 장애에도 멈추지 않는 멀티 에이전트",
    { x: 1.0, y: 3.0, w: 11, h: 0.8, fontFace: F, fontSize: 18, color: MUTED, margin: 0 });
  s.addText("AI실무활용학과  ·  24932001  ·  박정원", { x: 1.0, y: 5.2, w: 8, h: 0.4, fontFace: F, fontSize: 16, color: INK, margin: 0 });
  s.addText("지도: 서영진 교수  ·  세종사이버대학교", { x: 1.0, y: 5.65, w: 8, h: 0.4, fontFace: F, fontSize: 14, color: MUTED, margin: 0 });
  n += 1;
}
// 2. 개요
{
  const s = base("운영 중인 '답만 하는' 자동응답을 판단하는 에이전트로", "프로젝트 개요");
  s.addText("풀고 싶은 문제", { x: X, y: 1.4, w: 6, h: 0.35, fontFace: F, fontSize: 17, bold: true, color: ACC, margin: 0 });
  bullets(s, ["신청 기간마다 숙소·셔틀·환불 문의가 휴대폰으로 계속 들어옴",
              "기존 v0(규칙·템플릿)는 급한 문의·불만을 못 골라냄",
              "모르는 질문에도 엉뚱한 답을 보낼 위험",
              "리마인더·리포트 같은 '먼저 할 일'은 여전히 사람 몫"], X, 1.85, 6.0, 2.4);
  s.addText("한 줄 정의", { x: X, y: 4.45, w: 6, h: 0.35, fontFace: F, fontSize: 17, bold: true, color: ACC, margin: 0 });
  s.addText("문의를 분류하고, 근거로 답하고, 급한 건은 사람에게 넘기며, 행사 전 안내를 먼저 챙기는 운영 에이전트. 데이터는 모두 예시(가상), 발송은 모의 발송함.",
    { x: X, y: 4.9, w: 6.0, h: 1.4, fontFace: F, fontSize: 15, color: INK, margin: 0, valign: "top" });
  img(s, D.growth);
}
// 3. 구조
{
  const s = base("LangGraph 워크플로우 + 5개 전문 에이전트", "구현 내용 ① 구조");
  img(s, D.arch); img(s, D.graph);
  s.addText("오른쪽: 실제 그래프에서 draw_mermaid()로 그린 노드·조건부 분기", { x: 8.0, y: 7.0, w: 4.1, h: 0.3, fontFace: F, fontSize: 10, color: MUTED, margin: 0 });
}
// 4. 기본 기능
{
  const s = base("요금은 도구로 정확하게, 모르면 추측하지 않고 사무실 안내", "구현 내용 ② 기본 응대");
  bullets(s, ["RAG(지식베이스) + 도구 호출(요금·셔틀·연락처)",
              "분류 에이전트: 분야·긴급도·감정 → 긴급·불만·미답변은 운영팀 알림",
              "같은 발신자의 이어지는 대화는 첫 인사 생략, 마무리 인사 구분",
              "광고·인증번호 문자는 LLM 호출 전에 필터",
              "기존 v0 와 같은 인사·맺음말 템플릿 유지"], X, 1.4, 4.8, 4.6, 15);
  img(s, D.fee);
}
// 5. 복잡한 기능
{
  const s = base("예약은 함수 호출로, 외국어는 한국어로 처리한 뒤 번역", "구현 내용 ③ 예약 · 다국어");
  s.addText("셔틀 좌석 예약: 빠진 정보 되묻기 → 좌석 확인 → 예약 → 예약번호 (지어낸 번호는 품질 검사가 차단)",
    { x: X, y: 1.4, w: W, h: 0.4, fontFace: F, fontSize: 15, color: INK, margin: 0 });
  s.addText("다국어 상담: 언어 감지 → 한국어로 RAG·도구 → 용어집을 지킨 번역 (영·일·중·베트남어)",
    { x: X, y: 1.8, w: W, h: 0.4, fontFace: F, fontSize: 15, color: INK, margin: 0 });
  img(s, D.booking); img(s, D.multi);
}
// 6. 실패-극복
{
  const s = base("실패해도 참석자는 반드시 답을 받는다", "구현 내용 ④ 장애 대응 (하이라이트)");
  img(s, D.recovery);
  bullets(s, ["1번만 실패: 1회차 오류 → 2회차 성공 (경로 llm, 5.3초)",
              "계속 실패: 2회 실패 → 규칙 모드 폴백, 2인실 160,000원 정확 (1.2초)",
              "화면: 빨강(실패) → 노랑(재시도·폴백) → 초록(복구 · 처리 시간) + 경고 로그",
              "품질 검사: 지어낸 예약번호, 한국어 답장의 한자 섞임 → 규칙 모드"], 8.3, 1.45, 4.5, 5.3, 14);
}
// 7. 운영자
{
  const s = base("운영자는 평소 말투로, 못 하는 일은 분명히 거절", "구현 내용 ⑤ 운영자 명령 (Supervisor)");
  bullets(s, ["계획 수립 중 → 실행 중 → 완료 · N초 상태 표시",
              "'리포트 만들고 리마인더도' → report → reminder (계획 4.7초)",
              "'제주도 비행기 표 예매' → 작업 없음 → 처리 불가 안내",
              "운영 리포트 PDF · 참석자별 맞춤 리마인더 · 홍보 문구(TTS)"], X, 1.4, 5.0, 4.6, 15);
  img(s, D.operator);
}
// 8. 결과
{
  const s = base("실제 Claude 실행으로 확인한 숫자", "구현 내용 ⑥ 결과");
  const stats = [["27 / 27", "답장 대상 문의 모두 답장\n(예시 32건 중 5건은 광고·인사 등 건너뜀)"],
                 ["4.7초", "Claude 모드 문의 1건 평균 처리 시간\n(최소 2.9 · 최대 6.8초)"],
                 ["5/5 → 0/5", "'外부숙소' 한자 섞임\n시연 준비 중 발견 → 후처리·품질 검사"],
                 ["36개", "회귀 테스트 통과 (오프라인)\n깨끗한 사본에서 설치 → 테스트 확인"]];
  stats.forEach(([big, small], i) => {
    const x = X + i * 3.05;
    s.addText(big, { x, y: 1.9, w: 2.9, h: 1.0, fontFace: FB, fontSize: 36, bold: true, color: ACC, margin: 0 });
    s.addShape(pres.shapes.LINE, { x, y: 3.0, w: 2.7, h: 0, line: { color: LINE, width: 1 } });
    s.addText(small, { x, y: 3.15, w: 2.85, h: 1.2, fontFace: F, fontSize: 13, color: INK, margin: 0, valign: "top" });
  });
  s.addText("같은 32건을 LangGraph 전환 전후로 다시 돌려 규칙 모드 결과가 글자까지 같음을 확인 · 결과표와 답장 원문은 docs/results/ 에 그대로 첨부",
    { x: X, y: 5.0, w: W, h: 0.6, fontFace: F, fontSize: 13, color: MUTED, margin: 0 });
}
// 9. 동영상
{
  const s = base("시연 영상 (약 9분 45초)", "동영상");
  s.addText(D.video, { x: X, y: 1.45, w: 9.5, h: 0.45, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  const parts = [["① 도입", "훅 · 순서 안내 · 성장 이야기 · 전체 구조"], ["② 기본 기능", "요금 도구 · 대화 기억 · 긴급 문의 · 모르는 질문"],
                 ["③ 복잡한 기능", "셔틀 예약 · 다국어 · 운영자 명령 · 리포트 · 리마인더"], ["④ 하이라이트", "1번만 실패 → 재시도 / 계속 실패 → 폴백"],
                 ["⑤ 마무리", "트러블슈팅 · 테스트 · 향후 계획 · GitHub"]];
  parts.forEach(([a, b], i) => {
    const y = 2.25 + i * 0.85;
    s.addText(a, { x: X, y, w: 2.2, h: 0.5, fontFace: F, fontSize: 16, bold: true, color: INK, margin: 0 });
    s.addText(b, { x: X + 2.3, y, w: 7.0, h: 0.5, fontFace: F, fontSize: 15, color: MUTED, margin: 0 });
  });
  qr(s, D.qr_video, 10.6, 2.4, "시연 영상");
}
// 10. 회고
{
  const s = base("회고와 Future work", "회고");
  s.addText("배운 점", { x: X, y: 1.4, w: 5.8, h: 0.35, fontFace: F, fontSize: 17, bold: true, color: ACC, margin: 0 });
  bullets(s, ["LLM이 없거나 실패해도 같은 스키마로 내려가는 구조가 서비스를 지킴",
              "폴백은 실패를 숨기기도 함 → 로그·화면 표시를 함께",
              "실제 모델로 여러 번 돌려야 보이는 문제가 있음 (한자 섞임)",
              "트러블슈팅 20건을 테스트로 남겨 재발 방지"], X, 1.85, 5.8, 3.6, 14);
  s.addText("Future work", { x: 6.9, y: 1.4, w: 5.8, h: 0.35, fontFace: F, fontSize: 17, bold: true, color: ACC, margin: 0 });
  bullets(s, ["운영자가 승인한 메시지만 실제 문자·카톡 시스템으로 발송",
              "미답변 질문을 바로 지식베이스에 더하는 화면",
              "정답표 기반 자동 채점 (오프라인 · Claude · gpt-4o-mini)",
              "운영자 명령도 LangGraph로 병렬 실행·재계획",
              "셔틀 위치 같은 실시간 정보 도구"], 6.9, 1.85, 5.8, 3.6, 14);
}
// 11. GitHub
{
  const s = base("소스 코드와 문서", "GitHub");
  s.addText(D.github, { x: X, y: 1.5, w: 9.5, h: 0.45, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  bullets(s, ["src/ — Streamlit 앱과 에이전트 (.py)", "tests/ — 회귀 테스트 36개 (키 없이 실행)",
              "docs/dev-doc.pdf — 개발 문서 · docs/results/ — 실측 결과", "README.md — 3줄 설치 · 데모 GIF · 아키텍처"], X, 2.3, 9.0, 2.8, 15);
  qr(s, D.qr_github, 10.6, 2.0, "GitHub 저장소");
  s.addText("감사합니다", { x: X, y: 5.8, w: 6, h: 0.7, fontFace: FB, fontSize: 30, bold: true, color: INK, margin: 0 });
}
pres.writeFile({ fileName: D.out }).then(() => console.log("saved", D.out));
"""

with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
    f.write(JS)
subprocess.run(["node", f.name, json.dumps(DATA, ensure_ascii=False)], check=True,
               env={**__import__("os").environ, "NODE_PATH": subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip()})


def strip_bullet_size(path: Path) -> None:
    """PptxGenJS 가 글머리표에 쓰는 buSzPct val="100000" 은 스키마 검사에 걸려서 지웁니다 (기본 크기와 같음)."""
    import zipfile

    from lxml import etree
    ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    tmp = path.with_suffix(".tmp.pptx")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.startswith("ppt/slides/slide") and item.filename.endswith(".xml"):
                root = etree.fromstring(data)
                for el in root.iter(f"{ns}buSzPct"):
                    el.getparent().remove(el)
                data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            zout.writestr(item, data)
    tmp.replace(path)


strip_bullet_size(OUT)
print("saved", OUT.relative_to(ROOT))
