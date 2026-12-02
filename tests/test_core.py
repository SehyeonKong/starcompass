import os

import pytest

from starcompass.adapters.fetcher import assert_public, is_public_ip
from starcompass.adapters.rule_enricher import RuleEnricher, summarize
from starcompass.ports import FetchError
from starcompass.domain import Extracted
from starcompass.services import decide_enter, safe_name, terms_of


# ---- 분류 흉내 ----
def test_rule_enricher_brand_case():
    en = RuleEnricher().enrich("파타고니아 환경 캠페인", "광고와 브랜드 메시지로 매출이 늘었다")
    assert (en.category, en.sub) == ("업무", "브랜드 사례")
    assert en.confidence >= 0.5 and "캠페인" in en.tags


def test_rule_enricher_dev_and_fallback():
    assert RuleEnricher().enrich("Git rebase와 merge 차이", "").sub == "도구·자동화"
    en = RuleEnricher().enrich("고양이 사료 고르는 법", "성분표 읽기")
    assert (en.category, en.sub, en.confidence) == ("기타", "모음", 0.0)


def test_ascii_keywords_need_word_boundary():
    # 'db'가 'dbx' 속에서, 'eq'가 'equal' 속에서 잡히면 안 됨
    en = RuleEnricher().enrich("dbx equal", "")
    assert en.sub == "모음"


def test_summarize_skips_title_and_limits():
    s = summarize("제목 줄\n첫 문장이다. 두 번째 문장이다. " + "길다 " * 80, "제목 줄", limit=40)
    assert s.startswith("첫 문장이다.") and len(s) <= 41


# ---- 입력칸 Enter (D17) ----
@pytest.mark.parametrize("text,want", [("https://example.com/a", "save"), ("브랜드 사례", "search"), ("가" * 200, "save"), ("  ", "none")])
def test_decide_enter(text, want):
    assert decide_enter(text) == want


def test_safe_name():
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("a:b.txt") == "a_b.txt"


def test_terms_strip_particles_and_stopwords():
    assert terms_of("브랜딩 잘한 회사 예시 찾아줘") == ["브랜딩", "회사"]
    assert terms_of("회의록을 보여줘") == ["회의록"]


@pytest.mark.parametrize("url", ["http://127.0.0.1:8765/", "http://localhost/", "http://10.0.0.1/", "http://169.254.169.254/", "file:///etc/passwd"])
def test_fetch_blocks_internal(url):
    with pytest.raises(FetchError):
        assert_public(url)


@pytest.mark.parametrize("addr,ok", [("64:ff9b::7355:b116", True),    # IPv6 전용 망의 NAT64(안은 115.85.177.22)
                                     ("64:ff9b::a00:1", False),       # NAT64로 감싼 10.0.0.1
                                     ("64:ff9b::7f00:1", False),      # NAT64로 감싼 127.0.0.1
                                     ("::ffff:192.168.0.1", False), ("::1", False), ("fe80::1", False), ("fd00::1", False),
                                     ("2001:4860:4860::8888", True), ("8.8.8.8", True)])
def test_public_ip_check_handles_nat64(addr, ok):
    assert is_public_ip(addr) is ok


# ---- 넣기 → 처리 ----
def test_note_is_saved_classified_indexed(env):
    iid = env["ingest"].add_text("합주 셋리스트 정리\n11/30 공연 리허설 전에 3곡 순서 바꾸기")
    it = env["store"].get(iid)
    assert it["kind"] == "note" and not it["working"]
    assert it["title"] == "합주 셋리스트 정리"
    assert (it["cat_name"], it["sub_name"]) == ("음악", "합주·공연")
    assert iid in env["store"].fts_ids("셋리스트")


def test_link_uses_page_title_and_text(env):
    url = "https://example.com/nike"
    env["fetcher"].pages[url] = ('<html><head><title>x</title><meta property="og:title" content="나이키 30년 캠페인">'
                                 '<meta name="description" content="슬로건 하나로 지킨 브랜드"></head><body><p>광고 이야기</p></body></html>')
    iid = env["ingest"].add_text(url)
    it = env["store"].get(iid)
    assert it["kind"] == "link" and it["title"] == "나이키 30년 캠페인"
    assert it["sub_name"] == "브랜드 사례" and "슬로건" in it["text"]


