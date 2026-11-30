"""장면별 화면 녹화(docs/video/scenes/sceneNN.mp4) + 내레이션 mp3 → 시연 영상 (ffmpeg).

내레이션 입력 (docs/narration.md 의 s01~sNN 과 같은 번호. 장면 수 N 은 narration.md 에서 자동으로 셉니다):
  1) 장면별 파일:  docs/video/audio/s01.mp3 ~ sNN.mp3        (권장)
  2) 한 파일:      docs/video/audio/narration.mp3            → 장면 사이 2초 이상 쉰 구간에서 N조각으로 자동 분할
장면을 하나 더할 때(예: 마지막 강의): narration.md 에 '## s16 · 제목 (약 40초)' 를 쓰고
record_scenes.py 에 함수 s16 을 더한 뒤, 문서 장면이면 아래 DOC_SCENES 에 번호를 넣으면 됩니다.

싱크 규칙 (장면마다):
  - 장면 길이 = 내레이션 길이 + 앞 0.5초 + 뒤 0.8초
  - 화면이 짧으면 느리게 재생(문서 장면 최대 3배, 앱 장면 1.25배)한 뒤 남는 시간은 마지막 화면을 멈춤(tpad clone)
  - 화면이 길면 최대 1.8배까지 빠르게 재생
  - 자막: narration.md 문장을 장면 안에서 글자 수 비율로 나눠 SRT 로 만들고 영상에 입힘

사용법:
    python scripts/build_video.py --preview          # 목소리 없이 목표 길이로 → out/preview_no_voice_subs.mp4
    python scripts/build_video.py                    # 녹음으로 최종본 → out/final.mp4 (자막 포함)
    python scripts/build_video.py --audio docs/video/guide --name guide_tts   # 기계 음성 가이드로 싱크 점검
"""

import argparse
import json
import logging
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "docs" / "video"
SCENES = VIDEO / "scenes"
OUT = VIDEO / "out"
FONT_DIR = "/usr/share/fonts/truetype/sand-box/google/Nanum Gothic"
N = 0  # narration.md 의 장면 수 (main 에서 채움)
LEAD, TAIL, MAX_SPEED = 0.5, 0.8, 1.8
# 화면이 녹음보다 짧을 때 '느리게 재생'으로 채울 수 있는 최대 배율.
# 문서·다이어그램 장면(확대/스크롤 애니메이션)은 느리게 해도 자연스러워 3배까지, 앱 장면은 1.25배까지만.
DOC_SCENES = {1, 2, 3, 14, 15}
MAX_SLOW = {"doc": 3.0, "app": 1.25}
W, H = 1280, 720

# 자막에서는 읽기용 표기(한글 발음)를 원래 표기로 바꿔 보여 줍니다.
SUB_FIX = {"에이아이": "AI", "버전 영": "v0", "앤트로픽의 클로드 소넷": "Anthropic Claude Sonnet", "클로드": "Claude",
           "수퍼바이저": "Supervisor", "랭그래프": "LangGraph", "리포트랩": "ReportLab", "RAG": "RAG"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("build_video")


def run(cmd):
    """ffmpeg/ffprobe 실행. 실패하면 오류 끝부분을 보여 주고 멈춥니다."""
    res = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if res.returncode != 0:
        log.error("명령 실패: %s\n%s", " ".join(map(str, cmd[:6])), res.stderr[-1500:])
        raise SystemExit(1)
    return res


def duration(path: Path) -> float:
    """미디어 길이(초)."""
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path]).stdout
    return float(json.loads(out)["format"]["duration"])


