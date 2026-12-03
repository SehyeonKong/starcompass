"""달력 연동: LMS(무들) .ics · 자료에서 찾은 기한 제안 · 확인 탭 D-day."""
import os
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from starcompass.ical import parse_ics
from starcompass.services import dday
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher

ICS = open(os.path.join(os.path.dirname(__file__), "fixtures", "moodle_export.ics"), encoding="utf-8").read()
NOW = datetime(2026, 11, 25, 22, 0).timestamp()   # 2026-11-25 밤 10시(내 맥 시간)
URL = "https://learn.hoseo.ac.kr/calendar/export_execute.php?userid=1&authtoken=abc&preset_what=all&preset_time=recentupcoming"


def test_parse_moodle_ics():
    evs = {e["uid"]: e for e in parse_ics(ICS)}
    hw = evs["1234@learn.hoseo.ac.kr"]
    assert hw["kind"] == "deadline" and hw["categories"] == "운영체제(01)" and "10쪽 이내" in hw["description"]
    assert datetime.fromtimestamp(hw["start"]).strftime("%m-%d %H:%M") == "11-28 23:59"      # UTC → 한국 시간
    assert evs["1235@learn.hoseo.ac.kr"]["kind"] == "event"
    assert evs["1236@learn.hoseo.ac.kr"]["all_day"] is True
    assert evs["1237@learn.hoseo.ac.kr"]["kind"] == "deadline"                                 # 줄 이어짐(folding)


REAL_SHAPE = """BEGIN:VCALENDAR
PRODID:-//Moodle Pty Ltd//NONSGML Moodle Version 2020061508//EN
VERSION:2.0
BEGIN:VEVENT
UID:1@x
SUMMARY:과제 (12주차) is due
DTSTART:20261122T145500Z
DTEND:20261122T145500Z
CATEGORIES:네트워크프로그래밍(2026년도, 2학기, 0ADD6041, 01)
END:VEVENT
BEGIN:VEVENT
UID:2@x
SUMMARY:퀴즈 (13주차 1교시) opens
DTSTART:20261122T150000Z
DTEND:20261122T150000Z
CATEGORIES:네트워크프로그래밍(2026년도, 2학기, 0ADD6041, 01)
END:VEVENT
BEGIN:VEVENT
UID:3@x
SUMMARY:13주차 1차시
DTSTART:20261122T150000Z
DTEND:20261206T145959Z
CATEGORIES:홈페이지입문(2026년도, 2학기, 0ARG1297, 92)
END:VEVENT
BEGIN:VEVENT
UID:4@x
SUMMARY:(Chapter07) 과제1 is due
DTSTART:20261124T150000Z
DTEND:20261124T150000Z
CATEGORIES:컴퓨터비전(2026년도, 2학기, 0ADD6164, 02)
END:VEVENT
BEGIN:VEVENT
UID:6@x
SUMMARY:(Chapter06) 과제3 is due
DESCRIPTION:- CSS 속성 예제 실습\\n\\n#별도 제출 없음\\n
DTSTART:20261126T150000Z
DTEND:20261126T150000Z
CATEGORIES:홈페이지입문(2026년도, 2학기, 0ARG1297, 92)
END:VEVENT
BEGIN:VEVENT
UID:5@x
SUMMARY:사후조사 closes
DTSTART:20261204T145900Z
DTEND:20261204T145900Z
CATEGORIES:2026학년도 자살 예방 교육-A008_2026_1_0
END:VEVENT
END:VCALENDAR
"""


def test_moodle_titles_are_tidied():
    """실제 호서대 LMS 내보내기 모양: 영어 꼬리 → 한국어, 과목 이름, 수강 기간은 끝나는 때가 기한, 00:00 마감은 전날 23:59."""
    ev = {e["uid"]: e for e in parse_ics(REAL_SHAPE)}
    at = lambda e: datetime.fromtimestamp(e["start"]).strftime("%m-%d %H:%M")
    assert ev["1@x"]["title"] == "과제 (12주차) 마감 · 네트워크프로그래밍" and ev["1@x"]["kind"] == "deadline"
    assert ev["2@x"]["title"].startswith("퀴즈 (13주차 1교시) 열림") and ev["2@x"]["kind"] == "event"
    assert ev["3@x"]["title"] == "13주차 1차시 수강 · 홈페이지입문" and ev["3@x"]["kind"] == "deadline" and at(ev["3@x"]) == "12-06 23:59"
    assert at(ev["4@x"]) == "11-24 23:59" and ev["4@x"]["title"].endswith("· 컴퓨터비전")
    for k in ("1@x", "3@x", "4@x", "5@x"):   # 마감이 다음 날 칸으로 넘치지 않음
        assert datetime.fromtimestamp(ev[k]["end"]).date() == datetime.fromtimestamp(ev[k]["start"]).date()
    assert ev["5@x"]["title"] == "사후조사 마감 · 자살 예방 교육"
    assert ev["6@x"]["title"] == "(Chapter06) 과제3 마감 · 홈페이지입문 (별도 제출 없음)"
    assert "제출 없음" not in ev["1@x"]["title"]


