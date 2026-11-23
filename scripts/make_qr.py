"""포트폴리오 첫 장에 넣을 QR 코드(GitHub·시연 영상)를 만듭니다.

사용법:
    python scripts/make_qr.py --github https://github.com/아이디/저장소 --video https://youtu.be/영상
    (또는 .env 의 GITHUB_URL / VIDEO_URL 사용)
만든 뒤 python scripts/build_pdf.py 를 다시 실행하면 PDF 표지에 QR 이 들어갑니다.
"""

import argparse
import os
from pathlib import Path

import qrcode
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

parser = argparse.ArgumentParser()
parser.add_argument("--github", default=os.getenv("GITHUB_URL"))
parser.add_argument("--video", default=os.getenv("VIDEO_URL"))
args = parser.parse_args()

for name, url in (("github", args.github), ("video", args.video)):
    if not url:
        print(f"- {name}: 주소가 없어 건너뜀")
        continue
    path = ROOT / "docs" / "images" / f"qr_{name}.png"
    qrcode.make(url).save(path)
    (ROOT / "docs" / "images" / f"qr_{name}.txt").write_text(url, encoding="utf-8")
    print(f"- {name}: {path}")