def test_link_fetch_failure_still_saved(env):
    iid = env["ingest"].add_text("https://example.com/none")
    it = env["store"].get(iid)
    assert it["extract_state"] == "failed" and it["error"] and it["index_state"] == "done"
    assert it["title"] == "https://example.com/none"


def test_cmd_enter_saves_url_as_note(env):
    iid = env["ingest"].add_text("https://example.com/x", as_note=True)
    assert env["store"].get(iid)["kind"] == "note"


def test_file_md(env):
    iid = env["ingest"].add_file("메모.md", "# 믹싱 체인\n컴프레서 다음 EQ, 리버브는 센드로".encode())
    it = env["store"].get(iid)
    assert it["title"] == "믹싱 체인" and it["sub_name"] == "믹싱·장비"
    assert os.path.exists(it["file_path"]) and it["file_path"].startswith(str(env["tmp"]))


def test_unknown_file_kept_without_text(env):
    iid = env["ingest"].add_file("디자인.sketch", b"\x00\x01binary")
    it = env["store"].get(iid)
    assert it["extract_method"] == "none" and it["extract_note"] and it["sub_name"] == "모음"


def test_private_not_enriched(env):
    iid = env["ingest"].add_text("비밀 계약서 내용 메모", private=True)
    it = env["store"].get(iid)
    assert it["ai_state"] == "skipped" and it["needs_review"] and it["sub_name"] == "모음"


def test_low_confidence_goes_to_review_and_move_resolves(env):
    iid = env["ingest"].add_text("고양이 사료 고르는 법")
    assert env["store"].get(iid)["needs_review"]
    sid = env["store"].sub_id("생활", "요리·장보기")
    env["ingest"].move(iid, sid)
    it = env["store"].get(iid)
    assert it["sub_name"] == "요리·장보기" and not it["needs_review"]


def test_resume_picks_up_unfinished(env):
    calls = []
    env["ingest"].run = lambda fn, *a: calls.append(a)
    env["ingest"].add_text("나중에 정리될 메모")
    assert env["store"].counts()["working"] == 1
    env["ingest"].run = lambda fn, *a: fn(*a)
    assert env["ingest"].resume() == 1 and env["store"].counts()["working"] == 0


# ---- 찾기 ----
def _seed(env):
    ing = env["ingest"]
    a = ing.add_text("나이키 Just Do It 캠페인 30년: 슬로건 하나로 스포츠 의류 시장 1위를 지킨 과정")
    b = ing.add_text("배달의민족 B급 감성 광고와 배민체 폰트로 팬덤을 만든 이야기")
    c = ing.add_text("SQLite WAL 모드 동작 원리와 동시성 주의점")
    d = ing.add_text("11월 2주 기획 회의록\n결정 사항: 부스 패널 다시 그리기")
    return a, b, c, d


def test_search_short_and_long_terms(env):
    a, b, c, d = _seed(env)
    assert [r["item"]["id"] for r in env["search"].run("회의")["results"]][0] == d      # 2글자 → LIKE
    assert [r["item"]["id"] for r in env["search"].run("동시성")["results"]][0] == c    # 3글자 → FTS5


def test_search_sentence_finds_brand_items_via_related_sub(env):
    a, b, c, d = _seed(env)
    res = env["search"].run("브랜딩 잘한 회사 예시 찾아줘")
    ids = [r["item"]["id"] for r in res["results"]]
    assert set(ids[:2]) == {a, b} and c not in ids
    assert "업무 › 브랜드 사례" in res["related_subs"]


def test_snippet_marks_terms_and_skips_title_copy(env):
    _, _, c, _ = _seed(env)
    assert env["search"].run("동시성")["results"][0]["snippet"] == []          # 본문이 제목과 같으면 줄 생략
    env["ingest"].add_text("DB 메모\nWAL은 읽기와 쓰기 동시성을 높여 줌")
    r = env["search"].run("동시성")["results"]
    assert any(hit and txt == "동시성" for x in r for txt, hit in x["snippet"])