@pytest.mark.parametrize("days,label,tone", [(0, "D-day", "red"), (1, "D-1", "red"), (2, "D-2", "orange"), (3, "D-3", "orange"),
                                             (5, "D-5", "green"), (12, "D-12", "blue"), (-1, "D+1", "red")])
def test_dday(days, label, tone):
    d = dday(NOW + days * 86400, NOW)
    assert (d["label"], d["tone"]) == (label, tone)


@pytest.fixture
def app_env(tmp_path):
    fetcher = FakeFetcher({URL: ICS})
    app = create_app(str(tmp_path), fetcher=fetcher, clock=FakeClock(NOW), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        yield c, fetcher


def test_lms_sync_and_check_tab(app_env):
    c, fetcher = app_env
    r = c.post("/api/lms", data={"url": URL}).json()
    assert r["ok"] and r["added"] == 4 and r["deadlines"] == 2
    page = c.get("/f/due").text                                       # D-day는 일정 탭(12/03)
    assert "과제 2 마감" in page and "D-3" in page and "dd orange" in page and "LMS" in page
    assert "과제 2 마감" not in c.get("/f/review").text                 # 확인 탭엔 정할 것만
    counts = c.get("/api/counts").json()
    assert counts["due"] >= 1 and counts["check"] == 0
    # 다시 가져와도 늘지 않음, LMS에서 사라진 앞 일정은 지움
    assert c.post("/api/lms/sync").json()["added"] == 0
    fetcher.pages[URL] = ICS.replace("BEGIN:VEVENT\nUID:1235@learn.hoseo.ac.kr", "BEGIN:VEVENT\nUID:9999@x")
    assert c.post("/api/lms/sync").json()["removed"] == 1


def test_lms_login_page_is_failure_and_retry_soon(app_env):
    c, fetcher = app_env
    fetcher.pages[URL] = "<html>로그인</html>"
    r = c.post("/api/lms", data={"url": URL}).json()
    assert r["ok"] is False and "실패" in r["note"]
    assert c.app.state.store.get_setting("lms_last_sync")


def test_lms_url_must_be_https(app_env):
    c, _ = app_env
    assert c.post("/api/lms", data={"url": "http://learn.hoseo.ac.kr/x"}).status_code == 400


def test_ics_file_drop_imports_events(app_env):
    c, _ = app_env
    r = c.post("/api/files", files=[("files", ("lms.ics", ICS.encode(), "text/calendar"))]).json()
    assert r["events"] == 4 and r["ids"] == []


def test_item_deadline_becomes_proposal_then_event(app_env):
    """직접 쓴 메모가 아닌 자료(여기선 .txt 파일)는 확인 탭 제안 → 승인하면 달력.
    남이 쓴 글일 수 있어 달·날이 적힌 날짜만('오늘 발표는…'은 D-day 아님, 12/03)."""
    c, _ = app_env
    body = "소켓 과제 정리\nTCP 에코 서버. 과제 마감 12/3\n다음 회의 11/27 오후 2시\n오늘 발표는 이런 흐름으로 준비했습니다.".encode()
    iid = c.post("/api/files", files=[("files", ("소켓 과제 정리.txt", body, "text/plain"))]).json()["ids"][0]
    page = c.get("/f/review").text                                    # 제안은 확인 탭에 D-day 대신 날짜로
    assert "과제 마감" in page and "12.03" in page and "다음 회의" in page and "11.27" in page and "D-8" not in page
    assert "오늘 발표" not in page and "발표는" not in page
    props = c.app.state.store.proposals()
    assert len(props) == 2 and all(p["item_id"] == iid for p in props)
    deadline = next(p for p in props if p["payload"]["kind"] == "deadline")
    c.post(f"/proposals/{deadline['id']}/ok")
    other = next(p for p in props if p["id"] != deadline["id"])
    c.post(f"/proposals/{other['id']}/no")
    assert c.app.state.store.proposals() == []
    ev = c.app.state.store.deadlines(NOW, NOW + 30 * 86400)
    assert len(ev) == 1 and ev[0]["item_id"] == iid
    # 같은 자료를 다시 훑어도 제안이 또 생기지 않음
    from starcompass.services import Deadlines
    assert Deadlines(c.app.state.store, FakeClock(NOW)).scan(iid) == 0
    assert "과제 마감" in c.get("/f/due").text and "D-8" in c.get("/f/due").text     # 넣은 건 일정 탭에 D-day로
    # 끝냄 → 일정 탭에서 빠짐
    c.post(f"/events/{ev[0]['id']}/done")
    assert "과제 마감" not in c.get("/f/due").text


def test_private_item_not_scanned(app_env):
    c, _ = app_env
    c.post("/api/text", data={"text": "비밀 과제 마감 12/3", "private": 1})
    assert c.app.state.store.proposals() == []


def test_calendar_month_navigation(app_env):
    c, _ = app_env
    nxt = c.get("/f/cal", params={"ym": "2026-12"}).text
    assert 'aria-label="2026년 12월"' in nxt and 'data-ym="2027-01"' in nxt and 'data-ym="2026-11"' in nxt


def test_after_hook_failure_keeps_item_done(tmp_path):
    from starcompass.adapters.extractors import BasicExtractor
    from starcompass.adapters.rule_enricher import RuleEnricher
    from starcompass.services import Ingest
    from starcompass.store import Store
    store = Store(str(tmp_path / "t.db"))
    ing = Ingest(store, FakeFetcher(), BasicExtractor(), RuleEnricher(), FakeClock(NOW), str(tmp_path / "f"))
    ing.after = lambda iid: 1 / 0
    iid = ing.add_text("과제 마감 12/3")
    it = store.get(iid)
    assert it["index_state"] == "done" and not it["error"]


class MemSecrets:
    def __init__(self, fail=False):
        self.d, self.fail = {}, fail

    def get(self, name):
        return self.d.get(name)

    def set(self, name, value):
        if self.fail:
            raise OSError("키체인 잠김")
        self.d[name] = value

    def delete(self, name):
        self.d.pop(name, None)


def test_lms_url_lives_in_secrets_not_db(tmp_path):
    """LMS 주소(토큰 포함)는 키체인에. 예전 DB에 있던 건 켤 때 옮기고 DB에서 지움. 키체인에 못 넣으면 DB 것을 남김."""
    from starcompass.services import LmsSync
    from starcompass.store import Store
    store, sec = Store(str(tmp_path / "t.db")), MemSecrets()
    url = "https://learn.hoseo.ac.kr/calendar/export_execute.php?userid=1&authtoken=SECRET"
    store.set_setting("lms_ical_url", url)                       # 예전 판이 넣어 둔 것
    lms = LmsSync(store, FakeFetcher(), FakeClock(), sec)
    assert lms.migrate_from_db() and sec.get("lms_ical_url") == url
    assert store.get_setting("lms_ical_url") is None and lms.url() == url
    with open(tmp_path / "t.db", "rb") as f:
        assert b"SECRET" not in f.read()                          # 지운 자리도 덮어씀
    lms.set_url("")
    assert lms.url() == "" and not lms.status()["url"]
    lms.set_url(url)
    assert sec.get("lms_ical_url") == url and store.get_setting("lms_ical_url") is None

    store2 = Store(str(tmp_path / "u.db"))
    store2.set_setting("lms_ical_url", url)
    assert not LmsSync(store2, FakeFetcher(), FakeClock(), MemSecrets(fail=True)).migrate_from_db()
    assert store2.get_setting("lms_ical_url") == url             # 못 옮겼으면 지우지 않음


class _DocStore:
    """Deadlines가 쓰는 만큼만: 자료 하나 + 제안 모으기."""
    def __init__(self, it):
        self.it, self.props = it, []

    def get(self, iid):
        return self.it

    def add_proposal(self, action, payload, now, item_id=None, dedupe_key=None, source=None):
        if any(k == dedupe_key for k, *_ in self.props):
            return None
        self.props.append((dedupe_key, payload, source))
        return len(self.props)


def test_document_files_use_claude_dates_not_rules():
    """발표자료 메모 '오늘 발표는…'·논문 버전 번호 같은 건 규칙이 잡지 않음. 문서는 Claude가 찾은 날짜(지난 건 뺌)만."""
    from types import SimpleNamespace
    from starcompass.services import Deadlines
    deck = dict(id=1, kind="file", file_name="Ganpan(7차 수정본).pptx", private=0, title="Ganpan", note="", created_at=NOW,
                text="[메모] 오늘 발표는 탑승권을 들고 한국 여행을 떠나는 흐름으로 준비했습니다.\nMSMARCO NLG 과제 v2.1 시험")
    st = _DocStore(deck)
    d = Deadlines(st, FakeClock(NOW))
    assert d.scan(1) == 0 and st.props == []
    en = SimpleNamespace(dates=[dict(title="발표", start="2026-10-28", kind="event"),          # 지난 것
                                dict(title="최종 보고서 제출", start="2026-12-10T18:00", kind="deadline")])
    assert d.from_claude(1, en) == 1
    _, pl, source = st.props[0]
    assert pl["title"] == "최종 보고서 제출" and pl["day"] == "2026-12-10" and pl["start"] == "18:00" and source == "Claude가 찾은 기한"
    memo = dict(deck, kind="link", file_name=None, text="과제 마감 12/3")                         # 링크·글은 규칙 그대로
    st2 = _DocStore(memo)
    d2 = Deadlines(st2, FakeClock(NOW))
    assert d2.scan(1) == 1 and d2.from_claude(1, en) == 0


def test_memo_deadline_goes_straight_to_calendar_with_undo(app_env):
    """넣기에 직접 쓴 메모: '다음주까지'·'내일까지'도 알아듣고, 승인 없이 바로 달력 + 알림의 [되돌리기] 한 번에 취소, 다시 안 넣음."""
    c, _ = app_env      # 2026-11-25(수)
    st = c.app.state.store
    r = c.post("/api/text", data={"text": "다음주까지 발표 준비하기\n내일까지 과제 하기"}).json()
    assert sorted((e["title"], e["day"]) for e in r["events"]) == [("과제 하기", "2026-11-26"), ("발표 준비하기", "2026-12-04")]
    assert r["op"] and st.proposals() == []
    ev = st.deadlines(NOW, NOW + 30 * 86400)
    assert sorted(e["title"] for e in ev) == ["과제 하기", "발표 준비하기"] and all(e["item_id"] == r["id"] for e in ev)
    assert "발표 준비하기" in c.get("/f/due").text                    # 일정 탭 D-day 목록에
    from starcompass.services import Deadlines
    d = Deadlines(st, FakeClock(NOW))
    assert d.scan(r["id"]) == 0 and len(st.deadlines(NOW, NOW + 30 * 86400)) == 2     # 정리 뒤 훑기가 또 넣지 않음
    c.post(f"/api/ops/{r['op']}/revert")
    assert st.deadlines(NOW, NOW + 30 * 86400) == []
    assert d.scan(r["id"]) == 0 and st.deadlines(NOW, NOW + 30 * 86400) == []          # 되돌린 건 다시 안 넣음
    plain = c.post("/api/text", data={"text": "오늘 점심 맛있었다"}).json()
    assert plain["events"] == [] and plain["op"] is None
    secret = c.post("/api/text", data={"text": "다음주까지 비밀 일 하기", "private": 1}).json()
    assert secret["events"] == []


@pytest.mark.parametrize("text,day", [
    ("이번주 금요일까지 보고서 쓰기", "2026-11-27"), ("이번주까지 정리하기", "2026-11-27"), ("다음 주까지 발표 준비", "2026-12-04"),
    ("주말까지 방 청소", "2026-11-29"), ("월말까지 정산", "2026-11-30"), ("다음달 5일까지 등록금 내기", "2026-12-05"),
    ("3일 안에 답장하기", "2026-11-28"), ("모레까지 책 반납", "2026-11-27"), ("다음주 수요일까지 신청서 내기", "2026-12-02"),
])
def test_memo_period_words(text, day):
    from starcompass.deadlines import find_mentions
    today = datetime.fromtimestamp(NOW).date()
    assert [str(m.day) for m in find_mentions("", text, today, today)] == [day]


def test_period_words_do_not_fire_without_deadline_word():
    from starcompass.deadlines import find_mentions
    today = datetime.fromtimestamp(NOW).date()
    assert find_mentions("", "오늘날 기술 발표 동향", today, today) == []
    assert find_mentions("", "다음 주에 만나서 얘기", today, today) == []
