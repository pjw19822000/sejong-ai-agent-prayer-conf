# 실행·재현 상세 안내

> README 를 짧게 유지하려고 자세한 실행 옵션과 폴더 구조를 이 문서로 옮겼습니다.

## 1. 빠른 실행

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # 키가 없으면 그대로 두면 오프라인 모드
streamlit run src/app.py                              # http://localhost:8501
```

- 테스트: `python -m pytest -q tests` (항상 오프라인 모드, API 비용 없음)
- 예시 문의 32건 일괄 처리 결과표: `python scripts/run_demo.py` → `docs/results/eval_*.md`
- 다른 에이전트 1회씩 실행: `python scripts/run_llm_agents.py` → `docs/results/agents_*.md`
- 12~13주차 기능(셔틀 예약·다국어·폴백·LangGraph 회귀) 실측: `python scripts/run_week12_13_eval.py` → `docs/results/week12_13_*.md`
- 시연 영상(최종, 문장 단위 싱크): 한 번에 녹음한 파일을 `scripts/prepare_recording.py`로 정리(문장 안 쉼 0.3초·문장 사이 1초) → `docs/video/audio/s01~s15.mp3` + `docs/video/sync/sentence_cuts.json` → `python scripts/record_scenes.py`(장면 녹화, 짧은 입력은 사람 속도로 타이핑·긴 글은 붙여넣기, 문장 시작 표시 저장) → `python scripts/build_video_synced.py` → `docs/video/out/final.mp4` (화면 1배속, 목소리는 늘이거나 줄이지 않고 동작이 길면 문장 뒤에 무음, 자막 없음, faststart)
- 예전 방식(장면 길이에 맞춰 배속): `python scripts/build_video.py --preview` / `--no-subs`
- 지식베이스 다시 가져오기(원본은 읽기만): `python scripts/sync_kb.py <원본 knowledge.md>`
- QR 코드: `python scripts/make_qr.py --github <저장소 주소> --video <영상 주소>` → `python scripts/build_pdf.py`

### LLM 모드 바꾸기 (`.env`)
```
LLM_PROVIDER=anthropic  # auto / anthropic / openai / gemini / offline
ANTHROPIC_API_KEY=...   # 이 프로젝트의 실제 실행 모델 (ANTHROPIC_MODEL=claude-sonnet-5-5)
OPENAI_API_KEY=sk-...  # 수업 실습과 같은 gpt-4o-mini
GOOGLE_API_KEY=...     # Gemini 를 쓸 때
```

## 2. 폴더 구조

```
src/
  app.py                     Streamlit 시연 화면 (7개 탭: 대화형 상담 포함, 장애 시뮬레이션 토글)
  prayer_agent/
    config.py                .env 설정, 로깅 (logs/agent.log)
    llm.py                   LLM·임베딩 팩토리 (Claude / OpenAI / Gemini / 오프라인)
    schemas.py               Pydantic 스키마 (AgentRequest/Response, 분류, TaskPlan, 리포트, 참석자)
    knowledge.py             지식베이스 청킹, FAISS 벡터 검색 / BM25 키워드 검색
    tools.py                 @tool 도구 (행사 개요·셔틀·숙소 요금·연락처·D-day·지식 검색 + 셔틀 좌석 조회·예약·취소)
    guard.py                 광고·인증번호·자기응답(루프) 필터
    memory.py                발신자별 24시간 대화 기록 (발신자 해시)
    outbox.py                모의 발송함
    orchestrator.py          문의 파이프라인 + Supervisor(계획→실행→요약)
    graph.py                 LangGraph StateGraph 워크플로우 (필터→언어 감지→분류→응대→알림→발송, 조건부 분기)
    multilang.py             언어 감지, 다국어 문화 번역 + 용어집 점검 (영·일·중·베트남어)
    resilience.py            재시도·폴백 (LLM 오류 시 규칙 모드로 대체)
    agents/
      base.py                BaseAgent, AgentRegistry (13장)
      classifier.py          문의 분류·긴급도·감정 (구조화 출력)
      inquiry.py             문의 응대 (RAG + Tool Calling + v0 템플릿, 여러 턴 예약 이어 받기)
      report.py              운영 리포트 (통계·FAQ 제안·PDF)
      reminder.py            참석자 맞춤 조건부 리마인더
      promo.py               홍보 문구 + gTTS 음성
data/                        knowledge.md(개인정보 가린 사본), event_info.json, 예시 문의·참석자
docs/                        개발 문서(md/pdf), 시연 대본, 다이어그램, 스크린샷, 결과표
scripts/                     sync_kb, run_demo, run_llm_agents, run_week12_13_eval, capture_screens, record_scenes,
                             make_guide_audio, build_video, make_qr, build_pdf
tests/                       pytest 회귀 테스트 (오프라인 모드)
```

## 3. 구조 한눈에 보기

```mermaid
flowchart LR
    MSG["문자/카톡 문의"] --> G["Guard"] --> O{{"Orchestrator"}}
    OP["운영자 명령"] --> O
    O --> C["Classifier"] & I["Inquiry (RAG+Tools)"] & RP["Report"] & RM["Reminder"] & P["Promo"]
    I --> KB[("지식베이스")]
    I & RM --> OB[["Outbox(모의)"]]
```

## 4. 보안·개인정보
- API 키는 `.env` 에만 두고 git 에 올리지 않습니다 (`.gitignore`).
- 지식베이스 사본은 담당자 휴대폰 번호(끝 4자리만 남김)·이름·계좌를 가렸습니다.
- 발신자 번호는 저장하지 않고 SHA-256 해시 앞 12자리 + 끝 4자리만 씁니다.
