from datetime import date

import pytest

from starcompass.quickdate import parse_quick

TODAY = date(2026, 11, 25)   # 수요일


@pytest.mark.parametrize("text,day,start,title", [
    ("내일 3시 합주", date(2026, 11, 26), (15, 0), "합주"),
    ("오늘 오전 10시 30분 회의", TODAY, (10, 30), "회의"),
    ("금요일 오후 7시 반 공연", date(2026, 11, 27), (19, 30), "공연"),
    ("다음주 월요일 9시 발표", date(2026, 11, 30), (9, 0), "발표"),
    ("12/3 과제 마감", date(2026, 12, 3), None, "과제 마감"),
    ("12월 24일 저녁 8시 파티", date(2026, 12, 24), (20, 0), "파티"),
    ("28일 이사", date(2026, 11, 28), None, "이사"),
    ("3일 치과", date(2026, 12, 3), None, "치과"),
    ("14:00 미팅", TODAY, (14, 0), "미팅"),
    ("모레 2시에 은행", date(2026, 11, 27), (14, 0), "은행"),
    ("장보기", TODAY, None, "장보기"),
])
def test_parse(text, day, start, title):
    q = parse_quick(text, TODAY)
    assert (q.day, q.start, q.title) == (day, start, title)


def test_default_day_and_duration():
    q = parse_quick("합주 2시간", TODAY, default_day=date(2026, 11, 29))
    assert q.day == date(2026, 11, 29) and q.minutes == 120 and q.title == "합주"


def test_weekday_today_counts():
    assert parse_quick("수요일 점심", TODAY).day == TODAY


def test_explicit_year_and_version_numbers():
    t = date(2026, 12, 3)
    q = parse_quick("결과 발표 2025.03.12.", t)
    assert q.found and q.day == date(2025, 3, 12) and q.via == "ymd"
    assert parse_quick("마감 2026-12-11", t).day == date(2026, 12, 11)
    assert parse_quick("2026년 12월 24일 공연", t).day == date(2026, 12, 24)
    assert not parse_quick("MSMARCO v2.1 과제", t).found
    q = parse_quick("발표 12.18", t)
    assert q.day == date(2026, 12, 18) and q.via == "dot"
    assert parse_quick("회의 12/18", t).via == "md" and parse_quick("내일 회의", t).via == "rel"
