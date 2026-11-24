"""문의 응대 에이전트가 쓰는 도구(Function Calling) 모음.

12장 Agent12 의 `@tool check_availability / make_reservation` 패턴을 행사 운영에 맞게 바꿨습니다.
- 정확한 값(요금·셔틀 시간·연락처)은 LLM 이 '기억'으로 말하지 않고 도구로 '조회'하게 해서
  숫자 환각을 줄였습니다 (개발 문서 5.2·5.3).
- 모든 도구는 오프라인 모드에서도 그대로 호출할 수 있는 순수 파이썬 함수입니다.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date
from functools import lru_cache

from langchain_core.tools import tool

from .config import DATA_DIR, EVENT_START
from .knowledge import format_docs, get_kb

logger = logging.getLogger("prayer_agent.tools")


@lru_cache(maxsize=1)
def event_info() -> dict:
    """data/event_info.json 을 한 번만 읽어 캐시합니다."""
    with open(DATA_DIR / "event_info.json", encoding="utf-8") as f:
        return json.load(f)


def _normalize_day(day: str) -> str:
    """'8월 3일', '화요일', '둘째 날', '2027-08-03' 같은 표현을 '8/3' 키로 바꿉니다."""
    d = day.strip()
    # 숫자 날짜: '8/3', '8월 3일', '8.3', '2027-08-03' 모두 '8/3'으로 맞춥니다.
    m = re.search(r"(?:8\s*[/월.-]\s*|08-)0?(\d)", d)
    if m:
        return f"8/{m.group(1)}"
    # 요일·순서 표현: 행사가 8/2(월)~8/4(수)라 요일과 날짜가 1:1로 대응합니다.
    if any(k in d for k in ("월요일", "첫날", "첫째", "도착")):
        return "8/2"
    if any(k in d for k in ("화요일", "둘째", "이튿날")):
        return "8/3"
    if any(k in d for k in ("수요일", "셋째", "마지막")):
        return "8/4"
    # 알 수 없는 표현은 그대로 돌려주고, 호출한 쪽에서 '전체 일정'으로 대체합니다.
    return d


# ---------------- 도구 정의 ----------------
# @tool 데코레이터는 함수 이름·인자·docstring 을 LLM 이 읽는 '도구 설명'으로 바꿉니다.
# 그래서 docstring 에 '언제 쓰는 도구인지'와 인자 예시를 구체적으로 적었습니다.
@tool
def get_event_overview() -> str:
    """행사 이름, 주제, 일시, 장소, 등록비, 첫 강의 시간, 교재 등 기본 정보를 조회합니다."""
    # @tool 함수의 docstring 은 LLM 이 '언제 이 도구를 쓸지' 판단하는 설명서로 그대로 전달됩니다.
    o = event_info()["overview"]
    # 사전의 값만 한 줄씩 나열합니다 (LLM 이 읽기 쉬운 목록 형식).
    return "\n".join(f"- {v}" for v in o.values())


@tool
def get_shuttle_schedule(day: str) -> str:
    """특정 날짜(예: '8/3', '화요일', '첫날')의 셔틀버스 운행 시간과 승하차 장소를 조회합니다."""
    info = event_info()["shuttle"]
    key = _normalize_day(day)  # '화요일' → '8/3'
    # 날짜를 못 알아들으면 틀린 날을 고르는 대신 전체 일정을 보여 줍니다 (안전한 쪽으로 실패).
    # 날짜를 못 알아들었을 때 빈 답을 주기보다 3일치 전체를 주는 편이 안전합니다.
    lines = info.get(key)
    if not lines:
        logger.info("셔틀 조회: 알 수 없는 날짜 '%s' → 전체 일정 반환", day)
        all_lines = [f"[{k}] " + " / ".join(v) for k, v in info.items() if k.startswith("8/")]
        return "\n".join(all_lines) + f"\n- 승하차: {info['stops']}"
    return f"[{key}] 셔틀 운행\n" + "\n".join(f"- {l}" for l in lines) + f"\n- 승하차: {info['stops']}"


@tool
def calc_lodging_fee(room_type: str) -> str:
    """외부숙소(목원대 기숙사) 객실 유형별 요금을 조회합니다. 예: '4인실 4명', '2인실 1명 단독'."""
    fees = event_info()["lodging_fee"]
    # 띄어쓰기 차이("4인실4명" / "4인실 4명")를 무시하고 비교합니다.
    # '4인실 4명'과 '4인실4명'을 같게 보도록 공백을 지우고 비교합니다.
    rt = room_type.replace(" ", "")
    for name, won in fees.items():
        if name.replace(" ", "") == rt:
            return f"- {name}: {won:,}원 (객실 기준)\n- " + "\n- ".join(event_info()["lodging_rules"][:2])
    # 정확히 일치하지 않으면 전체 요금표를 돌려줘서 LLM/규칙이 고르게 합니다.
    # 객실 유형이 정확히 맞지 않으면 요금표 전체를 돌려줘 LLM 이 고르게 합니다 (추측 금지).
    table = "\n".join(f"- {k}: {v:,}원" for k, v in fees.items())
    return f"외부숙소 요금표(객실 기준)\n{table}"


@tool
def get_contact(topic: str) -> str:
    """주제(일반, 등록, 내부숙소, 외부숙소, 현장, 카카오톡)에 맞는 문의처를 조회합니다."""
    contacts = event_info()["contacts"]
    # topic 에 '외부숙소'처럼 분야 이름이 들어 있으면 그 담당자를, 없으면 사무실 대표번호를 돌려줍니다.
    # 주제 문자열에 연락처 키('등록', '외부숙소' 등)가 들어 있으면 그 연락처를 돌려줍니다.
    for key, value in contacts.items():
        if key in topic:
            return f"- {key} 문의: {value}"
    return f"- 일반 문의: {contacts['일반']}"


@tool
def days_until_event(today: str) -> str:
    """기준 날짜(YYYY-MM-DD)부터 행사 시작일까지 남은 날짜(D-day)를 계산합니다."""
    try:
        t = date.fromisoformat(today)
    except ValueError:
        return "날짜 형식은 YYYY-MM-DD 로 입력해 주세요."
    diff = (EVENT_START - t).days  # 양수면 행사 전, 0이면 당일, 음수면 행사 후
    if diff > 0:
        return f"행사(2027-08-02)까지 D-{diff} 입니다."
    if diff == 0:
        return "오늘이 행사 첫날(D-day)입니다."
    return f"행사 시작일로부터 {-diff}일 지났습니다."


@tool
def search_knowledge(query: str) -> str:
    """행사 지식베이스에서 질문과 관련된 내용을 검색합니다 (RAG 검색 도구)."""
    # Claude·오프라인 모드는 BM25 키워드 검색, OpenAI·Gemini 모드는 FAISS 벡터 검색 결과입니다.
    docs = get_kb().search(query)
    return format_docs(docs) if docs else "관련 정보를 찾지 못했습니다."


# 문의 응대 에이전트(create_agent)에 넘기는 도구 목록
# 문의 응대 에이전트에 한꺼번에 넘기는 도구 목록. 새 도구는 여기에 추가만 하면 LLM 이 바로 쓸 수 있습니다.
ALL_TOOLS = [get_event_overview, get_shuttle_schedule, calc_lodging_fee, get_contact, days_until_event, search_knowledge]


# ---------------- 12주차 2교시: 예약 처리 함수 호출 (셔틀 좌석 예약) ----------------
# 수업의 check_availability / make_reservation / cancel_reservation '예약 함수 3종 세트'를
# 셔틀 좌석 예약으로 바꿨습니다. 가상 예약 DB 는 outputs/shuttle_bookings.json (모의, 실제 예약 아님).
from .config import OUTPUT_DIR  # noqa: E402

BOOKING_PATH = OUTPUT_DIR / "shuttle_bookings.json"


def _load_bookings() -> dict:
    """가상 예약 DB 를 읽습니다. 파일이 없으면 빈 DB."""
    if BOOKING_PATH.exists():
        return json.loads(BOOKING_PATH.read_text(encoding="utf-8"))
    return {}


def _save_bookings(db: dict) -> None:
    """가상 예약 DB 를 저장합니다."""
    BOOKING_PATH.parent.mkdir(parents=True, exist_ok=True)
    BOOKING_PATH.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")


def clear_bookings() -> None:
    """시연·테스트 초기화용: 가상 예약 DB 를 비웁니다."""
    if BOOKING_PATH.exists():
        BOOKING_PATH.unlink()


def booking_exists(res_id: str) -> bool:
    """예약번호가 실제로 DB 에 있는지 (답장 품질 검사에서 '지어낸 예약번호'를 잡는 데 씀)."""
    return res_id in _load_bookings()


def _normalize_time(t: str) -> str:
    """'오전 9시', '9:00', '09시', '21:50' → 'HH:MM'. 못 알아들으면 원문."""
    m = re.search(r"(\d{1,2})\s*[:시]\s*(\d{2})?", t)
    if not m:
        return t.strip()
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if ("오후" in t or "저녁" in t or "밤" in t) and h < 12:
        h += 12
    return f"{h:02d}:{mi:02d}"


def _trip_key(day: str, time_: str):
    """(정규화된 'M/D HH:MM' 키, 오류 메시지). 예약 가능한 운행이 아니면 키 None."""
    cfg = event_info()["shuttle_booking"]
    d, t = _normalize_day(day), _normalize_time(time_)
    if d not in cfg["trips"]:
        return None, f"{day}에는 좌석 예약 셔틀이 없습니다. 예약 가능한 날짜: 8/3, 8/4 (8/2는 수시 운행이라 예약 불필요)"
    if t not in cfg["trips"][d]:
        return None, f"{d} {t} 출발 셔틀은 없습니다. {d} 예약 가능 시간: {', '.join(cfg['trips'][d])}"
    return f"{d} {t}", ""


def _remaining(key: str, db: dict) -> int:
    """운행 한 편의 남은 좌석 = 정원 - (미리 찬 좌석 + 예약 DB 합계)."""
    cfg = event_info()["shuttle_booking"]
    used = cfg["prebooked"].get(key, 0) + sum(b["seats"] for b in db.values() if b["trip"] == key)
    return cfg["seats_per_trip"] - used


@tool
def check_shuttle_seats(day: str, time: str, seats: int = 1) -> str:
    """셔틀 좌석 예약 전에 해당 운행(날짜·출발 시간)에 남은 좌석이 있는지 확인합니다.
    예: day='8/3' 또는 '화요일', time='09:00', seats=2"""
    key, err = _trip_key(day, time)
    if not key:
        return err
    left = _remaining(key, _load_bookings())
    if left >= seats:
        return f"{key} 셔틀 {seats}석 예약 가능 (잔여 {left}석)"
    return f"죄송합니다. {key} 셔틀은 좌석이 부족합니다 (잔여 {left}석)"


@tool
def reserve_shuttle_seat(day: str, time: str, seats: int, name: str) -> str:
    """셔틀 좌석을 예약합니다. 이름·날짜·출발 시간·인원이 모두 확인된 뒤에만 호출하세요.
    예: day='8/3', time='09:00', seats=2, name='김은혜'"""
    cfg = event_info()["shuttle_booking"]
    if not name or not name.strip():
        return "예약자 이름이 필요합니다."
    if not 1 <= int(seats) <= cfg["max_seats_per_booking"]:
        return f"한 번에 1~{cfg['max_seats_per_booking']}석까지 예약할 수 있습니다."
    key, err = _trip_key(day, time)
    if not key:
        return err
    db = _load_bookings()
    left = _remaining(key, db)
    if left < int(seats):
        return f"죄송합니다. {key} 셔틀은 예약이 마감되었습니다 (잔여 {left}석)"
    d, t = key.split()
    res_id = f"S-{d.replace('/', '')}{t.replace(':', '')}-{len(db) + 1:03d}"
    db[res_id] = {"trip": key, "seats": int(seats), "name": name.strip()}
    _save_bookings(db)
    logger.info("셔틀 예약(모의): %s %s", res_id, key)
    return f"예약 확정(모의): {res_id} ({key} 출발, {int(seats)}석, {name.strip()}님) · 탑승: {event_info()['shuttle']['stops']}"


@tool
def cancel_shuttle_reservation(reservation_id: str) -> str:
    """셔틀 좌석 예약을 예약번호(예: S-830900-001)로 취소합니다."""
    db = _load_bookings()
    rid = reservation_id.strip().upper()
    if rid in db:
        b = db.pop(rid)
        _save_bookings(db)
        return f"예약 {rid} ({b['trip']}, {b['seats']}석)이 취소되었습니다."
    return f"예약번호 {rid}를 찾을 수 없습니다."


BOOKING_TOOLS = [check_shuttle_seats, reserve_shuttle_seat, cancel_shuttle_reservation]
ALL_TOOLS = ALL_TOOLS + BOOKING_TOOLS
