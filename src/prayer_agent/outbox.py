"""모의 발송함(Outbox).

이 과제 프로젝트는 실제 문자·카카오톡을 보내지 않습니다.
보낼 메시지를 outputs/outbox.jsonl 에 기록만 하고, 실제 발송은 기존 운영 시스템의
MacroDroid(휴대폰 자동화) 파이프라인이 맡는다는 전제로 설계했습니다.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import List

from .config import OUTPUT_DIR

logger = logging.getLogger("prayer_agent.outbox")
# JSON Lines 형식: 한 줄에 메시지 하나. 파일 끝에 덧붙이기만 하므로 여러 에이전트가 기록해도 순서가 유지됩니다.
OUTBOX_PATH = OUTPUT_DIR / "outbox.jsonl"


def queue_message(recipient: str, channel: str, text: str, kind: str, meta: dict | None = None,
                  path: Path = OUTBOX_PATH) -> dict:
    """메시지를 모의 발송함에 넣습니다. 실제 전송은 하지 않습니다.

    Returns:
        기록된 항목(dict). status 는 항상 'queued(mock)'.
    """
    # 한 줄에 JSON 하나(JSONL) 형식 → 파일 끝에 덧붙이기만 하면 되고, 나중에 DB 로 옮기기도 쉽습니다.
    # kind: auto_reply(자동 답장) / staff_alert(운영팀 알림) / reminder:<규칙> 중 하나
    item = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "recipient": recipient,
        "channel": channel,
        "kind": kind,
        "text": text,
        "status": "queued(mock) - 실제 발송 안 함",
        "meta": meta or {},
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # ensure_ascii=False: 한글이 \uXXXX 로 깨지지 않게 그대로 저장
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
        logger.info("[OUTBOX] %s → %s (%s) %d자", kind, recipient, channel, len(text))
    except OSError as exc:
        logger.error("발송함 기록 실패: %s", exc)
    return item


def read_outbox(path: Path = OUTBOX_PATH, limit: int = 50) -> List[dict]:
    """최근 발송함 항목을 최신순으로 돌려줍니다."""
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    # 최신 기록이 화면 맨 위에 오도록 뒤집고, 너무 길어지지 않게 limit 건만 보여 줍니다.
    return list(reversed(rows))[:limit]


def clear_outbox(path: Path = OUTBOX_PATH) -> None:
    """시연을 처음부터 다시 할 때 발송함을 비웁니다."""
    if path.exists():
        path.unlink()
