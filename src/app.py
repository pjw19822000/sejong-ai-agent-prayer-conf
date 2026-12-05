"""Streamlit 시연 화면: 기도 컨퍼런스 운영 에이전트.

실행:  streamlit run src/app.py
13장 Agent13 의 Streamlit UI(채팅 + Supervisor 계획 표시 + 사이드바 시스템 상태)를 바탕으로
문의 시뮬레이터·리포트·리마인더·발송함 탭을 더했습니다.
※ 화면의 모든 문의·참석자는 예시(가상) 데이터이며, 실제 문자·카카오톡은 보내지 않습니다.
"""

from __future__ import annotations

import html
import json
import logging
import sys
import time as _time
from datetime import date, datetime, time
from pathlib import Path

# Streamlit 은 버튼을 누를 때마다 이 파일 전체를 위에서부터 다시 실행합니다.
# 그래서 무거운 객체(오케스트레이터·지식베이스)는 @st.cache_resource 로 한 번만 만들고,
# 화면마다 유지할 값(운영자 채팅 기록)은 st.session_state 에 둡니다.
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))  # src/ 를 import 경로에 추가

from prayer_agent.agents.reminder import RULES  # noqa: E402
from prayer_agent.config import DATA_DIR  # noqa: E402
from prayer_agent.llm import provider_label  # noqa: E402
from prayer_agent.orchestrator import Orchestrator  # noqa: E402
from prayer_agent.outbox import clear_outbox, read_outbox  # noqa: E402
from prayer_agent import resilience  # noqa: E402
from prayer_agent.tools import _load_bookings, clear_bookings  # noqa: E402

# 페이지 기본 설정 (넓은 화면 레이아웃: 왼쪽 입력 / 오른쪽 결과를 나란히 보여 주기 위함)
st.set_page_config(page_title="기도 컨퍼런스 운영 에이전트", page_icon="🙏", layout="wide")


@st.cache_resource
def get_system() -> Orchestrator:
    """오케스트레이터는 한 번만 만들어 재사용합니다 (지식베이스 색인 비용 절약)."""
    return Orchestrator()


# 앱 전체가 공유하는 오케스트레이터 (대화 메모리·발송함·리마인더 중복 방지 키를 함께 가짐)
system = get_system()


def describe(result) -> str:
    """trace 결과(dict 또는 문자열)를 한 줄 설명으로 바꿉니다. (JSON 을 그대로 보여 주면 화면이 너무 길어짐)"""
    if not isinstance(result, dict):
        return str(result)
    # 분류 단계 결과: 분야·긴급도·감정·담당자 확인 여부 + 판단 이유(기울임체)
    if "category" in result:
        return (f"분야 `{result['category']}` · 긴급도 `{result['urgency']}` · 감정 `{result['sentiment']}` · "
                f"담당자 확인 `{'필요' if result['needs_human'] else '불필요'}`  \n_{result['reason']}_")
    # 응대 단계 결과: 근거 답변 여부 + 실제로 호출된 도구 이름 + 근거 문장 최대 2개
    if "answered" in result:
        tools = ", ".join(result["tools"]) or "-"
        src = "<br>".join(result["sources"][:2])
        return f"{'근거 답변' if result['answered'] else '근거 없음 → 사무실 안내'} · 사용 도구 `{tools}`" + (
            f"  \n근거: {src}" if src else "")
    return str(result)


def phone_bubble(text: str) -> str:
    """답장을 휴대폰 말풍선처럼 보여 줍니다 (줄바꿈 유지, HTML 이스케이프)."""
    # 답장 안의 '<', '&' 같은 글자가 HTML 로 해석되지 않도록 먼저 이스케이프합니다.
    # white-space:pre-wrap 으로 줄바꿈을 그대로 보여 줘 실제 문자 화면과 비슷하게 만듭니다.
    safe = html.escape(text)
    return ("<div style='background:#fee500;border-radius:14px;padding:12px 14px;white-space:pre-wrap;"
            f"font-size:15px;line-height:1.55;max-width:460px;color:#222'>{safe}</div>")

