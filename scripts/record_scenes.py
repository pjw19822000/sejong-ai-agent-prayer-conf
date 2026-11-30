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
SCENE = {"t0": 0.0, "waits": [], "marks": [], "num": 0}
KEEP, TAIL_KEEP, LONG_WAIT = 1.5, 0.5, 4.0  # 4초 넘는 AI 응답 대기는 앞 1.5초 + 끝 0.5초만 남김 (점프 컷, 배속 아님)

# ---- 문장 단위 싱크 ----
# docs/video/sync/sentence_cuts.json: 장면 녹음(sNN.mp3) 안에서 '문장 사이 1초 쉼'의 가운데 시각.
# 장면 함수는 문장 k 를 말하기 시작할 화면 동작 직전에 say(k) 를 부릅니다. say 는 앞 문장 길이만큼
# 화면이 흘렀는지(잘라 낼 대기 구간은 빼고) 확인한 뒤 표시(mark)를 남기고, build_video.py 가
# 이 표시에 맞춰 문장 k 의 목소리를 놓습니다 (화면은 1배속, 목소리는 늘이거나 줄이지 않음).
import json as _json
_SYNC = ROOT / "docs" / "video" / "sync" / "sentence_cuts.json"
CUTS = _json.loads(_SYNC.read_text(encoding="utf-8")) if _SYNC.exists() else {}


def sent_durs(num):
    c = CUTS.get(f"s{num:02d}")
    if not c:
        return []
    b = [0.0] + c["cuts"] + [c["dur"]]
    return [b[i + 1] - b[i] for i in range(len(b) - 1)]


def _cut_amount(upto):
    """녹화 시작 후 upto 초까지 잘려 나갈 대기 시간 합계."""
    tot = 0.0
    for a, b in SCENE["waits"]:
        a2, b2 = a + KEEP, b - TAIL_KEEP
        if b2 > a2:
            tot += max(0.0, min(upto, b2) - a2)
    return tot


def eff_now():
    t = time.time() - SCENE["t0"]
    return t - _cut_amount(t)


def say(k, lead=0.0):
    """문장 k 시작 표시. 앞 문장(k-1)의 목소리 길이만큼 화면이 흐를 때까지 기다린 뒤 표시합니다."""
    durs = sent_durs(SCENE["num"])
    if k > 0 and SCENE["marks"] and k - 1 < len(durs):
        pk, pt = SCENE["marks"][-1]
        until = pt + sum(durs[pk:k]) + lead  # 앞 표시부터 이번 문장 전까지의 문장들 목소리 길이
        while eff_now() < until:
            time.sleep(0.05)
    SCENE["marks"].append((k, eff_now()))


def finish():
    """마지막 문장 목소리 길이만큼 화면을 유지합니다."""
    durs = sent_durs(SCENE["num"])
    if SCENE["marks"] and durs:
        k, t = SCENE["marks"][-1]
        while eff_now() < t + sum(durs[k:]) + 0.2:
            time.sleep(0.05)


def wait_idle(page, sec=1.5, timeout=240000, run=False):
    """Streamlit 재실행(LLM 호출 포함)이 끝날 때까지 기다립니다. 'Running' 표시가 사라지면 완료로 봅니다.

    Claude 응답 시간은 매번 달라서(Supervisor 는 40초~3분) 10초 넘게 기다린 구간은 기록해 두었다가
    영상에서 잘라 냅니다 (cut_long_waits). 화면 변화로 찾는 freezedetect 는 입력 커서·스피너 때문에
    구간을 제대로 못 찾아서, 기다린 시각을 직접 재는 방식을 택했습니다.
    """
    start = time.time()
    time.sleep(sec)
    try:
        # 'Running' 표시가 늦게 뜰 수 있어, 먼저 뜰 때까지(최대 3초) 기다린 뒤 사라질 때까지 기다립니다.
        if run:  # AI 호출이 있는 동작만: 표시가 늦게 떠도 놓치지 않게
            try:
                page.wait_for_selector('[data-testid="stStatusWidget"]', state="attached", timeout=3000)
            except Exception:
                pass
        page.wait_for_selector('[data-testid="stStatusWidget"]', state="detached", timeout=timeout)
    except Exception:  # 표시가 안 뜨는 짧은 재실행도 있어 실패해도 계속 진행
        log.debug("status widget wait timeout")
    end = time.time()
    if end - start > LONG_WAIT:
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


