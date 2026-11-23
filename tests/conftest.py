"""테스트는 항상 오프라인 모드로 돌립니다 (API 키·네트워크·비용 없이 재현 가능)."""
import os
import sys
from pathlib import Path

os.environ["LLM_PROVIDER"] = "offline"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
