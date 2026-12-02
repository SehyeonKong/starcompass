"""새 소분류 제안(FR-K4): Claude가 같은 대분류 안에 같은 새 소분류를 세 자료에 제안하면 확인 탭에 올림.
승인하면 소분류를 만들고 그 자료들을 옮김(한 op로 되돌릴 수 있음). 거절하면 같은 이름은 30일 동안 다시 묻지 않음."""
from __future__ import annotations

from .domain import Enrichment
from .store import Store, sub_key

NEED = 3
QUIET_DAYS = 30


class SubProposals:
    def __init__(self, store: Store, clock):
        self.store, self.clock = store, clock

    def note(self, iid: int, en: Enrichment) -> int | None:
        """정리가 끝날 때마다 부름. 모였으면 제안 id."""
        if not en.new_sub or en.model.startswith("rule"):
            return None
        key = sub_key(en.new_sub)
        if not key:
            return None
        cat = en.category
        dk = f"sub:{cat}:{key}"
        now = self.clock.now()
        with self.store.conn() as db:
            old = db.execute("SELECT id, status, resolved_at FROM proposals WHERE dedupe_key = ?", (dk,)).fetchone()
            if old and old["status"] == "pending":
                ids = self.store.items_with_new_sub(cat, key)          # 기다리는 동안 늘어난 자료도 담아 둠
                p = self.store.get_proposal(old["id"])
                if set(ids) - set(p["payload"]["items"]):
                    p["payload"]["items"] = sorted(set(ids) | set(p["payload"]["items"]))
                    db.execute("UPDATE proposals SET payload_json = ? WHERE id = ?",
                               (__import__("json").dumps(p["payload"], ensure_ascii=False), old["id"]))
                return None
            if old and old["status"] == "dismissed" and now - (old["resolved_at"] or 0) < QUIET_DAYS * 86400:
                return None
            if old:   # 30일 지난 거절·예전 승인 → 새로 물을 수 있게
                db.execute("DELETE FROM proposals WHERE id = ?", (old["id"],))
            if any(sub_key(s) == key for c, s in self.store.pairs() if c == cat):
                return None                                             # 그 사이 사용자가 만들었음
        ids = self.store.items_with_new_sub(cat, key)
        if len(ids) < NEED:
            return None
        return self.store.add_proposal("create_subcategory", dict(cat=cat, name=en.new_sub.strip()[:20], items=sorted(ids)), now, dedupe_key=dk,
                                       source="Claude 정리")

    def approve(self, pid: int) -> dict:
        p = self.store.get_proposal(pid)
        if not p or p["status"] != "pending" or p["action"] != "create_subcategory":
            raise ValueError("없는 제안이에요")
        pl, now = p["payload"], self.clock.now()
        top = next((c for c in self.store.tree() if c["name"] == pl["cat"]), None)
        if not top:
            raise ValueError(f"‘{pl['cat']}’ 분류가 없어요")
        with self.store.op("user", "proposal_approve", f"새 소분류 만듦: {pl['cat']} › {pl['name']}", now=now, proposal_id=pid):
            made = self.store.add_category(pl["name"], top["id"], now)
            moved = [i for i in pl["items"] if (it := self.store.get(i)) and it["cat_name"] == pl["cat"]]
            for iid in moved:
                self.store.set_override(iid, "category_id", str(made["sub_id"]), now)
            self.store.resolve_proposal(pid, "approved", now)
        for iid in moved:
            self.store.reindex(iid)
        return dict(made, moved=moved)

    def dismiss(self, pid: int) -> None:
        self.store.resolve_proposal(pid, "dismissed", self.clock.now())

    def pending(self) -> list[dict]:
        return [p for p in self.store.proposals() if p["action"] == "create_subcategory"]
