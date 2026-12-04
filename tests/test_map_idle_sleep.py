"""지도 가만히 1분이면 그리기 쉼(12/04 사용자: 지도 탭이 가만히 있어도 사파리 CPU 반 코어 → '가만히 1분 뒤 멈춤').
캡처 확인(SC_SLEEP_MS=3000, WebGL 그리기 수 세기): 비행 끝 3초 뒤 0 → 지도 위 마우스 움직임에 다시 그림 → 다시 0."""
import re
from pathlib import Path

ENGINE = (Path(__file__).resolve().parents[1] / "starcompass" / "web" / "static" / "3d" / "sc-engine.js").read_text(encoding="utf-8")


def _body(name):
    i = ENGINE.index(f"function {name}(")
    return ENGINE[i:ENGINE.index("\n    }\n", i)]


def test_sleeps_after_a_minute_unless_busy():
    assert re.search(r"SLEEP_MS = window\.SC_SLEEP_MS \|\| 60000", ENGINE)
    f = _body("frame")
    assert "if (busy) wakeAt = now;" in f                                       # 비행·이동·끌기 중엔 안 쉼
    assert "firstDrawn && now - wakeAt > SLEEP_MS" in f                          # 첫 화면은 꼭 그림
    assert f.index("if (document.hidden)") < f.index("lastT = now;") < f.index("now - wakeAt > SLEEP_MS")   # 깨어날 때 시간 안 튐


def test_wakes_on_hover_touch_resize_and_app_calls():
    assert "wake()" in _body("touch") and "wake();" in _body("onMove") and "wake();" in _body("onLeave") and "wake();" in _body("resize")
    assert "api[k] = function () { wake(); return f.apply(this, arguments); };" in ENGINE   # 앱이 부르면(새 자료·탭 바꿈·선택) 깸
    assert "k === 'view' || k === 'snapshot' || k === 'dispose'" in ENGINE                  # 보기만 하는 건 안 깨움
