# 12~13주차 추가 기능 실측 결과

- 실행 시각: 2026-11-24 10:53 (KST)
- LLM 모드: Anthropic Claude · claude-sonnet-5-5
- 데이터: 스크립트 안의 예시(가상) 문의, 기준 시각 2027-07-26 10:00

## 1. 다국어 상담 (12주차 3교시)

| # | 기대 | 감지(방법) | 문의 | 답변 | 답장 언어 확인 | 도구 | 알림 | 초 |
|---|---|---|---|---|---|---|---|---|
| 1 | en | en(llm) | How much is a 2-person room at the external lodging? | 근거 답변 | 통과 | calc_lodging_fee, search_knowledge | 필요 없음 | 12.0 |
| 2 | en | en(llm) | What time does the first session start on August 2? | 근거 답변 | 통과 | get_event_overview, search_knowledge | 필요 없음 | 6.9 |
| 3 | en | en(llm) | Can I bring my dog to the conference? | 기본/사무실 안내 | 통과 | search_knowledge, search_knowledge | 미답변 → 운영팀 알림(모의) | 6.5 |
| 4 | ja | ja(rule) | 8月3日の朝、シャトルバスは何時に出発しますか？ | 근거 답변 | 통과 | get_shuttle_schedule | 필요 없음 | 10.2 |
| 5 | ja | ja(rule) | 登録費はかかりますか？ | 근거 답변 | 통과 | get_event_overview, search_knowledge | 필요 없음 | 4.3 |
| 6 | zh | zh(rule) | 外部宿舍需要自己带被子吗？ | 근거 답변 | 통과 | search_knowledge | 필요 없음 | 8.2 |
| 7 | zh | zh(rule) | 会场附近有清真餐厅吗？ | 근거 답변 | 통과 | search_knowledge, search_knowledge | 담당자 확인 → 운영팀 알림(모의) | 7.0 |
| 8 | es | es(llm) | ¿Hay que pagar la inscripción? | 근거 답변 | 통과 | get_event_overview, search_knowledge | 필요 없음 | 10.4 |
| 9 | vi | vi(llm) | Có xe đưa đón từ trường Mokwon không? | 근거 답변 | 통과 | search_knowledge, get_event_overview | 필요 없음 | 19.4 |

**요약**: 언어 감지 9/9 · 답장이 문의 언어로 작성됨 9/9 · 근거 답변 8/9 (지식베이스에 답이 있는 질문 7건)

※ 답장 언어 확인은 문자 체계 검사라, 스페인어·베트남어처럼 라틴 문자 언어는 영어와 구분하지 못합니다(답장 원문으로 직접 확인).

## 2. 셔틀 좌석 예약 함수 호출 (12주차 2교시)

| # | 문의 | 사용 도구 | 답장 본문 |
|---|---|---|---|
| 1 | 8월 3일 아침 9시 셔틀 2자리 예약하고 싶어요 | - | 이름이 빠져 있습니다. 예약자 성함을 알려주시겠어요? |
| 2 | 김은혜입니다 | check_shuttle_seats, reserve_shuttle_seat | 김은혜님, 8/3 09:00 출발 셔틀 2석 예약이 확정되었습니다. 예약번호는 S-830900-001입니다. - 탑승 장소: 목원대 정문(배너 현수막) 또는 교회 옆 DK세차장 앞(배너 현수막) |
| 3 | 8월 3일 새벽 4시 10분 셔틀 3명 예약해 주세요. 이름은 박하늘입니다 | check_shuttle_seats, get_shuttle_schedule | 8/3 04:10 목원대 출발 셔틀은 잔여 좌석이 1석뿐이라 3명 예약은 어렵습니다. 같은 날 09:00 목원대 출발 셔틀도 있으니, 원하시면 그 시간 좌석을 확인해 드리겠습니다. 04:10에 1명만 예약하실 수도 있습니다. |
| 4 | 8월 4일 오후 3시 셔틀 1명 예약할게요. 이름은 이소망입니다 | check_shuttle_seats, get_shuttle_schedule | 8/4에는 오후 3시 출발 셔틀이 없어서 예약하지 못했습니다. 예약 가능한 시간은 아래와 같습니다. - 04:10 목원대 출발 → 교회 - 06:50 교회 출발 → 목원대 - 09:00 목원대 출발 → 교회  원하시는 출발 시간을 알려주시면 이소망 님 1명으로 예약해 드리겠습니다. |
| 5 | 방금 한 셔틀 예약 S-830900-001 취소해 주세요 | cancel_shuttle_reservation | 예약번호 S-830900-001(8/3 09:00, 2석) 취소가 완료되었습니다. |

- 예약 DB 최종 상태(모의): `{}`

## 3. 에러 처리·폴백 (13주차 3교시, 장애 시뮬레이션)

| # | 시나리오 | 결과 경로 | 단계 기록 |
|---|---|---|---|
| 1 | 응대 1회 실패 → 재시도 | llm | 1. 필터 → 1-1. 언어 감지 → 2. 분류 → 3. 응대 (1회차) → 3. 응대 → 3-2. 품질 검사 → 4. 담당자 알림 → 5. 발송 |
| 2 | 응대 계속 실패 → 규칙 모드 대체 | rules(fallback) | 1. 필터 → 1-1. 언어 감지 → 2. 분류 → 3. 응대 (1회차) → 3. 응대 (2회차) → 3-1. 폴백 → 4. 담당자 알림 → 5. 발송 |
| 3 | 번역 계속 실패 → 언어별 기본 안내 | default | 1. 필터 → 1-1. 언어 감지 → 2. 분류 → 3. 응대 → 3-2. 품질 검사 → 3-3. 다국어 응답 → 3-3. 다국어 응답 → 3-4. 폴백 → 4. 담당자 알림 → 5. 발송 |

