"""docs/dev-doc.md → docs/dev-doc.pdf 변환 스크립트.

1) ```mermaid 블록을 미리 렌더링한 PNG(docs/images/diagram_*.png)로 바꾸고
   (다이어그램 원본: docs/diagrams/*.mmd, 렌더링: mermaid-cli `mmdc`)
2) QR 이미지(docs/images/qr_*.png)가 있으면 표지에 넣고, 없으면 빈 자리 상자를 그립니다.
3) Markdown → HTML(나눔고딕) → 크롬 헤드리스로 A4 PDF 인쇄.

사용법: python scripts/build_pdf.py [--mmdc 경로]
"""

import argparse
import re
import shutil
import subprocess
from pathlib import Path

import markdown
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
IMG = DOCS / "images"

CSS = """
@page { size: A4; margin: 16mm 15mm 18mm 15mm; }
body { font-family: 'NanumGothic', 'Noto Sans CJK KR', 'Malgun Gothic', sans-serif; font-size: 10.3pt;
       line-height: 1.62; color: #1d1d1f; }
h1 { font-size: 22pt; color: #12355b; border-bottom: 3px solid #12355b; padding-bottom: 6px; margin-top: 0; }
h2 { font-size: 15pt; color: #12355b; border-left: 6px solid #4a90d9; padding-left: 8px; margin-top: 26px;
     page-break-after: avoid; }
h3 { font-size: 12pt; color: #234; margin-top: 18px; page-break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 8px 0 12px; font-size: 9.2pt; page-break-inside: auto; }
th, td { border: 1px solid #c9d3df; padding: 5px 7px; vertical-align: top; }
th { background: #e8f0fa; }
tr { page-break-inside: avoid; }
code { background: #f2f4f7; padding: 1px 4px; border-radius: 3px; font-size: 9pt; }
pre { background: #f6f8fa; border: 1px solid #e1e4e8; padding: 9px; border-radius: 6px; white-space: pre-wrap;
      font-size: 8.8pt; page-break-inside: avoid; }
blockquote { border-left: 4px solid #f0b429; background: #fffaf0; margin: 10px 0; padding: 6px 12px; color: #5a4a1a; }
img { max-width: 100%; border: 1px solid #d0d7de; border-radius: 4px; page-break-inside: avoid; }
img.diagram { border: none; display: block; margin: 6px auto; }
img.diagram.tall { max-height: 190mm; width: auto; }
img.shot { display: block; margin: 4px auto 10px; max-height: 118mm; width: auto; max-width: 100%; }
.qr { display: inline-block; width: 34mm; height: 34mm; border: 2px dashed #8aa; color: #678; font-size: 8.5pt;
      text-align: center; padding-top: 11mm; box-sizing: border-box; }
hr { border: none; border-top: 1px solid #dde3ea; margin: 18px 0; }
"""


def replace_mermaid(md: str) -> str:
    """<!-- diagram: 이름 --> 다음의 mermaid 블록을 렌더링된 PNG 로 바꿉니다."""
    def sub(m):
        name = m.group(1)
        cls = "diagram tall" if name == "architecture" else "diagram"
        return f'<img class="{cls}" src="images/diagram_{name}.png" alt="{name} 다이어그램">'
    return re.sub(r"<!-- diagram: (\w+) -->\s*```mermaid.*?```", sub, md, flags=re.S)


def replace_qr(md: str) -> str:
    """QR 자리를 이미지 또는 빈 상자로 바꿉니다."""
    cells = []
    for name, label in (("github", "GitHub QR"), ("video", "시연 영상 QR")):
        png = IMG / f"qr_{name}.png"
        if png.exists():
            url = (IMG / f"qr_{name}.txt").read_text(encoding="utf-8") if (IMG / f"qr_{name}.txt").exists() else ""
            cells.append(f'<img src="images/qr_{name}.png" style="width:34mm;border:none"><br><small>{url}</small>')
        else:
            cells.append(f'<span class="qr">{label}<br>(주소 확정 후 삽입)</span>')
    return re.sub(r"\| \[GitHub QR 자리.*?\|\n", f"| {cells[0]} | {cells[1]} |\n", md)


