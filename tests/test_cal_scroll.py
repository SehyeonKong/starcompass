"""달력 칸은 화면보다 길어도 칸 안에서 스크롤돼야 함 (body는 overflow:hidden). 12/04 사용자: 아래로 안 내려감."""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "starcompass/web/static/app.css").read_text()


def test_calendar_pane_scrolls_on_desktop():
    rule = re.search(r"^#p-cal \{([^}]*)\}", CSS, re.M)   # 줄 맨 앞 = 미디어쿼리 밖(데스크톱 기본)
    assert rule, "#p-cal 기본 규칙이 없음"
    body = rule.group(1)
    assert "overflow-y: auto" in body
    assert "max-height" in body
