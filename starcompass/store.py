"""SQLite 저장소 + FTS5 색인 (SRS §5의 일부만, 이름은 맞춤)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import unicodedata
from contextlib import contextmanager
from typing import Iterable

from .domain import DEFAULT_TREE, FALLBACK, Enrichment, Extracted

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories(
  id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES categories(id), name TEXT NOT NULL,
  sort INTEGER NOT NULL DEFAULT 0, created_by TEXT NOT NULL DEFAULT 'seed', UNIQUE(parent_id, name));
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, source_url TEXT, private INTEGER NOT NULL DEFAULT 0,
  extract_state TEXT NOT NULL DEFAULT 'pending', ai_state TEXT NOT NULL DEFAULT 'pending', index_state TEXT NOT NULL DEFAULT 'pending',
  error TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS captures(
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  channel TEXT NOT NULL, raw_payload TEXT, captured_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS contents(
  item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE, title TEXT, text TEXT,
  file_path TEXT, file_name TEXT, mime TEXT, size INTEGER, extract_method TEXT, extract_note TEXT, extracted_at REAL);
CREATE TABLE IF NOT EXISTS enrichments(
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE, version INTEGER NOT NULL,
  model TEXT, summary_short TEXT, category_id INTEGER REFERENCES categories(id), category_confidence REAL,
  tags_json TEXT, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS field_overrides(
  item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE, field TEXT NOT NULL, value TEXT, edited_at REAL NOT NULL,
  PRIMARY KEY(item_id, field));
CREATE TABLE IF NOT EXISTS notes(
  item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE, body_md TEXT, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS review_queue(
  item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE, reason TEXT NOT NULL, candidates_json TEXT, resolved_at REAL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, start_at REAL NOT NULL, end_at REAL NOT NULL, all_day INTEGER NOT NULL DEFAULT 0,
  tz TEXT, location TEXT, note_md TEXT, provider TEXT NOT NULL DEFAULT 'local', calendar_id TEXT, external_id TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL, deleted_at REAL);
CREATE INDEX IF NOT EXISTS events_start ON events(start_at);
CREATE TABLE IF NOT EXISTS proposals(
  id INTEGER PRIMARY KEY, action TEXT NOT NULL, payload_json TEXT NOT NULL, item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
  dedupe_key TEXT UNIQUE, status TEXT NOT NULL DEFAULT 'pending', created_at REAL NOT NULL, resolved_at REAL);
-- 색인: item_view가 자료마다 최신 정리 결과를 찾으므로 enrichments(item_id)가 없으면 자료 수의 제곱으로 느려짐
CREATE INDEX IF NOT EXISTS enrichments_item ON enrichments(item_id, version);
CREATE INDEX IF NOT EXISTS captures_item ON captures(item_id);
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(title, body, summary, tags, note, path, item_id UNINDEXED, tokenize='trigram');
CREATE VIEW IF NOT EXISTS item_view AS
SELECT i.id, i.kind, i.source_url, i.private, i.extract_state, i.ai_state, i.index_state, i.error, i.created_at, i.updated_at,
  c.text, c.file_path, c.file_name, c.mime, c.size, c.extract_method, c.extract_note,
  COALESCE(ft.value, NULLIF(c.title, ''), i.source_url, '') AS title,
  e.summary_short AS summary, e.tags_json, e.category_confidence AS confidence, e.model,
  CAST(COALESCE(fc.value, e.category_id) AS INTEGER) AS sub_id,
  n.body_md AS note,
  (SELECT 1 FROM review_queue r WHERE r.item_id = i.id AND r.resolved_at IS NULL) AS needs_review
FROM items i
LEFT JOIN contents c ON c.item_id = i.id
LEFT JOIN enrichments e ON e.id = (SELECT id FROM enrichments WHERE item_id = i.id ORDER BY version DESC LIMIT 1)
LEFT JOIN field_overrides ft ON ft.item_id = i.id AND ft.field = 'title'
LEFT JOIN field_overrides fc ON fc.item_id = i.id AND fc.field = 'category_id'
LEFT JOIN notes n ON n.item_id = i.id;
"""

ITEM_SELECT = """
SELECT v.*, s.name AS sub_name, s.id AS sub_id2, p.name AS cat_name, p.id AS cat_id
FROM item_view v LEFT JOIN categories s ON s.id = v.sub_id LEFT JOIN categories p ON p.id = s.parent_id
"""
# 본문(text) 없이: 지도·목록·브리핑처럼 제목만 쓰는 곳. 본문이 긴 문서 2000개면 본문까지 읽는 데 1.7초·1억 자
LIGHT_COLS = ("v.id, v.kind, v.source_url, v.private, v.extract_state, v.ai_state, v.index_state, v.error, v.created_at, "
              "v.updated_at, NULL AS text, v.file_path, v.file_name, v.mime, v.size, v.extract_method, v.extract_note, v.title, "
              "v.summary, v.tags_json, v.confidence, v.model, v.sub_id, v.note, v.needs_review")
