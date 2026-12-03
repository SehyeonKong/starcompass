"""음악 작업 파일 연결 + 곡 카드 (PRD §6.9, SRS §6.10)."""
import json
import os
import plistlib

import pytest
from fastapi.testclient import TestClient

from starcompass import music as M
from starcompass.music import Music, Probe, scan, song_key
from starcompass.services import Search
from tests.conftest import FakeClock, FakeFetcher

AFINFO = "File type ID:   MPG3\nData format:     2 ch,  44100 Hz, .mp3\nestimated duration: 214.300000 sec\n"


def fake_run(cmd):
    return AFINFO if cmd[0] == "afinfo" else ""


def old(path, t):
    """시계(FakeClock)보다 한 시간 전에 바뀐 것으로(로직 저장 중으로 안 보이게)."""
    for root, dirs, files in os.walk(path):
        for n in files + dirs:
            os.utime(os.path.join(root, n), (t - 3600, t - 3600))
    os.utime(path, (t - 3600, t - 3600))


def make_logic(path, bpm=73.0, num=6, den=8, tracks=2):
    alt = path / "Alternatives" / "000"
    alt.mkdir(parents=True)
    with open(alt / "MetaData.plist", "wb") as f:
        plistlib.dump(dict(BeatsPerMinute=bpm, SongKey="C", SongGenderKey="major", SongSignatureNumerator=num,
                           SongSignatureDenominator=den, NumberOfTracks=tracks, SampleRate=48000,
                           AudioFiles=["Audio Files/오디오 1 #05.wav"]), f)
    (alt / "ProjectData").write_bytes(b"proj" * 300)
    media = path / "Media" / "Audio Files"
    media.mkdir(parents=True)
    (media / "오디오 1 #01.wav").write_bytes(b"x")
    return path


@pytest.fixture
def band(tmp_path, env):
    """디어도트 작업물 흉내: 바로 위 음원 + 로직 프로젝트 + 로직 '프로젝트 폴더'(재/)."""
    root = tmp_path / "band"
    root.mkdir()
    (root / "Heart Attack_first1.mp3").write_bytes(b"a" * 5000)
    (root / "Heart Attack_first1.wav").write_bytes(b"b" * 9000)
    (root / "Heart Attack 3 (1).m4a").write_bytes(b"c" * 4000)
    (root / "존 기타 톤.mp3").write_bytes(b"d" * 3000)
    make_logic(root / "망각.logicx")
    song = root / "재"
    song.mkdir()
    (song / ".musicapps-project-folder").write_bytes(b"")
    make_logic(song / "재.logicx", bpm=120.0, num=4, den=4, tracks=5)
    (song / "Audio Files").mkdir()
    (song / "Audio Files" / "재_1.wav").write_bytes(b"r" * 100)
    (song / "재.m4a").write_bytes(b"e" * 6000)
    (root / ".hidden.mp3").write_bytes(b"h")
    (root / "notes.txt").write_text("가사")
    old(str(root), env["clock"].t)
    return root


@pytest.fixture
def mus(env, monkeypatch, tmp_path):
    monkeypatch.setattr(os.path, "expanduser", lambda p: p.replace("~", str(tmp_path)) if p.startswith("~") else p)
    m = Music(env["store"], env["clock"], str(tmp_path / "files"), probe=Probe(run=fake_run))
    env["ingest"].on_linked = m.refresh
    return m


def test_song_key_rules():
    assert song_key("Heart Attack_first1.mp3") == song_key("Heart Attack 3 (1).m4a") == song_key("Heart Attack.m4a") == "heart attack"
    assert song_key("구인류의사랑(26.11.20).logicx") == "구인류의사랑"
    assert song_key("땅거미 261124.logicx") == "땅거미"
    assert song_key("하트비트 퍼스트(9).wav") == "하트비트 퍼스트"
    assert song_key("망각4:4버전.logicx") == "망각4/4버전" != song_key("망각.logicx")     # 규칙으로는 못 묶음 → Claude
    assert M.display_name("/x/망각4:4버전.logicx") == "망각4/4버전"


