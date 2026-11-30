"""시연 영상용 '장면별 화면 녹화'를 자동으로 만드는 스크립트 (Playwright 비디오 녹화).

사람이 화면을 직접 녹화하지 않아도 되도록, 대본(docs/narration.md)의 장면(현재 15개)을
각각 하나의 영상 파일(docs/video/scenes/sceneNN.mp4)로 만듭니다.
나중에 scripts/build_video.py 가 장면별 내레이션 mp3(s01~s15) 길이에 맞춰 이 영상들을 늘이고 이어 붙입니다.

- 앱 장면(4~13, 이 중 8~10 은 12~13주차 '💬 대화형 상담' 탭): `streamlit run src/app.py --server.port 8601` 을 먼저 띄운 뒤 실제로 클릭·입력하며 녹화
  (LLM 모드면 Claude 를 실제로 호출하므로 장면 하나에 몇 번씩 API 가 불립니다)
- 문서 장면(1~3, 15): 개발 문서 PDF 쪽·다이어그램 이미지를 천천히 확대/스크롤하는 화면을 녹화
- 터미널 장면(14): 실제 pytest 출력을 터미널 모양 HTML 에 타이핑 효과로 재생해 녹화

사용법:
    python scripts/record_scenes.py            # 전체 장면
    python scripts/record_scenes.py 4 6        # 일부 장면만 다시 녹화
"""

import html
import re
import logging
import shutil
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = "http://localhost:8601"
OUT = ROOT / "docs" / "video" / "scenes"
TMP = ROOT / "docs" / "video" / "_raw"  # Playwright 가 남기는 webm 임시 폴더
W, H = 1600, 900  # 녹화 해상도. 합칠 때 1920×1080 으로 확대합니다.
CHROME = "/usr/bin/google-chrome"

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("record")

# 녹화 영상에는 마우스 커서가 찍히지 않아, 페이지에 빨간 점 커서를 그려 넣습니다.
# 클릭할 때는 점이 잠깐 커져서 '여기를 눌렀다'는 것이 보이게 합니다.
CURSOR_JS = """
(() => {
  const add = () => {
    if (document.getElementById('__cursor')) return;
    const c = document.createElement('div');
    c.id = '__cursor';
    c.style.cssText = 'position:fixed;left:-50px;top:-50px;width:22px;height:22px;border-radius:50%;' +
      'background:rgba(229,57,53,.55);border:2px solid #fff;box-shadow:0 0 6px rgba(0,0,0,.4);' +
      'z-index:2147483647;pointer-events:none;transform:translate(-50%,-50%);transition:width .12s,height .12s';
    document.documentElement.appendChild(c);
    addEventListener('mousemove', e => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true);
    addEventListener('mousedown', () => { c.style.width = c.style.height = '38px'; }, true);
    addEventListener('mouseup', () => { c.style.width = c.style.height = '22px'; }, true);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', add); else add();
})();
"""


# 장면별 '긴 대기 구간' 기록 (녹화 시작 기준 초). 영상으로 바꿀 때 이 구간을 잘라 냅니다.
SCENE = {"t0": 0.0, "waits": []}


def wait_idle(page, sec=1.5, timeout=240000):
    """Streamlit 재실행(LLM 호출 포함)이 끝날 때까지 기다립니다. 'Running' 표시가 사라지면 완료로 봅니다.

    Claude 응답 시간은 매번 달라서(Supervisor 는 40초~3분) 10초 넘게 기다린 구간은 기록해 두었다가
    영상에서 잘라 냅니다 (cut_long_waits). 화면 변화로 찾는 freezedetect 는 입력 커서·스피너 때문에
    구간을 제대로 못 찾아서, 기다린 시각을 직접 재는 방식을 택했습니다.
    """
    time.sleep(sec)
    start = time.time()
    try:
        page.wait_for_selector('[data-testid="stStatusWidget"]', state="detached", timeout=timeout)
    except Exception:  # 표시가 안 뜨는 짧은 재실행도 있어 실패해도 계속 진행
        log.debug("status widget wait timeout")
    end = time.time()
    if end - start > 10:
        SCENE["waits"].append((start - SCENE["t0"], end - SCENE["t0"]))
    time.sleep(0.6)


