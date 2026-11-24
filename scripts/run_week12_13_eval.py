"""12~13주차 추가 기능 실측 스크립트 → docs/results/week12_13_<모드>.md

1) 다국어 문의 9건 (영어·일본어·중국어·스페인어·베트남어, 지식베이스에 없는 질문 포함)
2) 셔틀 좌석 예약 대화 5건 (정보 부족 → 되묻기, 예약 확정, 마감, 없는 시간, 취소)
3) 장애 시뮬레이션 3건 (1회 실패 후 재시도 성공, 계속 실패 → 규칙 모드, 번역 실패 → 기본 안내)

사용법:
    python scripts/run_week12_13_eval.py                 # .env 설정대로 (Claude)
    LLM_PROVIDER=offline python scripts/run_week12_13_eval.py
문서에는 이 스크립트가 실제로 출력한 값만 씁니다. 예시 문의는 모두 가상 데이터입니다.
"""

import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import prayer_agent.outbox as ob  # noqa: E402
import prayer_agent.tools as tl  # noqa: E402
from prayer_agent import multilang, resilience  # noqa: E402
from prayer_agent.llm import provider_label  # noqa: E402
from prayer_agent.orchestrator import Orchestrator  # noqa: E402

NOW = datetime(2027, 7, 26, 10)
# (기대 언어, 문의, 지식베이스에 답이 있는가)
MULTI = [
    ("en", "How much is a 2-person room at the external lodging?", True),
    ("en", "What time does the first session start on August 2?", True),
    ("en", "Can I bring my dog to the conference?", False),
    ("ja", "8月3日の朝、シャトルバスは何時に出発しますか？", True),
    ("ja", "登録費はかかりますか？", True),
    ("zh", "外部宿舍需要自己带被子吗？", True),
    ("zh", "会场附近有清真餐厅吗？", False),
    ("es", "¿Hay que pagar la inscripción?", True),
    ("vi", "Có xe đưa đón từ trường Mokwon không?", True),
]
BOOKING = [  # (발신자, 메시지) — 같은 발신자는 이어지는 대화
    ("010-0000-1001", "8월 3일 아침 9시 셔틀 2자리 예약하고 싶어요"),
    ("010-0000-1001", "김은혜입니다"),
    ("010-0000-1002", "8월 3일 새벽 4시 10분 셔틀 3명 예약해 주세요. 이름은 박하늘입니다"),
    ("010-0000-1003", "8월 4일 오후 3시 셔틀 1명 예약할게요. 이름은 이소망입니다"),
    ("010-0000-1001", "방금 한 셔틀 예약 {rid} 취소해 주세요"),
]


def row(*cells):
    return "| " + " | ".join(str(c).replace("\n", " ").replace("|", "/") for c in cells) + " |"


