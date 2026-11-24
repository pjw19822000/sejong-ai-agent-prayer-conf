# 🙏 기도 컨퍼런스 운영 에이전트 (Prayer Conference Ops Agent)

> 세종사이버대학교 AI에이전트서비스개발(서영진 교수) 개인 프로젝트
> 운영 중인 **규칙·템플릿 자동응답(v0)** 을 수업에서 배운 **멀티 에이전트 구조**로 발전시킨 프로젝트입니다.

| 항목 | 내용 |
|---|---|
| 한 줄 소개 | 문자·카톡 문의를 **분류 → 근거 검색(RAG) → 도구 조회 → 답장** 하고, 운영자를 위해 **리포트·리마인더·홍보 문구**까지 만드는 에이전트 팀 |
| 수업 연결 | 4주차(Pydantic 구조화·PDF 리포트), 5~6주차(콘텐츠·TTS), 10~11주차(업무 비서·조건부 알림), 12장(RAG + 도구 호출), 13장(레지스트리·오케스트레이터·Supervisor·Streamlit), **12~13주차 추가 강의**(LangGraph 워크플로우·함수 호출 예약·다국어 문화 번역·장애 대응 폴백) |
| LLM | **Anthropic Claude `claude-sonnet-5-5`** 로 실제 실행·평가 (OpenAI `gpt-4o-mini`·Google Gemini 도 선택 가능), **키가 없으면 규칙 기반 오프라인 모드**로 동작 |
| 개발 문서 | [`docs/dev-doc.md`](docs/dev-doc.md) · PDF: [`docs/dev-doc.pdf`](docs/dev-doc.pdf) |
| 시연 대본 | [`docs/demo-script.md`](docs/demo-script.md) · 내레이션 원고 [`docs/narration.md`](docs/narration.md) · 장면 녹화 `docs/video/scenes/` |
| 실제 결과 | [`docs/results/eval_llm.md`](docs/results/eval_llm.md)(Claude 32건) · [`eval_offline.md`](docs/results/eval_offline.md) · [`agents_llm.md`](docs/results/agents_llm.md) · 12~13주차: [`week12_13_llm.md`](docs/results/week12_13_llm.md) · [`eval_llm_graph.md`](docs/results/eval_llm_graph.md) |

⚠️ **모든 문의·참석자는 예시(가상) 데이터**입니다. 이 프로젝트는 **실제 문자·카카오톡을 보내지 않고** `outputs/outbox.jsonl`(모의 발송함)에만 기록합니다. 실제 발송은 기존 운영 시스템(MacroDroid 파이프라인)이 담당한다는 전제입니다.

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
- 시연 영상: `python scripts/record_scenes.py`(장면 녹화) → `python scripts/build_video.py --preview`(목소리 없는 자막 미리보기) → 녹음 `s01.mp3`~`s12.mp3` 를 `docs/video/audio/` 에 넣고 `python scripts/build_video.py` → `docs/video/out/final.mp4`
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
tests/                       pytest 회귀 테스트 30개 (기존 15 + 12~13주차 15)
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
