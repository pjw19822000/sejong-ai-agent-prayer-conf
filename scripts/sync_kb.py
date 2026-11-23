"""기존 v0 자동응답 시스템의 지식베이스를 이 프로젝트로 '가려서' 복사하는 스크립트.

- 원본 저장소는 읽기만 합니다 (수정·커밋 없음).
- 과제물은 학과 홈페이지에 공개될 수 있으므로 개인 휴대폰 번호, 개인 이름, 계좌번호를 가립니다.
  교회 사무실 대표번호(기관 번호)와 강사 이름 같은 공개 정보는 그대로 둡니다.

사용법:
    python scripts/sync_kb.py [원본 knowledge.md 경로]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

DEFAULT_SRC = Path("/home/box/repos/prayer-conference-autoreply/kb/knowledge.md")
DST = Path(__file__).resolve().parents[1] / "data" / "knowledge.md"

# 개인 이름 → 역할 이름
NAME_MAP = {
    "등록담당 문희정 전도사": "등록담당 전도사",
    "문희정 전도사": "등록담당 전도사",
    "이동수 목사": "내부숙소 담당 목사",
    "김은국 목사": "외부숙소 담당 목사",
    " 김은국": " (예금주 비공개)",
}


def sanitize(text: str) -> str:
    """개인정보를 가린 텍스트를 돌려줍니다."""
    # 1) 휴대폰 번호: 끝 4자리만 남김 (기존 시스템 로그 방식과 같음)
    text = re.sub(r"010-\d{3,4}-(\d{4})", r"010-****-\1", text)
    # 2) 계좌번호: 숫자 전부 가림
    text = re.sub(r"(농협 )[\d-]{10,}", r"\1***-****-****-** (과제용 사본에서 가림)", text)
    # 3) 개인 이름 → 역할
    for k, v in NAME_MAP.items():
        text = text.replace(k, v)
    header = (
        "<!-- 과제용 사본: 원본 kb/knowledge.md(prayer-conference-autoreply)에서 "
        "개인 휴대폰 번호·이름·계좌를 가렸습니다. scripts/sync_kb.py 로 생성 -->\n"
    )
    return header + text


def main() -> None:
    """원본을 읽어 가린 사본을 data/knowledge.md 에 씁니다."""
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SRC
    try:
        raw = src.read_text(encoding="utf-8")
    except FileNotFoundError:
        sys.exit(f"원본 지식베이스를 찾을 수 없습니다: {src}")
    DST.parent.mkdir(parents=True, exist_ok=True)
    DST.write_text(sanitize(raw), encoding="utf-8")
    print(f"저장 완료: {DST} ({len(raw):,}자 → 개인정보 가림)")


if __name__ == "__main__":
    main()