class _ListHandler(logging.Handler):
    """처리 중에 남은 로그를 모아 화면에 보여 주기 위한 핸들러 (14주차 1교시: 실패 장면은 로그를 화면에)."""

    def __init__(self):
        """화면에 보여줄 로그 줄을 담을 목록을 만듭니다."""
        super().__init__(level=logging.INFO)
        self.lines: list[str] = []

    def emit(self, record):
        """한 건의 로그를 '레벨 로거이름 - 메시지' 형식으로 목록에 추가합니다."""
        self.lines.append(f"{record.levelname:<7} {record.name.replace('prayer_agent.', '')} - {record.getMessage()}")


def run_with_logs(fn, *args, **kwargs):
    """fn 을 실행하면서 걸린 시간과 prayer_agent 로그를 함께 돌려줍니다."""
    h = _ListHandler()
    root = logging.getLogger("prayer_agent")
    root.addHandler(h)
    t0 = _time.perf_counter()
    try:
        out = fn(*args, **kwargs)
    finally:
        root.removeHandler(h)
    return out, round(_time.perf_counter() - t0, 1), h.lines


def recovery_panel(trace: list, elapsed: float, logs: list[str]) -> None:
    """실패-극복 장면: 오류(빨강) → 재시도·폴백(노랑) → 복구 완료(초록) 순서로 보여 주고 로그를 붙입니다.
    장애가 없었으면 처리 시간만 보여 줍니다. (14주차 1교시 시연 영상 체크리스트)"""
    errors = [t for t in trace if isinstance(t["result"], str) and "오류" in t["result"]]
    fallbacks = [t for t in trace if "폴백" in t["step"] or (isinstance(t["result"], str) and "재시도" in t["result"])]
    if not errors:
        st.caption(f"⏱ 처리 시간 {elapsed}초")
        return
    st.error(f"1차 실패 — {errors[0]['step']}: {errors[0]['result']}")
    retried = any("재시도" in str(t["result"]) for t in errors)
    used_fallback = any(t["step"].startswith("3-1. 폴백") or t["step"].startswith("3-4. 폴백") for t in trace)
    if used_fallback:
        st.warning(("재시도도 실패 → " if retried else "") + "규칙 모드(폴백)로 대체해 답변")
    else:
        st.warning(f"재시도 → {len(errors) + 1}회차에 성공")
    st.success(f"복구 완료 — 참석자는 답장을 받았습니다 · 처리 시간 {elapsed}초 (재시도 대기 포함)")
    warn = [l for l in logs if l.startswith("WARNING") or l.startswith("ERROR") or "폴백" in l or "재시도" in l]
    if warn:
        st.code("\n".join(warn[-6:]), language="text")


# 예시 문의(가상 데이터) - 선택 상자에 넣어 시연을 빠르게 합니다.
samples = json.loads((DATA_DIR / "sample_inquiries.json").read_text(encoding="utf-8"))["logs"]