# ---- 3D 데이터 ----
def test_graph_export_shape(env):
    a, *_ = _seed(env)
    g = env["graph"].export()
    assert g["live"] and len(g["categories"]) == 6
    work = g["categories"][0]
    brand = next(s for s in work["subs"] if s["name"] == "브랜드 사례")
    assert any(it[3] == a and it[1] == "memo" and it[2] == 0 for it in brand["items"])


# ---- 분류 만들기 ----
def test_add_top_category_makes_default_sub_and_rule(env):
    made = env["store"].add_category("운동 기록")
    assert made["top"] and made["sub"] == "모음"
    assert any(c["name"] == "운동 기록" and c["subs"][0]["name"] == "모음" for c in env["store"].tree())
    env["ingest"].enricher.add_rule(made["cat"], made["sub"])
    iid = env["ingest"].add_text("오늘 운동 기록: 스쿼트 5세트")
    assert env["store"].get(iid)["cat_name"] == "운동 기록"


def test_add_sub_category_and_validation(env):
    work = env["store"].tree()[0]["id"]
    made = env["store"].add_category("채용", work)
    assert (made["cat"], made["sub"], made["top"]) == ("업무", "채용", False)
    with pytest.raises(ValueError):
        env["store"].add_category("채용", work)          # 같은 이름
    with pytest.raises(ValueError):
        env["store"].add_category("   ")                  # 빈 이름
    with pytest.raises(ValueError):
        env["store"].add_category("x", 999999)           # 없는 대분류


# ---- 분류 지우기 ----
def test_delete_top_category_moves_items_to_etc(env):
    store, ing = env["store"], env["ingest"]
    made = store.add_category("드르렁")
    ing.enricher.add_rule(made["cat"], made["sub"])
    iid = ing.add_text("드르렁 낮잠 기록\n오후 2시")
    assert store.get(iid)["cat_name"] == "드르렁"
    r = store.delete_category(made["id"], env["clock"].now())
    assert (r["moved"], r["to"], r["top"]) == (1, "기타", True)
    assert all(c["name"] != "드르렁" for c in store.tree())
    it = store.get(iid)
    assert (it["cat_name"], it["sub_name"]) == ("기타", "모음")                    # 자료는 남고 기타로
    ing.enricher.remove_rules(r["pairs"])
    again = ing.add_text("드르렁 낮잠 기록 2")
    assert store.get(again)["cat_name"] == "기타"                                  # 지운 분류로 다시 안 감
    assert any(h["item"]["id"] == iid for h in env["search"].run("낮잠")["results"])   # 검색도 그대로


def test_delete_sub_category_moves_to_moeum(env):
    store = env["store"]
    work = store.tree()[0]
    made = store.add_category("채용", work["id"])
    iid = env["ingest"].add_text("면접 일정 정리")
    store.set_override(iid, "category_id", str(made["id"]), 0)
    r = store.delete_category(made["id"], 1)
    assert r["moved"] == 1 and r["to"].startswith(work["name"] + " › ")
    assert store.get(iid)["cat_name"] == work["name"]


def test_category_colors_stay_put(env):
    """분류를 지워도 다른 분류 색이 밀리지 않고, 새 분류는 비어 있는 색을 받음."""
    store = env["store"]
    before = {c["name"]: c["color"] for c in store.tree()}
    assert sorted(before.values()) == list(range(len(before)))
    store.delete_category(next(c["id"] for c in store.tree() if c["name"] == "업무"), 0)
    after = {c["name"]: c["color"] for c in store.tree()}
    assert all(after[n] == before[n] for n in after)
    made = store.add_category("새 분류")
    assert next(c["color"] for c in store.tree() if c["id"] == made["id"]) == before["업무"]   # 비어 있던 첫 색
    g = env["graph"].export()
    assert {c["name"]: c["color"] for c in g["categories"]}["새 분류"] == before["업무"]
    assert {c["name"]: c["user"] for c in g["categories"]} == {**{n: False for n in after}, "새 분류": True}   # 지도: 내가 만든 분류는 바깥 궤도


