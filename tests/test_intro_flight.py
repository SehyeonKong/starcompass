"""첫 화면 비행(12/04 사용자: 탭 처음 열 때 별 사이를 빠르게 지나 이 태양계로, three.js 3D, 약 2.5초, 폰에선 안 함)."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "starcompass" / "web" / "static"
CSS = (STATIC / "app.css").read_text(encoding="utf-8")
JS = (STATIC / "app.js").read_text(encoding="utf-8")
ENGINE = (STATIC / "3d" / "sc-engine.js").read_text(encoding="utf-8")


def _fn(src, name):
    """function name(...) { ... } 본문(중괄호 짝 맞춤)."""
    i = src.index("function " + name + "(")
    j = src.index("{", i)
    depth = 0
    for k in range(j, len(src)):
        depth += {"{": 1, "}": -1}.get(src[k], 0)
        if depth == 0:
            return src[i:k + 1]
    raise AssertionError(name)


def test_only_first_open_of_tab_and_not_on_phone():
    w = _fn(JS, "introWanted")
    assert "body.classList.contains('phone')" in w                       # 폰에선 안 함
    assert "sessionStorage.getItem('sc-intro')" in w and "sessionStorage.setItem('sc-intro'" in w   # 탭 처음만(새로고침은 생략)
    assert "prefers-reduced-motion" in w
    assert "intro: extra && extra.intro ? { dur: 2.5" in JS              # 약 2.5초


def test_chrome_hidden_while_flying_and_always_comes_back():
    assert re.search(r"body\.intro \.bar, body\.intro \.panes, body\.intro \.scrim \{ opacity: 0; \}", CSS)
    assert "el.inert = on" in _fn(JS, "introChrome")                    # 감춘 동안 누를 수 없음
    start = _fn(JS, "start")
    assert "if (!ctrl) introDone()" in start                             # 지도가 못 뜨면 바로 돌려줌
    assert "if (introOn && !(extra && extra.intro)) introDone();" in _fn(JS, "mountGraph")   # 도중에 다시 그리면 끝냄


def test_engine_flies_in_3d_and_cleans_up():
    s = _fn(ENGINE, "startIntro")
    assert "far = to.dist * 7" in s and "new T.Points(" in s and "scene.add(pts)" in s
    step = _fn(ENGINE, "introStep")
    assert "if (anim) { endIntro(); return; }" in step                  # 다른 움직임이 오면 넘겨줌
    assert "1 - easeOut(k)" in step                                      # 빠르게 출발 → 살며시 도착
    end = _fn(ENGINE, "endIntro")
    assert "I.pts.geometry.dispose()" in end and "camera.far = 2000" in end and "starField.position.z = 0" in end
    assert "if (opts.intro && !reduced && !opts.view && !opts.follow) startIntro(opts.intro);" in ENGINE
    assert "if (!intro && !anim && !drag && !focused && !reduced)" in ENGINE   # 비행 중엔 저절로 돌기 안 함