# ---------------- 사이드바 ----------------
# 현재 LLM 모드, 등록된 에이전트, 시뮬레이션 기준 시각(리마인더·셔틀 판단에 쓰임)을 보여 줍니다.
with st.sidebar:
    st.header("⚙️ 시스템 상태")
    st.markdown(f"**LLM 모드**  \n`{provider_label()}`")
    st.metric("등록 에이전트", len(system.registry.agents))
    for name, desc in system.registry.list_agents():
        st.caption(f"• **{name}** — {desc}")
    # 14주차 1교시 체크리스트: LangGraph 시각화 다이어그램을 사이드바에 표시
    _graph_png = Path(__file__).resolve().parents[1] / "docs" / "images" / "diagram_langgraph_flow.png"
    if _graph_png.exists():
        with st.expander("🔀 LangGraph 워크플로우"):
            st.image(str(_graph_png))
    st.divider()
    st.subheader("🕒 기준 시각 (시뮬레이션)")
    # ?date=2027-08-03 처럼 주소로 기준 날짜를 줄 수 있습니다 (시연 영상 촬영·자동 스크린샷용).
    # 주소에 날짜가 없으면 기본값 2027-07-26(행사 D-7)을 씁니다.
    default_day = date.fromisoformat(st.query_params.get("date", "2027-07-26"))
    sim_date = st.date_input("날짜", value=default_day)
    sim_time = st.time_input("시각", value=time(10, 0))
    now = datetime.combine(sim_date, sim_time)
    # 행사 시작일까지 남은 날. 양수면 D-n, 0이면 첫날, 음수면 행사 n일째로 표시합니다.
    left = (date(2027, 8, 2) - sim_date).days
    st.caption(f"행사까지 D-{left}" if left > 0 else ("오늘 행사 시작(D-day)" if left == 0 else f"행사 {1 - left}일째"))
    # 초기화: 발송함 파일 삭제 + 대화 메모리 + 리마인더 중복 방지 키를 모두 비웁니다.
    if st.button("🔄 시연 초기화 (발송함·대화 기록 비우기)"):
        clear_outbox()
        system.store.clear()
        system.registry.get("reminder").sent_keys.clear()
        clear_bookings()  # 셔틀 좌석 예약(모의) DB 도 비움
        st.session_state.pop("chat", None)
        st.success("초기화했습니다.")
    st.divider()
    # 13주차 3교시: 실제 서비스의 5~10% 요청은 실패한다 → 일부러 장애를 내서 폴백이 동작하는지 보여 줍니다.
    st.subheader("🧪 장애 시뮬레이션")
    # 14주차 1교시: '1차 실패 → 재시도 → 성공'과 '계속 실패 → 폴백' 두 장면을 모두 보여 줄 수 있게 세 단계로 고릅니다.
    f1 = st.radio("응대 에이전트 LLM 오류", ["끔", "1번만 실패", "계속 실패"], horizontal=True, key="fault_inquiry_mode")
    f2 = st.toggle("번역 LLM 오류", key="fault_translate")
    resilience.set_fault("inquiry", {"끔": 0, "1번만 실패": 1, "계속 실패": -1}[f1])
    resilience.set_fault("translate", -1 if f2 else 0)
    st.warning("모든 문의·참석자는 **예시(가상) 데이터**입니다.\n실제 문자·카톡은 보내지 않고 '발송함'에만 기록합니다.")

st.title("🙏 기도 컨퍼런스 운영 에이전트")
st.caption("v0 규칙·템플릿 자동응답 → 멀티 에이전트(분류 · RAG 응대 · 리포트 · 리마인더 · 홍보)로 발전시킨 버전")

# 시연 흐름과 같은 순서의 탭 6개
tab1, tab_chat, tab2, tab3, tab4, tab5, tab6 = st.tabs(
    ["📱 문의 자동응대", "💬 대화형 상담", "🧭 운영자 명령", "📊 운영 리포트", "⏰ 리마인더", "📮 발송함(모의)", "📣 홍보 문구"])

