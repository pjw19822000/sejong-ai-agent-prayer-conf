"""13주차 2교시: LangGraph 로 다시 설계한 '문의 자동응대' 워크플로우.

기존 handle_incoming() 의 if 문 흐름을 StateGraph 의 노드·엣지로 옮기고,
수업의 '조건부 분기(add_conditional_edges)'로 결과 품질에 따라 경로를 바꿉니다.

    guard ─(차단)→ END
      └→ detect_lang ─(외국어·LLM 없음)→ foreign_offline → notify → send → END
            └→ classify ─(무관·이력 없는 인사)→ END
                  └→ respond ─(오류, 1회)→ respond        (재시도)
                        │     └(오류 2회)→ rule_fallback  (규칙 모드 대체)
                        └→ quality ─(지어낸 예약번호 등)→ rule_fallback
                              └→ localize ─(언어 불일치)→ localize(1회 재번역) / default 안내
                                    └→ notify → send → END

각 노드는 레지스트리의 에이전트를 부르기만 하고(13주차 1교시 '표준 인터페이스'),
분기 판단은 route_* 함수에 모아 두었습니다 → 흐름을 바꿀 때 에이전트 코드를 건드리지 않습니다.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, StateGraph

from . import multilang
from .config import Settings
from .schemas import InquiryAnswer
from .guard import check_message
from .llm import get_llm
from .memory import sender_key
from .outbox import queue_message
from .tools import booking_exists

logger = logging.getLogger("prayer_agent.graph")
MAX_RESPOND_ATTEMPTS = 2   # 응대 에이전트 재시도 포함 최대 시도 횟수
MAX_LOCALIZE_ATTEMPTS = 2  # 번역 재시도 포함 최대 시도 횟수


class InquiryState(TypedDict, total=False):
    """그래프 노드들이 함께 읽고 쓰는 상태. 노드는 바꾼 칸만 돌려줍니다."""
    channel: str
    sender: str
    key: str
    message: str            # 원문
    message_ko: str         # 한국어로 바꾼 문의 (한국어 문의면 원문과 같음)
    now: datetime
    blocked: bool
    paused: bool
    lang: Dict[str, Any]
    classification: Dict[str, Any]
    recent: bool
    answer: Dict[str, Any]
    reply: Optional[str]
    respond_attempts: int
    localize_attempts: int
    errors: List[str]
    quality: Dict[str, Any]
    status: str
    reason: str
    escalate: Optional[str]
    path: str
    trace: List[Dict[str, Any]]


def _t(state: InquiryState, step: str, result) -> List[Dict]:
    """trace 에 한 줄 추가한 새 목록 (상태를 직접 고치지 않고 새 값으로 돌려줌)."""
    return state.get("trace", []) + [{"step": step, "result": result}]


def build_inquiry_graph(orch):
    """오케스트레이터(레지스트리·대화 메모리 보유)를 받아 컴파일된 그래프를 만듭니다."""
    reg, store = orch.registry, orch.store

    # ---------------- 노드 ----------------
    def guard(s: InquiryState):
        """광고·인증번호·일시정지 문자를 LLM 호출 전에 걸러 냅니다."""
        g = check_message(s["message"], blocked=s.get("blocked", False), paused=s.get("paused", False))
        out = {"trace": _t(s, "1. 필터", "통과" if g.allowed else f"건너뜀 - {g.skip_reason}")}
        if not g.allowed:
            out.update(status="skipped", reason=g.skip_reason, reply=None)
        return out

    def detect_lang(s: InquiryState):
        """문의 언어를 감지하고, 외국어면 한국어로 번역해 이후 단계에 넘깁니다."""
        det = multilang.detect_language(s["message"])
        out = {"lang": det.model_dump(), "message_ko": s["message"]}
        note = f"{det.language_name}({det.language}) · {det.method} · 신뢰도 {det.confidence}"
        if det.language != "ko" and get_llm() is not None:
            try:  # 하이브리드 전략 ①: 입력은 한국어로 번역해 기존 분류·RAG·도구를 그대로 사용
                out["message_ko"] = multilang.to_korean(s["message"])
                note += f" → 한국어로 번역: {out['message_ko']}"
            except Exception as exc:
                out["errors"] = s.get("errors", []) + [f"입력 번역 실패: {exc}"]
                note += " → 번역 실패(원문으로 진행)"
        out["trace"] = _t(s, "1-1. 언어 감지", note)
        return out

    def foreign_offline(s: InquiryState):
        """LLM이 없을 때 외국어 문의에 해당 언어 기본 안내를 돌려줍니다."""
        lang = s["lang"]["language"]
        reply = multilang.TEMPLATES.get(lang, multilang.TEMPLATES["en"])["foreign_offline"]
        return {"reply": reply, "status": "replied", "escalate": "외국어", "path": "default",
                "answer": {"answered": False, "body": "", "reply": reply, "sources": [], "tools_used": []},
                "classification": {"category": "기타", "urgency": "보통", "sentiment": "중립", "needs_human": True,
                                   "is_relevant": True, "is_closing": False, "reason": "외국어 문의(번역 불가 모드)"},
                "trace": _t(s, "3. 응대", "LLM 없이는 번역할 수 없어 해당 언어 기본 안내 + 담당자 연결")}

    def classify(s: InquiryState):
        """분야·긴급도·감정을 분류하고, 무관하거나 이력 없는 인사는 건너뜁니다."""
        cls = reg.get("classifier").classify(s["message_ko"])
        recent = store.replied_within(s["key"], timedelta(hours=24), s["now"])
        out = {"classification": cls.model_dump(), "recent": recent, "trace": _t(s, "2. 분류", cls.model_dump())}
        if not cls.is_relevant and not (cls.is_closing and recent):
            out.update(status="skipped", reason="행사무관", reply=None,
                       trace=out["trace"] + [{"step": "3. 응대", "result": "행사와 무관한 메시지라 답장하지 않음"}])
        elif cls.is_closing and not recent:
            out.update(status="skipped", reason="이력 없는 인사", reply=None,
                       trace=out["trace"] + [{"step": "3. 응대", "result": "최근 24시간 대화가 없는 인사라 답장하지 않음"}])
        return out

    def respond(s: InquiryState):
        """분류 결과를 바탕으로 RAG·도구로 답장을 만듭니다. 실패하면 재시도·폴백 경로로 넘깁니다."""
        cls = s["classification"]
        attempt = s.get("respond_attempts", 0) + 1
        try:
            ans = reg.get("inquiry").respond(s["message_ko"], s["key"], s["now"],
                                             closing=cls["is_closing"] and s.get("recent", False),
                                             upset=cls["sentiment"] == "부정", strict=True)
            return {"answer": ans.model_dump(), "respond_attempts": attempt, "path": ans.path}
        except Exception as exc:  # 오류는 상태에 적고, 다음 경로는 route_after_respond 가 정합니다.
            logger.warning("응대 실패 (%d회차): %s", attempt, exc)
            return {"answer": {}, "respond_attempts": attempt, "errors": s.get("errors", []) + [str(exc)],
                    "trace": _t(s, f"3. 응대 ({attempt}회차)", f"오류 → {'재시도' if attempt < MAX_RESPOND_ATTEMPTS else '폴백'}: {exc}")}

    def rule_fallback(s: InquiryState):
        """폴백 2단계: LLM 대신 규칙(오프라인) 경로. 이것도 실패하면 3단계 기본 응답."""
        cls = s["classification"]
        try:
            ans = reg.get("inquiry").respond(s["message_ko"], s["key"], s["now"],
                                             closing=cls["is_closing"] and s.get("recent", False),
                                             upset=cls["sentiment"] == "부정", force_rules=True)
            note = "규칙 모드로 대체해 답변" if ans.answered else "규칙 모드도 근거 없음 → 사무실 안내"
        except Exception as exc:
            ans = InquiryAnswer(answered=False, body="", reply=Settings().fallback_text, path="default")
            note = f"규칙 모드도 실패 → 기본 응답: {exc}"
        return {"answer": ans.model_dump(), "path": ans.path, "trace": _t(s, "3-1. 폴백", note)}

    def quality(s: InquiryState):
        """답장 품질 검사 (코드 규칙). 실패 사유가 있으면 route_after_quality 가 폴백으로 보냅니다."""
        a = s["answer"]
        issues = []
        # 1) 지어낸 예약번호: 답장에 나온 S-번호가 실제 예약 DB 에 없으면 실패 (함수 호출 결과만 믿는다)
        for rid in re.findall(r"S-\d{5,6}-\d{3}", a.get("body", "")):
            if not booking_exists(rid) and "취소" not in a.get("body", ""):
                issues.append(f"예약 DB 에 없는 예약번호 {rid}")
        # 2) 문자 길이: 너무 긴 답장은 문자로 읽기 어려움 (본문 600자 초과)
        if len(a.get("body", "")) > 600:
            issues.append("본문 600자 초과")
        # 3) 한자 섞임: 한국어 본문(번역 전)에 한자가 남아 있으면 실패 (트러블슈팅 #20, '外부숙소')
        if re.search(r"[\u4e00-\u9fff]", a.get("body", "")):
            issues.append("한국어 답장에 한자 섞임")
        q = {"passed": not issues, "issues": issues}
        res = {"step": "3-2. 품질 검사", "result": "통과" if not issues else "실패 → 규칙 모드로 대체: " + ", ".join(issues)}
        return {"quality": q, "trace": s.get("trace", []) + [{"step": "3. 응대", "result": {
            "answered": a["answered"], "tools": a.get("tools_used", []), "sources": a.get("sources", [])}}, res]}

    def localize(s: InquiryState):
        """응답 단계: 한국어 문의면 그대로, 외국어 문의면 문화적 맥락 번역 + 언어별 템플릿."""
        a, lang = s["answer"], s["lang"]["language"]
        if lang == "ko":
            return {"reply": a["reply"]}
        attempt = s.get("localize_attempts", 0) + 1
        try:
            body = multilang.cultural_translate(a["body"], lang) if a["answered"] and a.get("body") else ""
            reply = multilang.wrap_localized(body, lang, a["answered"], a.get("first_reply", False), a.get("closing", False))
            ok = multilang.script_matches(body or reply, lang)
            return {"reply": reply, "localize_attempts": attempt, "quality": {**s.get("quality", {}), "lang_ok": ok},
                    "trace": _t(s, "3-3. 다국어 응답", f"{s['lang']['language_name']}로 번역 · 언어 확인 {'통과' if ok else '실패'}")}
        except Exception as exc:
            return {"localize_attempts": attempt, "quality": {**s.get("quality", {}), "lang_ok": False},
                    "errors": s.get("errors", []) + [f"번역 실패: {exc}"],
                    "trace": _t(s, "3-3. 다국어 응답", f"번역 실패({attempt}회차): {exc}")}

    def default_localized(s: InquiryState):
        """번역이 끝내 실패하면 그 언어의 고정 안내문 + 담당자 알림 (기본 응답)."""
        lang = s["lang"]["language"]
        reply = multilang.TEMPLATES.get(lang, multilang.TEMPLATES["en"])["foreign_offline"]
        return {"reply": reply, "escalate": "외국어 번역 실패", "path": "default",
                "answer": {**s["answer"], "answered": False},
                "trace": _t(s, "3-4. 폴백", "번역 실패 → 해당 언어 기본 안내 + 담당자 알림")}

    def notify(s: InquiryState):
        """긴급·불만·미답변 등 담당자 확인이 필요하면 운영팀 알림(모의)을 남깁니다."""
        cls, a = s["classification"], s["answer"]
        why = s.get("escalate")
        if not why and (cls.get("needs_human") or not a.get("answered")):
            # 알림 사유 우선순위: 긴급 > 불만 > 미답변 > 기타 담당자 확인
            why = "긴급" if cls["urgency"] == "높음" else ("불만" if cls["sentiment"] == "부정" else
                                                         ("미답변" if not a.get("answered") else "담당자 확인"))
        if not why and s["lang"]["language"] != "ko":
            why = None  # 외국어라도 근거 있게 답했으면 알림 불필요
        if why:
            queue_message("담당자(운영팀)", "admin", f"[{why}] {s['key']} ({s['channel']}) : {s['message']}",
                          kind="staff_alert", meta={"category": cls.get("category"), "lang": s["lang"]["language"]})
            return {"escalate": why, "trace": _t(s, "4. 담당자 알림", f"{why} → 운영팀 알림(모의)")}
        return {"trace": _t(s, "4. 담당자 알림", "필요 없음")}

    def send(s: InquiryState):
        """참석자 답장을 모의 발송함에 기록합니다. 실제 문자·카톡은 보내지 않습니다."""
        queue_message(s["key"], s["channel"], s["reply"], kind="auto_reply",
                      meta={"category": s["classification"].get("category"), "lang": s["lang"]["language"],
                            "path": s.get("path", "")})
        return {"status": "replied",
                "trace": _t(s, "5. 발송", "발송함에 기록(모의) - 실제 발송은 MacroDroid 파이프라인")}

    # ---------------- 조건부 분기 ----------------
    def route_after_guard(s):
        """필터를 통과하면 언어 감지, 건너뛸 문자는 종료로 보냅니다."""
        return "end" if s.get("status") == "skipped" else "detect_lang"

    def route_after_lang(s):
        """외국어인데 LLM이 없으면 기본 안내, 아니면 분류로 보냅니다."""
        return "foreign_offline" if s["lang"]["language"] != "ko" and get_llm() is None else "classify"

    def route_after_classify(s):
        """답장이 필요 없으면 종료, 아니면 응대로 보냅니다."""
        return "end" if s.get("status") == "skipped" else "respond"

    def route_after_respond(s):
        """응대가 성공하면 품질 검사, 아니면 재시도 또는 규칙 모드 폴백으로 보냅니다."""
        if s.get("answer"):
            return "quality"
        return "respond" if s.get("respond_attempts", 0) < MAX_RESPOND_ATTEMPTS else "rule_fallback"

    def route_after_quality(s):
        """품질 검사를 통과하면 다국어 정리, 실패하면 규칙 모드 폴백으로 보냅니다."""
        return "localize" if s["quality"]["passed"] else "rule_fallback"

    def route_after_localize(s):
        """번역이 괜찮으면 알림 단계, 아니면 재시도 또는 기본 안내로 보냅니다."""
        if s["lang"]["language"] == "ko" or s.get("quality", {}).get("lang_ok"):
            return "notify"
        return "localize" if s.get("localize_attempts", 0) < MAX_LOCALIZE_ATTEMPTS else "default_localized"

    g = StateGraph(InquiryState)
    for name, fn in [("guard", guard), ("detect_lang", detect_lang), ("foreign_offline", foreign_offline),
                     ("classify", classify), ("respond", respond), ("rule_fallback", rule_fallback),
                     ("quality", quality), ("localize", localize), ("default_localized", default_localized),
                     ("notify", notify), ("send", send)]:
        g.add_node(name, fn)
    g.set_entry_point("guard")
    g.add_conditional_edges("guard", route_after_guard, {"end": END, "detect_lang": "detect_lang"})
    g.add_conditional_edges("detect_lang", route_after_lang, {"foreign_offline": "foreign_offline", "classify": "classify"})
    g.add_conditional_edges("classify", route_after_classify, {"end": END, "respond": "respond"})
    g.add_conditional_edges("respond", route_after_respond,
                            {"quality": "quality", "respond": "respond", "rule_fallback": "rule_fallback"})
    g.add_conditional_edges("quality", route_after_quality, {"localize": "localize", "rule_fallback": "rule_fallback"})
    g.add_edge("rule_fallback", "localize")
    g.add_conditional_edges("localize", route_after_localize,
                            {"notify": "notify", "localize": "localize", "default_localized": "default_localized"})
    g.add_edge("default_localized", "notify")
    g.add_edge("foreign_offline", "notify")
    g.add_edge("notify", "send")
    g.add_edge("send", END)
    return g.compile()


def run_inquiry_graph(app, orch, channel: str, sender: str, message: str, now: Optional[datetime] = None,
                      blocked: bool = False, paused: bool = False) -> Dict:
    """그래프를 실행하고 기존 handle_incoming() 과 같은 모양의 결과 dict 를 돌려줍니다 (UI·스크립트 호환)."""
    now = now or datetime.now()
    start = time.perf_counter()
    key = sender_key(channel, sender)
    s = app.invoke({"channel": channel, "sender": sender, "key": key, "message": message, "now": now,
                    "blocked": blocked, "paused": paused, "trace": [], "errors": []})
    logger.info("그래프 처리 완료 %.2f초 status=%s", time.perf_counter() - start, s.get("status"))
    out = {"status": s.get("status", "skipped"), "reply": s.get("reply"), "trace": s["trace"],
           "language": s.get("lang", {}), "path": s.get("path", ""), "errors": s.get("errors", [])}
    if out["status"] == "skipped":
        out["reason"] = s.get("reason")
    else:
        out["classification"] = s["classification"]
        out["answer"] = {**s["answer"], "reply": s.get("reply")}
    return out