def test_scan_sees_packages_as_files_and_skips_recordings(band):
    got = [os.path.relpath(p, band) for p in scan(str(band))]
    assert got == sorted(["Heart Attack 3 (1).m4a", "Heart Attack_first1.mp3", "Heart Attack_first1.wav", "망각.logicx",
                          "재/재.logicx", "재/재.m4a", "존 기타 톤.mp3"])        # Audio Files·숨김·txt·패키지 안은 안 봄


def test_link_reads_logic_and_audio_into_search(env, mus, band):
    mus.add_folder(str(band))
    note = mus.scan_all()
    assert "7개 연결" in note
    store = env["store"]
    items = {it["title"]: it for it in store.list(limit=50)}
    lg = items["망각"]
    assert lg["kind"] == "linked" and lg["cat_name"] == "음악" and lg["sub_name"] == "곡 작업"
    assert lg["summary"] == "로직 프로젝트 · 73 BPM · C major 키 · 6/8박자 · 트랙 2개"
    assert lg["ai_state"] == "skipped"            # Claude 정리 안 씀
    v = mus.view(lg["id"])
    assert v["project"] and not v["playable"] and ("템포", "73 BPM") in v["facts"]
    assert "오디오 1 #05.wav" in v["audio_files"] and "오디오 1 #01.wav" in v["audio_files"]
    jae = mus.meta(items["재"]["id"])
    assert "재_1.wav" in jae["audio_files"]        # 프로젝트 폴더형: .logicx 옆의 Audio Files
    mp3 = items["Heart Attack_first1"] if "Heart Attack_first1" in items else None
    assert mp3 and "3:34" in mp3["summary"]
    hits = [r["item"]["id"] for r in Search(store).run("6/8박자")["results"]]
    assert lg["id"] in hits
    assert any(r["item"]["id"] == items["재"]["id"] for r in Search(store).run("재_1")["results"])
    assert mus.scan_all() is None                                    # 두 번째엔 새로 만들지 않음


def test_icloud_only_waits_then_reads_when_local(env, mus, band, monkeypatch):
    cloud = {str(band / "존 기타 톤.mp3")}
    monkeypatch.setattr(M, "is_local", lambda p: p not in cloud)
    calls = []
    mus.probe.run = lambda cmd: calls.append(cmd[-1]) or AFINFO
    mus.add_folder(str(band))
    mus.scan_all()
    iid = next(it["id"] for it in env["store"].list(limit=50) if it["title"] == "존 기타 톤")
    row = mus.link_row(iid)
    assert row["meta_state"] == "waiting_local" and row["quick_hash"] is None and not row["kept_copy_path"]
    assert str(band / "존 기타 톤.mp3") not in calls                  # 내용을 안 읽음(내려받기 안 일으킴)
    assert "iCloud에만 있음" in env["store"].get(iid)["summary"]
    assert mus.media_file(iid) is None
    got = []
    mus.downloader = got.append
    assert mus.fetch(iid) and got == [str(band / "존 기타 톤.mp3")] and mus.poll(iid)
    cloud.clear()                                                      # 다 받음
    assert not mus.poll(iid)
    row = mus.link_row(iid)
    assert row["meta_state"] == "done" and row["quick_hash"] and row["kept_copy_path"]
    assert mus.media_file(iid)[0] == str(band / "존 기타 톤.mp3")


def test_logic_saving_waits_until_quiet(env, mus, band):
    p = band / "새곡.logicx"
    make_logic(p)
    now = env["clock"].t
    old(str(p), now)
    os.utime(p / "Alternatives" / "000" / "ProjectData", (now - 10, now - 10))   # 10초 전 저장
    mus.add_folder(str(band))
    mus.scan_all()
    assert "새곡" not in {it["title"] for it in env["store"].list(limit=50)}
    env["clock"].t += 120
    mus.scan_all()
    assert "새곡" in {it["title"] for it in env["store"].list(limit=50)}