def human_keys(page, text):
    """사람이 치는 속도(초당 약 7자)로 한 글자씩 입력. 띄어쓰기·문장 끝에서는 잠깐 쉽니다."""
    import random
    rnd = random.Random(len(text))
    for ch in text:
        page.keyboard.type(ch)
        time.sleep(rnd.uniform(0.11, 0.17))
        if ch == " ":
            time.sleep(rnd.uniform(0.08, 0.16))
        elif ch in ".?!~。？":
            time.sleep(0.35)


LONG_TEXT = 60  # 이보다 긴 글(여러 문장 문의·문서)은 붙여넣기처럼 한 번에 넣습니다


def slow_type(page, locator, text, delay=None):
    """입력칸을 비우고 입력합니다. 짧은 글은 사람이 치듯 한 글자씩, 긴 글은 붙여넣기처럼 한 번에."""
    click(page, locator, 0.3)
    locator.fill("")
    if len(text) > LONG_TEXT or text.count(".") + text.count("?") > 1:
        time.sleep(0.4)
        locator.fill(text)
        time.sleep(0.6)
    else:
        human_keys(page, text)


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
        # 영상은 첫 화면이 그려질 때부터 기록됩니다. 빈 화면을 먼저 그려 영상 0초 = 시계 0초로 맞춥니다.
        page.set_content("<html><body style='margin:0;background:#f4f5f7'></body></html>")
        t0 = time.time()
        SCENE.update(t0=t0, waits=[], marks=[], num=num)
        try:
            fn(page)
            finish()
            time.sleep(0.8)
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
        marks_v = [(k, round(t, 3)) for k, t in SCENE["marks"]]
        (OUT / f"scene{num:02d}.json").write_text(_json.dumps({"marks": marks_v}, ensure_ascii=False), encoding="utf-8")
        log.info("장면 %02d 저장: %s (%.1f초 녹화)", num, mp4.name, time.time() - t0)


def cut_long_waits(mp4: Path, waits, keep=KEEP, tail=TAIL_KEEP):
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
        time.sleep(0.14 if i < len(command) and command[i:i + 1] != " " else 0.28)  # 사람이 치는 속도
    time.sleep(0.8)
    t.evaluate("(el, s) => el.textContent = s", prompt + command + "\n" + output)
    time.sleep(1.5)


# ---------------- 앱 장면 ----------------
def open_app(page, date=None, reset=False):
    """앱을 열고(필요하면 기준 날짜 지정) 필요하면 시연 초기화 버튼을 누릅니다."""
    page.goto(URL + (f"/?date={date}" if date else ""))
    wait_idle(page, 3)
    if reset:
        click(page, page.get_by_role("button", name="🔄 시연 초기화 (발송함·대화 기록 비우기)"))
        wait_idle(page, 1)


def point(page, target, pause=0.4, steps=30):
    """빨간 점 커서를 대상(locator 또는 (x, y))으로 천천히 옮겨 '지금 말하는 곳'을 가리킵니다."""
    try:
        if isinstance(target, tuple):
            x, y = target
        else:
            loc = target.first if hasattr(target, "first") else target
            loc.scroll_into_view_if_needed(timeout=3000)
            b = loc.bounding_box()
            if not b:
                return
            x, y = b["x"] + min(b["width"] / 2, 260), b["y"] + b["height"] / 2
        page.mouse.move(x, y, steps=steps)
        time.sleep(pause)
    except Exception:
        log.debug("point 실패: %s", target)


def ask_send(page, message, channel=None, sender=None, pick=False):
    """문의 자동응대 탭에서 문의 하나를 수신 시뮬레이션합니다 (입력 → 채널 → 발신자 → 수신 → 결과 대기).

    pick=True 면 '예시 문의 고르기' 상자에서 앞부분을 쳐서 고르고, 아니면 문의 내용 칸에 직접 입력합니다.
    """
    if pick:
        box = page.get_by_label("예시 문의 고르기")
        click(page, box)
        human_keys(page, message[:8])  # 선택 상자는 검색이 되므로 앞부분만 쳐도 찾습니다
        time.sleep(0.5)
        page.keyboard.press("Enter")
        wait_idle(page, 0.8)
    else:
        slow_type(page, page.get_by_label("문의 내용"), message)
    if channel:
        click(page, page.get_by_text(channel, exact=True), 0.3)
        wait_idle(page, 0.5)
    if sender:
        slow_type(page, page.get_by_label("발신자(가짜 번호)"), sender)
        page.keyboard.press("Tab")
    click(page, page.get_by_role("button", name="📨 수신 시뮬레이션"))
    wait_idle(page, 1, run=True)