def test_delete_category_guards(env):
    store = env["store"]
    tree = {c["name"]: c for c in store.tree()}
    with pytest.raises(ValueError):
        store.delete_category(tree["기타"]["id"], 0)                                # 기타는 못 지움
    with pytest.raises(ValueError):
        store.delete_category(next(s["id"] for s in tree["기타"]["subs"] if s["name"] == "모음"), 0)
    solo = store.add_category("혼자")
    with pytest.raises(ValueError):
        store.delete_category(solo["sub_id"], 0)                                    # 마지막 소분류는 대분류로 지움
    with pytest.raises(ValueError):
        store.delete_category(999999, 0)
    store.delete_category(tree["업무"]["id"], 0)                                     # 기본 분류도 지울 수 있음
    assert "업무" not in {c["name"] for c in store.tree()}


def test_search_inside_category_only(env):
    """대분류·소분류를 열어 둔 채 찾으면 그 안에서만."""
    a = env["ingest"].add_text("합주 셋리스트 체크리스트\n밴드 공연 전에 3곡 순서 바꾸기")
    b = env["ingest"].add_text("fastapi 서버 배포 체크리스트\n파이썬 백엔드 점검")
    ia, ib = env["store"].get(a), env["store"].get(b)
    assert ia["cat_id"] != ib["cat_id"]
    every = {r["item"]["id"] for r in env["search"].run("체크리스트")["results"]}
    assert {a, b} <= every
    only = {r["item"]["id"] for r in env["search"].run("체크리스트", view=f"cat:{ia['cat_id']}")["results"]}
    assert only == {a}
    sub = {r["item"]["id"] for r in env["search"].run("체크리스트", view=f"sub:{ib['sub_id']}")["results"]}
    assert sub == {b}
    assert {r["item"]["id"] for r in env["search"].run("체크리스트", view="nonsense")["results"]} == every   # 이상한 값이면 전체


def test_item_view_uses_enrichment_index(env):
    """자료마다 최신 정리 결과를 색인으로 찾음(없으면 자료 2000개에 분류 목록 147ms → 있으면 5ms)."""
    with env["store"].conn() as db:
        plan = " ".join(r[3] for r in db.execute("EXPLAIN QUERY PLAN SELECT * FROM item_view"))
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert "enrichments_item" in plan
    assert {"enrichments_item", "captures_item", "events_external"} <= names


def test_fts_row_is_item_id_and_old_index_rebuilt(tmp_path):
    """색인 한 줄 = 자료 하나(rowid = 자료 id). 예전 모양의 색인이 있는 DB는 켤 때 한 번 다시 만듦."""
    from starcompass.store import Store
    path = str(tmp_path / "old.db")
    s = Store(path)
    iid = s.create_item("note", 1.0, "input", raw="x")
    s.save_content(iid, Extracted("합주 셋리스트", "리허설은 7시", "note"), 1.0)
    s.reindex(iid)
    s.reindex(iid)                                     # 두 번 해도 한 줄
    with s.conn() as db:
        assert [tuple(r) for r in db.execute("SELECT rowid, item_id FROM items_fts")] == [(iid, iid)]
        db.execute("DELETE FROM items_fts")            # 예전 모양으로: rowid가 자료 id와 다름
        db.execute("INSERT INTO items_fts(rowid, title, body, summary, tags, note, path, item_id) VALUES(999,'합주 셋리스트','','','','','',?)", (iid,))
        db.execute("DELETE FROM settings WHERE key = 'fts_layout'")
    s2 = Store(path)
    with s2.conn() as db:
        assert [tuple(r) for r in db.execute("SELECT rowid, item_id FROM items_fts")] == [(iid, iid)]
    assert s2.fts_ids("리허설") == {iid}
    s2.delete(iid)
    with s2.conn() as db:
        assert db.execute("SELECT COUNT(*) FROM items_fts").fetchone()[0] == 0