def test_moved_renamed_and_missing(env, mus, band):
    mus.add_folder(str(band))
    mus.scan_all()
    byt = {it["title"]: it["id"] for it in env["store"].list(limit=50)}
    iid = byt["존 기타 톤"]
    kept = mus.link_row(iid)["kept_copy_path"]
    assert kept and os.path.exists(env["store"]._abs(kept))
    (band / "기타").mkdir()
    os.rename(band / "존 기타 톤.mp3", band / "기타" / "존 기타 톤.mp3")      # 옮김 → 같은 자료가 따라감
    assert "옮겨진 곳" in mus.scan_all()
    assert mus.link_row(iid)["path"] == str(band / "기타" / "존 기타 톤.mp3")
    os.remove(band / "기타" / "존 기타 톤.mp3")                               # 지움 → 원본 없음, 사본으로 재생
    assert "원본 없음" in mus.scan_all()
    v = mus.view(iid)
    assert v["missing"] and v["playable"] and mus.media_file(iid)[0] == env["store"]._abs(kept)
    assert len(env["store"].list(limit=50)) == 7                              # 새 자료가 생기지 않음


def test_spotlight_refind(env, mus, band, tmp_path):
    mus.add_folder(str(band))
    mus.scan_all()
    iid = next(it["id"] for it in env["store"].list(limit=50) if it["title"] == "존 기타 톤")
    away = tmp_path / "elsewhere"
    away.mkdir()
    os.rename(band / "존 기타 톤.mp3", away / "존 기타 톤.mp3")                # 감시 폴더 밖으로
    mus.finder = lambda name, size: [str(away / name)] if size == 3000 else []
    mus.scan_all()
    assert mus.link_row(iid)["path"] == str(away / "존 기타 톤.mp3") and not mus.view(iid)["missing"]


def test_song_cards_group_approve_attach_and_revert(env, mus, band):
    store = env["store"]
    mus.add_folder(str(band))
    mus.scan_all()
    ps = {p["payload"]["title"]: p for p in mus.pending()}
    assert set(ps) == {"Heart Attack", "재"}
    ha = next(p for t, p in ps.items() if t.startswith("Heart"))
    assert len(ha["payload"]["members"]) == 3
    jae = ps["재"]
    assert {m["role"] for m in jae["payload"]["members"]} == {"project", "bounce"}   # 프로젝트 폴더 안 = 같은 곡
    cid = mus.approve(ha["id"])
    s = mus.song(cid)
    labels = [ln["label"] for ln in s["lines"]]
    assert "Heart Attack_first1" in labels and len(s["lines"]) == 2                    # mp3·wav = 같은 버전 한 줄
    first = next(ln for ln in s["lines"] if ln["label"] == "Heart Attack_first1")
    assert [f["file_name"] for f in first["files"]] == ["Heart Attack_first1.mp3", "Heart Attack_first1.wav"]
    member = first["files"][0]["item_id"]
    assert mus.song_of(member)["id"] == cid
    assert any(r["item"]["id"] == member for r in Search(store).run(s["title"])["results"])   # 검색 글에 '곡: …'
    # 새 버전이 생기면 '붙일까?'
    (band / "Heart Attack_first4.mp3").write_bytes(b"z" * 100)
    old(str(band / "Heart Attack_first4.mp3"), env["clock"].t)
    mus.scan_all()
    att = [p for p in mus.pending() if p["action"] == "attach_to_song"]
    assert len(att) == 1 and att[0]["payload"]["collection_id"] == cid
    mus.approve(att[0]["id"])
    assert mus.song(cid)["n"] == 4
    # 되돌리기: 붙인 것 → 묶은 것
    op = store.ops(limit=1)[0]
    store.revert(op["id"], env["clock"].now())
    assert mus.song(cid)["n"] == 3
    first_op = next(o for o in store.ops(limit=20) if o["kind"] == "proposal_approve" and "만듦" in (o["summary"] or ""))
    store.revert(first_op["id"], env["clock"].now())
    assert mus.song(cid) is None and mus.song_of(member) is None


def test_dismissed_group_is_not_asked_again(env, mus, band):
    mus.add_folder(str(band))
    mus.scan_all()
    for p in mus.pending():
        mus.dismiss(p["id"])
    mus.scan_all()
    assert mus.pending() == []