def reply_bubble(page):
    return page.get_by_text("보낼 답장", exact=False)


def step(page, label):
    return page.get_by_text(label, exact=False)


def s04(page):
    open_app(page, reset=True)
    say(0)  # 페이지가 다 뜬 뒤부터 사용 (로딩 화면은 버림)
    say(1)
    point(page, (130, 120))  # 사이드바 'LLM 모드' 표시
    say(2)
    ask_send(page, "외부숙소 4인실 4명이면 얼마예요?", channel="kakao", pick=True)
    say(3)
    point(page, step(page, "처리 완료"))
    say(4)
    for lab in ("1. 필터", "2. 분류", "3. 응대", "5. 발송"):
        point(page, step(page, lab), pause=1.2, steps=20)
    say(5)
    point(page, reply_bubble(page))
    page.mouse.move(W * 0.72, H * 0.72, steps=25)


def s05(page):
    open_app(page)
    say(0)  # 페이지가 다 뜬 뒤부터 사용 (로딩 화면은 버림)
    ask_send(page, "그럼 2인실 2명은 얼마예요?", channel="kakao")
    say(1)
    point(page, reply_bubble(page))
    page.mouse.move(W * 0.66, H * 0.66, steps=20)
    say(2)
    page.mouse.move(W * 0.72, H * 0.7, steps=30)
    say(3)
    ask_send(page, "감사합니다~", channel="kakao")
    point(page, reply_bubble(page))
    page.mouse.move(W * 0.68, H * 0.75, steps=25)


def s06(page):
    open_app(page, date="2027-08-03")
    say(0)  # 페이지가 다 뜬 뒤부터 사용 (로딩 화면은 버림)
    say(1)
    point(page, (150, 560))  # 사이드바 기준 날짜 '행사 2일째'
    say(2)
    ask_send(page, "지금 목원대 정문인데 셔틀이 안 보여요 급해요", channel="sms", sender="010-0000-2222", pick=True)
    say(3)
    point(page, step(page, "2. 분류"))
    say(4)
    point(page, reply_bubble(page))
    page.mouse.move(W * 0.7, H * 0.72, steps=25)
    point(page, step(page, "4. 담당자 알림"))
    say(5)
    page.mouse.move(W * 0.72, H * 0.6, steps=30)


def s07(page):
    open_app(page, date="2027-08-03")
    say(0)  # 페이지가 다 뜬 뒤부터 사용 (로딩 화면은 버림)
    say(1)
    ask_send(page, "반려견 데려가도 되나요?", sender="010-0000-3333", pick=True)
    point(page, reply_bubble(page))
    say(2)
    point(page, step(page, "4. 담당자 알림"))
    say(3)
    ask_send(page, "[광고] 여름 특가 숙박 50% 할인", pick=True)
    point(page, step(page, "1. 필터"))


def s10(page):
    # 14주차 1교시: 계획 수립 중 → 실행 중 → 완료(처리 시간) 상태 표시, 그리고 처리할 수 없는 요청 안내
    open_app(page, date="2027-07-26")
    say(0)  # 페이지가 다 뜬 뒤부터 사용 (로딩 화면은 버림)
    click(page, page.get_by_role("tab", name="🧭 운영자 명령"))
    wait_idle(page, 0.8)
    say(1)
    chat = page.get_by_placeholder("무엇을 도와드릴까요?")
    slow_type(page, chat, "이번 주 문의 통계 리포트 만들고 참석자 리마인더도 보내줘")
    chat.press("Enter")
    wait_idle(page, 1, timeout=180000, run=True)
    say(2)
    page.mouse.move(W * 0.6, H * 0.6, steps=15)
    scroll(page, 500, steps=50)
    say(3)
    scroll(page, 500, steps=50)
    say(4)
    chat = page.get_by_placeholder("무엇을 도와드릴까요?")
    slow_type(page, chat, "제주도 비행기 표 예매해줘")
    chat.press("Enter")
    wait_idle(page, 1, timeout=180000, run=True)
    say(5)
    page.mouse.move(W * 0.6, H * 0.6, steps=15)
    scroll(page, 3000, steps=40)