ITEM_SELECT_LIGHT = ITEM_SELECT.replace("v.*", LIGHT_COLS, 1)


class Store:
    def __init__(self, path: str):
        self.path = path
        self.root = os.path.dirname(os.path.abspath(path))   # 데이터 폴더: 원본 파일 경로는 여기 기준 상대 경로로 둠
        self._lock = threading.RLock()
        with self.conn() as db:
            db.executescript(SCHEMA)
            # 예전 DB에 새 칸 붙이기(프로토타입용 간단 이전)
            cols = {r[1] for r in db.execute("PRAGMA table_info(events)")}
            for col, ddl in (("kind", "TEXT NOT NULL DEFAULT 'event'"), ("done_at", "REAL"), ("item_id", "INTEGER"),
                             ("push_id", "TEXT"), ("push_hash", "TEXT"), ("push_state", "TEXT")):   # 아이폰 '스타컴퍼스' 달력에 넣은 사본
                if col not in cols:
                    db.execute(f"ALTER TABLE events ADD COLUMN {col} {ddl}")
            db.execute("CREATE INDEX IF NOT EXISTS events_external ON events(provider, external_id)")   # LMS·아이폰 맞추기
            if not db.execute("SELECT 1 FROM categories LIMIT 1").fetchone():
                for ci, cat in enumerate(DEFAULT_TREE):
                    cid = db.execute("INSERT INTO categories(parent_id, name, sort) VALUES(NULL, ?, ?)", (cat.name, ci)).lastrowid
                    for si, sub in enumerate(cat.subs):
                        db.execute("INSERT INTO categories(parent_id, name, sort) VALUES(?, ?, ?)", (cid, sub.name, si))
            # 대분류 색 번호: 한 번 정하면 그대로(다른 분류를 지워도 색이 밀리지 않게). 예전 DB는 지금 보이는 순서대로
            if "color" not in {r[1] for r in db.execute("PRAGMA table_info(categories)")}:
                db.execute("ALTER TABLE categories ADD COLUMN color INTEGER")
            tops = db.execute("SELECT id, color FROM categories WHERE parent_id IS NULL ORDER BY sort, id").fetchall()
            used = {r["color"] for r in tops if r["color"] is not None}
            for i, r in enumerate(tops):
                if r["color"] is None:
                    col = i if i not in used else next(k for k in range(64) if k not in used)
                    used.add(col)
                    db.execute("UPDATE categories SET color = ? WHERE id = ?", (col, r["id"]))
            # 2글자 낱말 색인: trigram은 3글자부터라 2글자는 본문 전체를 LIKE로 훑었음(자료 2,000개 × 5만 자에 0.1초+).
            # 자료마다 '붙어 있는 두 글자'를 낱말 하나로 바꿔 넣고(겹침 없이) 자료 id만 기억. 내용은 안 둠(content='')
            # 칸 둘: meta(제목·요약·태그·메모·분류) / body(본문). 후보가 많을 때 제목 등에서 맞은 자료를 먼저 남기려고
            self.bigram = sqlite3.sqlite_version_info >= (3, 43)   # contentless_delete는 3.43부터. 없으면 예전처럼 LIKE
            want = "rowid+bigram2" if self.bigram else "rowid"
            redo = []
            # 예전 색인(rowid ≠ 자료 id)·2글자 색인이 없던 DB는 한 번 다시 만듦(표시를 남겨 다음부터는 안 함)
            if not db.execute("SELECT 1 FROM settings WHERE key = 'fts_layout' AND value = ?", (want,)).fetchone():
                db.execute("DELETE FROM items_fts")
                db.execute("DROP TABLE IF EXISTS items_bi")
                redo = [r[0] for r in db.execute("SELECT id FROM items")]
                db.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('fts_layout', ?)", (want,))
            if self.bigram:
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS items_bi USING fts5(meta, body, content='', contentless_delete=1, "
                           "detail='column', tokenize='unicode61')")
            self._fix_paths(db)
        for iid in redo:
            self.reindex(iid)

    def _fix_paths(self, db) -> None:
        """예전 DB의 절대 경로 → 데이터 폴더 기준 상대 경로. 폴더를 옮겨(저장소 이사·데이터 폴더 이사) 옛 경로가 틀려도
        '…/files/…' 뒷부분이 이 폴더에 있으면 그걸로 이음. 이 폴더 밖 파일(나중에 연결 파일)은 그대로 둠."""
        root = os.path.realpath(self.root) + os.sep
        for iid, p in db.execute("SELECT item_id, file_path FROM contents WHERE file_path LIKE '/%'").fetchall():
            rel = None
            if os.path.realpath(p).startswith(root):
                rel = os.path.relpath(os.path.realpath(p), root)
            elif "/files/" in p and os.path.exists(os.path.join(self.root, p[p.rindex("/files/") + 1:])):
                rel = p[p.rindex("/files/") + 1:]
            if rel:
                db.execute("UPDATE contents SET file_path = ? WHERE item_id = ?", (rel, iid))

    def _rel(self, path: str | None) -> str | None:
        if not path or not os.path.isabs(path):
            return path
        root = os.path.realpath(self.root) + os.sep
        real = os.path.realpath(path)
        return os.path.relpath(real, root) if real.startswith(root) else path

    def _abs(self, path: str | None) -> str | None:
        return os.path.join(self.root, path) if path and not os.path.isabs(path) else path

    def _item(self, r: sqlite3.Row) -> dict:
        d = _row(r)
        d["file_path"] = self._abs(d["file_path"])
        return d

    @contextmanager
    def conn(self):
        with self._lock:
            db = sqlite3.connect(self.path, timeout=10)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA journal_mode = WAL")
            try:
                yield db
                db.commit()
            finally:
                db.close()

    # ---- 카테고리 ----
    def tree(self) -> list[dict]:
        with self.conn() as db:
            rows = db.execute("SELECT * FROM categories ORDER BY sort, id").fetchall()
            counts = {r["sub_id"]: r["n"] for r in db.execute("SELECT sub_id, COUNT(*) n FROM item_view GROUP BY sub_id")}
        cats = [dict(id=r["id"], name=r["name"], color=r["color"] or 0, user=r["created_by"] == "user", subs=[])
                for r in rows if r["parent_id"] is None]
        by_id = {c["id"]: c for c in cats}
        for r in rows:
            if r["parent_id"] is not None and r["parent_id"] in by_id:
                by_id[r["parent_id"]]["subs"].append(dict(id=r["id"], name=r["name"], count=counts.get(r["id"], 0)))
        for c in cats:
            c["count"] = sum(s["count"] for s in c["subs"])
        return cats

    def sub_id(self, cat: str, sub: str) -> int:
        with self.conn() as db:
            r = db.execute("SELECT s.id FROM categories s JOIN categories p ON p.id = s.parent_id WHERE p.name = ? AND s.name = ?", (cat, sub)).fetchone()
            if r:
                return r["id"]
            r = db.execute("SELECT s.id FROM categories s JOIN categories p ON p.id = s.parent_id WHERE p.name = ? AND s.name = ?", FALLBACK).fetchone()
            return r["id"]

    def add_category(self, name: str, parent_id: int | None = None) -> dict:
        """사용자가 만든 분류. 대분류면 '모음' 소분류를 같이 만듦(자료는 소분류에 들어가니까)."""
        name = " ".join((name or "").split())
        if not name or len(name) > 20:
            raise ValueError("이름은 1~20자로 써 주세요")
        with self.conn() as db:
            if parent_id is not None and not db.execute("SELECT 1 FROM categories WHERE id = ? AND parent_id IS NULL", (parent_id,)).fetchone():
                raise ValueError("없는 대분류예요")
            dup = db.execute("SELECT 1 FROM categories WHERE name = ? AND parent_id IS ?", (name, parent_id)).fetchone()
            if dup:
                raise ValueError("같은 이름이 이미 있어요")
            if parent_id is None and db.execute("SELECT COUNT(*) FROM categories WHERE parent_id IS NULL").fetchone()[0] >= 12:
                raise ValueError("대분류는 12개까지예요")
            sort = db.execute("SELECT COALESCE(MAX(sort), -1) + 1 FROM categories WHERE parent_id IS ?", (parent_id,)).fetchone()[0]
            color = None
            if parent_id is None:   # 비어 있는 색 중 첫 번째
                used = {r[0] for r in db.execute("SELECT color FROM categories WHERE parent_id IS NULL AND color IS NOT NULL")}
                color = next(k for k in range(64) if k not in used)
            cid = db.execute("INSERT INTO categories(parent_id, name, sort, created_by, color) VALUES(?,?,?,'user',?)",
                             (parent_id, name, sort, color)).lastrowid
            sub = cid
            if parent_id is None:
                sub = db.execute("INSERT INTO categories(parent_id, name, sort, created_by) VALUES(?,?,0,'user')", (cid, "모음")).lastrowid
            cat_name = name if parent_id is None else db.execute("SELECT name FROM categories WHERE id = ?", (parent_id,)).fetchone()[0]
            sub_name = "모음" if parent_id is None else name
        return dict(id=cid, sub_id=sub, cat=cat_name, sub=sub_name, top=parent_id is None)

    def delete_category(self, cid: int, now: float) -> dict:
        """분류 지우기. 자료는 지우지 않고 옮김: 대분류 → '기타 › 모음', 소분류 → 같은 대분류의 '모음'(없으면 첫 소분류).
        '기타 › 모음'(갈 곳 없는 자료가 모이는 곳)과 대분류의 마지막 소분류는 지우지 않음."""
        with self.conn() as db:
            row = db.execute("SELECT * FROM categories WHERE id = ?", (cid,)).fetchone()
            if not row:
                raise ValueError("없는 분류예요")
            fb = db.execute("SELECT s.id, s.parent_id FROM categories s JOIN categories p ON p.id = s.parent_id "
                            "WHERE p.name = ? AND s.name = ?", FALLBACK).fetchone()
            top = row["parent_id"] is None
            if fb and cid in (fb["id"], fb["parent_id"]):
                raise ValueError(f"‘{FALLBACK[0]}’는 갈 곳 없는 자료가 모이는 곳이라 지울 수 없어요")
            if top:
                subs = [r["id"] for r in db.execute("SELECT id FROM categories WHERE parent_id = ?", (cid,))]
                target, to = fb["id"], FALLBACK[0]
            else:
                sib = db.execute("SELECT id, name FROM categories WHERE parent_id = ? AND id != ? ORDER BY sort, id",
                                 (row["parent_id"], cid)).fetchall()
                if not sib:
                    raise ValueError("마지막 소분류는 지울 수 없어요. 대분류를 지워 주세요")
                dest = next((r for r in sib if r["name"] == "모음"), sib[0])
                parent = db.execute("SELECT name FROM categories WHERE id = ?", (row["parent_id"],)).fetchone()["name"]
                subs, target, to = [cid], dest["id"], f"{parent} › {dest['name']}"
            target_cat = db.execute("SELECT parent_id FROM categories WHERE id = ?", (target,)).fetchone()["parent_id"]
            gone = subs + ([cid] if top else [])
            qs = ",".join("?" * len(gone))
            sq = ",".join("?" * len(subs)) or "NULL"
            moved = [r["id"] for r in db.execute(f"SELECT id FROM item_view WHERE sub_id IN ({sq})", subs)]
            # 되돌리기용 사본: 지우는 분류 줄, 자료들의 예전 분류 지정, 정리 결과의 예전 분류(마지막 한 번만 되돌릴 수 있음)
            mq = ",".join("?" * len(moved)) or "NULL"
            undo = dict(at=now, name=row["name"], top=top, cid=cid, target_sub=target, target_cat=target_cat, moved=moved,
                        cats=[dict(r) for r in db.execute(f"SELECT * FROM categories WHERE id IN ({qs}) ORDER BY parent_id IS NOT NULL, id", gone)],
                        overrides=[dict(r) for r in db.execute(
                            f"SELECT item_id, value, edited_at FROM field_overrides WHERE field = 'category_id' "
                            f"AND (item_id IN ({mq}) OR value IN ({qs}))", (*moved, *(str(g) for g in gone)))],
                        enrich=[[r[0], r[1]] for r in db.execute(f"SELECT id, category_id FROM enrichments WHERE category_id IN ({qs})", gone)])
            db.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('cat_undo', ?)", (json.dumps(undo, ensure_ascii=False),))
            for iid in moved:
                db.execute("INSERT OR REPLACE INTO field_overrides(item_id, field, value, edited_at) VALUES(?, 'category_id', ?, ?)",
                           (iid, str(target), now))
            db.execute(f"UPDATE enrichments SET category_id = ? WHERE category_id IN ({qs})", (target, *gone))
            db.execute(f"DELETE FROM field_overrides WHERE field = 'category_id' AND value IN ({qs})", tuple(str(g) for g in gone))
            pairs = [(row["name"], r["name"]) for r in db.execute(f"SELECT name FROM categories WHERE id IN ({sq})", subs)] if top else \
                [(parent, row["name"])]
            db.execute(f"DELETE FROM categories WHERE id IN ({sq})", subs)
            if top:
                db.execute("DELETE FROM categories WHERE id = ?", (cid,))
        for iid in moved:
            self.reindex(iid)    # 검색 색인의 분류 경로도 바꿈
        return dict(name=row["name"], top=top, moved=len(moved), to=to, pairs=pairs, items=moved,
                    target_sub=target, target_cat=target_cat)   # 화면: 자료가 날아갈 곳

    UNDO_SECONDS = 30 * 60   # 분류 지우기는 30분 안에 마지막 한 번만 되돌림

    def undo_delete_category(self, now: float) -> dict:
        """마지막으로 지운 분류를 되살리고, 옮겨졌던 자료를 원래 분류로 돌려놓음."""
        with self.conn() as db:
            r = db.execute("SELECT value FROM settings WHERE key = 'cat_undo'").fetchone()
            u = json.loads(r["value"]) if r else None
            if not u or now - u["at"] > self.UNDO_SECONDS:
                raise ValueError("되돌릴 게 없어요")
            for c in u["cats"]:
                if db.execute("SELECT 1 FROM categories WHERE id = ? OR (parent_id IS ? AND name = ?)",
                              (c["id"], c["parent_id"], c["name"])).fetchone():
                    raise ValueError(f"‘{c['name']}’ 분류가 다시 생겨서 되돌릴 수 없어요")
            if c0 := next((c for c in u["cats"] if c["parent_id"] is not None and c["parent_id"] not in {x["id"] for x in u["cats"]}), None):
                if not db.execute("SELECT 1 FROM categories WHERE id = ?", (c0["parent_id"],)).fetchone():
                    raise ValueError("위 분류가 지워져서 되돌릴 수 없어요")
            for c in u["cats"]:   # 대분류가 먼저(정렬해 둠)
                cols = list(c)
                db.execute(f"INSERT INTO categories({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [c[k] for k in cols])
            mq = ",".join("?" * len(u["moved"])) or "NULL"
            db.execute(f"DELETE FROM field_overrides WHERE field = 'category_id' AND item_id IN ({mq})", u["moved"])
            for o in u["overrides"]:
                db.execute("INSERT OR REPLACE INTO field_overrides(item_id, field, value, edited_at) VALUES(?, 'category_id', ?, ?)",
                           (o["item_id"], o["value"], o["edited_at"]))
            for eid, cat in u["enrich"]:
                db.execute("UPDATE enrichments SET category_id = ? WHERE id = ?", (cat, eid))
            db.execute("DELETE FROM settings WHERE key = 'cat_undo'")
            by_id = {c["id"]: c for c in u["cats"]}
            if u["top"]:
                pairs = [(by_id[u["cid"]]["name"], c["name"]) for c in u["cats"] if c["parent_id"] is not None]
            else:
                parent = db.execute("SELECT name FROM categories WHERE id = ?", (by_id[u["cid"]]["parent_id"],)).fetchone()["name"]
                pairs = [(parent, by_id[u["cid"]]["name"])]
        for iid in u["moved"]:
            self.reindex(iid)
        mine = set(self.user_subs())
        user = [p for p in pairs if p in mine]
        return dict(name=u["name"], top=u["top"], id=u["cid"], items=u["moved"], pairs=pairs, user_pairs=user,
                    from_sub=u["target_sub"], from_cat=u["target_cat"])

    def can_undo_category(self, now: float) -> str | None:
        """되돌릴 수 있으면 지운 분류 이름."""
        raw = self.get_setting("cat_undo")
        u = json.loads(raw) if raw else None
        return u["name"] if u and now - u["at"] <= self.UNDO_SECONDS else None

    def user_subs(self) -> list[tuple[str, str]]:
        with self.conn() as db:
            return [(r["c"], r["s"]) for r in db.execute(
                """SELECT p.name c, s.name s FROM categories s JOIN categories p ON p.id = s.parent_id
                   WHERE s.created_by = 'user' OR p.created_by = 'user'""")]

    def sub_path(self, sub_id: int) -> tuple[str, str]:
        with self.conn() as db:
            r = db.execute("SELECT p.name c, s.name s FROM categories s JOIN categories p ON p.id = s.parent_id WHERE s.id = ?", (sub_id,)).fetchone()
            return (r["c"], r["s"]) if r else FALLBACK

    # ---- 자료 ----
    def create_item(self, kind: str, now: float, channel: str, raw: str | None = None, source_url: str | None = None, private: bool = False) -> int:
        with self.conn() as db:
            iid = db.execute("INSERT INTO items(kind, source_url, private, created_at, updated_at) VALUES(?,?,?,?,?)",
                             (kind, source_url, int(private), now, now)).lastrowid
            db.execute("INSERT INTO captures(item_id, channel, raw_payload, captured_at) VALUES(?,?,?,?)", (iid, channel, raw, now))
            return iid

    def set_state(self, iid: int, now: float, error: str | None = None, **states: str) -> None:
        cols = ", ".join(f"{k} = ?" for k in states)
        with self.conn() as db:
            db.execute(f"UPDATE items SET {cols}{', ' if cols else ''}error = COALESCE(?, error), updated_at = ? WHERE id = ?",
                       (*states.values(), error, now, iid))

    def save_content(self, iid: int, ex: Extracted, now: float, file_path=None, file_name=None, mime=None, size=None) -> None:
        with self.conn() as db:
            db.execute("""INSERT INTO contents(item_id, title, text, file_path, file_name, mime, size, extract_method, extract_note, extracted_at)
                          VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET title=excluded.title, text=excluded.text,
                          extract_method=excluded.extract_method, extract_note=excluded.extract_note, extracted_at=excluded.extracted_at,
                          file_path=COALESCE(excluded.file_path, file_path), file_name=COALESCE(excluded.file_name, file_name),
                          mime=COALESCE(excluded.mime, mime), size=COALESCE(excluded.size, size)""",
                       (iid, ex.title, ex.text, self._rel(file_path), file_name, mime, size, ex.method, ex.note, now))

    def save_enrichment(self, iid: int, en: Enrichment, now: float, review_reason: str | None = None) -> int:
        sid = self.sub_id(en.category, en.sub)
        with self.conn() as db:
            ver = (db.execute("SELECT MAX(version) v FROM enrichments WHERE item_id = ?", (iid,)).fetchone()["v"] or 0) + 1
            db.execute("""INSERT INTO enrichments(item_id, version, model, summary_short, category_id, category_confidence, tags_json, created_at)
                          VALUES(?,?,?,?,?,?,?,?)""", (iid, ver, en.model, en.summary, sid, en.confidence, json.dumps(en.tags, ensure_ascii=False), now))
            if review_reason:
                db.execute("INSERT OR REPLACE INTO review_queue(item_id, reason, candidates_json, resolved_at) VALUES(?,?,?,NULL)",
                           (iid, review_reason, json.dumps([en.category, en.sub], ensure_ascii=False)))
        return sid

    def set_override(self, iid: int, field: str, value: str, now: float) -> None:
        with self.conn() as db:
            db.execute("INSERT OR REPLACE INTO field_overrides(item_id, field, value, edited_at) VALUES(?,?,?,?)", (iid, field, value, now))
            if field == "category_id":
                db.execute("UPDATE review_queue SET resolved_at = ? WHERE item_id = ?", (now, iid))

    def resolve_review(self, iid: int, now: float) -> None:
        with self.conn() as db:
            db.execute("UPDATE review_queue SET resolved_at = ? WHERE item_id = ?", (now, iid))

    def set_note(self, iid: int, body: str, now: float) -> None:
        with self.conn() as db:
            db.execute("INSERT OR REPLACE INTO notes(item_id, body_md, updated_at) VALUES(?,?,?)", (iid, body, now))

    def delete(self, iid: int) -> str | None:
        with self.conn() as db:
            r = db.execute("SELECT file_path FROM contents WHERE item_id = ?", (iid,)).fetchone()
            db.execute("DELETE FROM items_fts WHERE rowid = ?", (iid,))
            if self.bigram:
                db.execute("DELETE FROM items_bi WHERE rowid = ?", (iid,))
            db.execute("DELETE FROM items WHERE id = ?", (iid,))
            return self._abs(r["file_path"]) if r else None

    def get(self, iid: int) -> dict | None:
        with self.conn() as db:
            r = db.execute(ITEM_SELECT + " WHERE v.id = ?", (iid,)).fetchone()
            return self._item(r) if r else None

    def list(self, limit: int = 60, sub_id: int | None = None, cat_id: int | None = None, review: bool = False,
             ids: Iterable[int] | None = None, light: bool = False, body_chars: int | None = None) -> list[dict]:
        """light=True면 본문(text)은 None으로, body_chars를 주면 본문 앞 그만큼만(제목·요약·메모 등은 그대로)."""
        where, args = [], []
        if sub_id is not None:
            where.append("v.sub_id = ?"); args.append(sub_id)
        if cat_id is not None:
            where.append("p.id = ?"); args.append(cat_id)
        if review:
            where.append("v.needs_review = 1")
        if ids is not None:
            ids = list(ids)
            if not ids:
                return []
            where.append(f"v.id IN ({','.join('?' * len(ids))})"); args.extend(ids)
        base = ITEM_SELECT_LIGHT if light or body_chars else ITEM_SELECT
        sql = base + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY v.created_at DESC, v.id DESC LIMIT ?"
        with self.conn() as db:
            rows = [self._item(r) for r in db.execute(sql, (*args, limit))]
            if body_chars and not light and rows:
                # 본문 앞부분은 고른 자료만 따로 읽음: 정렬·LIMIT 전에 후보 전체의 본문을 읽으면(2,000개 × 5만 자) 0.7초
                ids_ = [r["id"] for r in rows]
                head = dict(db.execute(f"SELECT item_id, substr(text, 1, ?) FROM contents WHERE item_id IN ({','.join('?' * len(ids_))})",
                                       (body_chars, *ids_)))
                for r in rows:
                    r["text"] = head.get(r["id"])
            return rows

    def counts(self) -> dict:
        with self.conn() as db:
            return dict(
                total=db.execute("SELECT COUNT(*) FROM items").fetchone()[0],
                review=db.execute("SELECT COUNT(*) FROM review_queue WHERE resolved_at IS NULL").fetchone()[0],
                working=db.execute("SELECT COUNT(*) FROM items WHERE 'pending' IN (extract_state, ai_state, index_state)").fetchone()[0])

    def unfinished(self) -> list[int]:
        with self.conn() as db:
            return [r[0] for r in db.execute("SELECT id FROM items WHERE 'pending' IN (extract_state, ai_state, index_state) ORDER BY id")]

    # ---- 일정 (provider='local'. iCloud는 2단계에 같은 모양으로) ----
    def add_event(self, title: str, start: float, end: float, all_day: bool, now: float, note: str = "",
                  kind: str = "event", provider: str = "local", external_id: str | None = None, item_id: int | None = None,
                  calendar_id: str | None = None) -> int:
        with self.conn() as db:
            return db.execute("""INSERT INTO events(title, start_at, end_at, all_day, tz, note_md, kind, provider, external_id, item_id,
                                 calendar_id, created_at, updated_at) VALUES(?,?,?,?,'Asia/Seoul',?,?,?,?,?,?,?,?)""",
                              (title, start, end, int(all_day), note, kind, provider, external_id, item_id, calendar_id, now, now)).lastrowid

    def event_by_external(self, provider: str, external_id: str) -> dict | None:
        with self.conn() as db:
            r = db.execute("SELECT * FROM events WHERE provider = ? AND external_id = ?", (provider, external_id)).fetchone()
            return dict(r) if r else None

    def deadlines(self, a: float, b: float, include_done: bool = False) -> list[dict]:
        with self.conn() as db:
            q = "SELECT * FROM events WHERE deleted_at IS NULL AND kind = 'deadline' AND start_at >= ? AND start_at < ?"
            if not include_done:
                q += " AND done_at IS NULL"
            return [dict(r) for r in db.execute(q + " ORDER BY start_at", (a, b))]

    # ---- 제안(승인 대기, SRS proposals) ----
    def add_proposal(self, action: str, payload: dict, now: float, item_id: int | None = None, dedupe_key: str | None = None) -> int | None:
        with self.conn() as db:
            try:
                return db.execute("INSERT INTO proposals(action, payload_json, item_id, dedupe_key, created_at) VALUES(?,?,?,?,?)",
                                  (action, json.dumps(payload, ensure_ascii=False), item_id, dedupe_key, now)).lastrowid
            except sqlite3.IntegrityError:
                return None   # 같은 제안은 한 번만

    def proposals(self, status: str = "pending") -> list[dict]:
        with self.conn() as db:
            out = []
            for r in db.execute("SELECT * FROM proposals WHERE status = ? ORDER BY id", (status,)):
                d = dict(r); d["payload"] = json.loads(d.pop("payload_json")); out.append(d)
            return out

    def get_proposal(self, pid: int) -> dict | None:
        with self.conn() as db:
            r = db.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone()
            if not r:
                return None
            d = dict(r); d["payload"] = json.loads(d.pop("payload_json")); return d

    def resolve_proposal(self, pid: int, status: str, now: float) -> None:
        with self.conn() as db:
            db.execute("UPDATE proposals SET status = ?, resolved_at = ? WHERE id = ?", (status, now, pid))

    def update_event(self, eid: int, now: float, **f) -> None:
        cols = ", ".join(f"{k} = ?" for k in f)
        with self.conn() as db:
            db.execute(f"UPDATE events SET {cols}, updated_at = ? WHERE id = ?", (*f.values(), now, eid))

    def delete_event(self, eid: int, now: float) -> None:
        with self.conn() as db:
            db.execute("UPDATE events SET deleted_at = ? WHERE id = ?", (now, eid))

    def get_event(self, eid: int) -> dict | None:
        with self.conn() as db:
            r = db.execute("SELECT * FROM events WHERE id = ? AND deleted_at IS NULL", (eid,)).fetchone()
            return dict(r) if r else None

    def events_between(self, a: float, b: float) -> list[dict]:
        with self.conn() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM events WHERE deleted_at IS NULL AND start_at < ? AND end_at > ? ORDER BY all_day DESC, start_at", (b, a))]

    # ---- 설정 ----
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self.conn() as db:
            r = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return r["value"] if r else default

    def set_setting(self, key: str, value: str) -> None:
        with self.conn() as db:
            db.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (key, value))

    def backdate(self, iid: int, ts: float) -> None:
        """예시 자료용: 저장 시각을 과거로."""
        with self.conn() as db:
            db.execute("UPDATE items SET created_at = ?, updated_at = ? WHERE id = ?", (ts, ts, iid))
            db.execute("UPDATE captures SET captured_at = ? WHERE item_id = ?", (ts, iid))

    # ---- 색인 ----
    def reindex(self, iid: int) -> None:
        it = self.get(iid)
        if not it:
            return
        with self.conn() as db:
            # rowid = 자료 id: 지우기·바꾸기가 색인 한 줄만 건드림(item_id 칸으로 찾으면 색인 전체를 훑어 자료가 많을수록 느려짐)
            fields = (it["title"], it["text"] or "", it["summary"] or "", " ".join(it["tags"]), it["note"] or "",
                      f'{it["cat_name"] or ""} {it["sub_name"] or ""}')
            db.execute("DELETE FROM items_fts WHERE rowid = ?", (iid,))
            db.execute("INSERT INTO items_fts(rowid, title, body, summary, tags, note, path, item_id) VALUES(?,?,?,?,?,?,?,?)",
                       (iid, *fields, iid))
            if self.bigram:
                db.execute("DELETE FROM items_bi WHERE rowid = ?", (iid,))
                meta = " ".join(bigram_tokens(" ".join(fields[i] for i in (0, 2, 3, 4, 5))))
                db.execute("INSERT INTO items_bi(rowid, meta, body) VALUES(?, ?, ?)", (iid, meta, " ".join(bigram_tokens(fields[1]))))

    def fts_ids(self, term: str, meta_only: bool = False) -> set[int]:
        """3글자 이상은 FTS5(trigram), 띄어쓰기 없는 2글자는 2글자 색인, 그 밖(1글자 등)은 LIKE.
        meta_only=True면 본문 말고 제목·요약·태그·메모·분류에서 맞은 자료만."""
        with self.conn() as db:
            if self.bigram and len(term) == 2 and not any(ch.isspace() for ch in term):
                tok = _gram(_norm(term))
                q = ("meta : " if meta_only else "") + tok
                return {r[0] for r in db.execute("SELECT rowid FROM items_bi WHERE items_bi MATCH ?", (q,))}
            if meta_only:
                if len(term) >= 3:
                    q = '{title summary tags note path} : "' + term.replace('"', '""') + '"'
                    return {r[0] for r in db.execute("SELECT rowid FROM items_fts WHERE items_fts MATCH ?", (q,))}
                like = "%" + term.replace("%", r"\%").replace("_", r"\_") + "%"
                return {r[0] for r in db.execute("""SELECT rowid FROM items_fts WHERE title LIKE ?1 ESCAPE '\\' OR summary LIKE ?1 ESCAPE '\\'
                                     OR tags LIKE ?1 ESCAPE '\\' OR note LIKE ?1 ESCAPE '\\' OR path LIKE ?1 ESCAPE '\\'""", (like,))}
            if len(term) >= 3:
                q = '"' + term.replace('"', '""') + '"'
                rows = db.execute("SELECT rowid FROM items_fts WHERE items_fts MATCH ?", (q,))   # rowid = 자료 id(item_id 칸을 읽으면 줄마다 본문까지 읽음)
            else:
                like = "%" + term.replace("%", r"\%").replace("_", r"\_") + "%"
                rows = db.execute("""SELECT item_id FROM items_fts WHERE title LIKE ?1 ESCAPE '\\' OR body LIKE ?1 ESCAPE '\\'
                                     OR summary LIKE ?1 ESCAPE '\\' OR tags LIKE ?1 ESCAPE '\\' OR note LIKE ?1 ESCAPE '\\' OR path LIKE ?1 ESCAPE '\\'""", (like,))
            return {r[0] for r in rows}


def _norm(s: str) -> str:
    """검색과 같은 정규화(NFC + 소문자, services.normalize와 같음)."""
    return unicodedata.normalize("NFC", s or "").lower()


def _gram(pair: str) -> str:
    """두 글자 → 색인 낱말 하나(글자 번호를 16진수로: 문장 부호·대소문자와 상관없이 그대로 맞음)."""
    return f"g{ord(pair[0]):x}x{ord(pair[1]):x}"


def bigram_tokens(text: str) -> set[str]:
    """띄어쓰기로 끊긴 낱말 안에서 붙어 있는 두 글자를 모두(중복 없이). '사례를' → 사례·례를."""
    out = set()
    for w in _norm(text).split():
        for i in range(len(w) - 1):
            out.add(_gram(w[i:i + 2]))
    return out


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["tags"] = json.loads(d.pop("tags_json") or "[]")
    d["working"] = "pending" in (d["extract_state"], d["ai_state"], d["index_state"])
    d["needs_review"] = bool(d["needs_review"])
    d["private"] = bool(d["private"])
    return d