class FakeRunner:
    def __init__(self, groups):
        self.groups, self.calls = groups, []

    def run_json(self, system, prompt, schema, model, timeout):
        self.calls.append(prompt)
        ids = {}
        for ln in prompt.splitlines():
            if ": " in ln and ln.split(":")[0].isdigit():
                ids[ln.split(": ", 1)[1].split(" (")[0]] = int(ln.split(":")[0])
        return dict(data=dict(groups=[dict(title=t, ids=[ids[n] for n in names if n in ids]) for t, names in self.groups]))


def test_claude_groups_what_rules_cannot(env, mus, band):
    make_logic(band / "망각4:4버전.logicx")
    old(str(band), env["clock"].t)
    mus.runner = FakeRunner([("망각", ["망각.logicx", "망각4:4버전.logicx"])])
    mus.add_folder(str(band))
    mus.scan_all()
    p = next(p for p in mus.pending() if p["payload"]["title"] == "망각")
    assert p["source"] == "Claude 묶기" and len(p["payload"]["members"]) == 2
    assert len(mus.runner.calls) == 1
    mus.scan_all()
    assert len(mus.runner.calls) == 1                     # 물어본 자료는 다시 안 물음


def test_purge_keeps_original_and_does_not_relink(env, mus, band):
    store, ing = env["store"], env["ingest"]
    mus.add_folder(str(band))
    mus.scan_all()
    iid = next(it["id"] for it in store.list(limit=50) if it["title"] == "존 기타 톤")
    kept = store._abs(mus.link_row(iid)["kept_copy_path"])
    ing.trash(iid)
    mus.scan_all()
    assert len(store.list(limit=50)) == 6                 # 휴지통에 있는 동안 다시 만들지 않음
    ing.delete(iid)
    assert os.path.exists(band / "존 기타 톤.mp3")          # 원본은 그대로
    assert not os.path.exists(kept)                        # 보관 사본은 지움
    mus.scan_all()
    assert len(store.list(limit=50)) == 6                 # 영구 삭제한 경로는 다시 연결 안 함


def test_process_hands_linked_items_to_music(env, mus, band):
    """켤 때 덜 끝난 자료 이어서 정리: 연결 파일은 글 꺼내기 대신 Music.refresh."""
    iid = mus.link(str(band / "망각.logicx"))
    env["store"].set_state(iid, 0, extract_state="pending")
    env["ingest"].process(iid)
    it = env["store"].get(iid)
    assert it["extract_state"] == "done" and it["ai_state"] == "skipped" and "73 BPM" in it["summary"]


# ---------------- 화면 ----------------
@pytest.fixture
def web(tmp_path, monkeypatch):
    from starcompass.web.app import create_app
    monkeypatch.setenv("STARCOMPASS_ALLOWED_HOSTS", "phone.example")
    clock = FakeClock()
    app = create_app(str(tmp_path / "data"), fetcher=FakeFetcher(), clock=clock, background=False)
    app.state.music.probe.run = fake_run
    root = tmp_path / "home" / "band"
    root.mkdir(parents=True)
    (root / "Heart Attack_first1.mp3").write_bytes(bytes(range(256)) * 40)
    (root / "Heart Attack_first2.mp3").write_bytes(b"q" * 300)
    make_logic(root / "망각.logicx")
    old(str(root), clock.t)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        c.root = root
        yield c


