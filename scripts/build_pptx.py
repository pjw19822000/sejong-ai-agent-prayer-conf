"""발표 PPT(최종 프로젝트 제출용) 생성: docs/presentation.pptx

학교 공모전 양식 2쪽 '작품 소개서' 순서를 따릅니다.
  01 기본정보 → 02 작품 설명(목적·기능·기술·기대효과) → 03 이미지·영상·링크
그다음 구조·하이라이트·실측·회고 슬라이드를 붙입니다.
영상·GitHub 주소는 docs/images/qr_*.txt (scripts/make_qr.py)가 있으면 자동으로 들어갑니다.

사용: python scripts/build_pptx.py
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
IMG = ROOT / "docs" / "images"
OUT = ROOT / "docs" / "presentation.pptx"
SLIDE_IMG = IMG / "_pptx"

# ---- 작품 소개서(양식 2쪽)에서 바꿀 수 있는 값 ----
TITLE = "기도 컨퍼런스 운영 에이전트"
# 한 줄 소개 (50자 내외). 현재 47자.
ONE_LINER = "참석자 문자·카톡 문의를 분류하고 근거로 답하며, 장애에도 멈추지 않는 운영 에이전트"
# 표지 '학과/학번' 칸에 넣을 값
AUTHOR_NAME = "AI실무활용학과 24932001 박정원"
# 시연 영상 홍보 활용 (양식 03): True 이면 '심사용 시연 영상의 홍보 활용 가능'에 체크
VIDEO_PROMO_OK = True
VIDEO_SECONDS = "8분 23초"
DEPARTMENT = "AI실무활용학과"
STUDENT_ID = "24932001"
AUTHOR_SHORT = "박정원"
COURSE = "AI에이전트서비스개발"
ADVISOR = "서영진 교수"
SCHOOL = "세종사이버대학교"


def url(name, fallback):
    """qr_*.txt 에 저장된 주소를 읽고, 없으면 안내 문구를 씁니다."""
    f = IMG / f"qr_{name}.txt"
    return f.read_text(encoding="utf-8").strip() if f.exists() else fallback


def fit(path: Path, x, y, w, h):
    """이미지를 (x,y,w,h) 상자 안에 비율을 지켜 가운데 배치한 좌표."""
    iw, ih = Image.open(path).size
    s = min(w / iw, h / ih)
    fw, fh = iw * s, ih * s
    return {"path": str(path), "x": round(x + (w - fw) / 2, 3), "y": round(y + (h - fh) / 2, 3),
            "w": round(fw, 3), "h": round(fh, 3)}


def _fit_paste(canvas: Image.Image, im: Image.Image, box: tuple[int, int, int, int]) -> None:
    """box=(x, y, w, h) 안에 여백을 두고 이미지를 비율 유지로 붙입니다."""
    x, y, w, h = box
    s = min(w / im.width, h / im.height)
    nw, nh = int(im.width * s), int(im.height * s)
    im2 = im.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas.paste(im2, (x + (w - nw) // 2, y + (h - nh) // 2))


def prepare_images() -> None:
    """PPT에 넣을 대표·실행 화면을 만듭니다. 전화번호·예시 이름 칸은 잘라 냅니다."""
    SLIDE_IMG.mkdir(exist_ok=True)
    home = Image.open(IMG / "01_home.png")
    w, h = home.size
    # 발신자(가상 번호) 칸이 나오기 전까지만 — 작품 첫화면(제목·탭·입력)
    home.crop((int(w * 0.20), 0, w, int(h * 0.40))).save(SLIDE_IMG / "hero.png")

    # 요금 화면: 왼쪽 가상 번호는 빼고, 처리 단계와 노란 답장을 나란히 붙여 글자를 키웁니다.
    fee = Image.open(IMG / "02_inquiry_fee.png")
    fw, fh = fee.size
    panel = fee.crop((int(fw * 0.585), 0, fw, fh))
    steps = panel.crop((18, 68, 600, 492))
    answer = panel.crop((10, 522, 500, 825))  # "보낼 답장"부터 (위 처리시간 잘림 방지)
    # 슬라이드 이미지 칸(12.2 x 5.32인치)과 같은 비율
    ch = 1000
    cw = int(round(ch * 12.2 / 5.32))
    pad, gap = 36, 32
    canvas = Image.new("RGB", (cw, ch), (255, 255, 255))
    half_w = (cw - pad * 2 - gap) // 2
    box_h = ch - pad * 2
    _fit_paste(canvas, steps, (pad, pad, half_w, box_h))
    _fit_paste(canvas, answer, (pad + half_w + gap, pad, half_w, box_h))
    canvas.save(SLIDE_IMG / "shot_fee.png")

    # 다국어: 왼쪽 사이드바와 아래 입력창을 잘라 영어 답장·처리 단계만 남깁니다.
    multi = Image.open(IMG / "12_chat_multilang.png")
    mw, mh = multi.size
    multi.crop((360, 8, 1565, 625)).save(SLIDE_IMG / "shot_multi.png")

    # 장애 대응: 답장과 빨강·노랑·초록 복구 표시, 경고 로그만 남깁니다.
    rec = Image.open(IMG / "14_recovery_panel.png")
    rec.crop((40, 70, 1230, 580)).save(SLIDE_IMG / "shot_recovery.png")
    # 하이라이트 슬라이드용: 옆 설명과 맞춰 처리 단계까지 조금 더 넣습니다.
    rec.crop((40, 70, 1230, 900)).save(SLIDE_IMG / "shot_recovery_hl.png")

    # 처리 불가: 위쪽 이전 작업 결과와 빈 입력창을 자르고 거절 안내만 남깁니다.
    ref = Image.open(IMG / "15_operator_impossible.png")
    ref.crop((40, 250, 1240, 720)).save(SLIDE_IMG / "shot_refuse.png")


def main() -> None:
    """이미지를 준비하고 PptxGenJS로 PPT를 만든 뒤, 글머리표 스키마를 고칩니다."""
    prepare_images()
    data = {
        "out": str(OUT),
        "title": TITLE,
        "one_liner": ONE_LINER,
        "one_liner_len": f"{len(ONE_LINER)}자",
        "author_name": AUTHOR_NAME,
        "department": DEPARTMENT,
        "student_id": STUDENT_ID,
        "author_short": AUTHOR_SHORT,
        "course": COURSE,
        "advisor": ADVISOR,
        "school": SCHOOL,
        "video_promo_ok": VIDEO_PROMO_OK,
        "video_seconds": VIDEO_SECONDS,
        "github": url("github", "https://github.com/pjw19822000/sejong-ai-agent-prayer-conf"),
        "video": url("video", "https://youtu.be/C1fC60wrZ5o"),
        "qr_github": str(IMG / "qr_github.png") if (IMG / "qr_github.png").exists() else None,
        "qr_video": str(IMG / "qr_video.png") if (IMG / "qr_video.png").exists() else None,
        "hero": fit(SLIDE_IMG / "hero.png", 0.6, 1.2, 12.1, 5.35),
        "growth": fit(IMG / "diagram_growth.png", 6.85, 2.15, 6.0, 3.6),
        "arch": fit(IMG / "diagram_architecture.png", 6.9, 1.4, 5.8, 5.4),
        "graph": fit(IMG / "diagram_langgraph_flow.png", 7.3, 1.35, 5.4, 5.5),
        "fee": fit(SLIDE_IMG / "shot_fee.png", 0.55, 1.15, 12.2, 5.32),
        "multi": fit(SLIDE_IMG / "shot_multi.png", 0.55, 1.15, 12.2, 5.32),
        "recovery": fit(SLIDE_IMG / "shot_recovery.png", 0.55, 1.15, 12.2, 5.32),
        "refuse": fit(SLIDE_IMG / "shot_refuse.png", 0.55, 1.15, 12.2, 5.32),
        "recovery_big": fit(SLIDE_IMG / "shot_recovery_hl.png", 0.55, 1.4, 7.6, 5.4),
        "arch_ref": fit(IMG / "diagram_architecture.png", 0.5, 1.65, 6.6, 5.15),
        "graph_ref": fit(IMG / "diagram_langgraph_flow.png", 7.3, 1.65, 5.4, 5.15),
    }
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(JS)
        js_path = f.name
    node_path = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run(["node", js_path, json.dumps(data, ensure_ascii=False)], check=True,
                   env={**__import__("os").environ, "NODE_PATH": node_path})
    strip_bullet_size(OUT)
    print("saved", OUT.relative_to(ROOT))


JS = r"""
const pptxgen = require("pptxgenjs");
const D = JSON.parse(process.argv[2]);
const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE";
pres.title = D.title;
pres.author = D.author_name;
// 발표 PC(Windows)에 기본으로 있는 맑은 고딕을 씁니다.
const F = "Malgun Gothic", FB = "Malgun Gothic";
const INK = "1F2933", MUTED = "52606D", ACC = "3B5BDB", LINE = "D9DEE5", BG = "FFFFFF", SOFT = "F5F7FA", BOX = "EEF1F8";
const X = 0.55, W = 12.2;
let n = 0;
function base(title, kicker) {
  const s = pres.addSlide();
  s.background = { color: BG };
  s.addShape(pres.shapes.RECTANGLE, { x: 0, y: 0, w: 13.33, h: 0.09, fill: { color: ACC }, line: { color: ACC } });
  if (kicker) s.addText(kicker, { x: X, y: 0.26, w: W, h: 0.3, fontFace: F, fontSize: 14, color: ACC, bold: true, margin: 0 });
  s.addText(title, { x: X, y: 0.54, w: W, h: 0.55, fontFace: FB, fontSize: 26, bold: true, color: INK, margin: 0 });
  n += 1;
  s.addText(String(n), { x: 12.3, y: 7.08, w: 0.55, h: 0.28, fontFace: F, fontSize: 14, color: MUTED, align: "right", margin: 0 });
  return s;
}
function bullets(s, items, x, y, w, h, size) {
  s.addText(items.map((t, i) => ({ text: t, options: { bullet: true, breakLine: i < items.length - 1 } })),
    { x, y, w, h, fontFace: F, fontSize: size || 18, color: INK, paraSpaceAfter: 8, valign: "top", margin: 0 });
}
function img(s, b) { if (b) s.addImage({ path: b.path, x: b.x, y: b.y, w: b.w, h: b.h, line: { color: LINE, width: 0.75 } }); }
function qr(s, path, x, y, label) {
  if (path) s.addImage({ path, x, y, w: 1.55, h: 1.55 });
  else {
    s.addShape(pres.shapes.RECTANGLE, { x, y, w: 1.55, h: 1.55, fill: { color: SOFT }, line: { color: "9AA5B1", width: 1, dashType: "dash" } });
    s.addText("QR", { x, y, w: 1.55, h: 1.55, fontFace: F, fontSize: 14, color: MUTED, align: "center", valign: "middle", margin: 0 });
  }
  s.addText(label, { x: x - 0.25, y: y + 1.58, w: 2.05, h: 0.32, fontFace: F, fontSize: 14, color: INK, bold: true, align: "center", margin: 0 });
}
function box(s, x, y, w, h, title, sub) {
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, fill: { color: BOX }, line: { color: ACC, width: 1 }, rectRadius: 0.06 });
  if (sub) {
    s.addText(title, { x: x + 0.08, y: y + 0.1, w: w - 0.16, h: 0.32, fontFace: FB, fontSize: 16, bold: true, color: ACC, align: "center", margin: 0 });
    s.addText(sub, { x: x + 0.08, y: y + 0.42, w: w - 0.16, h: h - 0.52, fontFace: F, fontSize: 16, color: INK, align: "center", valign: "top", margin: 0 });
  } else {
    s.addText(title, { x: x + 0.08, y, w: w - 0.16, h, fontFace: F, fontSize: 16, color: INK, align: "center", valign: "middle", margin: 0 });
  }
}
function arrowH(s, x, y) {
  s.addShape(pres.shapes.RIGHT_ARROW, { x, y, w: 0.28, h: 0.16, fill: { color: ACC }, line: { color: ACC } });
}
function arrowV(s, x, y) {
  s.addShape(pres.shapes.DOWN_ARROW, { x, y, w: 0.16, h: 0.22, fill: { color: ACC }, line: { color: ACC } });
}

