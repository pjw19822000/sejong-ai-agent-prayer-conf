# 시연 영상 만들기

화면은 자동 녹화, 목소리는 발표자 녹음. 둘을 장면별로 맞춰 붙입니다.

| 폴더/파일 | 내용 |
|---|---|
| `scenes/scene01.mp4` ~ `scene15.mp4` | 장면별 화면 녹화 (1600×900, 소리 없음, Claude 모드 실제 실행). `python scripts/record_scenes.py`로 다시 만들 수 있음 |
| `audio/` | **여기에 발표자 녹음을 넣습니다**: `s01.mp3` ~ `s15.mp3` (또는 장면 사이 2초 이상 쉰 한 파일 `narration.mp3`) |
| `guide/s01.mp3` ~ `s15.mp3` | 기계 음성(gTTS) 가이드: 말 속도·길이 참고용, 싱크 점검용 |
| `out/preview_no_voice_subs.mp4` | 목소리 없이 자막만 넣은 미리보기 (narration.md 목표 길이 기준, 12~13주차 반영 15장면) |
| `out/guide_tts.mp4` | 기계 음성 가이드로 싱크를 점검한 영상 (참고용) |
| `out/final.mp4` | 발표자 녹음으로 만든 최종 영상 (`python scripts/build_video.py`) |
| `out/*.srt` | 자막 파일 (영상 편집기에서 따로 쓸 수 있음) |

## 순서
1. `docs/narration.md`를 장면별로 녹음 → `docs/video/audio/s01.mp3` … `s15.mp3`
   (한 파일로 녹음했다면 장면 사이를 2초 이상 쉬고 `docs/video/audio/narration.mp3`로 저장)
2. `python scripts/build_video.py` → `docs/video/out/final.mp4` (1280×720, 자막 포함)

싱크 규칙: 장면 길이 = 녹음 길이 + 앞 0.5초 + 뒤 0.8초. 화면이 짧으면 느리게 재생(문서 장면 최대 3배, 앱 장면 1.25배)하고
남는 시간은 마지막 화면을 멈춘 채 늘이며, 화면이 길면 최대 1.8배까지 빠르게 돌립니다. 자막은 narration.md 문장을
녹음 길이 안에서 글자 수 비율로 나눠 넣습니다.

## 장면 추가하기 (다음 주 마지막 강의용)
장면 수는 `narration.md`의 `## sNN · 제목 (약 N초)` 개수로 자동으로 정해집니다.
1. `docs/narration.md`에 `## s16 · 제목 (약 40초)`를 추가 (중간에 넣으려면 뒤 번호를 하나씩 미룸)
2. `scripts/record_scenes.py`에 `def s16(page): ...` 함수 하나 추가 → `python scripts/record_scenes.py 16`
3. 문서·다이어그램 장면이면 `scripts/build_video.py`의 `DOC_SCENES`에 번호 추가
4. `python scripts/build_video.py --preview`
