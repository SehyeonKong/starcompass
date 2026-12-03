"""움직임 다듬기(12/02 사용자 요청 '더 천천히, 부드럽게, 우아하게'): 정한 기준값이 화면 파일에 남아 있는지."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "starcompass" / "web" / "static"
CSS = (STATIC / "app.css").read_text(encoding="utf-8")
JS = (STATIC / "app.js").read_text(encoding="utf-8")
ENGINE = (STATIC / "3d" / "sc-engine.js").read_text(encoding="utf-8")


def _secs(token):
    return float(re.search(r"--" + token + r":\s*([\d.]+)s", CSS).group(1))


def test_motion_tokens_are_calm():
    assert _secs("t-quick") >= 0.3 and _secs("t-calm") >= 0.6 and _secs("t-slow") >= 0.9
    assert _secs("t-exit") < _secs("t-slow")            # 닫힘은 열림보다 짧게


def test_no_hardcoded_quick_transitions_left():
    fast = re.findall(r"(?:transition|animation):[^;]*?\b0?\.[1-3]\d?s", CSS)
    assert not fast, fast


def test_things_leave_gently_not_instantly():
    for sel in (".drawer.leaving", ".toast.leaving", "details.unfolding[open]", "#drawer-body.fresh", ".read-txt.moving", "@keyframes pop-in"):
        assert sel in CSS, sel
    assert "vanish($('drawer'))" in JS and "vanish(el)" in JS
    assert "$('drawer').hidden = true" not in JS and "$('drawer').hidden = false" not in JS


def test_reduced_motion_still_respected():
    assert re.search(r"prefers-reduced-motion: reduce\)\s*\{\s*\*, \*::before, \*::after \{ animation-duration: \.01ms", CSS)
    assert "if (reduced) { cam.dist = zoomGoal; zoomGoal = null; }" in ENGINE


def test_camera_glides():
    assert "(anim.ease || easeGlide)" in ENGINE
    assert not re.search(r"animateTo\([^;]*,\s*0\.[0-9]\)", ENGINE)   # 카메라 이동은 1초 넘게


def test_new_item_reload_continues_old_map():
    """넣은 자료가 정리돼 지도를 다시 그릴 때: 예전 지도를 지우지 않고 그 위에서 이어서(12/02 '뚝 끊긴 뒤 소행성이 들어옴')."""
    assert "if (!wait) refreshGraph();" in JS and "mountGraph(true, { carry: true })" in JS   # 12/03: 내가 넣은 것만 기다림
    assert "follow: old ?" in JS
    assert "clock: { t: t, lastInteract: lastInteract" in ENGINE           # 시계·회전·카메라까지 이어 받음
    assert "if (!firstDrawn && opts.follow) adopt(opts.follow(), true);" in ENGINE
    assert "fx.push(f); touch(); return f;" not in ENGINE                   # 효과가 배경 회전을 멈추지 않음


def test_new_item_is_absorbed_without_rebuilding_the_map():
    """새 자료는 지금 지도에 점만 더함(다시 만들면 0.5초 멈춰 '뚝'), 행성 순서는 자료 수로 바뀌지 않음(12/02)."""
    assert "ctrl.absorb && ctrl.absorb(d)" in JS
    assert "absorb: absorb," in ENGINE and "CAP = N + 48" in ENGINE and "geom.setDrawRange(0, N);" in ENGINE
    assert "sort(bySize)" not in ENGINE                     # 행성 순서를 자료 수로 다시 정하지 않음
    assert "rng(hstr('i' + it.ref))" in ENGINE              # 자료 자리는 자기 번호로(다른 자료가 늘어도 안 움직임)


def test_recent_list_is_folded_behind_a_button(client=None):
    """'최근 넣은 것'은 검색 첫 화면에서 버튼을 눌러야 펼쳐짐(12/02), 정리 중이면 버튼 옆에 표시. 넣기 탭엔 없음(12/03)."""
    tpl = STATIC.parent / "templates"
    html = (tpl / "_browse.html").read_text(encoding="utf-8")
    assert 'data-recent-toggle aria-expanded="false" aria-controls="recent"' in html
    assert '<div id="recent" class="card-list" hidden>' in html
    assert "recent-toggle" not in (tpl / "index.html").read_text(encoding="utf-8")
    assert "localStorage.setItem('sc.recentOpen'" in JS and "$('recent-live')" in JS


def test_saved_text_scatters_into_starlight():
    """메모를 넣으면 글자가 작은 별이 되어 하늘로 퍼져 스며듦(12/03 사용자 선택, 그게 '저장됨' 표시),
    움직임 줄이기면 안 함·비공개는 알림 유지."""
    assert "var flew = flyText(add);" in JS
    assert "if (locked() || !flew) toast(" in JS
    assert "prefers-reduced-motion: reduce)').matches) return false;" in JS
    assert "STAR_TEMPS" in JS and "function meteor" not in JS          # 별 색 온도, 유성은 뺌
    for sel in (".fly-layer", ".fly-canvas", "textarea.launching::placeholder"):
        assert sel in CSS, sel