def crop_shot(name: str) -> str:
    """스크린샷 아래쪽의 빈 여백을 잘라 doc_<이름>.png 로 저장하고 파일 이름을 돌려줍니다."""
    from PIL import Image, ImageOps

    im = Image.open(IMG / f"{name}.png").convert("RGB")
    # 사이드바(왼쪽 약 205px)를 제외한 본문 영역에서 내용이 있는 마지막 줄을 찾습니다.
    body = ImageOps.invert(im.crop((210, 0, im.width, im.height)).convert("L"))
    box = body.point(lambda v: 255 if v > 12 else 0).getbbox()
    bottom = min(im.height, (box[3] + 30) if box else im.height)
    out = f"doc_{name}.png"
    im.crop((0, 0, im.width, max(bottom, 500))).save(IMG / out)
    return out


def render_diagrams(mmdc: str) -> None:
    """mmdc 가 있으면 .mmd 원본을 PNG 로 다시 렌더링합니다 (없으면 기존 PNG 사용)."""
    if not mmdc or not Path(mmdc).exists():
        print("- mmdc 없음: 기존 다이어그램 PNG 를 사용합니다.")
        return
    import json
    import tempfile

    # 설치된 크롬을 쓰도록 puppeteer 설정을 임시 파일로 만듭니다 (크롬 별도 다운로드 불필요).
    pptr = Path(tempfile.gettempdir()) / "pptr.json"
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    pptr.write_text(json.dumps({"executablePath": chrome, "args": ["--no-sandbox"]} if chrome else {}))
    cfg = DOCS / "diagrams" / "mermaid-config.json"  # 한글 폰트(나눔고딕) 지정
    for src in (DOCS / "diagrams").glob("*.mmd"):
        subprocess.run([mmdc, "-p", str(pptr), "-c", str(cfg), "-i", str(src),
                        "-o", str(IMG / f"diagram_{src.stem}.png"), "-s", "2", "-b", "white"], check=True,
                       capture_output=True)
        print(f"- 렌더링: {src.name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mmdc", default=shutil.which("mmdc") or "/workspace/sejong/tools-mmdc/node_modules/.bin/mmdc")
    args = parser.parse_args()
    render_diagrams(args.mmdc)

    md = (DOCS / "dev-doc.md").read_text(encoding="utf-8")
    md = replace_qr(replace_mermaid(md))
    # 스크린샷은 문서용으로 아래 빈 공간을 잘라 낸 사본(images/doc_*.png)을 씁니다.
    md = re.sub(r"!\[([^\]]*)\]\(images/(\d\w*)\.png\)",
                lambda m: f'<img class="shot" alt="{m.group(1)}" src="images/{crop_shot(m.group(2))}">', md)
    body = markdown.markdown(md, extensions=["tables", "fenced_code", "sane_lists"])
    html = f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><style>{CSS}</style></head><body>{body}</body></html>"
    html_path = DOCS / "dev-doc.html"
    html_path.write_text(html, encoding="utf-8")

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=shutil.which("google-chrome") or None)
        page = browser.new_page()
        page.goto(html_path.as_uri())
        page.wait_for_load_state("networkidle")
        page.pdf(path=str(DOCS / "dev-doc.pdf"), format="A4", print_background=True,
                 display_header_footer=True, header_template="<span></span>",
                 footer_template="<div style='font-size:8px;width:100%;text-align:center;color:#888'>"
                                 "기도 컨퍼런스 운영 에이전트 · <span class='pageNumber'></span> / "
                                 "<span class='totalPages'></span></div>",
                 margin={"top": "16mm", "bottom": "18mm", "left": "15mm", "right": "15mm"})
        browser.close()
    html_path.unlink()  # 중간 파일 정리
    print("저장:", DOCS / "dev-doc.pdf")


if __name__ == "__main__":
    main()