def test_search_finds_word_deep_in_long_body(env):
    """본문 앞 2만 자 밖에만 있는 낱말도 찾음(점수는 본문 앞만 세지만 색인이 찾은 건 한 번 맞은 걸로)."""
    ing, store = env["ingest"], env["store"]
    iid = ing.add_text("긴 보고서\n" + "가나다라 " * 6000 + "\n끝부분에 스트라토캐스터 이야기")
    res = env["search"].run("스트라토캐스터")
    assert [r["item"]["id"] for r in res["results"]] == [iid]


def test_two_letter_index_matches_like(tmp_path):
    """2글자 색인: 낱말 안에서 붙은 두 글자만(띄어쓰기 건너 X), 대소문자·문장 부호 그대로, 고치기·지우기 따라감."""
    from starcompass.store import Store
    s = Store(str(tmp_path / "bi.db"))
    assert s.bigram
    a = s.create_item("note", 1.0, "input", raw="x")
    s.save_content(a, Extracted("합주 메모", "브랜드 사례를 모음. C# 예제와 DB 정리", "note"), 1.0)
    s.reindex(a)
    assert s.fts_ids("사례") == {a} and s.fts_ids("례를") == {a} and s.fts_ids("db") == {a} and s.fts_ids("c#") == {a}
    assert s.fts_ids("드사") == set()                  # '브랜드 사례'의 띄어쓰기를 건너뛴 두 글자는 아님
    assert s.fts_ids("합주", meta_only=True) == {a} and s.fts_ids("사례", meta_only=True) == set()
    s.save_content(a, Extracted("합주 메모", "다른 내용", "note"), 2.0)
    s.reindex(a)
    assert s.fts_ids("사례") == set() and s.fts_ids("내용") == {a}
    s.delete(a)
    assert s.fts_ids("내용") == set() and s.fts_ids("합주") == set()


def test_two_letter_index_built_for_old_db(tmp_path):
    """2글자 색인이 없던 DB는 켤 때 한 번 만듦."""
    from starcompass.store import Store
    path = str(tmp_path / "old2.db")
    s = Store(path)
    a = s.create_item("note", 1.0, "input", raw="x")
    s.save_content(a, Extracted("메모", "기타 연습", "note"), 1.0)
    s.reindex(a)
    with s.conn() as db:
        db.execute("DROP TABLE items_bi")
        db.execute("UPDATE settings SET value = 'rowid' WHERE key = 'fts_layout'")
    assert Store(path).fts_ids("연습") == {a}


def test_common_word_keeps_title_hits_over_recent_body_hits(env, monkeypatch):
    """흔한 낱말로 후보가 상한을 넘으면, 오래됐어도 제목에서 맞은 자료를 남김."""
    import starcompass.services as sv
    monkeypatch.setattr(sv, "CAND_CAP", 5)
    ing = env["ingest"]
    old = ing.add_text("사례 모음 정리\n오래된 메모")
    for i in range(8):
        ing.add_text(f"새 메모 {i}\n첫 문장은 다른 이야기다. " + "가" * 300 + " 끝에 사례")   # 요약에는 안 들어감
    ids = [r["item"]["id"] for r in env["search"].run("사례")["results"]]
    assert ids[0] == old and len(ids) == 5


