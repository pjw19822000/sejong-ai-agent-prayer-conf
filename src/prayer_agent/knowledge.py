"""지식베이스 로딩·청킹·검색(RAG의 R 부분).

12장 Agent12 의 `build_vectorstore()`(RecursiveCharacterTextSplitter + FAISS)를 그대로 따르되,
키가 없을 때도 시연·테스트가 가능하도록 '문자 2-gram 키워드 검색기'를 대체 경로로 두었습니다.

지식베이스 원본은 기존 v0 시스템의 kb/knowledge.md 이고, 이 프로젝트에는
개인 연락처·계좌를 가린 사본(data/knowledge.md)만 들어 있습니다 (scripts/sync_kb.py).
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import List, Optional

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from .config import DATA_DIR
from .llm import get_embeddings

logger = logging.getLogger("prayer_agent.knowledge")

# 지식베이스 사본 경로. 원본(v0 저장소)은 읽기만 하고, 이 파일은 scripts/sync_kb.py 로 다시 만들 수 있습니다.
KB_PATH = DATA_DIR / "knowledge.md"

# 문의에 자주 나오는 구어 표현 → 지식베이스 용어 (키워드 검색 보강용 동의어 사전)
# 사전 키가 질문에 '포함'되면 값을 질문 뒤에 덧붙입니다 (정확히 같은 단어일 필요 없음).
# 새 표현은 운영 리포트의 'FAQ 추가 제안'과 미답변 기록을 보고 여기에 추가하면 됩니다.
SYNONYMS = {
    "기숙사": "외부숙소 목원대",
    "목원대": "외부숙소",
    "교회에서 자": "내부숙소",
    "밥": "식사 식권",
    "점심": "중식 식권",
    "저녁밥": "석식 식권",
    "아침": "조식",
    "버스": "셔틀",
    "차 가져": "주차 차량",
    "주차": "주차 주차타워",
    "돈": "요금 입금",
    "얼마": "요금 등록비",
    "환불": "환불 외부숙소비",
    "취소": "환불",
    "아이": "어린이 돌봄방 자녀",
    "애들": "어린이 돌봄방",
    "와이파이": "와이파이",
    "책": "교재 기도학교3",
    "장소": "장소(집회) 대전한빛감리교회 주소",
    "강사": "강사",
    "비번": "와이파이",
    "어디서 사": "판매처 구매 현장",
    "가족": "가족 취침 외부숙소",
    "잃어버": "분실물 등록처",
    "두고 온": "분실물 등록처",
    "명단": "단체 등록 수정",
    "추가": "수정",
    "언제": "일시 일정",
    "어디": "장소 주소",
    "신청": "등록 사전등록",
    "접수": "등록",
    "이불": "침구류",
    "베개": "침구류",
}


def load_kb_text(path: Path = KB_PATH) -> str:
    """지식베이스 마크다운을 읽습니다. 파일이 없으면 명확한 오류를 냅니다."""
    if not path.exists():
        raise FileNotFoundError(
            f"지식베이스가 없습니다: {path}\n  → python scripts/sync_kb.py 로 사본을 만들어 주세요."
        )
    return path.read_text(encoding="utf-8")


def split_kb(text: str) -> List[Document]:
    """지식베이스를 '섹션 → 조각' 단위 Document 리스트로 나눕니다.

    왜 섹션 단위로 먼저 자르나?
      글자 수로만 자르면 서로 다른 섹션(예: 내부숙소 / 외부숙소)의 줄이 한 조각에 섞여
      엉뚱한 근거가 함께 검색됩니다 (개발 문서 트러블슈팅 #1).
      그래서 ##/### 제목으로 먼저 나누고, 각 조각 앞에 제목을 붙여 문맥을 유지합니다.
    """
    # chunk_size=350: 지식베이스의 한 섹션이 보통 300~600자라 1~2조각이 되도록 맞춘 값입니다.
    # separators 순서: 목록 항목('\n- ') → 줄바꿈 → 공백. 목록 한 줄이 중간에서 잘리지 않게 합니다.
    splitter = RecursiveCharacterTextSplitter(chunk_size=350, chunk_overlap=40, separators=["\n- ", "\n", " "])
    docs: List[Document] = []
    # h2/h3: 지금 읽고 있는 큰 제목/작은 제목, buffer: 그 제목 아래 본문 줄들
    h2, h3 = "", ""
    buffer: List[str] = []

    def flush():
        """모아 둔 본문 줄을 조각으로 잘라 docs 에 추가합니다 (제목이 바뀔 때마다 호출)."""
        body = "\n".join(buffer).strip()
        if not body:
            return
        title = " > ".join(t for t in (h2, h3) if t)
        for chunk in splitter.split_text(body):
            docs.append(Document(page_content=f"[{title}]\n{chunk}", metadata={"section": title}))

    # 마크다운을 한 줄씩 읽으며 ## / ### 제목을 기억하고, 제목이 바뀌면 앞 내용을 조각으로 저장합니다.
    for line in text.splitlines():
        if line.startswith("## "):
            flush(); buffer = []; h2, h3 = line[3:].strip(), ""
        elif line.startswith("### "):
            flush(); buffer = []; h3 = line[4:].strip()
        elif line.startswith("# ") or line.startswith(">"):
            continue  # 문서 제목·머리 설명은 검색 대상에서 제외
        else:
            buffer.append(line)
    flush()
    logger.info("지식베이스 청킹 완료: %d개 조각", len(docs))
    return docs


# ---------------- 오프라인 검색 도구 ----------------
def _bigrams(text: str) -> List[str]:
    """공백·기호를 뺀 문자 2-gram. 한국어는 형태소 분석 없이도 2-gram 이 꽤 잘 맞습니다."""
    # 소문자로 바꾸고 숫자·영문·한글만 남깁니다. 예: '4인실 요금?' → '4인실요금' → ['4인','인실','실요','요금']
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", text.lower())
    return [t[i : i + 2] for i in range(len(t) - 1)]


def expand_query(query: str) -> str:
    """동의어 사전으로 질문을 확장합니다 (예: '기숙사' → '외부숙소 목원대')."""
    extra = [v for k, v in SYNONYMS.items() if k in query]
    return query + " " + " ".join(extra)


class KeywordRetriever:
    """오프라인용 TF-IDF(문자 2-gram) 검색기. LangChain retriever 처럼 invoke() 를 제공합니다."""

    def __init__(self, docs: List[Document], k: int = 3):
        """조각마다 2-gram 빈도와 IDF(드문 글자쌍일수록 큰 가중치)를 미리 계산합니다."""
        self.docs = docs
        self.k = k
        self.doc_grams = [Counter(_bigrams(d.page_content)) for d in docs]
        df = Counter(g for grams in self.doc_grams for g in set(grams))
        n = len(docs)
        # IDF: 여러 조각에 흔히 나오는 글자쌍일수록 값이 작아집니다 (+0.5 는 0 으로 나누는 것을 막는 보정).
        self.idf = {g: math.log((n + 1) / (c + 0.5)) for g, c in df.items()}

    def score(self, query: str) -> List[tuple]:
        """(점수, 문서) 목록을 점수 내림차순으로 돌려줍니다."""
        q = Counter(_bigrams(expand_query(query)))
        # 점수 = Σ(겹치는 글자쌍의 IDF × 겹친 횟수). 흔한 글자쌍('기도', '컨퍼')은 IDF 가 작아 영향이 적습니다.
        results = []
        for grams, doc in zip(self.doc_grams, self.docs):
            s = sum(self.idf.get(g, 0) * min(cnt, grams[g]) for g, cnt in q.items() if g in grams)
            # 긴 조각이 무조건 유리해지지 않도록 길이로 살짝 나눠 줍니다.
            s = s / math.sqrt(1 + len(grams) / 50)
            results.append((s, doc))
        return sorted(results, key=lambda x: x[0], reverse=True)

    def invoke(self, query: str) -> List[Document]:
        """점수가 0보다 큰 상위 k개 조각을 돌려줍니다 (LangChain retriever 와 같은 이름의 메서드)."""
        return [d for s, d in self.score(query)[: self.k] if s > 0]


class KnowledgeBase:
    """RAG 검색 창구. 온라인이면 FAISS 벡터 검색, 오프라인이면 키워드 검색을 씁니다."""

    def __init__(self, path: Path = KB_PATH, k: int = 3):
        """지식베이스를 읽고 조각낸 뒤, 임베딩이 가능하면 FAISS 색인도 만듭니다."""
        self.text = load_kb_text(path)
        self.docs = split_kb(self.text)
        # 키워드 검색기는 항상 만들어 둡니다 → 벡터 검색이 실패해도 바로 대체할 수 있습니다.
        self.keyword = KeywordRetriever(self.docs, k=k)
        self.vector = None
        self.mode = "keyword"
        # 임베딩 모델은 OpenAI·Gemini 모드에서만 있습니다. Claude·오프라인 모드는 None → 키워드 검색만 사용.
        emb = get_embeddings()
        if emb is not None:
            try:
                from langchain_community.vectorstores import FAISS

                self.vector = FAISS.from_documents(self.docs, emb).as_retriever(search_kwargs={"k": k})
                self.mode = "faiss"
                logger.info("FAISS 벡터 저장소 구축 완료")
            except Exception as exc:  # 네트워크 오류·한도 초과 등
                logger.error("벡터 저장소 구축 실패 → 키워드 검색으로 대체: %s", exc)

    def search(self, query: str) -> List[Document]:
        """질문과 관련된 지식 조각을 돌려줍니다. 벡터 검색이 실패하면 키워드 검색으로 재시도."""
        if self.vector is not None:
            try:
                return self.vector.invoke(query)
            except Exception as exc:
                logger.warning("벡터 검색 실패 → 키워드 검색: %s", exc)
        return self.keyword.invoke(query)

    def best_score(self, query: str) -> float:
        """키워드 검색 최고 점수 (오프라인 모드에서 '모르는 질문' 판단에 사용)."""
        scored = self.keyword.score(query)
        return scored[0][0] if scored else 0.0


@lru_cache(maxsize=1)
def get_kb() -> KnowledgeBase:
    """지식베이스는 한 번만 만들어 재사용합니다 (Streamlit 의 st.cache_resource 와 같은 역할)."""
    return KnowledgeBase()


def format_docs(docs: List[Document]) -> str:
    """검색된 Document 리스트를 프롬프트에 넣을 텍스트로 합칩니다 (Agent12 의 format_docs)."""
    return "\n\n".join(d.page_content for d in docs)


# ---------- 오프라인 발췌용 '줄 단위' 검색 ----------
# 질문 끝말("있나요", "어디서", "알려주세요")은 어떤 줄과도 겹칠 수 있어 점수를 왜곡하므로 뺍니다.
STOP_WORDS = ["있나요", "있어요", "있을까요", "인가요", "하나요", "되나요", "되나", "어디서", "어디", "어떻게", "알려주세요",
              "알려줘", "주세요", "가능한가요", "가능", "궁금", "언제까지", "언제", "뭐예요", "무엇", "얼마나", "해야",
              "하는", "가요", "사요", "나요", "예요", "에요", "요?", "?"]
# 조사는 '단어 끝'에 붙은 것만 지웁니다. ('이'를 무조건 지우면 '와이파이'가 깨지는 버그가 있었습니다)
# (?=\s|$|\?) 는 '뒤에 공백·문장 끝·물음표가 올 때만'이라는 뜻의 전방 탐색입니다.
PARTICLES = re.compile(r"(은|는|이|가|을|를|에|도|요)(?=\s|$|\?)")


def _query_grams(query: str) -> set:
    """질문에서 끝말·조사를 빼고 핵심 2-gram 집합을 만듭니다."""
    q = query
    # 긴 끝말부터 지워야 '있나요'를 지우기 전에 '나요'가 먼저 지워져 '있'만 남는 일이 없습니다.
    for w in sorted(STOP_WORDS, key=len, reverse=True):
        q = q.replace(w, " ")
    q = PARTICLES.sub(" ", q)
    return set(_bigrams(q))


class LineIndex:
    """지식베이스의 목록 줄(- …) 하나하나를 검색 단위로 쓰는 BM25 색인.

    조각(chunk) 단위로 발췌하면 같은 조각 안의 엉뚱한 줄이 함께 나오는 문제가 있어(트러블슈팅 #1)
    오프라인 답변은 '줄' 단위로 찾습니다. 각 줄에는 소속 섹션 제목을 붙여 문맥을 보탭니다.
    """

    def __init__(self, text: str, k1: float = 1.2, b: float = 0.6):
        """BM25 매개변수: k1 은 같은 글자쌍 반복의 효과, b 는 줄 길이 보정 정도입니다."""
        self.entries: List[tuple] = []  # (섹션 제목, 줄 내용)
        h2 = h3 = ""
        for line in text.splitlines():
            if line.startswith("## "):
                h2, h3 = re.sub(r"\[.*?\]", "", line[3:]).strip(), ""
            elif line.startswith("### "):
                h3 = re.sub(r"\[.*?\]", "", line[4:]).strip()
            elif line.startswith("- ") and h2:
                clean = re.sub(r" ?\[[^\]]*\]", "", line[2:]).strip()
                self.entries.append((f"{h2} {h3}".strip(), clean))
        # 섹션 제목을 두 번 넣어 가중치를 줍니다 ('숙소' 질문이 '외부숙소' 섹션 줄을 더 잘 찾도록).
        self.grams = [Counter(_bigrams(f"{sec} {sec} {ln}")) for sec, ln in self.entries]
        n = len(self.entries)
        df = Counter(g for c in self.grams for g in set(c))
        # BM25 의 IDF 공식: log(1 + (전체 줄 수 - 등장 줄 수 + 0.5) / (등장 줄 수 + 0.5))
        self.idf = {g: math.log(1 + (n - c + 0.5) / (c + 0.5)) for g, c in df.items()}
        # 줄 길이 보정에 쓰는 평균 줄 길이(글자쌍 개수)
        self.avg = sum(sum(c.values()) for c in self.grams) / max(n, 1)
        self.k1, self.b = k1, b

    def search(self, query: str, k: int = 3) -> List[tuple]:
        """(점수, 커버리지, 섹션, 줄) 목록. 커버리지 = 원래 질문의 핵심 2-gram 중 그 줄에 있는 비율."""
        # core: 원래 질문의 핵심 글자쌍 / expanded: 동의어까지 더한 글자쌍
        core = _query_grams(query)
        # 점수는 동의어까지 넓혀서 계산하고, 커버리지는 원래 질문 기준으로만 계산합니다.
        # → 동의어 덕분에 찾긴 찾되, 질문과 실제로 겹치는 내용이 적으면 '모름'으로 처리할 수 있습니다.
        expanded = core | _query_grams(" ".join(v for kk, v in SYNONYMS.items() if kk in query))
        out = []
        for (sec, ln), tf in zip(self.entries, self.grams):
            length = sum(tf.values())
            s = 0.0
            for g in expanded:
                if g in tf:
                    f = tf[g]
                    # BM25 점수 한 항: IDF × (빈도 포화 효과) / (줄 길이 보정)
                    s += self.idf[g] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * length / self.avg))
            # 커버리지: 질문 핵심어가 이 줄에 얼마나 들어 있는지 (낮으면 '모르는 질문'으로 처리)
            cov = len([g for g in core if g in tf]) / max(len(core), 1)
            out.append((s, cov, sec, ln))
        out.sort(key=lambda x: x[0], reverse=True)
        return out[:k]


@lru_cache(maxsize=1)
def get_line_index() -> LineIndex:
    """줄 단위 색인도 한 번만 만들어 재사용합니다."""
    return LineIndex(load_kb_text())