def click(page, locator, pause=0.6):
    """커서를 대상 위치로 천천히 옮긴 뒤 클릭합니다 (시청자가 커서 이동을 따라갈 수 있게)."""
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    if box:
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=25)
        time.sleep(pause)
    locator.click()


def slow_type(page, locator, text, delay=90):
    """입력칸을 비우고 사람이 치듯 한 글자씩 입력합니다."""
    click(page, locator, 0.3)
    locator.fill("")
    locator.press_sequentially(text, delay=delay)


def scroll(page, dy, steps=30, pause=0.03):
    """마우스 휠로 부드럽게 스크롤합니다."""
    for _ in range(steps):
        page.mouse.wheel(0, dy / steps)
        time.sleep(pause)


class Recorder:
    """장면 하나 = 브라우저 컨텍스트 하나 = webm 하나. 끝나면 mp4 로 바꿔 scenes/ 에 저장합니다."""

    def __init__(self, pw):
        self.browser = pw.chromium.launch(executable_path=CHROME, args=["--lang=ko-KR"])

    def scene(self, num, fn):
        raw = TMP / f"s{num:02d}"
        shutil.rmtree(raw, ignore_errors=True)
        ctx = self.browser.new_context(viewport={"width": W, "height": H}, record_video_dir=str(raw),
                                       record_video_size={"width": W, "height": H}, locale="ko-KR")
        ctx.add_init_script(CURSOR_JS)
        page = ctx.new_page()
        t0 = time.time()
        SCENE.update(t0=t0, waits=[])
        try:
            fn(page)
            time.sleep(1.5)  # 마지막 화면을 잠깐 유지 (합칠 때 이 프레임을 늘려 씁니다)
        except Exception:
            log.exception("장면 %d 녹화 중 오류 — 여기까지 녹화된 영상은 저장합니다", num)
        finally:
            ctx.close()  # 컨텍스트를 닫아야 webm 이 완성됩니다
        webm = next(raw.glob("*.webm"))
        mp4 = OUT / f"scene{num:02d}.mp4"
        # webm(VP8) → mp4(H.264). 30fps 고정으로 바꿔 두면 나중에 이어 붙이기 쉽습니다.
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(webm), "-r", "30", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-crf", "20", "-an", str(mp4)], check=True)
        cut_long_waits(mp4, SCENE["waits"])
        log.info("장면 %02d 저장: %s (%.1f초 녹화)", num, mp4.name, time.time() - t0)


