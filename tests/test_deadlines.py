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
