"""문장 단위 싱크 최종 영상: 장면 화면(1배속) + 본인 녹음(늘이거나 줄이지 않음) → docs/video/out/final.mp4

입력
  - docs/video/scenes/sceneNN.mp4 + sceneNN.json  (record_scenes.py 가 남긴 문장 시작 표시 marks: [[문장번호, 초], ...])
  - docs/video/audio/sNN.mp3                       (scripts/prepare_recording.py 로 쉼을 정리한 장면별 녹음)
  - docs/video/sync/sentence_cuts.json             (장면 녹음 안 '문장 사이 1초 쉼'의 가운데 시각)

규칙 (표시가 있는 문장마다 한 구간)
  - 화면 구간 = 이 표시 ~ 다음 표시, 목소리 구간 = 해당 문장(들) + 앞뒤 쉼 절반씩
  - 화면이 더 길면(동작이 문장보다 오래 걸리면) 그 문장 뒤에만 무음을 넣음
  - 목소리가 더 길면 그 구간의 마지막 화면을 멈춘 채 유지(배속·늘이기 없음)
  - 화면은 첫 표시(say(0), 페이지가 다 뜬 시각)부터 씀 → 로딩 화면은 버림
  - 장면 앞뒤 0.4초 여백 → 장면 사이 목소리 간격 약 1초 (장면 녹음 양끝에 0.1초씩 남아 있음)
  - 자막 없음, -movflags +faststart (moov 앞쪽 → 채팅·브라우저에서 바로 재생)

사용: python scripts/build_video_synced.py [--name final]
"""
import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V = ROOT / "docs" / "video"
LEAD = TAIL = 0.4
W, H = 1280, 720


def dur(p):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)]))


def plan(num, cuts):
    """장면 하나의 구간 계획: [(화면 시작, 화면 끝, 목소리 시작, 목소리 끝, 구간 길이), ...]"""
    vid = V / "scenes" / f"scene{num:02d}.mp4"
    marks = json.loads((V / "scenes" / f"scene{num:02d}.json").read_text())["marks"]
    vlen = dur(vid)
    c = cuts[f"s{num:02d}"]
    b = [0.0] + c["cuts"] + [dur(V / "audio" / f"s{num:02d}.mp3")]
    ks = [k for k, _ in marks]
    vs = [min(t, vlen) for _, t in marks] + [vlen]
    segs = []
    for i, k in enumerate(ks):
        k2 = ks[i + 1] if i + 1 < len(ks) else len(b) - 1
        a0, a1 = b[k], b[k2]
        v0, v1 = vs[i], vs[i + 1]
        segs.append([v0, v1, a0, a1])
    out = []
    for i, (v0, v1, a0, a1) in enumerate(segs):
        L = max(v1 - v0, a1 - a0)
        out.append({"k": ks[i], "v0": v0, "v1": v1, "a0": a0, "a1": a1, "len": L,
                    "silence_after": max(0.0, (v1 - v0) - (a1 - a0)), "freeze": max(0.0, (a1 - a0) - (v1 - v0))})
    return vid, out


def build_scene(num, cuts, work):
    vid, segs = plan(num, cuts)
    au = V / "audio" / f"s{num:02d}.mp3"
    fc, vl, al = [], [], []
    n = len(segs)
    for i, s in enumerate(segs):
        lead = LEAD if i == 0 else 0.0
        tail = TAIL if i == n - 1 else 0.0
        L = s["len"] + lead + tail
        fz = L - lead - (s["v1"] - s["v0"])
        fc.append(f"[0:v]trim=start={s['v0']:.3f}:end={s['v1']:.3f},setpts=PTS-STARTPTS,"
                  f"tpad=start_mode=clone:start_duration={lead:.3f}:stop_mode=clone:stop_duration={fz:.3f}[v{i}]")
        fc.append(f"[1:a]atrim=start={s['a0']:.3f}:end={s['a1']:.3f},asetpts=PTS-STARTPTS,"
                  f"adelay={int(lead * 1000)}:all=1,apad=whole_dur={L:.3f},atrim=end={L:.3f}[a{i}]")
        vl.append(f"[v{i}]"); al.append(f"[a{i}]")
    fc.append("".join(vl) + f"concat=n={n}:v=1:a=0,scale={W}:{H}:force_original_aspect_ratio=decrease,"
              f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:white,fps=30,format=yuv420p[v]")
    fc.append("".join(al) + f"concat=n={n}:v=0:a=1,aresample=44100,aformat=channel_layouts=stereo[a]")
    out = work / f"part{num:02d}.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(vid), "-i", str(au), "-filter_complex", ";".join(fc),
                    "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "21", "-preset", "veryfast",
                    "-c:a", "aac", "-b:a", "160k", str(out)], check=True)
    return out, segs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="final")
    a = ap.parse_args()
    cuts = json.loads((V / "sync" / "sentence_cuts.json").read_text())
    nums = sorted(int(k[1:]) for k in cuts)
    work = V / "out" / f"_parts_{a.name}"
    work.mkdir(parents=True, exist_ok=True)
    parts, report, t = [], [], 0.0
    for n in nums:
        p, segs = build_scene(n, cuts, work)
        d = dur(p)
        report.append({"scene": f"s{n:02d}", "start": round(t, 2), "len": round(d, 2),
                       "audio": round(dur(V / "audio" / f"s{n:02d}.mp3"), 2),
                       "silence_added": round(sum(s["silence_after"] for s in segs), 2),
                       "freeze": round(sum(s["freeze"] for s in segs), 2),
                       "segments": [{k: round(v, 2) if isinstance(v, float) else v for k, v in s.items()} for s in segs]})
        print(f"s{n:02d} 시작 {t:6.1f}s 길이 {d:5.1f}s (녹음 {report[-1]['audio']:.1f}s, 문장 뒤 무음 +{report[-1]['silence_added']:.1f}s, 화면 멈춤 {report[-1]['freeze']:.1f}s)")
        parts.append(p); t += d
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in parts))
    out = V / "out" / f"{a.name}.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                    "-movflags", "+faststart", str(out)], check=True)
    (V / "sync" / f"timing_{a.name}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(f"완성: {out} ({dur(out):.1f}초)")


if __name__ == "__main__":
    main()