def main():
    tmp = ROOT / "outputs" / "_eval_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    ob.OUTBOX_PATH, tl.BOOKING_PATH = tmp / "outbox.jsonl", tmp / "bookings.json"
    tl.clear_bookings()
    resilience.clear_faults()
    mode = provider_label()
    o = Orchestrator()
    L = [f"# 12~13주차 추가 기능 실측 결과", "", f"- 실행 시각: {datetime.now():%Y-%m-%d %H:%M} (KST)", f"- LLM 모드: {mode}",
         "- 데이터: 스크립트 안의 예시(가상) 문의, 기준 시각 2027-07-26 10:00", ""]

    # 1) 다국어
    L += ["## 1. 다국어 상담 (12주차 3교시)", "", row("#", "기대", "감지(방법)", "문의", "답변", "답장 언어 확인", "도구", "알림", "초"),
          "|---|---|---|---|---|---|---|---|---|"]
    det_ok = lang_ok = ans = 0
    details = []
    for i, (exp, msg, has) in enumerate(MULTI, 1):
        t = time.perf_counter()
        r = o.handle_incoming("kakao", f"010-0000-20{i:02d}", msg, now=NOW)
        sec = time.perf_counter() - t
        lg = r["language"]
        d_ok = lg.get("language") == exp
        body = r["answer"].get("body", "") if r["status"] == "replied" else ""
        l_ok = multilang.script_matches(r["reply"] or "", exp)
        esc = next((t["result"] for t in r["trace"] if t["step"].startswith("4")), "-")
        det_ok += d_ok; lang_ok += l_ok; ans += bool(r.get("answer", {}).get("answered"))
        L.append(row(i, exp, f"{lg.get('language')}({lg.get('method')}){'' if d_ok else ' ✗'}", msg,
                     "근거 답변" if r.get("answer", {}).get("answered") else "기본/사무실 안내",
                     "통과" if l_ok else "실패", ", ".join(r.get("answer", {}).get("tools_used", [])) or "-", esc, f"{sec:.1f}"))
        details.append(f"### #{i} {msg}\n```\n{r['reply']}\n```")
    L += ["", f"**요약**: 언어 감지 {det_ok}/{len(MULTI)} · 답장이 문의 언어로 작성됨 {lang_ok}/{len(MULTI)} · "
          f"근거 답변 {ans}/{len(MULTI)} (지식베이스에 답이 있는 질문 {sum(h for *_, h in MULTI)}건)",
          "", "※ 답장 언어 확인은 문자 체계 검사라, 스페인어·베트남어처럼 라틴 문자 언어는 영어와 구분하지 못합니다(답장 원문으로 직접 확인).", ""]

    # 2) 예약
    L += ["## 2. 셔틀 좌석 예약 함수 호출 (12주차 2교시)", "", row("#", "문의", "사용 도구", "답장 본문"), "|---|---|---|---|"]
    rid = ""
    for i, (snd, msg) in enumerate(BOOKING, 1):
        msg = msg.format(rid=rid or "S-830900-001")
        r = o.handle_incoming("sms", snd, msg, now=NOW)
        a = r.get("answer", {})
        import re
        m = re.search(r"S-\d{5,6}-\d{3}", a.get("body", ""))
        if m and not rid:
            rid = m.group(0)
        L.append(row(i, msg, ", ".join(a.get("tools_used", [])) or "-", a.get("body", r.get("reason", ""))[:160]))
    L += ["", f"- 예약 DB 최종 상태(모의): `{tl._load_bookings()}`", ""]

    # 3) 장애 시뮬레이션
    L += ["## 3. 에러 처리·폴백 (13주차 3교시, 장애 시뮬레이션)", "", row("#", "시나리오", "결과 경로", "단계 기록"), "|---|---|---|---|"]
    scen = [("응대 1회 실패 → 재시도", lambda: resilience.set_fault("inquiry", 1), "외부숙소 4인실 4명이면 얼마예요?", "sms"),
            ("응대 계속 실패 → 규칙 모드 대체", lambda: resilience.set_fault("inquiry", -1), "외부숙소 4인실 4명이면 얼마예요?", "sms"),
            ("번역 계속 실패 → 언어별 기본 안내", lambda: resilience.set_fault("translate", -1), "シャトルは何時ですか？", "kakao")]
    for i, (name, arm, msg, ch) in enumerate(scen, 1):
        resilience.clear_faults(); arm()
        r = o.handle_incoming(ch, f"010-0000-30{i:02d}", msg, now=NOW)
        steps = " → ".join(t["step"] for t in r["trace"])
        L.append(row(i, name, r.get("path") or "-", steps))
        details.append(f"### 장애 시나리오 {i}: {name}\n```\n{r['reply']}\n```")
    resilience.clear_faults()
    L += ["", "※ 오프라인 모드에서는 LLM 호출이 없어 장애 시뮬레이션 지점(응대·번역)에 도달하지 않습니다.", "",
          "## 실제 답장 문구", ""] + details
    out = ROOT / "docs" / "results" / ("week12_13_" + ("offline" if "오프라인" in mode else "llm") + ".md")
    out.write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L[:60]))
    print("saved:", out)


if __name__ == "__main__":
    main()