# ---------------- 1. 문의 자동응대 ----------------
# 왼쪽: 문의 입력 / 오른쪽: 오케스트레이터가 남긴 단계별 trace 와 최종 답장
with tab1:
    st.subheader("들어온 문자·카톡을 에이전트가 처리하는 과정")
    c1, c2 = st.columns([1, 1])
    with c1:
        # 예시 문의를 고르면 입력칸이 채워지고, 직접 입력도 할 수 있습니다.
        pick = st.selectbox("예시 문의 고르기", ["(직접 입력)"] + [s["message"] for s in samples])
        message = st.text_area("문의 내용", value="" if pick == "(직접 입력)" else pick, height=90)
        # 채널은 v0 와 같은 두 가지(sms/kakao). 대화 기억은 채널+발신자 단위로 따로 관리됩니다.
        channel = st.radio("채널", ["sms", "kakao"], horizontal=True)
        # 실제 번호 대신 010-0000-xxxx 형식의 가짜 번호만 씁니다 (저장 시에도 해시 + 끝 4자리만 남음).
        sender = st.text_input("발신자(가짜 번호)", value="010-0000-1234")
        go = st.button("📨 수신 시뮬레이션", type="primary")
    with c2:
        # 버튼을 누르면 오케스트레이터의 '문의 자동응대' 파이프라인을 실행합니다.
        if go and message.strip():
            with st.status("에이전트 처리 중…", expanded=True) as status:
                # 필터 → 분류 → 응대 → 담당자 알림 → 발송함, 다섯 단계를 실행하고 단계별 기록(trace)을 받습니다.
                result, sec, logs = run_with_logs(system.handle_incoming, channel, sender, message, now=now)
                for t in result["trace"]:
                    st.markdown(f"**{t['step']}** — {describe(t['result'])}")
                status.update(label=f"처리 완료: {result['status']} · {sec}초", state="complete", expanded=True)
            recovery_panel(result["trace"], sec, logs)
            if result.get("reply"):
                st.markdown("**📤 보낼 답장 (발송함에 기록)**")
                st.html(phone_bubble(result["reply"]))  # st.html: 마크다운 해석 없이 그대로 표시
            else:
                st.warning(f"답장하지 않음 — {result.get('reason')}")

# ---------------- 1-2. 대화형 상담 (12주차 2·3교시 + 13주차 3교시) ----------------
# 참석자 한 명과 이어지는 대화를 st.session_state 에 세션으로 보관합니다 (새로고침 전까지 유지).
# 같은 세션은 같은 가짜 번호로 처리되므로, "예약할게요" → "김은혜입니다"처럼 나눠 말해도 이어서 이해합니다.
with tab_chat:
    st.subheader("참석자와 이어지는 대화 — 예약(함수 호출) · 다국어 · 폴백을 한 화면에서")
    st.caption("예) 8월 3일 아침 9시 셔틀 2자리 예약하고 싶어요 / How much is a 2-person room? / シャトルは何時ですか？")
    if "chat" not in st.session_state:
        import random
        st.session_state.chat = {"sid": f"010-0000-{random.randint(5000, 9999)}", "messages": []}
    chat = st.session_state.chat
    k1, k2, k3 = st.columns(3)
    k1.metric("대화 턴 수", len([m for m in chat["messages"] if m["role"] == "user"]))
    k2.metric("세션(가짜 번호)", chat["sid"][-4:])
    k3.metric("셔틀 예약(모의)", len(_load_bookings()))
    for i, m in enumerate(chat["messages"]):
        with st.chat_message(m["role"]):
            st.markdown(m["content"].replace("\n", "  \n"))
            if m.get("meta"):
                st.caption(m["meta"])
            if m.get("trace") and i == len(chat["messages"]) - 1:  # 마지막 답장: 실패-극복 과정 표시
                recovery_panel(m["trace"], m.get("elapsed", 0), m.get("logs", []))
            if m.get("trace"):  # 가장 최근 답장의 처리 단계만 펼쳐서 보여 줍니다
                with st.expander("LangGraph 처리 단계", expanded=i == len(chat["messages"]) - 1):
                    for t in m["trace"]:
                        st.markdown(f"**{t['step']}** — {describe(t['result'])}")
    if prompt := st.chat_input("참석자 메시지를 입력하세요", key="attendee_chat"):
        chat["messages"].append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.status("LangGraph 워크플로우 실행 중…", expanded=False) as status:
                result, sec, logs = run_with_logs(system.handle_incoming, "kakao", chat["sid"], prompt, now=now)
                for t in result["trace"]:
                    st.markdown(f"**{t['step']}** — {describe(t['result'])}")
                status.update(label=f"처리 단계 보기 · {sec}초", state="complete")
            reply = result.get("reply") or f"(답장하지 않음 — {result.get('reason')})"
            lang = result.get("language", {})
            tools = ", ".join((result.get("answer") or {}).get("tools_used", [])) or "-"
            meta = (f"언어 {lang.get('language_name', '-')} · 경로 `{result.get('path') or '-'}` · 도구 {tools} · {sec}초")
            st.markdown(reply.replace("\n", "  \n"))
            st.caption(meta)
        chat["messages"].append({"role": "assistant", "content": reply, "meta": meta, "trace": result["trace"],
                                 "elapsed": sec, "logs": logs})
        st.rerun()
    with st.expander("셔틀 좌석 예약 DB (모의) 보기"):
        st.json(_load_bookings())

