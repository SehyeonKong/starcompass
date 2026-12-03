"""분류 손보기(FR-K2): 이름 바꾸기·옮기기·합치기 — 모두 op 하나로 되돌림, '기타' 보호, 2단계 넘지 않음."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def tree(st):
    return {c["name"]: {s["name"]: s["id"] for s in c["subs"]} for c in st.tree()}


def test_rename_and_search_path(env):
    st, ing = env["store"], env["ingest"]
    sub = st.sub_id("업무", "회의록")
    iid = ing.add_text("부스 운영 회의록")
    assert st.get(iid)["sub_id"] == sub
    r = st.rename_category(sub, "회의 기록", 1.0)
    assert tree(st)["업무"].get("회의 기록") == sub and st.get(iid)["sub_name"] == "회의 기록"
    assert iid in st.fts_ids("회의 기록")                                           # 색인의 분류 경로도
    with pytest.raises(ValueError, match="같은 이름"):
        st.rename_category(sub, "브랜드 사례", 2.0)
    with pytest.raises(ValueError, match="이름을 못 바꿔요"):
        st.rename_category(st.sub_id("기타", "모음"), "잡동사니", 2.0)
    st.revert(r["op_id"], 3.0)
    assert st.get(iid)["sub_name"] == "회의록"


def test_move_sub_between_tops(env):
    st, ing = env["store"], env["ingest"]
    sub = st.sub_id("업무", "회의록")
    iid = ing.add_text("부스 운영 회의록")
    life = next(c["id"] for c in st.tree() if c["name"] == "생활")
    st.move_category(sub, life, 1.0)
    assert st.get(iid)["cat_name"] == "생활" and "회의록" in tree(st)["생활"]
    with pytest.raises(ValueError, match="대분류는 옮길 수 없어요"):
        st.move_category(life, next(c["id"] for c in st.tree() if c["name"] == "업무"), 2.0)
    with pytest.raises(ValueError, match="대분류 안으로만"):
        st.move_category(st.sub_id("생활", "요리·장보기"), sub, 2.0)


def test_merge_subs_and_revert(env):
    st, ing = env["store"], env["ingest"]
    a, b = st.sub_id("업무", "회의록"), st.sub_id("업무", "브랜드 사례")
    iid = ing.add_text("부스 운영 회의록")
    r = st.merge_category(a, b, 1.0)
    assert r["moved"] == 1 and st.get(iid)["sub_id"] == b and "회의록" not in tree(st)["업무"]
    st.revert(r["op_id"], 2.0)
    assert st.get(iid)["sub_id"] == a and "회의록" in tree(st)["업무"]


def test_merge_tops_combines_same_names_and_revert(env):
    st, ing = env["store"], env["ingest"]
    made = st.add_category("취미", now=1.0)                         # 취미 › 모음
    st.add_category("요리·장보기", made["id"], 1.0)                 # 생활에도 같은 이름 있음
    hobby_cook = tree(st)["취미"]["요리·장보기"]
    iid = ing.add_text("메모 하나")
    st.set_override(iid, "category_id", str(hobby_cook), 1.0)
    life = next(c["id"] for c in st.tree() if c["name"] == "생활")
    r = st.merge_category(made["id"], life, 2.0)
    t = tree(st)
    assert "취미" not in t and st.get(iid)["sub_id"] == t["생활"]["요리·장보기"] and "모음" in t["생활"]   # 같은 이름은 합침, 다른 건 옮김
    st.revert(r["op_id"], 3.0)
    t = tree(st)
    assert set(t["취미"]) == {"모음", "요리·장보기"} and st.get(iid)["sub_id"] == hobby_cook
    with pytest.raises(ValueError, match="대분류는 대분류끼리"):
        st.merge_category(made["id"], hobby_cook, 4.0)
    with pytest.raises(ValueError, match="기타"):
        st.merge_category(next(c["id"] for c in st.tree() if c["name"] == "기타"), life, 4.0)


def test_category_edit_api(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        sub = st.sub_id("업무", "회의록")
        assert c.post(f"/api/categories/{sub}/rename", data={"name": "회의 기록"}).json()["op_id"]
        assert c.post(f"/api/categories/{sub}/rename", data={"name": "브랜드 사례"}).status_code == 400
        html = c.get("/f/catlist").text
        assert f'data-cat-form="{sub}"' in html and "로 합치기" in html and "안으로 옮기기" in html
        iid = c.post("/api/text", data={"text": "회의 기록 메모"}).json()["id"]
        assert st.get(iid)["sub_name"] == "회의 기록"                               # 흉내 분류기 규칙도 새 이름으로


def test_reorder_tops_and_subs_then_revert(tmp_path):
    """분류 순서 바꾸기(12/03 사용자: 개발↔생활 궤도 자리 바꾸기): 목록·지도 순서가 따라옴, op 하나씩 되돌림."""
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    names = lambda: [c["name"] for c in st.tree()]
    ids = {c["name"]: c["id"] for c in st.tree()}
    assert names() == ["업무", "개발", "음악", "공부", "생활", "기타"]
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        a = c.post(f"/api/categories/{ids['생활']}/order", data={"pos": 1}).json()
        b = c.post(f"/api/categories/{ids['개발']}/order", data={"pos": 4}).json()
        assert names() == ["업무", "생활", "음악", "공부", "개발", "기타"]
        assert [x["name"] for x in c.get("/api/graph").json()["categories"]] == names()     # 지도 궤도 순서도
        html = c.get("/f/catlist").text
        assert 'data-cat-move=' in html and 'aria-label="기타 위로"' in html and 'data-act="order"' not in html   # ↑↓(12/04), 기타도 옮김
        sub = st.sub_id("업무", "발표 자료")
        c.post(f"/api/categories/{sub}/order", data={"pos": 0})
        assert [s["name"] for s in st.tree()[0]["subs"]][0] == "발표 자료"
        assert c.post(f"/api/categories/{sub}/order", data={"pos": 99}).json()["pos"] == 3      # 끝을 넘으면 맨 끝
        c.post(f"/api/ops/{b['op_id']}/revert")
        c.post(f"/api/ops/{a['op_id']}/revert")
    assert names() == ["업무", "개발", "음악", "공부", "생활", "기타"]
    eng = (Path(__file__).parent.parent / "starcompass/web/static/3d/sc-engine.js").read_text(encoding="utf-8")
    assert "var order = M.cats.slice();" in eng and "var SUN_GAP = 40, MIN_GAP = 25, CLEAR = 3;" in eng and "c.name === '공부'" in eng   # 고리는 공부에


def test_orbit_spacing_keeps_inner_planets_away_from_sun():
    """12/04 사용자: 해~첫째·둘째 행성이 가까움 → 1.8배쯤. 이어서 '행성 사이가 너무 멂' → 해~첫째는 그대로, 사이만 약 20% 줄임.
    실데이터 모양(생활·공부·음악·개발·기타)으로 계산한 궤도 반지름."""
    import math
    body = lambda n: 0.8 + 0.5 * math.log10(n + 1)
    off = lambda j: j * 0.9 if j <= 7 else 6.3 + (j - 7) * 0.6      # 위성 궤도: 8번째 뒤로는 0.6씩
    def sys_r(n, subs, ring=False):
        b0 = body(n) * 2.3 + 0.85 if ring else body(n) + 1.25
        return b0 + off(subs - 1) + 0.45
    s = [sys_r(4, 4), sys_r(68, 7, True), sys_r(42, 19), sys_r(51, 18), sys_r(3, 1)]
    SUN_GAP, MIN_GAP, CLEAR, BELT = 40, 25, 3, 4        # sc-engine.js layoutSolar와 같은 값
    r = [SUN_GAP + s[0]]
    r.append(r[0] + max(s[0] + s[1] + CLEAR, MIN_GAP))
    r.append(r[1] + max(s[1] + s[2] + CLEAR, MIN_GAP))
    belt_b = r[2] + s[2] + CLEAR / 2 + BELT
    r.append(max(belt_b + CLEAR / 2 + s[3], r[2] + MIN_GAP))
    r.append(r[3] + max(s[3] + s[4] + CLEAR, MIN_GAP))
    old1 = 20 + s[0]
    assert 1.7 < r[0] / old1 < 1.9 and abs(r[0] - 45.55) < 0.1               # 해~첫째는 1.8배 그대로(안 건드림)
    gaps = [b - a for a, b in zip(r, r[1:])]
    prev = [32.0, 36.2, 49.2, 32.0]                                          # 바로 전(dc6e9ad) 행성 사이
    assert all(0.7 < g / p < 0.9 for g, p in zip(gaps, prev))                # 사이마다 10~30% 줄임
    assert all(g >= MIN_GAP for g in gaps)
    assert all(g >= a + b + CLEAR for g, a, b in zip(gaps, s, s[1:]))        # 이웃 위성 원반끼리 안 겹침
    assert "function bandOff(j) { return j <= 7 ? j * 0.9 : 6.3 + (j - 7) * 0.6; }" in (Path(__file__).parent.parent / "starcompass/web/static/3d/sc-engine.js").read_text(encoding="utf-8")
