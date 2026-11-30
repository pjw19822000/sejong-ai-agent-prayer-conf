"""시연 영상 마지막 장면(s15)과 발표 PPT 에 쓰는 '마무리 카드' 이미지를 만듭니다.

GitHub·영상 QR(docs/images/qr_*.png, scripts/make_qr.py 로 생성)이 있으면 넣고, 없으면 '주소 확정 후' 자리 상자를 그립니다.
사용: python scripts/make_outro_card.py  → docs/images/card_outro.png
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
IMG = ROOT / "docs" / "images"
FONT = "/usr/share/fonts/truetype/sand-box/google/Nanum Gothic/NanumGothic-{}.ttf"
W, H = 1600, 900


def font(size, weight="Regular"):
    try:
        return ImageFont.truetype(FONT.format(weight), size)
    except OSError:
        return ImageFont.load_default()


def main():
    im = Image.new("RGB", (W, H), "#ffffff")
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 14], fill="#3b5bdb")
    d.text((90, 80), "기도 컨퍼런스 운영 에이전트", font=font(60, "ExtraBold"), fill="#1f2933")
    d.text((90, 165), "문의 분류 → 근거 검색 → 답장 → 담당자 알림, 장애에도 멈추지 않게", font=font(32), fill="#52606d")
    d.text((90, 270), "향후 계획", font=font(38, "Bold"), fill="#3b5bdb")
    plans = ["운영자가 승인한 메시지만 실제 문자·카톡 시스템으로 발송",
             "답하지 못한 질문을 바로 지식베이스에 더하는 화면",
             "행사 당일 셔틀 위치 같은 실시간 정보 도구 연결"]
    for i, t in enumerate(plans):
        d.text((110, 335 + i * 62), f"{i + 1}. {t}", font=font(31), fill="#1f2933")
    for j, (name, label) in enumerate((("github", "GitHub 저장소"), ("video", "시연 영상"))):
        x, y, s = 1000 + j * 290, 540, 240
        qr = IMG / f"qr_{name}.png"
        if qr.exists():
            im.paste(Image.open(qr).convert("RGB").resize((s, s)), (x, y))
        else:
            d.rectangle([x, y, x + s, y + s], outline="#9aa5b1", width=4)
            d.text((x + 40, y + 95), "주소 확정 후", font=font(28), fill="#7b8794")
            d.text((x + 70, y + 135), "QR 삽입", font=font(28), fill="#7b8794")
        d.text((x + 20, y + s + 15), label, font=font(28, "Bold"), fill="#1f2933")
    url = (IMG / "qr_github.txt").read_text(encoding="utf-8").strip() if (IMG / "qr_github.txt").exists() else "github.com/(주소 확정 후 추가)"
    d.text((90, 640), "소스 코드·문서", font=font(34, "Bold"), fill="#3b5bdb")
    d.text((90, 695), url, font=font(34), fill="#1f2933")
    d.text((90, 800), "감사합니다", font=font(44, "ExtraBold"), fill="#1f2933")
    out = IMG / "card_outro.png"
    im.save(out)
    print("저장:", out.relative_to(ROOT))


if __name__ == "__main__":
    main()
