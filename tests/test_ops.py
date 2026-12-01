"""이력(ops·history)과 op 단위 되돌리기 (FR-E4, FR-G6·G11)."""
import pytest
from fastapi.testclient import TestClient

from starcompass.services import Calendar, Deadlines, LmsSync
from starcompass.store import OpConflict
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def ops_of(store, kind=None):
    return [o for o in store.ops(limit=500) if kind is None or o["kind"] == kind]


def test_title_note_move_are_recorded_and_reverted(env):
    store, ing = env["store"], env["ingest"]
    iid = ing.add_text("고양이 사료 고르는 법")
    orig = store.get(iid)
    ing.set_title(iid, "사료 메모")
    ing.set_note(iid, "다음 달에 다시")
    sub = store.sub_id("생활", "요리·장보기")
    ing.move(iid, sub)
    kinds = [o["kind"] for o in store.ops(item_id=iid)]
    assert kinds == ["item_move", "item_note", "item_title"]                     # 최근 것부터
    move = store.ops(item_id=iid)[0]
    assert move["actor"] == "user" and {c["entity"] for c in move["changes"]} >= {"override"}
    store.revert(move["id"], 10)
    assert store.get(iid)["sub_id"] == orig["sub_id"]
    store.revert(store.ops(item_id=iid)[2]["id"], 11)                            # 메모 되돌리기 → 메모 없음
    assert store.get(iid)["note"] is None
    title_op = next(o for o in store.ops(item_id=iid) if o["kind"] == "item_title")
    store.revert(title_op["id"], 12)
    assert store.get(iid)["title"] == orig["title"]
    assert any(h["item"]["id"] == iid for h in env["search"].run("고양이")["results"])   # 색인도 다시


def test_revert_refuses_when_field_changed_later_and_reverting_revert(env):
    store, ing = env["store"], env["ingest"]
    iid = ing.add_text("회의록 정리")
    ing.set_title(iid, "첫 제목")
    first = ops_of(store, "item_title")[0]["id"]
    ing.set_title(iid, "둘째 제목")
    second = ops_of(store, "item_title")[0]["id"]
    with pytest.raises(OpConflict, match="제목"):
        store.revert(first, 5)                                                     # 그 뒤 또 바뀜 → 덮어쓰지 않음
    assert store.get(iid)["title"] == "둘째 제목"
    r = store.revert(second, 6)
    assert store.get(iid)["title"] == "첫 제목"
    store.revert(r["op_id"], 7)                                                    # 되돌리기도 op: 다시 되돌림
    assert store.get(iid)["title"] == "둘째 제목"
    with pytest.raises(ValueError, match="이미"):
        store.revert(second, 8)


def test_no_change_no_op_and_failed_change_leaves_nothing(env):
    store, ing = env["store"], env["ingest"]
    iid = ing.add_text("메모 하나")
    ing.set_note(iid, "같은 말")
    n = len(ops_of(store))
    ing.set_note(iid, "같은 말")                                                    # 같은 값 → 기록 없음
    assert len(ops_of(store)) == n
    store.add_category("독서")
    with pytest.raises(ValueError):
        store.add_category("독서")                                                  # 실패한 일은 기록도 없음
    assert len(ops_of(store, "category_add")) == 1


def test_category_add_revert_and_items_inside_refuse(env):
    store, ing = env["store"], env["ingest"]
    made = store.add_category("독서", now=1)
    op = ops_of(store, "category_add")[0]
    assert len(op["changes"]) == 2                                                 # 대분류 + '모음'
    store.revert(op["id"], 2)
    assert all(c["name"] != "독서" for c in store.tree())
    made = store.add_category("독서", now=3)
    iid = ing.add_text("메모")
    store.set_override(iid, "category_id", str(made["sub_id"]), 4)
    with pytest.raises(OpConflict, match="독서"):
        store.revert(ops_of(store, "category_add")[0]["id"], 5)                     # 자료가 들어간 분류는 안 지움