def narration() -> dict:
    """narration.md → {번호: (목표 초, 문장 목록)}"""
    text = (ROOT / "docs" / "narration.md").read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"^## s(\d\d) · [^\n]*\(약 (\d+)초\)\n(.*?)(?=^## s|\Z)", text, re.S | re.M):
        body = m.group(3).strip()
        for a, b in SUB_FIX.items():
            body = body.replace(a, b)
        # 문장 단위로 자막을 나눕니다 (마침표·물음표 뒤 공백/줄바꿈 기준)
        sents = []
        for s in re.split(r"(?<=[.?!])\s+", body):
            s = s.strip()
            # 40자가 넘는 문장은 쉼표에서 한 번 더 나눠 자막이 두 줄을 넘지 않게 합니다.
            while len(s) > 40 and ", " in s[15:]:
                cut = s.index(", ", 15) + 1
                sents.append(s[:cut].strip())
                s = s[cut:].strip()
            if s:
                sents.append(s)
        out[int(m.group(1))] = (float(m.group(2)), sents)
    return out


def split_single(mp3: Path, out_dir: Path) -> None:
    """한 파일 녹음을 가장 긴 무음 N-1곳에서 잘라 s01~sNN.mp3 로 나눕니다."""
    err = run(["ffmpeg", "-i", mp3, "-af", "silencedetect=noise=-35dB:d=1.2", "-f", "null", "-"]).stderr
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    gaps = sorted(zip(starts, ends), key=lambda g: g[1] - g[0], reverse=True)[: N - 1]
    if len(gaps) < N - 1:
        log.error("쉬는 구간이 %d곳뿐이라 %d장면으로 나눌 수 없습니다. 장면 사이를 2초 이상 쉬어 주세요.", len(gaps), N)
        raise SystemExit(1)
    cuts = [0.0] + sorted((s + e) / 2 for s, e in gaps) + [duration(mp3)]
    for i in range(N):
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3, "-ss", f"{cuts[i]:.2f}", "-to", f"{cuts[i+1]:.2f}",
             "-af", "silenceremove=start_periods=1:start_threshold=-40dB,areverse,"
                    "silenceremove=start_periods=1:start_threshold=-40dB,areverse",
             out_dir / f"s{i+1:02d}.mp3"])
    log.info("한 파일 녹음을 %d조각으로 나눴습니다: %s", N, [round(c, 1) for c in cuts])


def build_part(n: int, target: float, audio, work: Path) -> Path:
    """장면 하나를 target 초 길이로 맞추고(빨리/멈춤), 소리(없으면 무음)를 붙입니다."""
    video = SCENES / f"scene{n:02d}.mp4"
    v_len = duration(video)
    if v_len > target:  # 화면이 길면 빠르게 (최대 1.8배)
        speed = min(v_len / target, MAX_SPEED)
    else:  # 화면이 짧으면 먼저 느리게 재생해 채우고, 그래도 모자라면 마지막 화면을 멈춤
        slow = MAX_SLOW["doc" if n in DOC_SCENES else "app"]
        speed = max(v_len / target, 1 / slow)
    final = max(target, v_len / speed)
    pad = max(0.0, final - v_len / speed)
    vf = (f"setpts=PTS/{speed:.4f},tpad=stop_mode=clone:stop_duration={pad:.2f},"
          f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:white,fps=30")
    out = work / f"part{n:02d}.mp4"
    if audio:
        af = f"[1:a]adelay={int(LEAD*1000)}:all=1,apad,aresample=44100[a]"
        inputs = ["-i", video, "-i", audio]
    else:  # 미리보기: 무음 트랙을 넣어 두면 이어 붙일 때 형식이 맞습니다
        af = "[1:a]aresample=44100[a]"
        inputs = ["-i", video, "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", f"[0:v]{vf}[v];{af}",
         "-map", "[v]", "-map", "[a]", "-t", f"{final:.2f}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "21",
         "-c:a", "aac", "-b:a", "160k", out])
    log.info("s%02d: 목표 %.1f초 · 화면 %.1f초 → %.1f초 (×%.2f, 멈춤 %.1f초)", n, target, v_len, final, speed, pad)
    return out