// 1. 01 기본정보
{
  const s = pres.addSlide(); s.background = { color: BG };
  s.addShape(pres.shapes.RECTANGLE, { x: 0, y: 0, w: 0.32, h: 7.5, fill: { color: ACC }, line: { color: ACC } });
  s.addText(D.course + "  ·  최종 프로젝트  ·  작품 소개서", { x: 0.9, y: 1.15, w: 11.5, h: 0.35, fontFace: F, fontSize: 16, color: ACC, bold: true, margin: 0 });
  s.addText(D.title, { x: 0.9, y: 1.65, w: 11.6, h: 0.95, fontFace: FB, fontSize: 36, bold: true, color: INK, margin: 0 });
  s.addText("한 줄 소개", { x: 0.9, y: 2.75, w: 11.5, h: 0.32, fontFace: F, fontSize: 16, color: ACC, bold: true, margin: 0 });
  s.addText(D.one_liner, { x: 0.9, y: 3.12, w: 11.5, h: 0.7, fontFace: F, fontSize: 18, color: INK, margin: 0 });
  s.addShape(pres.shapes.LINE, { x: 0.9, y: 4.0, w: 5.5, h: 0, line: { color: LINE, width: 1 } });
  s.addText("학과/학번", { x: 0.9, y: 4.25, w: 11, h: 0.32, fontFace: F, fontSize: 16, color: ACC, bold: true, margin: 0 });
  s.addText(D.author_name, { x: 0.9, y: 4.62, w: 11, h: 0.4, fontFace: F, fontSize: 18, color: INK, margin: 0 });
  s.addText("지도  " + D.advisor + "  ·  " + D.school, { x: 0.9, y: 5.2, w: 11, h: 0.35, fontFace: F, fontSize: 16, color: MUTED, margin: 0 });
  n += 1;
  s.addText(String(n), { x: 12.3, y: 7.08, w: 0.55, h: 0.28, fontFace: F, fontSize: 14, color: MUTED, align: "right", margin: 0 });
}

