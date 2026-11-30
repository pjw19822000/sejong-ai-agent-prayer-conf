# 🙏 기도 컨퍼런스 운영 에이전트

> **참석자 문자·카톡 문의를 분류 → 근거 검색 → 답장 → 담당자 알림까지 자동으로.**
> Claude 실측: 예시 문의 32건 중 답장 대상 27건 모두 답장(근거 있는 답변 24건), 1건 평균 4.7초 · 긴급·불만 12건은 운영팀에 자동 알림

![시연 GIF](docs/demo.gif)

🎬 시연 영상: [YouTube (일부 공개)](https://youtu.be/C1fC60wrZ5o) · 📄 [개발 문서 PDF](docs/dev-doc.pdf) · 📊 [발표 PPT](docs/presentation.pptx) · 📝 [기술 블로그 초안](docs/blog/langgraph-retry-fallback.md)

세종사이버대학교 AI에이전트서비스개발(서영진 교수) 개인 프로젝트 · 데이터는 모두 예시(가상)이고 발송은 모의 발송함에만 기록됩니다.

## 🤔 왜 만들었나요? (문제)

교회 기도 컨퍼런스 신청 기간에는 숙소·셔틀·환불 같은 비슷한 문의가 휴대폰으로 계속 들어옵니다.
이미 쓰고 있던 **규칙·템플릿 자동응답(v0)** 은 정해진 형식으로 답만 할 뿐, ① 급한 문의·불만을 골라내지 못하고
② 모르는 질문에도 엉뚱한 답을 보낼 위험이 있으며 ③ 리마인더·리포트 같은 "먼저 할 일"은 여전히 사람이 챙겨야 했습니다.

## ✨ 핵심 기능

- **문의 자동응대** — 지식베이스 RAG + 요금·셔틀 계산 도구 호출, 근거가 없으면 추측하지 않고 사무실 안내
- **분류·긴급도·감정 판단** — 긴급/불만/미답변이면 운영팀에 알림 (구조화 출력)
- **셔틀 좌석 예약(함수 호출)** — 빠진 정보는 되묻고, 좌석 확인 → 예약 → 예약번호 (지어낸 번호는 품질 검사가 차단)
- **다국어 상담** — 언어 감지 → 한국어로 검색 → 용어집을 지킨 번역 (영·일·중·베트남어)
- **장애에도 멈추지 않음** — LLM 오류 시 재시도 → 규칙 모드 폴백, 화면에 오류 → 재시도 → 복구 과정과 로그 표시
- **운영자 명령(Supervisor)** — "리포트 만들고 리마인더도 보내줘" → 계획 → 에이전트 순차 실행, 못 하는 요청은 분명히 거절
- **운영 리포트(PDF)·맞춤 리마인더·홍보 문구(TTS)**

## 🏗 아키텍처

```mermaid
flowchart LR
    subgraph UI["화면 (Streamlit)"]
        A["문의 자동응대 · 대화형 상담"]
        B["운영자 명령"]
    end
    subgraph Core["에이전트 (LangGraph · Supervisor)"]
        G["필터 → 언어 감지 → 분류"] --> R{"응대<br/>실패 시 재시도"}
        R -- 성공 --> Q["품질 검사"]
        R -- 2회 실패 --> F["규칙 모드 폴백"]
        S["Supervisor 계획"] --> AG["리포트 · 리마인더 · 홍보"]
    end
    subgraph Data["데이터·외부"]
        KB[("지식베이스 RAG")]
        T["도구: 요금·셔틀·좌석 예약"]
        LLM["Claude API"]
        OB[["모의 발송함"]]
    end
    A --> G
    B --> S
    R --> KB & T & LLM
    Q & F --> OB
    AG --> OB
```

LangGraph 그래프 전체(노드·조건부 분기): [`docs/images/diagram_langgraph_flow.png`](docs/images/diagram_langgraph_flow.png)

## 🚀 설치 및 실행

```bash
pip install -r requirements.txt
cp .env.example .env        # ANTHROPIC_API_KEY 를 채우면 Claude 모드, 비워 두면 오프라인(규칙) 모드
streamlit run src/app.py    # http://localhost:8501
```

- 테스트: `python -m pytest -q tests` (항상 오프라인 모드, API 비용 없음)
- 결과표 재현·영상 만들기 등 자세한 실행 방법과 폴더 구조: [`docs/RUNNING.md`](docs/RUNNING.md)

## 🧰 기술 스택

| 영역 | 사용 기술 |
|---|---|
| LLM | Anthropic Claude (claude-sonnet-5-5) · OpenAI/Gemini 선택 · 키 없으면 규칙 모드 |
| 에이전트 | LangGraph StateGraph · LangChain Tool Calling · Supervisor(TaskPlan) · Pydantic |
| 검색 | FAISS 벡터 검색 / BM25 키워드 검색 |
| 화면·문서 | Streamlit · ReportLab(PDF) · gTTS |
| 검증 | pytest 회귀 테스트 · 예시 32건 일괄 비교 (오프라인 vs Claude) |

## 📈 결과와 배운 점

- 같은 32건을 LangGraph 전환 전후로 다시 돌려 규칙 모드 결과는 한 글자도 바뀌지 않음을 확인 (회귀 테스트)
- 실패 사례: 일본어 답장에서 "목원대" 이름이 매번 다르게 번역 → 용어집 점검 추가 / 'Wi-Fi의 이'를 조사로 지워 검색 실패 → 토큰화 수정
- 트러블슈팅 과정은 [기술 블로그 초안](docs/blog/langgraph-retry-fallback.md)과 [개발 문서 8장](docs/dev-doc.pdf)에 정리

## 🔭 향후 계획

1. 운영자가 승인한 메시지만 실제 문자·카톡 시스템으로 발송 (현재는 모의 발송함)
2. 미답변 문의를 운영자가 확인하면 지식베이스에 바로 추가하는 화면
3. 행사 당일 셔틀 위치·대기 인원 같은 실시간 정보 도구 연결

## 🔒 보안·개인정보

API 키는 `.env` 에만 두고 git 에 올리지 않습니다 · 지식베이스 사본은 연락처·계좌를 가렸습니다 · 발신자 번호는 해시 + 끝 4자리만 저장합니다.