# ---------------- 2. 운영자 명령 ----------------
# 13장 Streamlit 채팅 UI 와 같은 구조: 계획(판단 근거·실행 모드·작업 목록) → 에이전트별 결과 → 요약
with tab2:
    st.subheader("운영자가 자연어로 일을 시키면 Supervisor 가 계획을 세워 에이전트에게 나눠 줍니다")
    st.caption("예) 이번 주 문의 통계 리포트 만들고 참석자 리마인더도 보내줘 / 카카오톡 홍보 문구 써줘 / 외부숙소 2인실 요금 알려줘")
    if "messages" not in st.session_state:
        st.session_state.messages = []
    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
    # 사용자가 입력하면: 기록 → 화면 표시 → system.run() → 계획·결과 표시 → 기록
    if prompt := st.chat_input("무엇을 도와드릴까요?"):
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            # 14주차 1교시: st.status 로 '계획 수립 중 → 실행 중 → 완료' 상태와 처리 시간을 보여 줍니다.
            with st.status("📝 계획 수립 중…", expanded=True) as status:
                t0 = _time.perf_counter()
                plan = system.plan(prompt)
                status.update(label=f"⚙️ 실행 중 — 작업 {len(plan.tasks)}개")
                # Supervisor 실행: 계획(plan) → 에이전트 순차 실행 → 요약. 기준 시각을 넘겨 리마인더가 같은 날짜로 평가되게 합니다.
                result = system.run(prompt, {"now": now.isoformat()}, plan=plan)
                sec = round(_time.perf_counter() - t0, 1)
                st.write(f"판단 근거: {result['plan'].reasoning}")
                st.write(f"실행 모드: {result['plan'].execution_mode}")
                for i, task in enumerate(result["plan"].tasks, 1):
                    st.write(f"{i}. [{task.agent}] {task.task}")
                for r in result["results"]:
                    if r.status == "success":
                        st.success(f"[{r.agent_name}] {r.message}")
                    else:
                        st.error(f"[{r.agent_name}] {r.message} ({r.error})")
                if not result["plan"].tasks:  # 처리할 수 없는 요청: 억지로 실행하지 않고 분명히 안내
                    status.update(label=f"⛔ 처리할 수 없는 요청 · {sec}초", state="error", expanded=True)
                else:
                    status.update(label=f"✅ 모든 작업 완료 · {sec}초", state="complete", expanded=True)
            if not result["plan"].tasks:
                st.error("이 시스템이 처리할 수 없는 요청입니다. 행사 문의·리포트·리마인더·홍보 문구 중에서 요청해 주세요.")
            st.markdown(result["summary"])
            st.caption(f"⏱ 처리 시간 {sec}초 · 에이전트 {len(result['results'])}개 실행")
        st.session_state.messages.append({"role": "assistant", "content": result["summary"]})