def srt_time(t: float) -> str:
    """초 → SRT 시각 문자열 (00:01:02,345)."""
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def main():
    global LEAD, TAIL, MAX_SPEED
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", default=str(VIDEO / "audio"), help="s01.mp3~sNN.mp3 (또는 narration.mp3) 폴더")
    ap.add_argument("--preview", action="store_true", help="목소리 없이 narration.md 목표 길이로 미리보기")
    ap.add_argument("--name", default=None, help="출력 파일 이름 (기본: final 또는 preview_no_voice_subs)")
    ap.add_argument("--no-subs", action="store_true", help="자막 없이")
    ap.add_argument("--lead", type=float, default=LEAD, help="장면 시작 후 목소리까지 쉼(초)")
    ap.add_argument("--tail", type=float, default=TAIL, help="목소리 끝난 뒤 다음 장면까지 쉼(초)")
    ap.add_argument("--max-speed", type=float, default=MAX_SPEED, help="화면이 길 때 최대 빠르기 배수")
    args = ap.parse_args()

    LEAD, TAIL, MAX_SPEED = args.lead, args.tail, args.max_speed

    global N
    nar = narration()
    N = max(nar)
    missing = [n for n in range(1, N + 1) if n not in nar or not (SCENES / f"scene{n:02d}.mp4").exists()]
    if missing:
        log.error("narration.md 또는 scenes/ 에 빠진 장면 번호가 있습니다: %s", missing)
        raise SystemExit(1)
    log.info("장면 %d개 (narration.md 기준, 목표 합계 %.0f초)", N, sum(v[0] for v in nar.values()))
    audio_dir = Path(args.audio)
    audio_dir = audio_dir if audio_dir.is_absolute() else ROOT / audio_dir
    if not args.preview and not (audio_dir / "s01.mp3").exists() and (audio_dir / "narration.mp3").exists():
        split_single(audio_dir / "narration.mp3", audio_dir)
    name = args.name or ("preview_no_voice_subs" if args.preview else "final")
    work = OUT / f"_parts_{name}"
    work.mkdir(parents=True, exist_ok=True)

    parts, srt, t0 = [], [], 0.0
    for n in range(1, N + 1):
        goal, sents = nar[n]
        audio = None
        if args.preview:
            spoken = goal
        else:
            audio = audio_dir / f"s{n:02d}.mp3"
            if not audio.exists():
                log.error("녹음 파일이 없습니다: %s", audio)
                raise SystemExit(1)
            spoken = duration(audio)
        part = build_part(n, spoken + LEAD + TAIL, audio, work)
        parts.append(part)
        # 자막: 말하는 구간(LEAD ~ LEAD+spoken)을 문장 글자 수 비율로 나눔
        total = sum(len(s) for s in sents) or 1
        t = t0 + LEAD
        for s in sents:
            d = spoken * len(s) / total
            srt.append((t, t + d, s))
            t += d
        t0 += duration(part)

    OUT.mkdir(parents=True, exist_ok=True)
    srt_path = OUT / f"{name}.srt"
    srt_path.write_text("\n".join(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{txt}\n" for i, (a, b, txt) in enumerate(srt, 1)),
                        encoding="utf-8")
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
    joined = work / "joined.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined])
    out = OUT / f"{name}.mp4"
    if args.no_subs:  # +faststart: 재생 정보(moov)를 앞으로 → 채팅·브라우저에서 바로 재생
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", joined, "-c", "copy", "-movflags", "+faststart", out])
    else:
        style = "FontName=NanumGothic,FontSize=13,PrimaryColour=&H00FFFFFF,BackColour=&H80000000,BorderStyle=3,Outline=1,MarginV=22"
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", joined, "-vf",
             f"subtitles={srt_path}:fontsdir='{FONT_DIR}':force_style='{style}'",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "21", "-c:a", "copy", "-movflags", "+faststart", out])
    log.info("완성: %s (%.1f초) · 자막: %s", out, duration(out), srt_path.name)


if __name__ == "__main__":
    main()
