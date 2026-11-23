"""문서용 스크린샷을 자동으로 찍는 스크립트 (Playwright + 설치된 Chrome).

먼저 `streamlit run src/app.py --server.port 8601` 을 띄운 뒤 실행합니다.
"""

import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

# 인자: [ops]  → 운영자 화면(06~10)만 다시 찍습니다 (Claude 호출을 아끼려고).
ONLY_OPS = "ops" in sys.argv[1:]
URL = next((a for a in sys.argv[1:] if a.startswith("http")), "http://localhost:8601")
OUT = Path(__file__).resolve().parents[1] / "docs" / "images"
OUT.mkdir(parents=True, exist_ok=True)


def wait_idle(page, sec=2.5, timeout=180000):
    """Streamlit 은 재실행이 끝날 때까지 'Running' 표시가 있어 그동안 기다립니다.

    Claude 모드의 Supervisor 는 리포트+리마인더까지 40초 넘게 걸려, 처음의 20초 제한으로는
    '작업 처리 중' 화면이 찍혔습니다 → 기본 제한을 180초로 늘렸습니다.
    """
    time.sleep(sec)
    try:
        page.wait_for_selector('[data-testid="stStatusWidget"]', state="detached", timeout=timeout)
    except Exception:
        pass
    time.sleep(0.8)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--lang=ko-KR"])
    page = browser.new_page(viewport={"width": 1440, "height": 1500}, device_scale_factor=1)
    page.goto(URL)
    wait_idle(page, 5)
    # 초기화
    page.get_by_role("button", name="🔄 시연 초기화 (발송함·대화 기록 비우기)").click()
    wait_idle(page)
    if not ONLY_OPS:
        page.screenshot(path=str(OUT / "01_home.png"))

    def ask(msg, fname):
        box = page.get_by_label("문의 내용")
        box.fill(msg)
        page.get_by_role("button", name="📨 수신 시뮬레이션").click()
        wait_idle(page, 3)
        page.screenshot(path=str(OUT / fname), full_page=True)

    if not ONLY_OPS:
        ask("외부숙소 4인실 4명이면 얼마예요?", "02_inquiry_fee.png")
        # 행사 당일(8/3)로 기준 날짜를 바꿔 긴급 문의를 시연합니다.
        page.goto(URL + "/?date=2027-08-03")
        wait_idle(page, 4)
        ask("지금 목원대 정문인데 셔틀이 안 보여요 급해요", "03_inquiry_urgent.png")
        ask("감사합니다~", "03b_inquiry_closing.png")  # 같은 발신자의 마무리 인사 → 마무리 문구
        ask("반려견 데려가도 되나요?", "04_inquiry_unknown.png")
        ask("[광고] 여름 특가 숙박 50% 할인", "05_inquiry_ad.png")
    page.goto(URL + "/?date=2027-07-26")
    wait_idle(page, 4)

    # 운영자 명령
    page.get_by_role("tab", name="🧭 운영자 명령").click()
    wait_idle(page, 1)
    chat = page.get_by_placeholder("무엇을 도와드릴까요?")
    chat.fill("이번 주 문의 통계 리포트 만들고 참석자 리마인더도 보내줘")
    chat.press("Enter")
    wait_idle(page, 4)
    page.screenshot(path=str(OUT / "06_supervisor.png"), full_page=True)

    # 리포트
    page.get_by_role("tab", name="📊 운영 리포트").click()
    wait_idle(page, 1)
    page.get_by_role("button", name="📊 리포트 생성").click()
    wait_idle(page, 4)
    page.screenshot(path=str(OUT / "07_report.png"), full_page=True)

    # 리마인더: 행사 전날(D-1) 기준으로 조건이 여러 개 걸리는 모습을 찍습니다.
    page.goto(URL + "/?date=2027-08-01")
    wait_idle(page, 4)
    page.get_by_role("tab", name="⏰ 리마인더").click()
    wait_idle(page, 1)
    page.get_by_role("button", name="⏰ 조건 평가 → 발송함에 넣기").click()
    wait_idle(page, 3)
    page.screenshot(path=str(OUT / "08_reminder.png"), full_page=True)

    # 발송함
    page.get_by_role("tab", name="📮 발송함(모의)").click()
    wait_idle(page, 2)
    page.screenshot(path=str(OUT / "09_outbox.png"), full_page=True)

    # 홍보
    page.get_by_role("tab", name="📣 홍보 문구").click()
    wait_idle(page, 1)
    page.get_by_role("button", name="📣 문구 생성").click()
    wait_idle(page, 3)
    page.screenshot(path=str(OUT / "10_promo.png"), full_page=True)
    browser.close()
print("saved to", OUT)