def test_web_folder_settings_item_play_and_song(web):
    r = web.post("/api/music/folders", data={"path": str(web.root)})
    assert r.status_code == 200 and "band" in r.text
    web.post("/api/music/scan")
    rev = web.get("/f/review").text
    assert "곡 위성을 만들어 묶을까요" in rev
    items = {it["title"]: it for it in web.app.state.store.list(limit=20)}
    mp3 = items["Heart Attack_first1"]["id"]
    d = web.get(f"/f/item/{mp3}").text
    assert f'src="/items/{mp3}/media"' in d and "Finder에서 보기" in d
    full = web.get(f"/items/{mp3}/media")
    assert full.status_code == 200 and full.headers["content-type"] == "audio/mpeg" and len(full.content) == 10240
    part = web.get(f"/items/{mp3}/media", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and part.content == bytes(range(100))     # 앞뒤로 건너뛰기
    lg = items["망각"]["id"]
    d = web.get(f"/f/item/{lg}").text
    assert "로직에서 열기" in d and "73 BPM" in d and "/media" not in d
    assert web.get(f"/items/{lg}/media").status_code == 404
    # 폰(Tailscale 주소)에선 로직 열기·Finder 버튼 숨기고 막음
    pid = next(p["id"] for p in web.app.state.store.proposals() if p["action"] == "group_song")
    assert web.post(f"/proposals/{pid}/ok").status_code == 200
    s = web.get(f"/f/item/{mp3}").text
    assert "data-song=" in s
    song_id = int(s.split('data-song="')[1].split('"')[0])
    card = web.get(f"/f/song/{song_id}").text
    assert "Heart Attack" in card and "곡 위성 풀기" in card
    # 곡 위성(음악 › Heart Attack) 창: 곡 파일 줄(재생)이 맨 위, 같은 파일이 아래 목록에 또 나오지 않음
    sid = web.app.state.store.get(mp3)["sub_id"]
    sub = web.get(f"/f/sub/{sid}").text
    assert "Heart Attack" in sub and "song-line" in sub and f'src="/items/{mp3}/media"' in sub
    assert f'class="sub-item" data-item="{mp3}"' not in sub
    assert web.post(f"/songs/{song_id}/rename", data={"title": "하트 어택"}).status_code == 200
    assert "하트 어택" in web.get("/f/music").text
    assert web.app.state.store.get(mp3)["sub_name"] == "하트 어택"            # 위성 이름도 같이
    r = web.post(f"/songs/{song_id}/remove")
    assert "sc-toast" in r.headers["HX-Trigger"] and "곡 작업" in r.text
    assert "풀린 곡 카드" in web.get(f"/f/song/{song_id}").text
    assert web.app.state.store.get(mp3)["sub_name"] == "곡 작업"


def test_web_link_api_checks_path(web, tmp_path):
    r = web.post("/api/link", data={"path": str(web.root / "망각.logicx")})
    assert r.status_code == 200 and r.json()["id"]
    assert web.post("/api/link", data={"path": "/etc/hosts"}).status_code == 400
    txt = web.root / "memo.txt"
    txt.write_text("x")
    assert web.post("/api/link", data={"path": str(txt)}).status_code == 400


def test_phone_cannot_open_on_mac(web):
    iid = web.post("/api/link", data={"path": str(web.root / "망각.logicx")}).json()["id"]
    assert "로직에서 열기" not in web.get(f"/f/item/{iid}", headers={"host": "phone.example"}).text
    assert web.post(f"/items/{iid}/open", headers={"host": "phone.example"}).status_code == 403
    assert web.post(f"/items/{iid}/reveal", headers={"host": "phone.example"}).status_code == 403


def test_folder_without_mac_permission_is_not_missing(env, mus, band, monkeypatch):
    """바탕화면 권한이 없는 서버: 폴더를 못 열면 안의 자료를 '원본 없음'으로 만들지 않고 ⚙에 알림."""
    mus.add_folder(str(band))
    mus.scan_all()
    monkeypatch.setattr(M, "readable", lambda p: False)
    real_exists = os.path.exists
    monkeypatch.setattr(os.path, "exists", lambda p: False if str(p).startswith(str(band)) else real_exists(p))
    assert mus.scan_all() is None
    with env["store"].conn() as db:
        assert not db.execute("SELECT COUNT(*) FROM linked_files WHERE missing_since IS NOT NULL").fetchone()[0]
    assert mus.last()["blocked"] == [str(band)]


def test_scan_skips_when_already_running(env, mus, band):
    mus.add_folder(str(band))
    assert mus._busy.acquire()
    try:
        assert mus.scan_all() is None
        assert not env["store"].list(limit=50)
    finally:
        mus._busy.release()
    assert "7개 연결" in mus.scan_all()


def test_same_files_with_other_title_are_proposed_once(env, mus, band):
    mus.add_folder(str(band))
    mus.scan_all()
    rows = [r for r in mus._links().values() if "Heart Attack" in r["path"]]
    before = len(mus.pending())
    assert mus._propose_group("하트 어택", "하트 어택", rows, env["clock"].now(), source="Claude") == 0
    assert mus._propose_group("Heart Attack", "heart attack", list(reversed(rows)), env["clock"].now()) == 0
    assert len(mus.pending()) == before


def test_approving_one_closes_duplicate_title_proposal(env, mus, band):
    """같은 파일을 다른 제목으로 묶자는 제안이 둘(전에 생긴 것) → 하나 승인하면 나머지는 닫히고, 곡 카드는 하나."""
    mus.add_folder(str(band))
    mus.scan_all()
    rows = [r for r in mus._links().values() if "Heart Attack" in r["path"]]
    mine = next(p for p in mus.pending() if p["payload"]["title"] == "Heart Attack")
    with env["store"].conn() as db:      # 예전 중복 키로 이미 들어가 있던 제안 흉내
        db.execute("UPDATE proposals SET dedupe_key = 'old' WHERE id = ?", (mine["id"],))
    assert mus._propose_group("하트 어택", "하트 어택", rows, env["clock"].now(), source="Claude") == 1
    dup = next(p for p in mus.pending() if p["payload"]["title"] == "하트 어택")
    mus.approve(mine["id"])
    assert dup["id"] not in [p["id"] for p in mus.pending()]
    assert [c["title"] for c in mus.songs()].count("Heart Attack") == 1 and "하트 어택" not in [c["title"] for c in mus.songs()]
    with pytest.raises(ValueError):
        mus.approve(dup["id"])


def test_rename_keeps_item_and_title_follows(env, mus, band):
    """맥에서 이름 바꾸기 → 같은 자료(곡 카드 그대로)가 따라가고, 자동 제목만 새 이름으로. 직접 고친 제목은 그대로."""
    mus.add_folder(str(band))
    mus.scan_all()
    byt = {it["title"]: it["id"] for it in env["store"].list(limit=50)}
    a, b, logic = byt["존 기타 톤"], byt["Heart Attack_first1"], byt["망각"]
    env["ingest"].set_title(b, "하트어택 첫 녹음")
    os.rename(band / "존 기타 톤.mp3", band / "존 기타 톤 최종.mp3")
    os.rename(band / "Heart Attack_first1.mp3", band / "HA_take1.mp3")
    os.rename(band / "망각.logicx", band / "망각 완성.logicx")
    assert "3개 옮겨진 곳" in mus.scan_all()
    titles = {it["id"]: it["title"] for it in env["store"].list(limit=50)}
    assert len(titles) == 7                                   # 새 자료가 생기지 않음
    assert titles[a] == "존 기타 톤 최종" and titles[logic] == "망각 완성"
    assert titles[b] == "하트어택 첫 녹음"
    assert mus.link_row(logic)["path"] == str(band / "망각 완성.logicx")
    assert a in [r["item"]["id"] for r in Search(env["store"]).run("최종")["results"]]


def test_link_race_leaves_no_empty_item_and_orphan_is_not_stuck(env, mus, band):
    """12/03 사고: 폴더 훑기와 Finder 연결이 같은 파일을 동시에 넣어 경로 없는 빈 자료가 '정리 중'에 영원히 남음
    → 지도 갱신·날아드는 연출이 통째로 멈춤. 이제 뒤쪽은 빈 자료를 치우고 먼저 연결된 자료를 돌려주고,
    예전에 남은 빈 자료는 다시 정리할 때 '정리 중'에서 빠짐."""
    store, p = env["store"], str(band / "존 기타 톤.mp3")
    real_create = store.create_item
    winner = {}

    def racing_create(*a, **k):   # 내가 자료를 만드는 사이 다른 쪽이 같은 경로를 먼저 연결함
        iid = real_create(*a, **k)
        if not winner:
            other = real_create("linked", 1.0, "music", raw=p)
            with store.conn() as db:
                db.execute("INSERT INTO linked_files(item_id, path, meta_state, checked_at) VALUES(?,?, 'waiting_local', 0)", (other, p))
            winner["id"] = other
        return iid
    store.create_item = racing_create
    got = mus.link(p, channel="finder")
    store.create_item = real_create
    assert got == winner["id"]
    with store.conn() as db:
        live = [r[0] for r in db.execute("SELECT id FROM items WHERE kind = 'linked' AND deleted_at IS NULL")]
    assert live == [winner["id"]]                                                 # 빈 자료는 휴지통으로
    orphan = real_create("linked", 2.0, "finder", raw="/없는/경로.mp3")           # 예전에 남은 빈 자료
    env["ingest"].process(orphan)
    assert orphan not in store.unfinished()                                       # 더는 '정리 중'이 아님
    assert store.get(orphan)["error"] == "연결한 파일 경로가 없어요"


def test_counts_tell_map_which_items_to_wait_for(env, tmp_path):
    """지도는 자기가 넣은 것·막 생긴 것(3분 안)만 기다림: 오래 안 끝나는 자료가 갱신을 막지 않게(12/03)."""
    from starcompass.web.app import create_app
    app = create_app(str(tmp_path / "d"), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        old_id = st.create_item("linked", 0.0, "finder", raw="/x.mp3")   # 오래전에 멈춘 자료
        c0 = c.get("/api/counts").json()
        assert old_id in c0["working_ids"] and c0["working"] >= 1 and c0["fresh_working"] == 0
    js = (M.__file__.replace("music.py", "web/static/app.js"))
    src = open(js, encoding="utf-8").read()
    assert "var wait = mine || c.fresh_working > 0;" in src and "if (!wait) refreshGraph();" in src
    assert "if (!c.working) refreshGraph();" not in src


def _sub_of(store, iid):
    it = store.get(iid)
    return (it["cat_name"], it["sub_name"])


def test_song_card_is_a_satellite(env, mus, band):
    """곡 카드 묶기 = '음악 › 곡 제목' 소분류(위성)를 만들고 파일을 옮김. 붙이기도 그 위성으로. 되돌리면 위성도 사라짐."""
    store = env["store"]
    mus.add_folder(str(band))
    mus.scan_all()
    ha = next(p for p in mus.pending() if p["payload"]["title"] == "Heart Attack")
    ids = [m["item_id"] for m in ha["payload"]["members"]]
    assert {_sub_of(store, i) for i in ids} == {("음악", "곡 작업")}
    cid = mus.approve(ha["id"])
    music = next(c for c in store.tree() if c["name"] == "음악")
    sat = next(sb for sb in music["subs"] if sb["name"] == "Heart Attack")
    assert sat["count"] == 3 and "Heart Attack" in sat["hint"]           # 가사·메모도 Claude가 여기로 넣게 설명을 붙임
    assert {_sub_of(store, i) for i in ids} == {("음악", "Heart Attack")}
    assert mus.song(cid)["sub_id"] == sat["id"] and mus.song_by_sub(sat["id"]) == cid
    mus.scan_all()
    assert _sub_of(store, ids[0]) == ("음악", "Heart Attack")            # 다시 훑어도 그대로
    (band / "Heart Attack_first4.mp3").write_bytes(b"z" * 100)
    old(str(band / "Heart Attack_first4.mp3"), env["clock"].t)
    mus.scan_all()
    att = next(p for p in mus.pending() if p["action"] == "attach_to_song")
    new = att["payload"]["members"][0]["item_id"]
    mus.approve(att["id"])
    assert _sub_of(store, new) == ("음악", "Heart Attack")
    store.revert(store.ops(limit=1)[0]["id"], env["clock"].now())
    assert _sub_of(store, new) == ("음악", "곡 작업")
    made = next(o for o in store.ops(limit=20) if o["kind"] == "proposal_approve" and "만듦" in (o["summary"] or ""))
    store.revert(made["id"], env["clock"].now())
    assert "Heart Attack" not in [sb["name"] for sb in next(c for c in store.tree() if c["name"] == "음악")["subs"]]
    assert {_sub_of(store, i) for i in ids} == {("음악", "곡 작업")}


def test_rename_and_remove_song_follow_satellite(env, mus, band):
    store = env["store"]
    mus.add_folder(str(band))
    mus.scan_all()
    jae = next(p for p in mus.pending() if p["payload"]["title"] == "재")
    ids = [m["item_id"] for m in jae["payload"]["members"]]
    cid = mus.approve(jae["id"])
    sid = mus.song(cid)["sub_id"]
    store.rename_category(sid, "재 (2026)", env["clock"].now())            # 분류 화면에서 위성 이름을 바꾸면 곡 제목도
    assert mus.song(cid)["title"] == "재 (2026)" and mus.song_of(ids[0])["title"] == "재 (2026)"
    mus.rename_song(cid, "재와 불")                                         # 곡 제목을 바꾸면 위성 이름도
    assert _sub_of(store, ids[0]) == ("음악", "재와 불")
    with pytest.raises(ValueError):
        mus.rename_song(cid, "가" * 25)                                     # 위성 이름은 20자까지
    r = mus.remove_song(cid)
    assert r["moved_to"] == "음악 › 곡 작업"
    assert {_sub_of(store, i) for i in ids} == {("음악", "곡 작업")}
    assert "재와 불" not in [sb["name"] for c in store.tree() for sb in c["subs"]]
    store.revert(store.ops(limit=1)[0]["id"], env["clock"].now())           # 풀기 되돌리기 → 위성과 파일이 돌아옴
    assert mus.song(cid) and {_sub_of(store, i) for i in ids} == {("음악", "재와 불")}


def test_user_made_satellite_pulls_matching_files(env, mus, band):
    """사용자가 '음악 › 구인류의 사랑'을 먼저 만들면 띄어쓰기만 다른 파일도(하나여도) 그 위성에 넣을까 물음. 풀어도 위성은 그대로."""
    store = env["store"]
    make_logic(band / "구인류의사랑(26.11.20).logicx")
    old(str(band), env["clock"].t)
    music = next(c for c in store.tree() if c["name"] == "음악")
    made = store.add_category("구인류의 사랑", music["id"], env["clock"].now())
    mus.add_folder(str(band))
    mus.scan_all()
    p = next(p for p in mus.pending() if p["payload"].get("sub_id"))
    assert p["payload"]["title"] == "구인류의 사랑" and len(p["payload"]["members"]) == 1
    iid = p["payload"]["members"][0]["item_id"]
    n_subs = len(music["subs"]) + 1
    cid = mus.approve(p["id"])
    music = next(c for c in store.tree() if c["name"] == "음악")
    assert len(music["subs"]) == n_subs                                     # 새로 안 만들고 그 위성을 씀
    assert _sub_of(store, iid) == ("음악", "구인류의 사랑") and mus.song(cid)["sub_id"] == made["id"]
    assert mus.remove_song(cid)["moved_to"] is None                         # 사용자가 만든 위성은 지우지 않음
    assert "구인류의 사랑" in [sb["name"] for sb in next(c for c in store.tree() if c["name"] == "음악")["subs"]]
    mus.scan_all()
    assert not [q for q in mus.pending() if q["payload"].get("sub_id") == made["id"]]   # 푼 위성은 다시 안 물음


def test_new_satellite_asks_claude_again_for_lonely_files(env, mus, band):
    """혼자라 못 묶은 파일(구인류.m4a)도 곡 위성이 새로 생기면 그 이름과 함께 Claude에 한 번 더 물음."""
    store = env["store"]
    (band / "구인류.m4a").write_bytes(b"k" * 500)
    old(str(band), env["clock"].t)
    mus.runner = FakeRunner([])
    mus.add_folder(str(band))
    mus.scan_all()
    asked = len(mus.runner.calls)
    mus.scan_all()
    assert len(mus.runner.calls) == asked                                   # 물어본 건 다시 안 물음
    music = next(c for c in store.tree() if c["name"] == "음악")
    store.add_category("구인류의 사랑", music["id"], env["clock"].now())
    mus.runner = FakeRunner([("구인류의 사랑", ["구인류.m4a"])])
    mus.scan_all()
    assert len(mus.runner.calls) == 1 and "구인류의 사랑" in mus.runner.calls[0]
    p = next(p for p in mus.pending() if p["payload"].get("sub_id"))
    assert p["source"] == "Claude 묶기" and [m["name"] for m in p["payload"]["members"]] == ["구인류.m4a"]
    mus.scan_all()
    assert len(mus.runner.calls) == 1