※ 오프라인 모드에서는 LLM 호출이 없어 장애 시뮬레이션 지점(응대·번역)에 도달하지 않습니다.

## 실제 답장 문구

### #1 How much is a 2-person room at the external lodging?
```
Blessings to you! Thank you for registering for the Prayer Conference.

Please note that the rates for double rooms at the off-site accommodation (Mokwon University(목원대) dormitory) are charged per room.
- Double room, 2 guests: KRW 160,000
- Double room, 1 guest (single occupancy): KRW 160,000
- Double room, 1 guest (sharing with another attendee): KRW 80,000

Is there anything else we can help you with?
```
### #2 What time does the first session start on August 2?
```
Blessings to you! Thank you for registering for the Prayer Conference.

The first lecture on Monday, Aug 2 will begin at 7 PM. On-site registration will be available on the same day from 3 PM in the second-floor lobby of the Main Building.

Is there anything else we can help you with?
```
### #3 Can I bring my dog to the conference?
```
Blessings to you! Thank you for registering for the Prayer Conference.

For accurate information, please contact the Hanbit Church office (+82-42-535-4245, Tue-Sat 9:00-16:00 KST).
```
### #4 8月3日の朝、シャトルバスは何時に出発しますか？
```
主の祝福がありますように。祈りカンファレンスにお申し込みいただき、ありがとうございます。

8月3日の朝のシャトル運行は次のとおりです。
- 04:10 Mokwon University(목원대)発 → 教会
- 06:50 教会発 → Mokwon University(목원대)
- 09:00 Mokwon University(목원대)発 → 教会

乗降場所は、Mokwon University(목원대)正門と、教会の隣のDK Car Wash(DK세차장)前です。どちらもバナーの横断幕が掲げられております。

ほかにご不明な点はございますか。
```
### #5 登録費はかかりますか？
```
主の祝福がありますように。祈りカンファレンスにお申し込みいただき、ありがとうございます。

登録費は無料です。ただし、教材「기도학교3」は現地にて KRW 15,000(現金または口座振込)でご購入いただけます。

ほかにご不明な点はございますか。
```
### #6 外部宿舍需要自己带被子吗？
```
愿主赐福！感谢您报名参加祷告大会。

是的,外部住宿(Mokwon University(목원대) 宿舍)的床上用品需要您自行准备。垃圾袋、卫生纸、毛巾、洗漱用品也需要您自行准备。

请问还有其他需要了解的吗？
```
### #7 会场附近有清真餐厅吗？
```
愿主赐福！感谢您报名参加祷告大会。

无法确认是否有清真餐厅。您可以通过以下链接查看周边餐厅的地图。
- https://naver.me/FtogDjuQ
- https://maps.app.goo.gl/kwQrosh8gGsapvSn6

请问还有其他需要了解的吗？
```
### #8 ¿Hay que pagar la inscripción?
```
¡Bendiciones! Le agradecemos sinceramente su inscripción a la Conferencia de Oración.

No, la inscripción es gratuita. El libro de texto "기도학교3" se puede adquirir en el lugar por KRW 15,000 (en efectivo o por transferencia bancaria).

¿Hay algo más en lo que podamos ayudarle?
```
### #9 Có xe đưa đón từ trường Mokwon không?
```
Cầu xin ơn phước của Chúa ở cùng quý vị! Xin chân thành cảm ơn quý vị đã đăng ký tham dự Hội nghị Cầu nguyện.

Dạ vâng, có xe buýt đưa đón (shuttle) xuất phát từ Mokwon University(목원대) ạ.
- Ngày 2 tháng 8 (Thứ Hai): Từ 16:30~18:00, xe chạy liên tục tại cổng chính Mokwon University(목원대). Sau buổi nhóm họp buổi tối, xe sẽ chạy từ nhà thờ về chỗ ở trong vòng 1 tiếng.
- Ngày 3 tháng 8 (Thứ Ba) ~ ngày 4 tháng 8 (Thứ Tư): Xe xuất phát từ Mokwon University(목원대) đến nhà thờ lúc 04:10 và 09:00, và xuất phát từ nhà thờ đến Mokwon University(목원대) lúc 06:50 và 21:50.
Tối ngày 4 tháng 8 (Thứ Tư) sẽ không có xe đưa đón ạ.

Quý khách có cần chúng tôi hỗ trợ thêm điều gì nữa không ạ?
```
### 장애 시나리오 1: 응대 1회 실패 → 재시도
```
사랑하고 축복합니다! 기도 컨퍼런스를 신청해주시어 감사합니다^^

외부숙소(목원대 기숙사) 4인실에 4명이 묵으시면 180,000원이고, 객실 기준 요금입니다.
- 외부숙소는 선착순 400명이며, 입금하신 순서대로 등록이 완료됩니다.
- 입금하지 않으면 취소되고, 요금이 오르면 추후 공지됩니다.

더 궁금하신 내용 있으신가요? ^^
```
### 장애 시나리오 2: 응대 계속 실패 → 규칙 모드 대체
```
사랑하고 축복합니다! 기도 컨퍼런스를 신청해주시어 감사합니다^^

- 4인실 4명: 180,000원 (객실 기준)
- 외부숙소(목원대 기숙사)는 선착순 400명, 입금순으로 등록 완료, 미입금 시 취소
- 요금은 객실 기준이며 인상 시 추후 공지

더 궁금하신 내용 있으신가요? ^^
```
### 장애 시나리오 3: 번역 계속 실패 → 언어별 기본 안내
```
お問い合わせありがとうございます。担当者が確認のうえ、改めてご連絡いたします。
```