def test_review_resolve_is_reverted(env):
    store, ing = env["store"], env["ingest"]
    iid = ing.add_text("고양이 사료 고르는 법")
    assert store.get(iid)["needs_review"]
    store.resolve_review(iid, 5)
    assert not store.get(iid)["needs_review"]
    store.revert(ops_of(store, "review_ok")[0]["id"], 6)
    assert store.get(iid)["needs_review"]


def test_events_add_edit_done_delete_revert(env):
    store, clock = env["store"], env["clock"]
    cal = Calendar(store, clock)
    r = cal.quick_add("내일 3시 합주", "")
    eid = r["id"]
    cal.update(eid, "합주(변경)", r["day"], "16:00", "18:00", False, "")
    store.update_event(eid, clock.now(), done_at=clock.now())
    store.delete_event(eid, clock.now())
    kinds = [o["kind"] for o in ops_of(store)][:4]
    assert kinds == ["event_delete", "event_done", "event_edit", "event_add"]
    store.revert(ops_of(store, "event_delete")[0]["id"], clock.now())
    assert store.get_event(eid)["title"] == "합주(변경)"
    store.revert(ops_of(store, "event_done")[0]["id"], clock.now())
    assert store.get_event(eid)["done_at"] is None
    store.revert(ops_of(store, "event_edit")[0]["id"], clock.now())
    assert store.get_event(eid)["title"] == "합주"
    store.revert(ops_of(store, "event_add")[0]["id"], clock.now())
    assert store.get_event(eid) is None                                            # 지운 표시(아이폰 사본도 지워지게)


def test_phone_bookkeeping_fields_are_not_history(env):
    store, clock = env["store"], env["clock"]
    eid = store.add_event("합주", 1.0, 2.0, False, clock.now())
    n = len(ops_of(store))
    store.update_event(eid, clock.now(), push_id="X", push_hash="h", push_state="push")
    assert len(ops_of(store)) == n and store.get_event(eid)["push_id"] == "X"


def test_proposal_approve_is_one_op(env):
    store, clock = env["store"], env["clock"]
    dl = Deadlines(store, clock)
    pid = store.add_proposal("add_event", dict(title="과제 마감", day="2025-11-28", start="", kind="deadline"), clock.now())
    eid = dl.approve(pid)
    op = ops_of(store, "proposal_approve")[0]
    assert op["proposal_id"] == pid and {c["entity"] for c in op["changes"]} == {"events", "proposals"}
    store.revert(op["id"], clock.now())
    assert store.get_event(eid) is None and store.get_proposal(pid)["status"] == "pending"   # 다시 확인 탭에


ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:a1
SUMMARY:과제 1 마감
DTSTART:20251201T150000Z
DTEND:20251201T150000Z
END:VEVENT
END:VCALENDAR
"""


def test_sync_changes_are_actor_sync(env):
    store, clock = env["store"], env["clock"]
    lms = LmsSync(store, FakeFetcher(), clock, None)
    lms.import_ics(ICS, "lms")
    op = ops_of(store)[0]
    assert op["actor"] == "sync" and op["kind"] == "lms_import" and op["changes"][0]["entity"] == "events"
    n = len(ops_of(store))
    lms.import_ics(ICS, "lms")                                                      # 바뀐 게 없으면 기록도 없음
    assert len(ops_of(store)) == n


def test_ops_api(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/text", data={"text": "합주 셋리스트"}).json()["id"]
        c.post(f"/items/{iid}/title", data={"title": "셋리스트 v2"})
        ops = c.get("/api/ops", params={"item": iid}).json()
        assert ops[0]["kind"] == "item_title" and ops[0]["changes"][0]["after"] == "셋리스트 v2"
        assert c.post(f"/api/ops/{ops[0]['id']}/revert").status_code == 200
        assert app.state.store.get(iid)["title"] == "합주 셋리스트"
        assert c.post("/api/ops/9999/revert").status_code == 400
        assert c.post(f"/api/ops/{ops[0]['id']}/revert", headers={"Origin": "https://evil.example"}).status_code == 403