def cut_long_waits(mp4: Path, waits, keep=3.0, tail=0.5):
    """LLM 응답을 기다린 긴 구간을 '앞 3초 + 끝 0.5초'만 남기고 잘라 냅니다.

    Args:
        waits: [(시작초, 끝초), ...] — wait_idle 이 기록한 10초 넘는 대기 구간
    읽을 시간을 주려고 일부러 멈춘 구간(time.sleep)은 기록되지 않으므로 그대로 남습니다.
    """
    cuts = [(a + keep, b - tail) for a, b in waits if b - tail > a + keep]
    if not cuts:
        return
    expr = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in cuts)
    tmp = mp4.with_suffix(".cut.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp4), "-vf",
                    f"select='not({expr})',setpts=N/FRAME_RATE/TB", "-r", "30", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-crf", "20", "-an", str(tmp)], check=True)
    tmp.replace(mp4)
    log.info("  └ 긴 대기 %d곳 단축: %s", len(cuts), [(round(a, 1), round(b, 1)) for a, b in cuts])


# ---------------- 문서·이미지 장면용 HTML ----------------
def image_page(page, img: Path, title: str, hold=6.0, zoom=1.12):
    """이미지 한 장을 보여 주는 장면.

    - 가로로 넓은 이미지: 화면에 맞춰 띄우고 천천히 확대(켄 번스 효과)
    - 세로로 긴 이미지(문서 쪽·세로 다이어그램): 화면 너비에 맞춰 키운 뒤 위에서 아래로 천천히 내려가며 보여 줌
    제목 띠는 이미지 위에 겹쳐 그려서, 확대해도 제목이 가려지지 않게 했습니다.
    """
    from PIL import Image

    w, h = Image.open(img).size
    tall = h / w > 0.75
    data = __import__("base64").b64encode(img.read_bytes()).decode()
    head = ('<div style="position:fixed;top:0;left:0;right:0;height:64px;z-index:5;background:rgba(43,47,54,.88);'
            'color:#fff;font:700 28px NanumGothic,sans-serif;display:flex;align-items:center;justify-content:center">'
            f'{html.escape(title)}</div>')
    if tall:
        # 너비 72vw 로 키우고, (이미지 높이 - 화면 높이)만큼 hold 초 동안 위로 이동
        page.set_content(f"""<html><body style="margin:0;background:#f4f5f7;overflow:hidden">{head}
          <img id="im" src="data:image/png;base64,{data}" style="display:block;width:72vw;margin:80px auto 0;
          box-shadow:0 4px 18px rgba(0,0,0,.15);background:#fff;transition:transform {hold}s ease-in-out"></body></html>""")
        time.sleep(1.5)
        shift = page.evaluate("Math.max(0, document.getElementById('im').getBoundingClientRect().height + 100 - innerHeight)")
        page.evaluate(f"document.getElementById('im').style.transform='translateY(-{shift}px)'")
    else:
        page.set_content(f"""<html><body style="margin:0;background:#f4f5f7;display:flex;align-items:center;
          justify-content:center;height:100vh;overflow:hidden">{head}
          <img id="im" src="data:image/png;base64,{data}" style="max-width:90vw;max-height:78vh;margin-top:60px;
          box-shadow:0 4px 18px rgba(0,0,0,.15);background:#fff;transition:transform {hold}s ease-in-out;
          transform-origin:50% 40%"></body></html>""")
        time.sleep(0.8)
        page.evaluate(f"document.getElementById('im').style.transform='scale({zoom})'")
    time.sleep(hold + 0.5)


def crop_png(src: Path, top: float, bottom: float) -> Path:
    """PNG 의 세로 일부(비율 top~bottom)만 잘라 새 파일로 저장합니다 (표지 윗부분만 크게 보여 줄 때)."""
    from PIL import Image

    im = Image.open(src)
    out = src.with_name(src.stem + f"_crop{int(top * 100)}_{int(bottom * 100)}.png")
    im.crop((0, int(im.height * top), im.width, int(im.height * bottom))).save(out)
    return out


def pdf_page_png(page_no: int) -> Path:
    """개발 문서 PDF 의 특정 쪽을 PNG 로 바꿉니다 (poppler pdftoppm)."""
    out = TMP / f"pdf_p{page_no}"
    subprocess.run(["pdftoppm", "-f", str(page_no), "-l", str(page_no), "-png", "-r", "110", "-singlefile",
                    str(ROOT / "docs" / "dev-doc.pdf"), str(out)], check=True)
    return out.with_suffix(".png")


def find_pdf_page(keyword: str) -> int:
    """PDF 에서 keyword(장 제목)가 나오는 '마지막' 쪽 번호를 찾습니다.

    목차·개요에도 같은 제목이 나올 수 있어, 본문인 마지막 등장 쪽을 고릅니다.
    """
    txt = subprocess.run(["pdftotext", "-layout", str(ROOT / "docs" / "dev-doc.pdf"), "-"],
                         capture_output=True, text=True, check=True).stdout
    pages = txt.split("\f")
    hits = [i + 1 for i, p in enumerate(pages) if keyword in p]
    return hits[-1] if hits else 1


def terminal_page(page, command: str, output: str):
    """터미널처럼 보이는 화면에 명령을 타이핑하고 실제 출력 결과를 보여 줍니다."""
    page.set_content("""<html><body style="margin:0;background:#1e1e1e;color:#d4d4d4;
      font:22px/1.5 'DejaVu Sans Mono',monospace;padding:40px"><div style="color:#9cdcfe;margin-bottom:12px">
      ● ● ●  terminal — agent-prayer-conf</div><pre id="t" style="white-space:pre-wrap;margin:0"></pre></body></html>""")
    t = page.locator("#t")
    prompt = "(.venv) $ "
    for i in range(len(command) + 1):  # 명령어 타이핑 효과
        t.evaluate("(el, s) => el.textContent = s", prompt + command[:i] + "▌")
        time.sleep(0.06)
    time.sleep(0.8)
    t.evaluate("(el, s) => el.textContent = s", prompt + command + "\n" + output)
    time.sleep(5)


# ---------------- 앱 장면 ----------------
def open_app(page, date=None, reset=False):
    """앱을 열고(필요하면 기준 날짜 지정) 필요하면 시연 초기화 버튼을 누릅니다."""
    page.goto(URL + (f"/?date={date}" if date else ""))
    wait_idle(page, 3)
    if reset:
        click(page, page.get_by_role("button", name="🔄 시연 초기화 (발송함·대화 기록 비우기)"))
        wait_idle(page, 1)


def ask(page, message, channel=None, sender=None, pick=False, read=5.0):
    """문의 자동응대 탭에서 문의 하나를 수신 시뮬레이션합니다.

    pick=True 면 '예시 문의 고르기' 상자에서 검색해 고르고, 아니면 문의 내용 칸에 직접 입력합니다.
    """
    if pick:
        box = page.get_by_label("예시 문의 고르기")
        click(page, box)
        page.keyboard.type(message[:8], delay=80)  # 선택 상자는 검색이 되므로 앞부분만 쳐도 찾습니다
        time.sleep(0.5)
        page.keyboard.press("Enter")
        wait_idle(page, 0.8)
    else:
        slow_type(page, page.get_by_label("문의 내용"), message)
    if channel:
        click(page, page.get_by_text(channel, exact=True), 0.3)
        wait_idle(page, 0.5)
    if sender:
        slow_type(page, page.get_by_label("발신자(가짜 번호)"), sender, 40)
        page.keyboard.press("Tab")
    click(page, page.get_by_role("button", name="📨 수신 시뮬레이션"))
    wait_idle(page, 2)
    # 오른쪽 결과(답장 말풍선)가 보이도록 살짝 내려 줍니다.
    page.mouse.move(W * 0.72, H * 0.6, steps=15)
    scroll(page, 260)
    time.sleep(read)
    scroll(page, -260)


def s04(page):
    open_app(page, reset=True)
    page.mouse.move(130, 120, steps=25)  # 사이드바 'LLM 모드' 가리키기
    time.sleep(2.5)
    ask(page, "외부숙소 4인실 4명이면 얼마예요?", channel="kakao", pick=True, read=7)


def s05(page):
    open_app(page)
    ask(page, "그럼 2인실 2명은 얼마예요?", channel="kakao", read=6)
    ask(page, "감사합니다~", channel="kakao", read=5)


def s06(page):
    open_app(page, date="2027-08-03")
    page.mouse.move(150, 560, steps=25)  # 사이드바 '행사 2일째' 가리키기
    time.sleep(2)
    ask(page, "지금 목원대 정문인데 셔틀이 안 보여요 급해요", channel="sms", sender="010-0000-2222", pick=True, read=8)


def s07(page):
    open_app(page, date="2027-08-03")
    ask(page, "반려견 데려가도 되나요?", sender="010-0000-3333", pick=True, read=6)
    ask(page, "[광고] 여름 특가 숙박 50% 할인", pick=True, read=4)


def s10(page):
    # 14주차 1교시: 계획 수립 중 → 실행 중 → 완료(처리 시간) 상태 표시, 그리고 처리할 수 없는 요청 안내
    open_app(page, date="2027-07-26")
    click(page, page.get_by_role("tab", name="🧭 운영자 명령"))
    wait_idle(page, 0.8)
    chat = page.get_by_placeholder("무엇을 도와드릴까요?")
    slow_type(page, chat, "이번 주 문의 통계 리포트 만들고 참석자 리마인더도 보내줘", 70)
    chat.press("Enter")
    wait_idle(page, 3, timeout=180000)
    page.mouse.move(W * 0.6, H * 0.6, steps=15)
    scroll(page, 500, steps=50)
    time.sleep(4)
    scroll(page, 500, steps=50)
    time.sleep(3)
    chat = page.get_by_placeholder("무엇을 도와드릴까요?")
    slow_type(page, chat, "제주도 비행기 표 예매해줘", 80)
    chat.press("Enter")
    wait_idle(page, 3, timeout=180000)
    page.mouse.move(W * 0.6, H * 0.6, steps=15)
    scroll(page, 3000, steps=40)
    time.sleep(5)


def s11(page):
    open_app(page, date="2027-07-26")
    click(page, page.get_by_role("tab", name="📊 운영 리포트"))
    wait_idle(page, 0.8)
    click(page, page.get_by_role("button", name="📊 리포트 생성"))
    wait_idle(page, 3, timeout=180000)
    page.mouse.move(W * 0.6, H * 0.6, steps=15)
    for _ in range(4):  # 그래프 → 표 → FAQ 제안 → 할 일 순서로 천천히 내려가며 보여 줍니다
        scroll(page, 380, steps=40)
        time.sleep(2.5)
    dl = page.get_by_role("button", name="📄 PDF 다운로드")
    if dl.count():
        dl.first.scroll_into_view_if_needed()
        page.mouse.move(*(lambda b: (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2))(dl.first.bounding_box()), steps=20)
        time.sleep(2)


def s12(page):
    open_app(page, date="2027-08-01")
    click(page, page.get_by_role("tab", name="⏰ 리마인더"))
    wait_idle(page, 0.8)
    click(page, page.get_by_role("button", name="⏰ 조건 평가 → 발송함에 넣기"))
    wait_idle(page, 3, timeout=180000)
    page.mouse.move(W * 0.6, H * 0.6, steps=15)
    scroll(page, 500, steps=50)
    time.sleep(4)
    page.mouse.wheel(0, -5000)
    time.sleep(0.5)
    click(page, page.get_by_role("tab", name="📮 발송함(모의)"))
    wait_idle(page, 1)
    page.mouse.move(W * 0.6, H * 0.6, steps=15)
    scroll(page, 600, steps=60)
    time.sleep(4)


# ---------------- 12~13주차 새 장면 (대화형 상담 탭) ----------------
def chat_say(page, text, read=5.0):
    """'💬 대화형 상담' 탭의 채팅 입력칸에 참석자 메시지를 치고 답장이 나올 때까지 기다립니다."""
    box = page.get_by_placeholder("참석자 메시지를 입력하세요")
    slow_type(page, box, text, 70)
    box.press("Enter")
    wait_idle(page, 2, timeout=180000)
    page.mouse.move(W * 0.6, H * 0.55, steps=15)
    scroll(page, 1500, steps=30)  # 마지막 답장과 'LangGraph 처리 단계'가 보이게 아래로
    time.sleep(read)


def open_chat(page, reset=False):
    open_app(page, reset=reset)
    click(page, page.get_by_role("tab", name="💬 대화형 상담"))
    wait_idle(page, 0.8)


def s08(page):
    # 12주차 2교시 Function Calling: 이름이 빠지면 되묻고 → 좌석 확인 → 예약 도구 → 예약번호
    open_chat(page, reset=True)
    chat_say(page, "8월 3일 아침 9시 셔틀 2자리 예약하고 싶어요", read=4)
    chat_say(page, "김은혜입니다", read=6)
    click(page, page.get_by_text("셔틀 좌석 예약 DB (모의) 보기"))
    time.sleep(1)
    scroll(page, 800, steps=20)
    time.sleep(4)


def s09(page):
    # 12주차 3교시 다국어: 언어 감지 → 한국어로 RAG·도구 → 문화 맞춤 번역(용어집)
    open_chat(page)
    chat_say(page, "How much is a 2-person room at the external lodging?", read=6)
    chat_say(page, "8月3日の朝、シャトルバスは何時に出発しますか？", read=7)


def show_recovery(page, read=8.0):
    """마지막 답장의 실패-극복 패널(빨강 → 노랑 → 초록 + 로그)이 화면 가운데 오도록 스크롤합니다."""
    err = page.locator('[data-testid="stAlertContentError"]').last
    if err.count():
        err.evaluate("e => e.scrollIntoView({behavior: 'smooth', block: 'start'})")
        time.sleep(0.8)
        scroll(page, -300, steps=15)  # 답장 끝부분(경로·처리 시간)도 함께 보이게 조금 위로
    time.sleep(read)


def s13(page):
    # 실패-극복 하이라이트 (13주차 3교시 기능 + 14주차 1교시 연출):
    # ① '1번만 실패' → 1회차 오류(빨강) → 재시도 성공(노랑→초록) + 로그
    # ② '계속 실패' → 2회 실패 → 규칙 모드 폴백으로도 정확한 답
    open_chat(page, reset=True)
    click(page, page.get_by_text("1번만 실패", exact=True))
    wait_idle(page, 1)
    time.sleep(1.5)
    chat_say(page, "외부숙소 4인실 4명이면 얼마예요?", read=1)
    show_recovery(page, read=9)
    page.mouse.wheel(0, -5000)
    time.sleep(0.4)
    click(page, page.get_by_text("계속 실패", exact=True))
    wait_idle(page, 1)
    time.sleep(1)
    chat_say(page, "외부숙소 2인실 2명이면 얼마예요?", read=1)
    show_recovery(page, read=9)


# ---------------- 문서·터미널 장면 ----------------
def s01(page):
    image_page(page, crop_png(pdf_page_png(1), 0.0, 0.45), "AI에이전트서비스개발 개인 프로젝트", hold=9, zoom=1.08)


def s02(page):
    image_page(page, ROOT / "docs" / "images" / "diagram_growth.png", "성장 이야기: v0 → 멀티 에이전트", hold=14, zoom=1.15)


def s03(page):
    image_page(page, ROOT / "docs" / "images" / "diagram_architecture.png", "전체 구조", hold=12, zoom=1.2)


def s14(page):
    # 화면에 보이는 테스트 결과는 녹화 직전에 실제로 실행한 출력입니다 (오프라인 모드로 실행).
    res = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=ROOT, capture_output=True, text=True,
                         env={**__import__("os").environ, "LLM_PROVIDER": "offline"})
    terminal_page(page, "python -m pytest -q tests", res.stdout.strip()[-1500:])
    image_page(page, pdf_page_png(find_pdf_page("8. 트러블슈팅") + 1), "트러블슈팅 기록 (개발 문서 8장)", hold=6, zoom=1.1)


