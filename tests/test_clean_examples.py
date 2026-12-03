"""프로토 때 넣은 예시 자료(--seed)만 휴지통으로: 실제로 넣은 자료·다른 입구로도 넣은 예시는 남김, 딸린 제안은 거절."""
from starcompass.__main__ import main
from starcompass.seed import seed
from starcompass.services import trash_examples


def test_trash_only_examples(env, capsys):
    st, ing, clock = env["store"], env["ingest"], env["clock"]
    n = seed(ing, clock.now())
    mine = ing.add_text("진짜 메모: 내일 은행 가기", as_note=True)
    ex = st.example_items()
    assert len(ex) == n and mine not in {e["id"] for e in ex}
    kept = ex[0]["id"]
    st.add_capture(kept, clock.now(), "web")                         # 나중에 내가 다시 넣은 것 → 실제 자료로 봄
    pid = st.add_proposal("add_event", {"title": "예시 마감"}, clock.now(), item_id=ex[1]["id"], dedupe_key="x")
    gone, dismissed = trash_examples(st, clock.now())
    assert len(gone) == n - 1 and dismissed == 1 and st.get_proposal(pid)["status"] == "dismissed"
    left = {it["id"] for it in st.list(limit=500, light=True)}
    assert left == {mine, kept} and len(st.trashed()) == n - 1      # 휴지통(30일, 되살릴 수 있음)
    assert st.example_items() == [] and trash_examples(st, clock.now()) == ([], 0)


def test_cli_lists_then_trashes_with_yes(tmp_path, capsys):
    from starcompass.web.app import create_app
    from tests.conftest import FakeClock, FakeFetcher
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    seed(app.state.ingest, 1_764_000_000.0)
    assert main(["clean-examples", "--data", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "예시 자료" in out and "합주 셋리스트" in out and "--yes" in out and app.state.store.example_items()   # 목록만
    assert main(["clean-examples", "--data", str(tmp_path), "--yes"]) == 0
    assert "휴지통으로" in capsys.readouterr().out and app.state.store.example_items() == []
    assert main(["clean-examples", "--data", str(tmp_path)]) == 0 and "지울 것 없음" in capsys.readouterr().out