// 2. 02 개발 목적
{
  const s = base("어떤 문제를 풀기 위한 서비스인가", "02 작품 설명  ·  개발 목적");
  s.addText("풀고 싶은 문제", { x: X, y: 1.2, w: W, h: 0.35, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  bullets(s, [
    "행사 신청 기간에 숙소·셔틀·환불 문의가 문자·카톡으로 몰립니다.",
    "기존 규칙·템플릿 자동응답(v0)은 급한 문의와 불만을 골라내지 못합니다.",
    "모르는 질문에도 잘못된 답을 보낼 위험이 있습니다."
  ], X, 1.6, W, 1.7, 18);
  s.addText("이 작품이 하는 일", { x: X, y: 3.35, w: W, h: 0.35, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  s.addText("문의를 분류하고, 안내 자료를 근거로 답하며, 급한 건은 담당자에게 알립니다. 장애가 나도 참석자가 답을 받습니다. 데이터는 예시(가상)이고, 발송은 모의 발송함만 사용합니다.",
    { x: X, y: 3.75, w: W, h: 0.85, fontFace: F, fontSize: 18, color: INK, margin: 0, valign: "top" });
  const steps = [
    ["v0", "규칙 템플릿\n자동응답"],
    ["v1", "레지스트리\n키워드 라우팅"],
    ["v2", "분류·RAG\n도구 호출"],
    ["v3", "리포트\n리마인더·홍보"],
    ["v4", "예약·다국어\n폴백·LangGraph"]
  ];
  const bw = 2.1, bh = 1.55, gap = 0.38, x0 = X;
  steps.forEach(([t, sub], i) => {
    const x = x0 + i * (bw + gap);
    box(s, x, 4.75, bw, bh, t, sub);
    if (i < steps.length - 1) arrowH(s, x + bw + 0.04, 4.75 + bh / 2 - 0.08);
  });
}

// 3. 02 주요 기능
{
  const s = base("주요 기능 세 가지", "02 작품 설명  ·  주요 기능");
  const feats = [
    ["①", "문의 자동 응대", "분야·긴급도·감정을 분류하고, 지식베이스와 요금·셔틀 도구로 근거 있게 답합니다. 긴급·불만은 담당자에게 알리고, 모르면 사무실로 안내합니다."],
    ["②", "셔틀 예약 · 다국어 상담", "빠진 정보를 되물은 뒤 함수 호출로 좌석을 조회·예약합니다. 영·일·중·베트남어는 한국어로 처리한 다음, 용어집을 지켜 번역합니다."],
    ["③", "장애 대응 · 운영 지원", "LLM이 실패하면 재시도하고, 계속 실패하면 규칙 모드로 폴백합니다. 운영자는 평소 말로 리포트·리마인더를 시키고, 못 하는 일은 거절합니다."]
  ];
  feats.forEach(([num, title, body], i) => {
    const y = 1.25 + i * 1.9;
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: X, y, w: W, h: 1.75, fill: { color: SOFT }, line: { color: LINE, width: 0.75 }, rectRadius: 0.08 });
    s.addText(num, { x: X + 0.2, y: y + 0.18, w: 0.7, h: 0.45, fontFace: FB, fontSize: 22, bold: true, color: ACC, margin: 0 });
    s.addText(title, { x: X + 1.0, y: y + 0.16, w: 10.6, h: 0.4, fontFace: FB, fontSize: 18, bold: true, color: INK, margin: 0 });
    s.addText(body, { x: X + 1.0, y: y + 0.6, w: 10.6, h: 0.95, fontFace: F, fontSize: 16, color: INK, margin: 0, valign: "top" });
  });
}

// 4. 02 AI 활용 기술
{
  const s = base("활용한 AI 기술과 개발 도구", "02 작품 설명  ·  AI 활용 기술");
  s.addText("LLM · 에이전트 · RAG", { x: X, y: 1.2, w: W, h: 0.35, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  bullets(s, [
    "LLM: Claude (claude-sonnet-5-5). 키가 없으면 규칙 모드로 동작합니다.",
    "에이전트: LangGraph 워크플로우와 전문 에이전트 5개(분류·응대·리포트·리마인더·홍보), Supervisor.",
    "RAG: 행사 안내 자료를 나눠 검색(BM25·벡터)하고, 요금·셔틀 도구를 호출합니다.",
    "기타: 다국어 번역과 용어집, 답장 품질 검사, 홍보 문구 TTS(gTTS)."
  ], X, 1.65, W, 3.2, 18);
  s.addText("개발 도구", { x: X, y: 5.05, w: W, h: 0.35, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  s.addText("Python, LangChain 1.x, LangGraph, Streamlit, Pydantic, pytest",
    { x: X, y: 5.5, w: W, h: 0.5, fontFace: F, fontSize: 18, color: INK, margin: 0 });
}

// 5. 02 전체 구조 (큰 글씨 도식)
{
  const s = base("서비스가 돌아가는 전체 구조", "02 작품 설명  ·  AI 활용 기술");
  s.addText("참석자 문의 처리", { x: X, y: 1.2, w: 8.4, h: 0.35, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  const a = [
    ["참석자", "문자·카톡 문의"],
    ["1. 필터", "광고·무관 제외"],
    ["2. 분류", "분야·긴급도·감정"],
    ["3. 응대", "RAG·도구로 답장"],
    ["4. 알림", "급한 건 담당자"],
    ["5. 발송", "모의 발송함"]
  ];
  const bw = 1.85, bh = 1.35, gap = 0.28, y1 = 1.65;
  a.forEach(([t, sub], i) => {
    const x = X + i * (bw + gap);
    box(s, x, y1, bw, bh, t, sub);
    if (i < a.length - 1) arrowH(s, x + bw + 0.02, y1 + bh / 2 - 0.08);
  });
  // 폴백 가지
  box(s, X + 3 * (bw + gap), 3.2, bw, 1.15, "실패 시", "규칙 모드 폴백");
  s.addShape(pres.shapes.DOWN_ARROW, { x: X + 3 * (bw + gap) + bw / 2 - 0.08, y: y1 + bh + 0.02, w: 0.16, h: 0.18, fill: { color: ACC }, line: { color: ACC } });
  s.addText("응대가 실패하면 재시도한 뒤, 계속 실패하면 규칙 모드로 답을 이어 갑니다.",
    { x: X + 3 * (bw + gap) + bw + 0.2, y: 3.4, w: 4.3, h: 0.8, fontFace: F, fontSize: 16, color: MUTED, margin: 0, valign: "middle" });
  // 운영자
  s.addText("운영자 지원", { x: X, y: 4.55, w: 6, h: 0.35, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  const b = [
    ["운영자", "평소 말투로 지시"],
    ["Supervisor", "계획 후 실행"],
    ["리포트·리마인더·홍보", "못 하는 일은 거절"]
  ];
  const cw = 2.7, cx0 = X, cy = 5.0;
  b.forEach(([t, sub], i) => {
    const x = cx0 + i * (cw + 0.35);
    box(s, x, cy, cw, 1.2, t, sub);
    if (i < b.length - 1) arrowH(s, x + cw + 0.03, cy + 0.52);
  });
  s.addText("기반: 지식베이스(BM25) · 요금·셔틀 도구 · 대화 기억 24시간",
    { x: X, y: 6.4, w: W, h: 0.4, fontFace: F, fontSize: 16, color: MUTED, margin: 0 });
}

// 6. 02 기대효과
{
  const s = base("일상에서 쓰는 방법, 이 작품만의 점", "02 작품 설명  ·  기대효과");
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: X, y: 1.3, w: 5.9, h: 5.2, fill: { color: SOFT }, line: { color: LINE, width: 0.75 }, rectRadius: 0.08 });
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 6.7, y: 1.3, w: 5.9, h: 5.2, fill: { color: SOFT }, line: { color: LINE, width: 0.75 }, rectRadius: 0.08 });
  s.addText("일상에서의 활용", { x: 0.8, y: 1.5, w: 5.5, h: 0.4, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  bullets(s, [
    "운영자는 반복되는 숙소·셔틀 문의 응대 시간을 줄입니다.",
    "급한 민원과 불만은 놓치지 않고 담당자에게 넘어갑니다.",
    "참석자는 늦은 시간 문의를 남겨도 근거 있는 답을 받습니다.",
    "리포트·리마인더·홍보 문구도 평소 말로 시킬 수 있습니다."
  ], 0.8, 2.15, 5.5, 4.0, 16);
  s.addText("차별점", { x: 6.95, y: 1.5, w: 5.5, h: 0.4, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  bullets(s, [
    "발송은 모의라 실제 문자·카톡이 나가지 않습니다.",
    "LLM이 멈춰도 규칙 모드 폴백으로 답을 이어 갑니다.",
    "지어낸 예약번호나 한자 섞임은 품질 검사가 걸러 냅니다.",
    "분류·도구·폴백 과정이 화면에 그대로 보여 검증할 수 있습니다."
  ], 6.95, 2.15, 5.5, 4.0, 16);
}

// 7. 03 대표 이미지
{
  const s = base("대표 이미지", "03 이미지·영상·링크  ·  대표 이미지 1장");
  img(s, D.hero);
  s.addText("시연 화면의 첫 화면. 문의 자동응대·운영자 명령·리포트·리마인더·발송함(모의)·홍보 문구 탭으로 구성됩니다.",
    { x: X, y: 6.72, w: 11.5, h: 0.35, fontFace: F, fontSize: 16, color: MUTED, margin: 0 });
}

// 8. 03 실행 화면 ①
{
  const s = base("실행 화면 ①", "03 이미지·영상·링크  ·  실행 화면 1/4");
  img(s, D.fee);
  s.addText("① 숙소 요금 문의 — 도구로 계산한 근거 답장", { x: X, y: 6.55, w: W, h: 0.42, fontFace: F, fontSize: 18, color: INK, margin: 0 });
}

// 9. 03 실행 화면 ②
{
  const s = base("실행 화면 ②", "03 이미지·영상·링크  ·  실행 화면 2/4");
  img(s, D.multi);
  s.addText("② 영어 문의 — 한국어로 처리한 뒤 다시 번역", { x: X, y: 6.55, w: W, h: 0.42, fontFace: F, fontSize: 18, color: INK, margin: 0 });
}

// 10. 03 실행 화면 ③
{
  const s = base("실행 화면 ③", "03 이미지·영상·링크  ·  실행 화면 3/4");
  img(s, D.recovery);
  s.addText("③ 장애 대응 — 실패 후 규칙 모드로 복구", { x: X, y: 6.55, w: W, h: 0.42, fontFace: F, fontSize: 18, color: INK, margin: 0 });
}

// 11. 03 실행 화면 ④
{
  const s = base("실행 화면 ④", "03 이미지·영상·링크  ·  실행 화면 4/4");
  img(s, D.refuse);
  s.addText("④ 처리 불가 — 범위 밖 요청은 거절하고 이유를 안내", { x: X, y: 6.55, w: W, h: 0.42, fontFace: F, fontSize: 18, color: INK, margin: 0 });
}

// 12. 03 시연 영상
{
  const s = base("시연 영상", "03 이미지·영상·링크  ·  시연 영상");
  s.addText(D.video, { x: X, y: 1.25, w: 9.4, h: 0.4, fontFace: F, fontSize: 20, bold: true, color: ACC, margin: 0 });
  s.addText("길이 " + D.video_seconds + "  ·  YouTube 일부 공개(링크가 있는 사람만)", { x: X, y: 1.72, w: 9.4, h: 0.35, fontFace: F, fontSize: 16, color: MUTED, margin: 0 });
  const promo = D.video_promo_ok
    ? "☑  심사용 시연 영상의 홍보 활용 가능"
    : "☐  심사용 시연 영상의 홍보 활용 가능";
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: X, y: 2.2, w: 7.8, h: 0.55, fill: { color: SOFT }, line: { color: LINE, width: 0.75 }, rectRadius: 0.06 });
  s.addText(promo, { x: X + 0.2, y: 2.28, w: 7.4, h: 0.4, fontFace: F, fontSize: 18, bold: true, color: INK, margin: 0, valign: "middle" });
  const parts = [
    ["① 도입", "작품 소개 · 성장 이야기 · 전체 구조"],
    ["② 기본 기능", "요금 도구 · 대화 기억 · 긴급 문의"],
    ["③ 복잡한 기능", "셔틀 예약 · 다국어 · 운영자 명령"],
    ["④ 하이라이트", "실패 → 재시도 · 폴백으로 복구"],
    ["⑤ 마무리", "테스트 · 향후 계획 · GitHub"]
  ];
  parts.forEach(([a, b], i) => {
    const y = 2.95 + i * 0.72;
    s.addText(a, { x: X, y, w: 2.5, h: 0.45, fontFace: F, fontSize: 18, bold: true, color: INK, margin: 0 });
    s.addText(b, { x: X + 2.6, y, w: 6.6, h: 0.45, fontFace: F, fontSize: 16, color: MUTED, margin: 0 });
  });
  qr(s, D.qr_video, 10.7, 1.4, "시연 영상");
}

// 13. 03 공개 링크
{
  const s = base("서비스 공개 링크", "03 이미지·영상·링크  ·  공개 링크");
  s.addText("일반인이 볼 수 있는 주소는 GitHub 공개 저장소입니다. 별도의 상시 운영 URL은 없습니다.",
    { x: X, y: 1.25, w: 9.3, h: 0.7, fontFace: F, fontSize: 18, color: INK, margin: 0 });
  s.addText(D.github, { x: X, y: 2.05, w: 9.3, h: 0.45, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  bullets(s, [
    "src/ — Streamlit 앱과 에이전트 소스 (.py, 한국어 주석)",
    "tests/ — 회귀 테스트 36개 (API 키 없이 실행)",
    "docs/dev-doc.pdf — 개발 문서, docs/results/ — 실측 결과",
    "README.md — 3줄 설치 · 구조 설명"
  ], X, 2.7, 9.0, 3.2, 16);
  qr(s, D.qr_github, 10.7, 1.9, "GitHub 저장소");
}

// 14. 참고: LangGraph 흐름 (큰 글씨)
{
  const s = base("문의가 처리되는 흐름", "참고  ·  구조");
  s.addText("정상 경로", { x: X, y: 1.2, w: W, h: 0.35, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  const row1 = [
    ["1. 필터", "광고·무관 제외"],
    ["1-1. 언어 감지", "외국어는 한국어로"],
    ["2. 분류", "분야·긴급도·감정"],
    ["3. 응대", "RAG·도구로 답장"]
  ];
  row1.forEach(([t, sub], i) => {
    const x = X + i * 3.05;
    box(s, x, 1.6, 2.75, 1.25, t, sub);
    if (i < row1.length - 1) arrowH(s, x + 2.75 + 0.02, 2.15);
  });
  const row2 = [
    ["3-2. 품질 검사", "예약번호·한자 확인"],
    ["3-3. 다국어", "용어집을 지켜 번역"],
    ["4. 담당자 알림", "긴급·불만·미답변"],
    ["5. 발송(모의)", "실제 발송 없음"]
  ];
  row2.forEach(([t, sub], i) => {
    const x = X + i * 3.05;
    box(s, x, 3.15, 2.75, 1.25, t, sub);
    if (i < row2.length - 1) arrowH(s, x + 2.75 + 0.02, 3.7);
  });
  s.addShape(pres.shapes.DOWN_ARROW, { x: X + 3 * 3.05 + 1.3, y: 2.88, w: 0.16, h: 0.24, fill: { color: ACC }, line: { color: ACC } });
  s.addText("예외 경로", { x: X, y: 4.6, w: W, h: 0.35, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  box(s, X, 5.05, 5.7, 1.15, "응대 실패", "1회 재시도 후 규칙 모드 폴백");
  arrowH(s, X + 5.82, 5.52);
  box(s, X + 6.2, 5.05, 5.7, 1.15, "품질·번역 실패", "규칙 모드 또는 해당 언어 기본 안내");
  s.addText("이 흐름은 실제 LangGraph 그래프와 같습니다. 처리 단계와 폴백 이유는 시연 화면에 그대로 나옵니다.",
    { x: X, y: 6.35, w: W, h: 0.4, fontFace: F, fontSize: 16, color: MUTED, margin: 0 });
}

// 15. 하이라이트
{
  const s = base("실패해도 참석자는 답을 받습니다", "참고  ·  하이라이트");
  img(s, D.recovery_big);
  bullets(s, [
    "한 번만 실패: 재시도 후 성공",
    "계속 실패: 규칙 모드로 폴백해 요금을 정확히 답함",
    "화면: 빨강(실패) → 노랑(재시도·폴백) → 초록(복구)",
    "처리 시간과 경고 로그를 함께 표시"
  ], 8.35, 1.5, 4.4, 5.0, 16);
}

// 16. 실측 결과
{
  const s = base("실제 Claude 실행으로 확인한 숫자", "참고  ·  결과");
  const stats = [
    ["27 / 27", "답장 대상 문의는 모두 답장\n(예시 32건 중 5건은 광고·인사 등 건너뜀)"],
    ["4.7초", "Claude 모드 문의 1건 평균 처리 시간\n(최소 2.9 · 최대 6.8초)"],
    ["5/5 → 0/5", "한자 ‘外’가 섞인 표기\n시연 준비 중 발견 → 후처리·품질 검사로 해소"],
    ["36개", "회귀 테스트 통과 (오프라인)\n깨끗한 사본에서 설치 후 확인"]
  ];
  stats.forEach(([big, small], i) => {
    const x = X + i * 3.05;
    s.addText(big, { x, y: 1.6, w: 2.9, h: 0.95, fontFace: FB, fontSize: 32, bold: true, color: ACC, margin: 0 });
    s.addShape(pres.shapes.LINE, { x, y: 2.65, w: 2.7, h: 0, line: { color: LINE, width: 1 } });
    s.addText(small, { x, y: 2.85, w: 2.9, h: 1.7, fontFace: F, fontSize: 16, color: INK, margin: 0, valign: "top" });
  });
  s.addText("같은 32건을 LangGraph 전환 전후로 다시 돌려, 규칙 모드 결과가 글자까지 같음을 확인했습니다. 결과표와 답장 원문은 docs/results/에 있습니다.",
    { x: X, y: 4.9, w: W, h: 0.9, fontFace: F, fontSize: 16, color: MUTED, margin: 0 });
}

// 17. 회고
{
  const s = base("회고와 앞으로의 계획", "참고  ·  회고");
  s.addText("배운 점", { x: X, y: 1.25, w: 5.8, h: 0.4, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  bullets(s, [
    "LLM이 없거나 실패해도 같은 형식으로 내려가는 구조가 서비스를 지킵니다.",
    "폴백만 하면 실패가 숨겨지므로, 로그와 화면 표시를 함께 둡니다.",
    "실제 모델로 여러 번 돌려야 보이는 문제(한자 섞임)가 있습니다.",
    "트러블슈팅 기록을 테스트로 남겨 같은 실수를 막았습니다."
  ], X, 1.8, 5.8, 4.6, 16);
  s.addText("앞으로의 계획", { x: 6.9, y: 1.25, w: 5.8, h: 0.4, fontFace: F, fontSize: 18, bold: true, color: ACC, margin: 0 });
  bullets(s, [
    "운영자가 승인한 메시지만 실제 문자·카톡 시스템으로 보냅니다.",
    "답하지 못한 질문을 지식베이스에 바로 더하는 화면을 만듭니다.",
    "정답표 기반 자동 채점으로 모델을 비교합니다.",
    "셔틀 위치 같은 실시간 정보 도구를 연결합니다."
  ], 6.9, 1.8, 5.8, 4.6, 16);
}

// 18. 닫는 장
{
  const s = base("감사합니다", "AI에이전트서비스개발  ·  최종 프로젝트");
  s.addText(D.title, { x: X, y: 1.3, w: 9.3, h: 0.5, fontFace: FB, fontSize: 24, bold: true, color: INK, margin: 0 });
  s.addText(D.author_name, { x: X, y: 1.9, w: 9.3, h: 0.4, fontFace: F, fontSize: 18, color: MUTED, margin: 0 });
  s.addText("시연 영상", { x: X, y: 2.6, w: 9.0, h: 0.32, fontFace: F, fontSize: 16, color: ACC, bold: true, margin: 0 });
  s.addText(D.video, { x: X, y: 2.98, w: 9.0, h: 0.4, fontFace: F, fontSize: 18, color: INK, margin: 0 });
  s.addText("소스 코드 · 문서", { x: X, y: 3.55, w: 9.0, h: 0.32, fontFace: F, fontSize: 16, color: ACC, bold: true, margin: 0 });
  s.addText(D.github, { x: X, y: 3.92, w: 9.0, h: 0.4, fontFace: F, fontSize: 18, color: INK, margin: 0 });
  qr(s, D.qr_video, 10.7, 2.5, "시연 영상");
  qr(s, D.qr_github, 10.7, 4.55, "GitHub 저장소");
}

pres.writeFile({ fileName: D.out }).then(() => console.log("saved", D.out));
"""



def strip_bullet_size(path: Path) -> None:
    """PptxGenJS가 글머리표에 쓰는 buSzPct val="100000"은 스키마 검사에 걸려서 지웁니다."""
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


if __name__ == "__main__":
    main()