def s11(page):
    open_app(page, date="2027-07-26")
    say(0)  # 페이지가 다 뜬 뒤부터 사용 (로딩 화면은 버림)
    click(page, page.get_by_role("tab", name="📊 운영 리포트"))
    wait_idle(page, 0.8)
    click(page, page.get_by_role("button", name="📊 리포트 생성"))
    wait_idle(page, 1, timeout=180000, run=True)
    page.mouse.move(W * 0.6, H * 0.6, steps=15)
    for _ in range(4):  # 그래프 → 표 → FAQ 제안 → 할 일 순서로 천천히 내려가며 보여 줍니다
        scroll(page, 380, steps=30)
        time.sleep(0.8)
    say(1)
    dl = page.get_by_role("button", name="📄 PDF 다운로드")
    if dl.count():
        point(page, dl)
    say(2)
    scroll(page, -900, steps=40)


def s12(page):
    open_app(page, date="2027-08-01")
    say(0)  # 페이지가 다 뜬 뒤부터 사용 (로딩 화면은 버림)
    click(page, page.get_by_role("tab", name="⏰ 리마인더"))
    wait_idle(page, 0.8)
    click(page, page.get_by_role("button", name="⏰ 조건 평가 → 발송함에 넣기"))
    wait_idle(page, 1, timeout=180000, run=True)
    say(1)
    page.mouse.move(W * 0.6, H * 0.6, steps=15)
    scroll(page, 250, steps=40)
    time.sleep(4)
    scroll(page, 250, steps=40)
    say(2)
    page.mouse.wheel(0, -5000)
    time.sleep(0.5)
    click(page, page.get_by_role("tab", name="📮 발송함(모의)"))
    wait_idle(page, 1)
    page.mouse.move(W * 0.6, H * 0.6, steps=15)
    scroll(page, 600, steps=60)


# ---------------- 12~13주차 새 장면 (대화형 상담 탭) ----------------
def chat_say(page, text):
    """'💬 대화형 상담' 탭의 채팅 입력칸에 참석자 메시지를 치고 답장이 나올 때까지 기다립니다."""
    box = page.get_by_placeholder("참석자 메시지를 입력하세요")
    slow_type(page, box, text)
    box.press("Enter")
    wait_idle(page, 1, timeout=180000, run=True)
    page.mouse.move(W * 0.6, H * 0.55, steps=15)
    scroll(page, 1500, steps=30)  # 마지막 답장과 'LangGraph 처리 단계'가 보이게 아래로


def s08(page):
    # 12주차 2교시 Function Calling: 이름이 빠지면 되묻고 → 좌석 확인 → 예약 도구 → 예약번호
    open_app(page, reset=True)
    say(0)  # 페이지가 다 뜬 뒤부터 사용 (로딩 화면은 버림)
    say(1)
    click(page, page.get_by_role("tab", name="💬 대화형 상담"))
    wait_idle(page, 0.8)
    say(2)
    chat_say(page, "8월 3일 아침 9시 셔틀 2자리 예약하고 싶어요")
    say(3)
    chat_say(page, "김은혜입니다")
    say(4)
    click(page, page.get_by_text("셔틀 좌석 예약 DB (모의) 보기"))
    time.sleep(1)
    scroll(page, 800, steps=20)


def s09(page):
    # 12주차 3교시 다국어: 언어 감지 → 한국어로 RAG·도구 → 문화 맞춤 번역(용어집)
    open_app(page)
    say(0)  # 페이지가 다 뜬 뒤부터 사용 (로딩 화면은 버림)
    click(page, page.get_by_role("tab", name="💬 대화형 상담"))
    wait_idle(page, 0.8)
    say(1)
    chat_say(page, "How much is a 2-person room at the external lodging?")
    say(2)
    page.mouse.move(W * 0.62, H * 0.5, steps=30)
    say(3)
    chat_say(page, "8月3日の朝、シャトルバスは何時に出発しますか？")
    say(4)
    page.mouse.move(W * 0.62, H * 0.45, steps=30)


