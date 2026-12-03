from datetime import date

from starcompass.deadlines import find_mentions

BASE = date(2026, 11, 25)


def test_finds_deadline_and_appointment():
    ms = find_mentions("소켓 과제 정리", "TCP 에코 서버. 네트워크 프로그래밍 과제 마감 12/3\n다음 회의 금요일 오후 2시", BASE, BASE)
    got = {(m.kind, m.day, m.title) for m in ms}
    assert ("deadline", date(2026, 12, 3), "네트워크 프로그래밍 과제 마감") in got
    assert ("event", date(2026, 11, 27), "다음 회의") in got


def test_skips_past_and_plain_dates():
    assert find_mentions("메모", "11월 2주 기획 정리, 일정 지킴", BASE, BASE) == []
    assert find_mentions("메모", "과제 마감 11/1", BASE, BASE) == []          # 지난 날짜


def test_relative_to_saved_day_and_title_cleanup():
    ms = find_mentions("회의록", "액션 아이템은 금요일까지", date(2026, 11, 23), date(2026, 11, 23))
    assert ms and ms[0].day == date(2026, 11, 27) and ms[0].kind == "deadline" and not ms[0].title.endswith("까지")


def test_title_line_counts():
    ms = find_mentions("합주 셋리스트 11/30", "1. 신곡 2. 커버", BASE, BASE)
    assert ms and ms[0].day == date(2026, 11, 30) and ms[0].title == "합주 셋리스트"


def test_others_text_needs_explicit_date():
    """12/03 확인 탭에 엉뚱한 D-day: 남이 쓴 글(웹 글·발표 대본·논문)의 '오늘'·'30일'·'v2.1'·참고문헌 날짜."""
    today = date(2026, 12, 3)
    noise = ["오늘 발표는 탑승권을 들고 한국 여행을 떠나는 흐름으로 준비했습니다.",
             "오늘 시황도 같이 봐요: 점검 전에 지수, 다가오는 금리 회의와 실적 반응을 찾아요.",
             "종목: 최근 실적 발표일과 다음 날 주가 반응, 최근 30일 뉴스 3개 이하",
             "RAG의 생성 능력을 시험하기 위해 MSMARCO NLG 과제 v2.1 43 을 사용한다.",
             "[1] 보건복지부, 「2023년 치매역학조사 및 실태조사 결과 발표」, 2025.03.12."]
    for s in noise:
        assert find_mentions("자료", s, today, today, explicit_only=True) == [], s
    assert find_mentions("자료", noise[4], today, today) == []          # 연도가 지난 날짜는 메모에서도 뺌
    assert find_mentions("자료", noise[3], today, today) == []          # 버전 번호는 날짜 아님
    ok = find_mentions("공지", "기말 발표 12월 18일 오후 3시\n보고서 제출 마감 2026-12-20", today, today, explicit_only=True)
    assert {(m.day, m.kind) for m in ok} == {(date(2026, 12, 18), "event"), (date(2026, 12, 20), "deadline")}
    mine = find_mentions("메모", "다음주 금요일까지 100만원 현금 뽑기", today, today)   # 내가 쓴 메모는 '다음주 금요일'도 믿음
    assert mine and mine[0].day == date(2026, 12, 11)
