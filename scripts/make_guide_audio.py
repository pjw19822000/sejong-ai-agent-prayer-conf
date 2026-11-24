"""narration.md 를 TTS(gTTS)로 읽어 '가이드 음성'을 만듭니다 → docs/video/guide/s01.mp3 ~ sNN.mp3 (narration.md 장면 수만큼)

용도: 1) 녹음 전에 장면별 길이·말 속도를 참고, 2) build_video.py 싱크 파이프라인을 미리 검증.
최종 영상에는 정원 님이 직접 녹음한 목소리를 씁니다.
"""

import re
from pathlib import Path

from gtts import gTTS

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "video" / "guide"


def scenes() -> dict:
    """장면 번호 → 읽을 문장(자막·제목 줄 제외)."""
    text = (ROOT / "docs" / "narration.md").read_text(encoding="utf-8")
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"## s(\d\d)", line)
        if m:
            cur = int(m.group(1))
            out[cur] = []
        elif cur and line.strip() and not line.startswith(("#", "---", "-")):
            out[cur].append(line.strip().replace("[학과] [이름]", "발표자"))
    return {k: " ".join(v) for k, v in out.items()}


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for n, text in scenes().items():
        gTTS(text, lang="ko").save(str(OUT / f"s{n:02d}.mp3"))
        print(n, len(text), "자")