def show_recovery(page):
    """마지막 답장의 실패-극복 패널(빨강 → 노랑 → 초록 + 로그)이 화면 가운데 오도록 스크롤합니다."""
    err = page.locator('[data-testid="stAlertContentError"]').last
    if err.count():
        err.evaluate("e => e.scrollIntoView({behavior: 'smooth', block: 'start'})")
        time.sleep(0.8)
        scroll(page, -300, steps=15)  # 답장 끝부분(경로·처리 시간)도 함께 보이게 조금 위로
        point(page, err)


def s13(page):
    # 실패-극복 하이라이트 (13주차 3교시 기능 + 14주차 1교시 연출):
    # ① '1번만 실패' → 1회차 오류(빨강) → 재시도 성공(노랑→초록) + 로그
    # ② '계속 실패' → 2회 실패 → 규칙 모드 폴백으로도 정확한 답
    open_app(page, reset=True)
    say(0)  # 페이지가 다 뜬 뒤부터 사용 (로딩 화면은 버림)
    click(page, page.get_by_role("tab", name="💬 대화형 상담"))
    wait_idle(page, 0.8)
    say(1)
    click(page, page.get_by_text("1번만 실패", exact=True))
    wait_idle(page, 1)
    chat_say(page, "외부숙소 4인실 4명이면 얼마예요?")
    say(2)
    show_recovery(page)
    for sel in ('[data-testid="stAlertContentWarning"]', '[data-testid="stAlertContentSuccess"]'):
        loc = page.locator(sel).last
        if loc.count():
            point(page, loc, pause=1.0)
    say(3)
    code = page.locator('[data-testid="stCode"]').last
    if code.count():
        point(page, code)
    say(4)
    page.mouse.wheel(0, -5000)
    time.sleep(0.4)
    click(page, page.get_by_text("계속 실패", exact=True))
    wait_idle(page, 1)
    say(5)
    chat_say(page, "외부숙소 2인실 2명이면 얼마예요?")
    show_recovery(page)
    say(6)
    page.mouse.move(W * 0.62, H * 0.62, steps=30)


# ---------------- 문서·터미널 장면 ----------------
# 문서 장면은 문장 길이(sentence_cuts.json)만큼 화면을 보여 주도록 hold 를 계산합니다.
def hold_for(num, ks, extra=0.0):
    d = sent_durs(num)
    return max(3.0, sum(d[k] for k in ks if k < len(d)) - 1.6 + extra)


def s01(page):
    say(0)
    image_page(page, crop_png(pdf_page_png(1), 0.0, 0.45), "AI에이전트서비스개발 개인 프로젝트", hold=hold_for(1, range(4)), zoom=1.08)


def s02(page):
    say(0)
    image_page(page, ROOT / "docs" / "images" / "diagram_growth.png", "성장 이야기: v0 → 멀티 에이전트", hold=hold_for(2, range(5)), zoom=1.15)


def s03(page):
    say(0)
    image_page(page, ROOT / "docs" / "images" / "diagram_architecture.png", "전체 구조", hold=hold_for(3, range(6)), zoom=1.2)


def s14(page):
    # 화면에 보이는 테스트 결과는 녹화 직전에 실제로 실행한 출력입니다 (오프라인 모드로 실행).
    res = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=ROOT, capture_output=True, text=True,
                         env={**__import__("os").environ, "LLM_PROVIDER": "offline"})
    say(0)
    image_page(page, pdf_page_png(find_pdf_page("8. 트러블슈팅") + 1), "트러블슈팅 기록 (개발 문서 8장)", hold=hold_for(14, [0, 1]), zoom=1.1)
    say(2)
    terminal_page(page, "python -m pytest -q tests", res.stdout.strip()[-1500:])


def s15(page):
    # 같은 32건 비교표(7.9) → LangGraph 회귀(7.16) → 회고(10장) → 향후 계획·GitHub 카드
    say(0)
    h = hold_for(15, [0])
    image_page(page, pdf_page_png(find_pdf_page("7.9 예시")), "같은 32건: 규칙 모드 vs Claude", hold=h * 0.5, zoom=1.15)
    image_page(page, pdf_page_png(find_pdf_page("7.16 LangGraph")), "LangGraph 전환 뒤 회귀 확인 (7.16)", hold=max(2.0, h * 0.5 - 2.3), zoom=1.1)
    say(1)
    image_page(page, ROOT / "docs" / "images" / "card_outro.png", "향후 계획 · GitHub", hold=hold_for(15, [1, 2, 3], extra=3.0), zoom=1.04)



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