# ---------------- 3. 운영 리포트 ----------------
# 리포트 에이전트를 직접 호출해 지표·그래프·FAQ 제안을 보여 주고 PDF 를 내려받게 합니다.
with tab3:
    st.subheader("문의 기록 → 통계 → 요약·FAQ 제안 → PDF")
    # 지표(metric) 4개 → 분야별 막대그래프 → 요약 → FAQ 제안/할 일 → PDF 다운로드 순서로 보여 줍니다.
    if st.button("📊 리포트 생성"):
        with st.spinner("리포트 작성 중…"):
            # 숫자는 코드가 계산하고(compute_stats), 요약·FAQ 제안·할 일만 LLM 이 씁니다.
            out = system.registry.get("report").make_report()
        rep, stats = out["report"], out["stats"]
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("전체 수신", stats["total_received"])
        m2.metric("필터 제외", stats["filtered_out"])
        m3.metric("자동 답변율(예시 로그)", f"{stats['answer_rate']}%")
        m4.metric("담당자 확인", stats["needs_human"])
        # 분야별 문의 수 막대그래프 (가로 막대가 한글 분야 이름을 읽기 쉬움)
        st.bar_chart({c: n for c, n in stats["by_category"]}, horizontal=True)
        st.markdown(f"**{rep['title']}**\n\n{rep['summary']}")
        cc1, cc2 = st.columns(2)
        cc1.markdown("**FAQ 추가 제안**\n" + "\n".join(f"- {x}" for x in rep["faq_suggestions"]))
        cc2.markdown("**오늘 할 일**\n" + "\n".join(f"- {x}" for x in rep["action_items"]))
        if out["pdf_path"]:
            st.download_button("📄 PDF 다운로드", Path(out["pdf_path"]).read_bytes(),
                               file_name=Path(out["pdf_path"]).name, mime="application/pdf")

# ---------------- 4. 리마인더 ----------------
# 사이드바 기준 시각으로 규칙을 평가합니다. 같은 날 같은 규칙은 다시 보내지 않습니다.
with tab4:
    st.subheader("기준 시각에 조건을 통과한 참석자에게만 맞춤 안내")
    with st.expander("규칙 목록 보기"):
        for r in RULES:
            st.write(f"• `{r.rule_id}` {r.title} — {r.facts}")
    agent = system.registry.get("reminder")
    # 예시 참석자 6명(가상)을 표로 보여 줘, 어떤 조건이 걸릴지 시청자가 미리 볼 수 있게 합니다.
    st.dataframe([a.model_dump() for a in agent.load_attendees()], use_container_width=True)
    # plan() 으로 조건을 평가한 뒤 send() 로 발송함에 넣습니다 (두 단계로 나눠 테스트하기 쉽게).
    if st.button("⏰ 조건 평가 → 발송함에 넣기"):
        reminders = agent.plan(now)
        if not reminders:
            st.info("지금 기준으로 보낼 리마인더가 없습니다 (발송 허용 시간 09~21시, 이미 보낸 건 제외).")
        else:
            agent.send(reminders, now)
            st.success(f"{len(reminders)}건을 발송함(모의)에 넣었습니다.")
            st.dataframe([r.model_dump() for r in reminders], use_container_width=True)

# ---------------- 5. 발송함 ----------------
# outputs/outbox.jsonl 의 최근 기록. 답장·담당자 알림·리마인더가 모두 여기에 쌓입니다.
with tab5:
    st.subheader("모의 발송함 — 실제 발송은 기존 MacroDroid 파이프라인이 담당")
    rows = read_outbox()  # 최신 기록이 위로 오도록 뒤집어서 읽습니다.
    if rows:
        st.dataframe([{k: r[k] for k in ("time", "kind", "recipient", "channel", "text", "status")} for r in rows],
                     use_container_width=True)
    else:
        st.info("아직 기록이 없습니다.")

# ---------------- 6. 홍보 ----------------
# 채널별 길이 제한에 맞춘 홍보 문구와 (선택) gTTS 안내 음성
with tab6:
    st.subheader("채널별 홍보 문구 (+ 안내 음성)")
    ch = st.radio("채널", ["문자", "카카오톡", "SNS"], horizontal=True)
    tts = st.checkbox("안내 음성(mp3)도 만들기 (gTTS, 인터넷 필요)")
    if st.button("📣 문구 생성"):
        promo = system.registry.get("promo")  # 레지스트리에서 꺼내 직접 호출 (Supervisor 없이)
        # LLM 모드면 채널 길이 제한 안에서 문구를 새로 쓰고, 오프라인이면 템플릿 문구를 씁니다.
        text = promo.write(ch)
        st.text_area("결과", text, height=120)
        if tts:
            audio = promo.to_speech(text)
            if audio:
                st.audio(audio)
            else:
                st.error("음성 생성에 실패했습니다 (네트워크 확인).")