def s15(page):
    # 같은 32건을 오프라인·Claude 로 돌린 비교표(7.9) → 회고(10장) 순서로 보여 줍니다.
    image_page(page, pdf_page_png(find_pdf_page("7.9 예시")), "같은 32건: 규칙 모드 vs Claude", hold=7, zoom=1.15)
    image_page(page, pdf_page_png(find_pdf_page("7.16 LangGraph")), "LangGraph 전환 뒤 회귀 확인 (7.16)", hold=6, zoom=1.1)
    image_page(page, pdf_page_png(find_pdf_page("10. 회고")), "회고와 다음 목표 (개발 문서 10장)", hold=6, zoom=1.1)
    # 14주차 1교시: 마무리에 향후 계획과 GitHub 안내 (주소가 생기면 make_qr.py → make_outro_card.py 후 다시 녹화)
    image_page(page, ROOT / "docs" / "images" / "card_outro.png", "향후 계획 · GitHub", hold=7, zoom=1.04)


# 장면 번호 = 함수 이름(sNN). 다음 주 장면은 함수 sNN 하나만 추가하면 자동으로 잡힙니다.
SCENES = {int(k[1:]): f for k, f in sorted(globals().items()) if re.fullmatch(r"s\d\d", k) and callable(f)}

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    TMP.mkdir(parents=True, exist_ok=True)
    wanted = [int(a) for a in sys.argv[1:]] or list(SCENES)
    with sync_playwright() as pw:
        rec = Recorder(pw)
        for n in wanted:
            rec.scene(n, SCENES[n])
        rec.browser.close()
    print("saved to", OUT)