def test_fetch_checks_address_at_connect_time(monkeypatch):
    """이름이 처음엔 바깥 주소였다가 접속할 때 내부 주소로 바뀌어도(DNS 리바인딩) 붙지 않음."""
    import socket
    from starcompass.adapters import fetcher as fm
    calls = []

    def fake_getaddrinfo(host, port, *a, **kw):
        calls.append(host)
        ip = "93.184.216.34" if len(calls) == 1 else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    connected = []
    monkeypatch.setattr(fm.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(fm.socket.socket, "connect", lambda self, sa: connected.append(sa))
    with pytest.raises(FetchError, match="내부 주소"):
        fm.UrllibFetcher(timeout=2).fetch("http://rebind.example/")
    assert len(calls) == 2 and connected == []


def test_fetch_connects_to_checked_address(monkeypatch):
    """검사한 주소로 실제로 붙어서 받아 옴(시험에선 내 맥 안 서버를 바깥 주소로 쳐 줌)."""
    import http.server
    import threading
    from starcompass.adapters import fetcher as fm

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = "<title>안녕</title>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(fm, "is_public_ip", lambda a: True)
        ctype, html = fm.UrllibFetcher(timeout=3).fetch(f"http://127.0.0.1:{srv.server_port}/")
        assert "text/html" in ctype and "안녕" in html
    finally:
        srv.shutdown()


def test_undo_delete_top_category(env):
    """대분류 지우기 되돌리기: 분류·색·자료 자리·규칙이 그대로 돌아옴."""
    store, ing, now = env["store"], env["ingest"], env["clock"].now()
    tree0 = {c["name"]: c for c in store.tree()}
    work = tree0["업무"]
    items = [ing.add_text("파타고니아 브랜드 캠페인 사례"), ing.add_text("회의록 정리 노트")]
    before = {i: (store.get(i)["cat_name"], store.get(i)["sub_name"]) for i in items}
    hand = ing.add_text("손으로 옮긴 메모")
    store.set_override(hand, "category_id", str(work["subs"][0]["id"]), now)       # 사용자가 직접 업무로 옮긴 자료
    r = store.delete_category(work["id"], now)
    sync = lambda: ing.enricher.sync_rules([(c["name"], s["name"]) for c in store.tree() for s in c["subs"]], store.user_subs())  # noqa: E731
    sync()
    store.revert(r["op_id"], now + 5)
    sync()
    tree1 = {c["name"]: c for c in store.tree()}
    assert tree1["업무"]["id"] == work["id"] and tree1["업무"]["color"] == work["color"]
    assert [s["name"] for s in tree1["업무"]["subs"]] == [s["name"] for s in work["subs"]]
    assert {i: (store.get(i)["cat_name"], store.get(i)["sub_name"]) for i in items} == before
    assert store.get(hand)["sub_id"] == work["subs"][0]["id"]
    assert store.get(ing.add_text("또 다른 브랜드 캠페인 사례"))["cat_name"] == "업무"    # 규칙도 돌아옴
    assert any(h["item"]["id"] == items[0] for h in env["search"].run("업무", view=f"cat:{work['id']}")["results"])
    with pytest.raises(ValueError, match="이미 되돌렸어요"):
        store.revert(r["op_id"], now + 6)                                          # 한 번만


def test_undo_delete_sub_category_and_limits(env):
    store, ing = env["store"], env["ingest"]
    work = store.tree()[0]
    made = store.add_category("채용", work["id"])
    ing.enricher.add_rule(made["cat"], made["sub"])
    iid = ing.add_text("채용 면접 질문")
    assert store.get(iid)["sub_name"] == "채용"
    r = store.delete_category(made["id"], 100)
    assert store.get(iid)["sub_name"] != "채용"
    store.revert(r["op_id"], 100 + 86400)                                         # 시간 제한 없음(이력이 남아 있으면)
    assert store.get(iid)["sub_name"] == "채용"
    r2 = store.delete_category(made["id"], 300)
    store.add_category("채용", work["id"])                                          # 지운 뒤 같은 이름을 또 만들면
    with pytest.raises(ValueError, match="채용"):
        store.revert(r2["op_id"], 301)


def test_memo_card_has_title_before_processing(env):
    """정리 줄이 밀려 있어도 방금 넣은 메모 카드는 첫 줄이 제목(12/03 회귀: '제목 없음 · 정리 중'으로 보였음)."""
    ing = env["ingest"]
    ing.run = lambda fn, *a: None          # 정리는 아직 안 돎
    iid, _ = ing.save_text("합주 셋리스트 바꾸기\n1번 곡 템포 다시")
    it = env["store"].get(iid)
    assert it["title"] == "합주 셋리스트 바꾸기" and it["extract_state"] == "pending"
    ing.run = lambda fn, *a: fn(*a)        # 정리하면 같은 제목 그대로
    ing.process(iid)
    assert env["store"].get(iid)["title"] == "합주 셋리스트 바꾸기"
