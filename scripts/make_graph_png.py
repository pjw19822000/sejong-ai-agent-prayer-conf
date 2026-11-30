"""LangGraph 그래프 구조를 그대로 그림으로 저장합니다 (14주차 1교시: 사이드바에 워크플로우 다이어그램).

graph.get_graph().draw_mermaid() 결과를 docs/diagrams/langgraph_flow.mmd 로 저장하고,
mermaid-cli(mmdc)가 있으면 docs/images/langgraph_flow.png 로 변환합니다.
사용: python scripts/make_graph_png.py [--mmdc 경로]
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("LLM_PROVIDER", "offline")  # 구조만 그리면 되므로 키 없이 실행

from prayer_agent.orchestrator import Orchestrator  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--mmdc", default=shutil.which("mmdc") or "/workspace/sejong/tools-mmdc/node_modules/.bin/mmdc")
args = ap.parse_args()

mmd = Orchestrator().graph.get_graph().draw_mermaid()
# 노드 이름(함수명) 옆에 화면 trace 와 같은 한글 단계명을 붙여 읽기 쉽게 합니다. 연결선은 그래프 그대로입니다.
LABELS = {"guard": "1. 필터", "detect_lang": "1-1. 언어 감지", "foreign_offline": "외국어·오프라인 → 담당자",
          "classify": "2. 분류", "respond": "3. 응대 (실패 시 재시도)", "rule_fallback": "3-1. 규칙 폴백",
          "quality": "3-2. 품질 검사", "localize": "3-3. 다국어 응답", "default_localized": "3-4. 번역 폴백",
          "notify": "4. 담당자 알림", "send": "5. 발송(모의)"}
for k, v in LABELS.items():
    mmd = mmd.replace(f"\t{k}({k})", f'\t{k}("{k}<br/>{v}")')
src = ROOT / "docs" / "diagrams" / "langgraph_flow.mmd"
src.write_text(mmd, encoding="utf-8")
print("저장:", src.relative_to(ROOT))
out = ROOT / "docs" / "images" / "diagram_langgraph_flow.png"  # build_pdf.py 와 같은 이름 규칙
if Path(args.mmdc).exists():
    import json
    import tempfile
    pptr = Path(tempfile.gettempdir()) / "pptr.json"
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    pptr.write_text(json.dumps({"executablePath": chrome, "args": ["--no-sandbox"]} if chrome else {}))
    cfg = ROOT / "docs" / "diagrams" / "mermaid-config.json"  # 한글 폰트
    subprocess.run([args.mmdc, "-p", str(pptr), "-c", str(cfg), "-i", str(src), "-o", str(out),
                    "-s", "2", "-b", "white"], check=True, capture_output=True)
    print("저장:", out.relative_to(ROOT))
else:
    print("mmdc 가 없어 PNG 변환은 건너뜀 (https://mermaid.live 에 .mmd 를 붙여 넣어도 됩니다)")
