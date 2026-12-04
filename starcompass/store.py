"""SQLite 저장소 + FTS5 색인 (SRS §5의 일부만, 이름은 맞춤)."""
from __future__ import annotations

import json
import os
import re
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
-- 이력(FR-E4): 한 동작 = op 하나, 칸 하나의 바뀐 값 = history 한 줄. 되돌리기는 op 단위(되돌리기도 새 op)
CREATE TABLE IF NOT EXISTS ops(
  id INTEGER PRIMARY KEY, actor TEXT NOT NULL, kind TEXT NOT NULL, summary TEXT, meta_json TEXT, proposal_id INTEGER,
  auto_rule_id INTEGER, reverts_op_id INTEGER, reverted_by_op_id INTEGER, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS history(
  id INTEGER PRIMARY KEY, op_id INTEGER NOT NULL REFERENCES ops(id), entity TEXT NOT NULL, entity_id INTEGER NOT NULL,
  field TEXT NOT NULL, before TEXT, after TEXT, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS history_op ON history(op_id);
CREATE INDEX IF NOT EXISTS history_entity ON history(entity, entity_id);
-- Claude 호출 기록(AI-9): 예산(AI-15)·사용량 화면의 바탕. 내용은 남기지 않음
CREATE TABLE IF NOT EXISTS ai_calls(
  id INTEGER PRIMARY KEY, task TEXT NOT NULL, model TEXT, lane TEXT NOT NULL DEFAULT 'bg', at REAL NOT NULL, sec REAL,
  input_tokens INTEGER, output_tokens INTEGER, cache_read INTEGER, cost_usd REAL, ok INTEGER NOT NULL DEFAULT 1, error_kind TEXT);
CREATE INDEX IF NOT EXISTS ai_calls_at ON ai_calls(at);
-- 자동 허용(FR-G7~9): (누가 제안했나 × 무엇을) 규칙. 끌 때까지 유지
CREATE TABLE IF NOT EXISTS auto_rules(
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, action TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
  use_count INTEGER NOT NULL DEFAULT 0, last_used_at REAL, created_at REAL NOT NULL, UNIQUE(source, action));
-- 예약 작업 실행 기록(FR-M8): 정해진 시각 일은 예정 시각(slot)마다 한 줄, 주기 일은 slot='interval' 한 줄을 고쳐 씀
CREATE TABLE IF NOT EXISTS schedule_runs(
  id INTEGER PRIMARY KEY, job TEXT NOT NULL, slot TEXT NOT NULL, status TEXT NOT NULL, started_at REAL NOT NULL,
  finished_at REAL, note TEXT, UNIQUE(job, slot));
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(title, body, summary, tags, note, path, item_id UNINDEXED, tokenize='trigram');
"""

VIEW = """
CREATE VIEW item_view AS
SELECT i.id, i.kind, i.source_url, i.private, i.extract_state, i.ai_state, i.index_state, i.error, i.created_at, i.updated_at, i.has_secret,
  c.text, c.file_path, c.file_name, c.mime, c.size, c.extract_method, c.extract_note, c.locs_json,
  COALESCE(ft.value, NULLIF(c.title, ''), i.source_url, '') AS title,
  COALESCE(fs.value, e.summary_short) AS summary, COALESCE(fg.value, e.tags_json) AS tags_json, e.category_confidence AS confidence, e.model,
  e.summary_long, e.phrases_json, e.item_type, e.lang, CASE WHEN fv.value = '1' THEN NULL ELSE e.stale END AS stale, e.has_code,
  e.alts_json, e.new_sub,
  CAST(COALESCE(fc.value, e.category_id) AS INTEGER) AS sub_id,
  n.body_md AS note,
  (SELECT 1 FROM review_queue r WHERE r.item_id = i.id AND r.resolved_at IS NULL) AS needs_review
FROM items i
LEFT JOIN contents c ON c.item_id = i.id
LEFT JOIN enrichments e ON e.id = (SELECT id FROM enrichments WHERE item_id = i.id ORDER BY version DESC LIMIT 1)
LEFT JOIN field_overrides ft ON ft.item_id = i.id AND ft.field = 'title'
LEFT JOIN field_overrides fc ON fc.item_id = i.id AND fc.field = 'category_id'
LEFT JOIN field_overrides fs ON fs.item_id = i.id AND fs.field = 'summary'
LEFT JOIN field_overrides fg ON fg.item_id = i.id AND fg.field = 'tags'
LEFT JOIN field_overrides fv ON fv.item_id = i.id AND fv.field = 'stale_ok'
LEFT JOIN notes n ON n.item_id = i.id
WHERE i.deleted_at IS NULL;
"""
# Claude 정리(M1)로 늘어난 칸: 예전 DB에 붙임
ENRICH_COLS = (("summary_long", "TEXT"), ("phrases_json", "TEXT"), ("item_type", "TEXT"), ("lang", "TEXT"), ("stale", "TEXT"),
               ("has_code", "INTEGER"), ("alts_json", "TEXT"), ("new_sub", "TEXT"), ("review_reason", "TEXT"), ("input_chars", "INTEGER"))

ITEM_SELECT = """
SELECT v.*, s.name AS sub_name, s.id AS sub_id2, p.name AS cat_name, p.id AS cat_id
FROM item_view v LEFT JOIN categories s ON s.id = v.sub_id LEFT JOIN categories p ON p.id = s.parent_id
"""
# 본문(text) 없이: 지도·목록·브리핑처럼 제목만 쓰는 곳. 본문이 긴 문서 2000개면 본문까지 읽는 데 1.7초·1억 자
LIGHT_COLS = ("v.id, v.kind, v.source_url, v.private, v.extract_state, v.ai_state, v.index_state, v.error, v.created_at, "
              "v.updated_at, v.has_secret, NULL AS text, v.file_path, v.file_name, v.mime, v.size, v.extract_method, v.extract_note, v.locs_json, v.title, "
              "v.summary, v.tags_json, v.confidence, v.model, v.summary_long, v.phrases_json, v.item_type, v.lang, v.stale, v.has_code, "
              "v.alts_json, v.new_sub, v.sub_id, v.note, v.needs_review")
ITEM_SELECT_LIGHT = ITEM_SELECT.replace("v.*", LIGHT_COLS, 1)


# 이력에 남기는 칸: 사용자에게 뜻이 있는 것만(아이폰 사본 표시·updated_at 같은 살림 칸은 뺌)
TRACKED = {
    "events": ("events", ("title", "start_at", "end_at", "all_day", "location", "note_md", "kind", "item_id", "deleted_at", "done_at")),
    "categories": ("categories", ("parent_id", "name", "sort", "created_by", "color", "hint", "about")),
    "enrichments": ("enrichments", ("category_id", "summary_short")),   # 한 줄 요약 짧게(shorten.py)도 op 하나로 되돌림
    "proposals": ("proposals", ("status", "resolved_at")),
    "items": ("items", ("private", "deleted_at")),
    # 곡 카드(music.py가 표를 만듦): 승인으로 만든 카드·붙인 자료는 op 하나로 되돌림
    "collections": ("collections", ("type", "title", "note_md", "song_key", "created_at", "deleted_at", "sub_id", "own_sub")),
    "collection_members": ("collection_members", ("collection_id", "item_id", "role", "version_label", "added_at")),
}
SPECIAL = {   # 자료 id로 찾는 칸: (표, 자료 칸, 값 칸)
    "override": ("field_overrides", "item_id", "value"),
    "note": ("notes", "item_id", "body_md"),
    "review": ("review_queue", "item_id", "resolved_at"),
}


class _Absent:
    """줄이 없음(값이 None인 것과 다름)."""
    def __repr__(self):
        return "ABSENT"


ABSENT = _Absent()


class OpConflict(ValueError):
    """되돌리려는 칸을 그 뒤 다른 일이 또 바꿈."""
    def __init__(self, labels: list[str]):
        self.labels = labels
        super().__init__("그 뒤에 또 바뀐 곳이 있어 되돌리지 않았어요: " + ", ".join(dict.fromkeys(labels)))


def _enc(v):
    return None if v is ABSENT else json.dumps(v, ensure_ascii=False)


def _dec(s):
    return ABSENT if s is None else json.loads(s)


def _same(a, b) -> bool:
    return (a is ABSENT and b is ABSENT) or (a is not ABSENT and b is not ABSENT and a == b)


FIELD_LABEL = {"title": "제목", "category_id": "분류", "body": "메모", "resolved_at": "확인", "start_at": "시각", "end_at": "끝 시각",
               "note_md": "메모", "deleted_at": "지움", "done_at": "끝냄", "status": "상태", "name": "이름"}


def _label(db, r) -> str:
    ent, eid, f = r["entity"], r["entity_id"], r["field"]
    what = FIELD_LABEL.get(f, f)
    if ent in SPECIAL:
        t = db.execute("SELECT title FROM item_view WHERE id = ?", (eid,)).fetchone()
        return f"‘{(t[0] if t else str(eid))[:30]}’ {what}"
    if ent == "events":
        t = db.execute("SELECT title FROM events WHERE id = ?", (eid,)).fetchone()
        return f"일정 ‘{(t[0] if t else str(eid))[:30]}’" + ("" if f == "*" else f" {what}")
    if ent in ("collections", "collection_members"):
        cid = eid if ent == "collections" else (db.execute("SELECT collection_id FROM collection_members WHERE id = ?", (eid,)).fetchone() or [None])[0]
        t = db.execute("SELECT title FROM collections WHERE id = ?", (cid,)).fetchone() if cid else None
        return f"곡 카드 ‘{(t[0] if t else str(eid))[:30]}’"
    if ent == "categories":
        d = _dec(r["before"]) if r["before"] else _dec(r["after"])
        if not isinstance(d, dict):
            return f"분류 {eid}"
        p = db.execute("SELECT name FROM categories WHERE id = ?", (d["parent_id"],)).fetchone() if d["parent_id"] else None
        return f"분류 ‘{p[0] + ' › ' if p else ''}{d['name']}’"
    return f"{ent} {eid} {what}"


class Store:
    def __init__(self, path: str):
        self.path = path
        self.root = os.path.dirname(os.path.abspath(path))   # 데이터 폴더: 원본 파일 경로는 여기 기준 상대 경로로 둠
        self._lock = threading.RLock()
        self._local = threading.local()     # 지금 스레드에서 진행 중인 op(이력 묶음)
        with self.conn() as db:
            db.executescript(SCHEMA)
            # 예전 DB에 새 칸 붙이기(프로토타입용 간단 이전)
            cols = {r[1] for r in db.execute("PRAGMA table_info(events)")}
            for col, ddl in (("kind", "TEXT NOT NULL DEFAULT 'event'"), ("done_at", "REAL"), ("item_id", "INTEGER"),
                             ("push_id", "TEXT"), ("push_hash", "TEXT"), ("push_state", "TEXT")):   # 아이폰 '스타컴퍼스' 달력에 넣은 사본
                if col not in cols:
                    db.execute(f"ALTER TABLE events ADD COLUMN {col} {ddl}")
            db.execute("CREATE INDEX IF NOT EXISTS events_external ON events(provider, external_id)")   # LMS·아이폰 맞추기
            db.execute("DELETE FROM settings WHERE key = 'cat_undo'")   # 예전 분류 되돌리기 사본(이제 ops 이력으로)
            if "ai_tries" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
                db.execute("ALTER TABLE items ADD COLUMN ai_tries INTEGER NOT NULL DEFAULT 0")   # Claude 정리 실패 횟수
            if "has_secret" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
                db.execute("ALTER TABLE items ADD COLUMN has_secret INTEGER NOT NULL DEFAULT 0")   # 비밀값 같은 부분을 가리고 보냄(AI-18)
            if "source" not in {r[1] for r in db.execute("PRAGMA table_info(proposals)")}:
                db.execute("ALTER TABLE proposals ADD COLUMN source TEXT NOT NULL DEFAULT 'ai'")   # 누가 제안했나
            if "deleted_at" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
                db.execute("ALTER TABLE items ADD COLUMN deleted_at REAL")        # 휴지통(FR-E5): 30일 뒤 정해진 청소가 지움
            if "canonical_url" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
                db.execute("ALTER TABLE items ADD COLUMN canonical_url TEXT")      # 같은 링크 알아보기(FR-C5)
                for iid, url in db.execute("SELECT id, source_url FROM items WHERE source_url IS NOT NULL").fetchall():
                    db.execute("UPDATE items SET canonical_url = ? WHERE id = ?", (canonical_url(url), iid))
            db.execute("CREATE INDEX IF NOT EXISTS items_canon ON items(canonical_url)")
            if "content_hash" not in {r[1] for r in db.execute("PRAGMA table_info(contents)")}:
                db.execute("ALTER TABLE contents ADD COLUMN content_hash TEXT")    # 같은 파일 알아보기(sha256)
            db.execute("CREATE INDEX IF NOT EXISTS contents_hash ON contents(content_hash)")
            if "locs_json" not in {r[1] for r in db.execute("PRAGMA table_info(contents)")}:
                db.execute("ALTER TABLE contents ADD COLUMN locs_json TEXT")   # \f로 나눈 부분의 이름('3쪽'·'슬라이드 5')
            have = {r[1] for r in db.execute("PRAGMA table_info(enrichments)")}
            for col, ddl in ENRICH_COLS:
                if col not in have:
                    db.execute(f"ALTER TABLE enrichments ADD COLUMN {col} {ddl}")
            db.execute("DROP VIEW IF EXISTS item_view")   # 칸이 늘면 다시 만듦(가벼움)
            db.execute(VIEW)
            if not db.execute("SELECT 1 FROM categories LIMIT 1").fetchone():
                for ci, cat in enumerate(DEFAULT_TREE):
                    cid = db.execute("INSERT INTO categories(parent_id, name, sort) VALUES(NULL, ?, ?)", (cat.name, ci)).lastrowid
                    for si, sub in enumerate(cat.subs):
                        db.execute("INSERT INTO categories(parent_id, name, sort) VALUES(?, ?, ?)", (cid, sub.name, si))
            # 대분류 색 번호: 한 번 정하면 그대로(다른 분류를 지워도 색이 밀리지 않게). 예전 DB는 지금 보이는 순서대로
            ccols = {r[1] for r in db.execute("PRAGMA table_info(categories)")}
            if "color" not in ccols:
                db.execute("ALTER TABLE categories ADD COLUMN color INTEGER")
            if "hint" not in ccols:   # 분류 설명(12/03): Claude가 분류를 고를 때 보는 '무엇이 들어가나'·대분류 정리 기준
                db.execute("ALTER TABLE categories ADD COLUMN hint TEXT")
            if "about" not in ccols:   # 소개 카드(12/03): 프로젝트가 무엇인지·진행 단계·다음 할 일·작업 폴더
                db.execute("ALTER TABLE categories ADD COLUMN about TEXT")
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
            except BaseException:
                cur = getattr(self._local, "op", None)
                if cur is not None and cur.get("made_in") is db:   # op 줄도 같이 취소됐으니 다음 변경 때 새로 만듦
                    cur["id"] = None
                raise
            finally:
                db.close()

    # ---- 카테고리 ----
    def tree(self) -> list[dict]:
        with self.conn() as db:
            rows = db.execute("SELECT * FROM categories ORDER BY sort, id").fetchall()
            counts = {r["sub_id"]: r["n"] for r in db.execute("SELECT sub_id, COUNT(*) n FROM item_view GROUP BY sub_id")}
        cats = [dict(id=r["id"], name=r["name"], color=r["color"] or 0, user=r["created_by"] == "user", hint=r["hint"] or "",
                     about=r["about"] or "", subs=[])
                for r in rows if r["parent_id"] is None]
        by_id = {c["id"]: c for c in cats}
        for r in rows:
            if r["parent_id"] is not None and r["parent_id"] in by_id:
                by_id[r["parent_id"]]["subs"].append(dict(id=r["id"], name=r["name"], count=counts.get(r["id"], 0), hint=r["hint"] or "",
                                                          about=r["about"] or ""))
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

    def add_category(self, name: str, parent_id: int | None = None, now: float = 0.0, hint: str = "") -> dict:
        """사용자가 만든 분류. 대분류면 '모음' 소분류를 같이 만듦(자료는 소분류에 들어가니까). hint = 처음부터 붙일 분류 설명."""
        name = " ".join((name or "").split())
        if not name or len(name) > 20:
            raise ValueError("이름은 1~20자로 써 주세요")
        with self.op("user", "category_add", f"분류 만듦: {name}", now=now), self.conn() as db:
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
            cid = self._insert_category(db, parent_id, name, sort, "user", color, " ".join(hint.split())[:80] or None)
            sub = cid
            if parent_id is None:
                sub = self._insert_category(db, cid, "모음", 0, "user", None)
            cat_name = name if parent_id is None else db.execute("SELECT name FROM categories WHERE id = ?", (parent_id,)).fetchone()[0]
            sub_name = "모음" if parent_id is None else name
            self._local.op["meta"] = dict(id=cid, top=parent_id is None)
        return dict(id=cid, sub_id=sub, cat=cat_name, sub=sub_name, top=parent_id is None)

    def _insert_category(self, db, parent_id, name, sort, created_by, color, hint=None) -> int:
        cid = db.execute("INSERT INTO categories(parent_id, name, sort, created_by, color, hint) VALUES(?,?,?,?,?,?)",
                         (parent_id, name, sort, created_by, color, hint)).lastrowid
        self._rec(db, "categories", cid, "*", ABSENT, self._get(db, "categories", cid, "*"))
        return cid

    def delete_category(self, cid: int, now: float, into: int | None = None) -> dict:
        """분류 지우기. 자료는 지우지 않고 옮김: 대분류 → '기타 › 모음', 소분류 → 같은 대분류의 '모음'(없으면 첫 소분류).
        '기타 › 모음'(갈 곳 없는 자료가 모이는 곳)과 대분류의 마지막 소분류는 지우지 않음. 한 op로 남아 한 번에 되돌림."""
        with self.conn() as db:
            row = db.execute("SELECT * FROM categories WHERE id = ?", (cid,)).fetchone()
            if not row:
                raise ValueError("없는 분류예요")
        with self.op("user", "category_delete", f"분류 지움: {row['name']}", now=now) as op, self.conn() as db:
            # into = 합치기(소분류 → 다른 소분류): 자료가 그리로 감
            fb = db.execute("SELECT s.id, s.parent_id FROM categories s JOIN categories p ON p.id = s.parent_id "
                            "WHERE p.name = ? AND s.name = ?", FALLBACK).fetchone()
            top = row["parent_id"] is None
            if fb and cid in (fb["id"], fb["parent_id"]):
                raise ValueError(f"‘{FALLBACK[0]}’는 갈 곳 없는 자료가 모이는 곳이라 지울 수 없어요")
            if top:
                subs = [r["id"] for r in db.execute("SELECT id FROM categories WHERE parent_id = ? ORDER BY sort, id", (cid,))]
                target, to = fb["id"], FALLBACK[0]
            elif into is not None:
                d = db.execute("SELECT s.id, s.name, p.name pn FROM categories s JOIN categories p ON p.id = s.parent_id WHERE s.id = ?",
                               (into,)).fetchone()
                if not d or into == cid:
                    raise ValueError("합칠 소분류가 없어요")
                parent = db.execute("SELECT name FROM categories WHERE id = ?", (row["parent_id"],)).fetchone()["name"]
                subs, target, to = [cid], d["id"], f"{d['pn']} › {d['name']}"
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
            for iid in moved:
                self._change(db, "override", iid, "category_id", str(target))
            for (eid,) in db.execute(f"SELECT id FROM enrichments WHERE category_id IN ({qs})", gone).fetchall():
                self._change(db, "enrichments", eid, "category_id", target)
            for (iid,) in db.execute(f"SELECT item_id FROM field_overrides WHERE field = 'category_id' AND value IN ({qs})",
                                     tuple(str(g) for g in gone)).fetchall():
                self._change(db, "override", iid, "category_id", ABSENT)
            pairs = [(row["name"], r["name"]) for r in db.execute(f"SELECT name FROM categories WHERE id IN ({sq})", subs)] if top else \
                [(parent, row["name"])]
            for sid in subs:
                self._change(db, "categories", sid, "*", ABSENT)
            if top:
                self._change(db, "categories", cid, "*", ABSENT)
            op["meta"] = dict(name=row["name"], top=top, id=cid, items=moved, target_sub=target, target_cat=target_cat)
        for iid in moved:
            self.reindex(iid)    # 검색 색인의 분류 경로도 바꿈
        return dict(name=row["name"], top=top, moved=len(moved), to=to, pairs=pairs, items=moved,
                    target_sub=target, target_cat=target_cat, op_id=op["id"])   # 화면: 자료가 날아갈 곳

    # ---- 분류 손보기(FR-K2): 이름 바꾸기·옮기기·합치기. 모두 op 하나로 되돌림 ----
    def _cat(self, db, cid: int):
        r = db.execute("SELECT * FROM categories WHERE id = ?", (cid,)).fetchone()
        if not r:
            raise ValueError("없는 분류예요")
        return r

    def _is_fallback(self, db, cid: int) -> bool:
        fb = db.execute("SELECT s.id, s.parent_id FROM categories s JOIN categories p ON p.id = s.parent_id "
                        "WHERE p.name = ? AND s.name = ?", FALLBACK).fetchone()
        return bool(fb) and cid in (fb["id"], fb["parent_id"])

    def _items_under(self, db, cid: int) -> list[int]:
        return [r[0] for r in db.execute("""SELECT v.id FROM item_view v JOIN categories s ON s.id = v.sub_id
                                            WHERE s.id = ? OR s.parent_id = ?""", (cid, cid))]

    def rename_category(self, cid: int, name: str, now: float) -> dict:
        name = " ".join((name or "").split())
        if not name or len(name) > 20:
            raise ValueError("이름은 1~20자로 써 주세요")
        with self.conn() as db:
            row = self._cat(db, cid)
        with self.op("user", "category_rename", f"분류 이름: {row['name']} → {name}", now=now) as op, self.conn() as db:
            if self._is_fallback(db, cid):
                raise ValueError(f"‘{FALLBACK[0]} › {FALLBACK[1]}’는 갈 곳 없는 자료가 모이는 곳이라 이름을 못 바꿔요")
            if db.execute("SELECT 1 FROM categories WHERE parent_id IS ? AND name = ? AND id != ?", (row["parent_id"], name, cid)).fetchone():
                raise ValueError("같은 이름이 이미 있어요(합치기를 써 주세요)")
            self._change(db, "categories", cid, "name", name)
            items = self._items_under(db, cid)
            op["meta"] = dict(id=cid, items=items)
        for iid in items:
            self.reindex(iid)        # 색인의 분류 경로
        return dict(id=cid, name=name, op_id=op["id"])

    def set_category_hint(self, cid: int, hint: str, now: float) -> dict:
        """분류 설명(12/03): 소분류는 '무엇이 들어가나'(예: 치매 어르신 돌봄 앱·도어락), 대분류는 정리 기준(예: 소분류 = 프로젝트 이름).
        Claude 정리가 분류 목록과 함께 봄. 빈 글이면 지움. 되돌리기 가능"""
        hint = " ".join((hint or "").split())
        if len(hint) > 80:
            raise ValueError("설명은 80자까지예요")
        with self.conn() as db:
            row = self._cat(db, cid)
        with self.op("user", "category_hint", f"분류 설명: {row['name']}", now=now) as op, self.conn() as db:
            self._change(db, "categories", cid, "hint", hint or None)
            op["meta"] = dict(id=cid)
        return dict(id=cid, hint=hint, op_id=op["id"])

    def set_category_about(self, cid: int, about: str, now: float) -> dict:
        """소개 카드 글(12/03): 소분류를 열면 맨 위에 보임(무엇인지·단계·다음 할 일·폴더). 빈 글이면 지움. 되돌리기 가능"""
        from .about import clean_about
        about = clean_about(about)
        with self.conn() as db:
            row = self._cat(db, cid)
        with self.op("user", "category_about", f"분류 소개: {row['name']}", now=now) as op, self.conn() as db:
            self._change(db, "categories", cid, "about", about or None)
            op["meta"] = dict(id=cid)
        return dict(id=cid, about=about, op_id=op["id"])

    def category_about(self, cid: int) -> str:
        with self.conn() as db:
            r = db.execute("SELECT about FROM categories WHERE id = ?", (cid,)).fetchone()
        return (r["about"] or "") if r else ""

    def hints(self) -> dict[tuple[str, str], str]:
        """분류 설명: (대분류, 소분류) → 설명, 대분류 자체는 (대분류, '')."""
        out = {}
        for c in self.tree():
            if c["hint"]:
                out[(c["name"], "")] = c["hint"]
            for sb in c["subs"]:
                if sb["hint"]:
                    out[(c["name"], sb["name"])] = sb["hint"]
        return out

    def place_category(self, cid: int, pos: int, now: float) -> dict:
        """분류 순서 바꾸기(12/03 사용자: 개발↔생활 자리 바꾸기): 같은 층(대분류끼리·같은 대분류의 소분류끼리)에서 pos번째(0부터)로.
        지도 궤도 순서·목록 순서가 이 순서를 따름. 바뀐 sort만 기록해 op 하나로 되돌림"""
        with self.conn() as db:
            row = self._cat(db, cid)
            sib = [r["id"] for r in db.execute("SELECT id FROM categories WHERE parent_id IS ? ORDER BY sort, id", (row["parent_id"],))]
        sib.remove(cid)
        pos = max(0, min(int(pos), len(sib)))
        sib.insert(pos, cid)
        with self.op("user", "category_order", f"분류 순서: {row['name']} → {pos + 1}번째", now=now) as op, self.conn() as db:
            for k, i in enumerate(sib):
                if db.execute("SELECT sort FROM categories WHERE id = ?", (i,)).fetchone()[0] != k:
                    self._change(db, "categories", i, "sort", k)
            op["meta"] = dict(id=cid, pos=pos)
        return dict(id=cid, pos=pos, op_id=op["id"])

    def move_category(self, cid: int, parent_id: int, now: float) -> dict:
        """소분류를 다른 대분류로(대분류는 옮기지 않음: 2단계를 넘지 않게)."""
        with self.conn() as db:
            row = self._cat(db, cid)
            dest = self._cat(db, parent_id)
        if row["parent_id"] is None:
            raise ValueError("대분류는 옮길 수 없어요(합치기를 써 주세요)")
        if dest["parent_id"] is not None:
            raise ValueError("소분류는 대분류 안으로만 옮겨요")
        with self.op("user", "category_move", f"분류 옮김: {row['name']} → {dest['name']}", now=now) as op, self.conn() as db:
            if self._is_fallback(db, cid):
                raise ValueError("‘기타 › 모음’은 옮길 수 없어요")
            if db.execute("SELECT 1 FROM categories WHERE parent_id = ? AND name = ?", (parent_id, row["name"])).fetchone():
                raise ValueError(f"‘{dest['name']}’ 안에 같은 이름이 있어요(합치기를 써 주세요)")
            if not db.execute("SELECT 1 FROM categories WHERE parent_id = ? AND id != ?", (row["parent_id"], cid)).fetchone():
                raise ValueError("대분류의 마지막 소분류라 옮길 수 없어요")
            self._change(db, "categories", cid, "parent_id", parent_id)
            items = self._items_under(db, cid)
            op["meta"] = dict(id=cid, items=items)
        for iid in items:
            self.reindex(iid)
        return dict(id=cid, parent_id=parent_id, op_id=op["id"])

    def merge_category(self, cid: int, into: int, now: float) -> dict:
        """합치기: 소분류 → 소분류(자료를 옮기고 지움), 대분류 → 대분류(소분류를 옮기되 같은 이름은 합침). op 하나."""
        with self.conn() as db:
            a, b = self._cat(db, cid), self._cat(db, into)
            if cid == into:
                raise ValueError("같은 분류예요")
            if (a["parent_id"] is None) != (b["parent_id"] is None):
                raise ValueError("대분류는 대분류끼리, 소분류는 소분류끼리 합쳐요")
            if self._is_fallback(db, cid):
                raise ValueError("‘기타’는 다른 곳에 합칠 수 없어요")
        with self.op("user", "category_merge", f"분류 합침: {a['name']} → {b['name']}", now=now) as op:
            if a["parent_id"] is not None:
                r = self.delete_category(cid, now, into=into)
                moved = r["items"]
            else:
                with self.conn() as db:
                    subs = db.execute("SELECT id, name FROM categories WHERE parent_id = ? ORDER BY sort, id", (cid,)).fetchall()
                    there = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM categories WHERE parent_id = ?", (into,))}
                moved = []
                for s in subs:
                    if s["name"] in there:
                        moved += self.delete_category(s["id"], now, into=there[s["name"]])["items"]
                    else:
                        with self.conn() as db:
                            self._change(db, "categories", s["id"], "parent_id", into)
                            moved += self._items_under(db, s["id"])
                with self.conn() as db:
                    self._change(db, "categories", cid, "*", ABSENT)          # 빈 대분류 지움
            op["kind"] = "category_merge"
            op["meta"] = dict(id=cid, into=into, items=moved)
        for iid in moved:
            self.reindex(iid)
        return dict(id=cid, into=into, moved=len(moved), op_id=op["id"])

    # ---- 한 줄 요약 짧게(shorten.py, 12/04) ----
    def short_summary_targets(self) -> list[dict]:
        """다시 쓸 한 줄 요약(가장 최근 정리 결과). 비공개·휴지통·직접 고친 요약은 뺌."""
        with self.conn() as db:
            rows = db.execute("""SELECT v.id, v.title, e.summary_short AS summary, e.id AS eid FROM item_view v
                JOIN enrichments e ON e.id = (SELECT id FROM enrichments WHERE item_id = v.id ORDER BY version DESC LIMIT 1)
                WHERE v.private = 0 AND COALESCE(e.summary_short, '') != ''
                  AND NOT EXISTS (SELECT 1 FROM field_overrides f WHERE f.item_id = v.id AND f.field = 'summary')
                ORDER BY v.id""").fetchall()
        return [dict(r) for r in rows]

    def set_short_summary(self, eid: int, text: str, expect: str | None = None) -> bool:
        """정리 결과의 한 줄 요약을 바꿈(이력에 남음). 지금 값이 expect와 다르면(그 사이 다시 정리됨) 안 바꿈."""
        with self.conn() as db:
            cur = self._get(db, "enrichments", eid, "summary_short")
            if cur is ABSENT or (expect is not None and cur != expect):
                return False
            self._change(db, "enrichments", eid, "summary_short", text)
        return True

    # ---- 이력(ops·history)과 되돌리기 (FR-E4) ----
    @contextmanager
    def op(self, actor: str, kind: str, summary: str = "", now: float = 0.0, meta: dict | None = None, proposal_id: int | None = None):
        """이 안에서 바뀐 칸은 op 하나로 묶임. 이미 바깥 op 안이면 그 op에 붙음. 바뀐 게 없으면 op도 안 남김.
        DB 연결을 붙잡고 있지 않으므로(바뀌는 순간마다 짧게 씀) 동기화처럼 오래 걸리는 일을 감싸도 화면이 안 멈춤."""
        cur = getattr(self._local, "op", None)
        if cur is not None:
            yield cur
            return
        cur = dict(id=None, actor=actor, kind=kind, summary=summary, at=now, meta=meta, proposal_id=proposal_id)
        self._local.op = cur
        try:
            yield cur
        finally:
            self._local.op = None
            if cur["id"] and cur["meta"] is not None:
                with self.conn() as db:
                    db.execute("UPDATE ops SET meta_json = ?, summary = ? WHERE id = ?",
                               (json.dumps(cur["meta"], ensure_ascii=False), cur["summary"], cur["id"]))

    def _rec(self, db, entity: str, eid: int, field: str, before, after) -> None:
        if before == after:
            return
        cur = getattr(self._local, "op", None)
        if cur is None:   # op 밖에서 바뀌면 그 한 번을 op 하나로
            cur = dict(id=None, actor="user", kind=f"{entity}.{field}", summary="", at=0.0, meta=None, proposal_id=None)
        if cur["id"] is None:
            cur["id"] = db.execute("""INSERT INTO ops(actor, kind, summary, meta_json, proposal_id, reverts_op_id, auto_rule_id, at)
                                      VALUES(?,?,?,?,?,?,?,?)""",
                                   (cur["actor"], cur["kind"], cur["summary"], json.dumps(cur["meta"], ensure_ascii=False) if cur["meta"] else None,
                                    cur["proposal_id"], cur.get("reverts"), cur.get("auto_rule_id"), cur["at"])).lastrowid
            cur["made_in"] = db
        db.execute("INSERT INTO history(op_id, entity, entity_id, field, before, after, at) VALUES(?,?,?,?,?,?,?)",
                   (cur["id"], entity, eid, field, _enc(before), _enc(after), cur["at"]))

    def _get(self, db, entity: str, eid: int, field: str):
        if entity == "content":            # 직접 쓴 문서의 제목·본문(field = 칸 이름)
            r = db.execute(f"SELECT {'title' if field == 'title' else 'text'} FROM contents WHERE item_id = ?", (eid,)).fetchone()
            return r[0] if r else ABSENT
        if entity in SPECIAL:
            table, key, col = SPECIAL[entity]
            extra = " AND field = ?" if entity == "override" else ""
            r = db.execute(f"SELECT {col} FROM {table} WHERE {key} = ?{extra}", (eid, field) if extra else (eid,)).fetchone()
            return r[0] if r else ABSENT
        table, fields = TRACKED[entity]
        if field == "*":
            r = db.execute(f"SELECT id, {', '.join(fields)} FROM {table} WHERE id = ?", (eid,)).fetchone()
            return dict(r) if r else ABSENT
        r = db.execute(f"SELECT {field} FROM {table} WHERE id = ?", (eid,)).fetchone()
        return r[0] if r else ABSENT

    def _set(self, db, entity: str, eid: int, field: str, value, now: float) -> None:
        if entity == "content":
            db.execute(f"UPDATE contents SET {'title' if field == 'title' else 'text'} = ? WHERE item_id = ?", (value, eid))
            return
        if entity == "override":
            if value is ABSENT:
                db.execute("DELETE FROM field_overrides WHERE item_id = ? AND field = ?", (eid, field))
            else:
                db.execute("INSERT OR REPLACE INTO field_overrides(item_id, field, value, edited_at) VALUES(?,?,?,?)", (eid, field, value, now))
        elif entity == "note":
            if value is ABSENT:
                db.execute("DELETE FROM notes WHERE item_id = ?", (eid,))
            else:
                db.execute("INSERT OR REPLACE INTO notes(item_id, body_md, updated_at) VALUES(?,?,?)", (eid, value, now))
        elif entity == "review":
            if value is ABSENT:
                db.execute("DELETE FROM review_queue WHERE item_id = ?", (eid,))
            else:
                db.execute("UPDATE review_queue SET resolved_at = ? WHERE item_id = ?", (value, eid))
        else:
            table, fields = TRACKED[entity]
            if field == "*":
                if value is ABSENT:
                    db.execute(f"DELETE FROM {table} WHERE id = ?", (eid,))
                else:
                    cols = ["id", *fields]
                    extra = ", created_at, updated_at" if table == "events" else ""
                    db.execute(f"INSERT INTO {table}({', '.join(cols)}{extra}) VALUES({', '.join('?' * len(cols))}{', ?, ?' if extra else ''})",
                               (*[value.get(c) for c in cols], *((now, now) if extra else ())))
            else:
                db.execute(f"UPDATE {table} SET {field} = ?{', updated_at = ?' if table == 'events' else ''} WHERE id = ?",
                           (value, now, eid) if table == "events" else (value, eid))

    def _change(self, db, entity: str, eid: int, field: str, value) -> None:
        """칸 하나를 바꾸고 이력에 남김(값이 같으면 아무것도 안 함)."""
        before = self._get(db, entity, eid, field)
        if before == value:
            return
        cur = getattr(self._local, "op", None)
        self._set(db, entity, eid, field, value, cur["at"] if cur else 0.0)
        self._rec(db, entity, eid, field, before, value)

    def revert(self, op_id: int, now: float, actor: str = "user") -> dict:
        """op 하나를 통째로 되돌림. 그 뒤 다른 일이 같은 칸을 또 바꿨으면 덮어쓰지 않고 겹친 칸을 알려 주며 거절."""
        with self.conn() as db:
            o = db.execute("SELECT * FROM ops WHERE id = ?", (op_id,)).fetchone()
            if not o:
                raise ValueError("없는 기록이에요")
            if o["reverted_by_op_id"]:
                raise ValueError("이미 되돌렸어요")
            if o["kind"] == "trash_purge":
                raise ValueError("휴지통에서 영구 삭제한 건 되돌릴 수 없어요")
            rows = db.execute("SELECT * FROM history WHERE op_id = ? ORDER BY id DESC", (op_id,)).fetchall()
            clash = [r for r in rows if not _same(self._get(db, r["entity"], r["entity_id"], r["field"]), _dec(r["after"]))]
            moving = {r["entity_id"] for r in rows if r["entity"] == "override" and r["field"] == "category_id"}   # 이 op가 같이 되돌리는 자료
            enr = {r["entity_id"] for r in rows if r["entity"] == "enrichments"}
            for r in rows:
                if r["entity"] != "categories" or r["field"] != "*":
                    continue
                before = _dec(r["before"])
                if before is ABSENT:   # 만든 분류를 지우는 되돌리기: 그 사이 (이 op 밖의) 자료가 들어갔으면 못 지움
                    inside = {x[0] for x in db.execute("SELECT id FROM item_view WHERE sub_id = ?", (r["entity_id"],))} - moving
                    refs = {x[0] for x in db.execute("SELECT id FROM enrichments WHERE category_id = ?", (r["entity_id"],))} - enr
                    if inside or refs:
                        clash.append(r)
                elif db.execute("SELECT 1 FROM categories WHERE id != ? AND parent_id IS ? AND name = ?",   # 지운 분류를 되살림: 같은 이름이 또 생겼으면
                                (r["entity_id"], before["parent_id"], before["name"])).fetchone():
                    clash.append(r)
            if clash:
                raise OpConflict([_label(db, r) for r in clash])
        meta = json.loads(o["meta_json"]) if o["meta_json"] else {}
        base = meta.get("kind", o["kind"]) if o["kind"] == "revert" else o["kind"]   # 되돌리기를 되돌리면 원래 일의 종류
        touched: set[int] = set()
        with self.op(actor, "revert", f"되돌림: {o['summary'] or o['kind']}", now=now, meta={**meta, "of": op_id, "kind": base}) as cur:
            cur["reverts"] = op_id
            with self.conn() as db:
                for r in rows:
                    before = _dec(r["before"])
                    if r["entity"] == "events" and r["field"] == "*" and before is ABSENT:
                        self._change(db, "events", r["entity_id"], "deleted_at", now)   # 일정은 지운 표시만(아이폰 사본도 지워지게)
                    else:
                        self._change(db, r["entity"], r["entity_id"], r["field"], before)
                    if r["entity"] in ("override", "note", "content"):
                        touched.add(r["entity_id"])
                db.execute("UPDATE ops SET reverted_by_op_id = ? WHERE id = ?", (cur["id"], op_id))
        touched |= set(meta.get("items", []))
        for iid in touched:
            self.reindex(iid)
        return dict(op_id=cur["id"], of=op_id, kind=base, redo=o["kind"] == "revert", meta=meta, items=sorted(touched))

    def ops(self, limit: int = 50, item_id: int | None = None) -> list[dict]:
        """최근 기록(되돌리기 버튼용). item_id를 주면 그 자료의 칸이 바뀐 기록만."""
        with self.conn() as db:
            if item_id is None:
                rows = db.execute("SELECT * FROM ops ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = db.execute("""SELECT DISTINCT o.* FROM ops o JOIN history h ON h.op_id = o.id
                                     WHERE h.entity IN ('override', 'note', 'review', 'items', 'content') AND h.entity_id = ? ORDER BY o.id DESC LIMIT ?""",
                                  (item_id, limit)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["meta"] = json.loads(d.pop("meta_json") or "null")
                d["changes"] = [dict(entity=h["entity"], id=h["entity_id"], field=h["field"], before=_dec(h["before"]), after=_dec(h["after"]))
                                for h in db.execute("SELECT * FROM history WHERE op_id = ? ORDER BY id", (r["id"],))]
                for c in d["changes"]:
                    if c["before"] is ABSENT:
                        c["before"] = None
                    if c["after"] is ABSENT:
                        c["after"] = None
                out.append(d)
            return out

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
            iid = db.execute("INSERT INTO items(kind, source_url, canonical_url, private, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                             (kind, source_url, canonical_url(source_url) if source_url else None, int(private), now, now)).lastrowid
            db.execute("INSERT INTO captures(item_id, channel, raw_payload, captured_at) VALUES(?,?,?,?)", (iid, channel, raw, now))
            return iid

    def set_state(self, iid: int, now: float, error: str | None = None, **states: str) -> None:
        cols = ", ".join(f"{k} = ?" for k in states)
        with self.conn() as db:
            db.execute(f"UPDATE items SET {cols}{', ' if cols else ''}error = COALESCE(?, error), updated_at = ? WHERE id = ?",
                       (*states.values(), error, now, iid))

    def set_doc(self, iid: int, title: str, body: str, now: float) -> None:
        """직접 쓴 문서 고치기(이력에 남아 되돌릴 수 있음). 다시 정리는 부르는 쪽이."""
        with self.op("user", "doc_edit", f"문서 고침: {title[:40]}", now=now), self.conn() as db:
            self._change(db, "content", iid, "title", title)
            self._change(db, "content", iid, "text", body)
            db.execute("UPDATE items SET ai_state = 'pending', updated_at = ? WHERE id = ?", (now, iid))

    def source_urls(self) -> list[str]:
        """휴지통 밖 링크 자료의 주소(출처 사이트 거르기 목록용)."""
        with self.conn() as db:
            return [u for (u,) in db.execute("SELECT source_url FROM item_view WHERE source_url IS NOT NULL AND source_url != ''")]

    def set_has_secret(self, iid: int, on: bool) -> None:
        with self.conn() as db:
            db.execute("UPDATE items SET has_secret = ? WHERE id = ?", (int(on), iid))

    def clear_error(self, iid: int) -> None:
        with self.conn() as db:
            db.execute("UPDATE items SET error = NULL, ai_tries = 0 WHERE id = ?", (iid,))

    def find_same(self, url: str | None = None, content_hash: str | None = None) -> int | None:
        """같은 링크(정규화한 주소) 또는 같은 파일(내용 해시)로 이미 저장한 자료."""
        with self.conn() as db:
            if url:
                r = db.execute("SELECT id FROM items WHERE canonical_url = ? AND deleted_at IS NULL ORDER BY id LIMIT 1", (canonical_url(url),)).fetchone()
            else:
                r = db.execute("""SELECT c.item_id FROM contents c JOIN items i ON i.id = c.item_id
                                  WHERE c.content_hash = ? AND i.deleted_at IS NULL ORDER BY c.item_id LIMIT 1""", (content_hash,)).fetchone()
            return r[0] if r else None

    def add_capture(self, iid: int, now: float, channel: str, raw: str | None = None) -> int:
        """같은 자료를 또 저장: 새 자료 대신 저장 기록만 더함. 몇 번 저장했는지."""
        with self.conn() as db:
            db.execute("INSERT INTO captures(item_id, channel, raw_payload, captured_at) VALUES(?,?,?,?)", (iid, channel, raw, now))
            return db.execute("SELECT COUNT(*) FROM captures WHERE item_id = ?", (iid,)).fetchone()[0]

    def set_hash(self, iid: int, h: str) -> None:
        with self.conn() as db:
            db.execute("UPDATE contents SET content_hash = ? WHERE item_id = ?", (h, iid))

    def set_private(self, iid: int, on: bool, now: float) -> None:
        """나중에 비공개로 바꾸기(D23): 분류는 그 자리에 고정하고 Claude 정리 결과(요약·태그·찾을 말)는 지움.
        다시 풀면 ai_state=pending → 큐가 다시 정리. 비공개 여부와 분류 고정은 이력에 남음(지운 AI 결과는 되살리지 않음)."""
        with self.op("user", "item_private" if on else "item_public", "비공개로 바꿈" if on else "비공개 풂", now=now), self.conn() as db:
            cur = db.execute("SELECT private FROM items WHERE id = ?", (iid,)).fetchone()
            if not cur or bool(cur[0]) == on:
                return
            self._change(db, "items", iid, "private", int(on))
            if on:
                sub = db.execute("SELECT sub_id FROM item_view WHERE id = ?", (iid,)).fetchone()[0]
                if sub is not None:
                    self._change(db, "override", iid, "category_id", str(sub))
                db.execute("DELETE FROM enrichments WHERE item_id = ? AND model NOT LIKE 'rule%' AND model != 'private'", (iid,))
                db.execute("""INSERT INTO enrichments(item_id, version, model, summary_short, category_id, category_confidence, tags_json, created_at)
                              VALUES(?, (SELECT COALESCE(MAX(version), 0) + 1 FROM enrichments WHERE item_id = ?), 'private', '', ?, 0, '[]', ?)""",
                           (iid, iid, sub, now))
                db.execute("UPDATE items SET ai_state = 'skipped', has_secret = 0 WHERE id = ?", (iid,))
            else:
                db.execute("UPDATE items SET ai_state = 'pending', ai_tries = 0 WHERE id = ?", (iid,))
        self.reindex(iid)

    def bump_ai_tries(self, iid: int) -> None:
        with self.conn() as db:
            db.execute("UPDATE items SET ai_tries = ai_tries + 1 WHERE id = ?", (iid,))

    def save_content(self, iid: int, ex: Extracted, now: float, file_path=None, file_name=None, mime=None, size=None) -> None:
        with self.conn() as db:
            db.execute("""INSERT INTO contents(item_id, title, text, file_path, file_name, mime, size, extract_method, extract_note, extracted_at, locs_json)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET title=excluded.title, text=excluded.text,
                          extract_method=excluded.extract_method, extract_note=excluded.extract_note, extracted_at=excluded.extracted_at,
                          locs_json=excluded.locs_json,
                          file_path=COALESCE(excluded.file_path, file_path), file_name=COALESCE(excluded.file_name, file_name),
                          mime=COALESCE(excluded.mime, mime), size=COALESCE(excluded.size, size)""",
                       (iid, ex.title, ex.text, self._rel(file_path), file_name, mime, size, ex.method, ex.note, now,
                        json.dumps(ex.locs, ensure_ascii=False) if ex.locs else None))

    def save_enrichment(self, iid: int, en: Enrichment, now: float, review_reason: str | None = None) -> int:
        """새 정리 결과를 새 버전으로(FR-P2). 사용자가 고친 칸(field_overrides)은 item_view에서 그대로 이김.
        확인 필요면 후보(고른 것 + 다음 후보 2개)와 함께 review_queue에(FR-K5). 이유가 없으면 예전 확인 필요는 풀어 둠."""
        sid = self.sub_id(en.category, en.sub)
        reason = review_reason or en.review
        j = lambda v: json.dumps(v, ensure_ascii=False)   # noqa: E731
        with self.conn() as db:
            ver = (db.execute("SELECT MAX(version) v FROM enrichments WHERE item_id = ?", (iid,)).fetchone()["v"] or 0) + 1
            db.execute("""INSERT INTO enrichments(item_id, version, model, summary_short, category_id, category_confidence, tags_json, created_at,
                          summary_long, phrases_json, item_type, lang, stale, has_code, alts_json, new_sub, review_reason, input_chars)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (iid, ver, en.model, en.summary, sid, en.confidence, j(en.tags), now, en.summary_long or None,
                        j(en.search_phrases) if en.search_phrases else None, en.item_type or None, en.lang or None, en.stale,
                        int(en.has_code), j([list(a) for a in en.alternatives]) if en.alternatives else None, en.new_sub, reason,
                        en.input_chars or None))
            if reason:
                db.execute("INSERT OR REPLACE INTO review_queue(item_id, reason, candidates_json, resolved_at) VALUES(?,?,?,NULL)",
                           (iid, reason, j([[en.category, en.sub], *[list(a) for a in en.alternatives]])))
            elif not db.execute("SELECT 1 FROM field_overrides WHERE item_id = ? AND field = 'category_id'", (iid,)).fetchone():
                db.execute("DELETE FROM review_queue WHERE item_id = ? AND resolved_at IS NULL", (iid,))   # 다시 정리해 확실해짐
        return sid

    def review_info(self, ids: list[int]) -> dict[int, dict]:
        """확인 탭: 자료마다 확인 이유와 후보 분류(고른 것 + 다음 후보, 지금 있는 분류만) [(대, 소, 소분류 id)]."""
        if not ids:
            return {}
        q = ",".join("?" * len(ids))
        with self.conn() as db:
            have = {(r["c"], r["s"]): r["id"] for r in db.execute(
                "SELECT s.id, p.name c, s.name s FROM categories s JOIN categories p ON p.id = s.parent_id")}
            out = {}
            for r in db.execute(f"SELECT item_id, reason, candidates_json FROM review_queue WHERE item_id IN ({q}) AND resolved_at IS NULL", ids):
                raw = json.loads(r["candidates_json"] or "[]")
                pairs = [raw] if raw and isinstance(raw[0], str) else raw          # 예전 모양: [대, 소] 하나
                cands = []
                for p in pairs:
                    sid = have.get(tuple(p)) if isinstance(p, list) and len(p) == 2 else None
                    if sid and sid not in [c[2] for c in cands]:
                        cands.append((p[0], p[1], sid))
                out[r["item_id"]] = dict(reason=r["reason"], cands=cands[:3])
            return out

    def items_with_new_sub(self, cat: str, key: str) -> list[int]:
        """같은 대분류에서 Claude가 같은(비슷한) 새 소분류를 제안한 자료(최신 정리 기준)."""
        with self.conn() as db:
            rows = db.execute("""SELECT v.id, v.new_sub FROM item_view v JOIN categories s ON s.id = v.sub_id JOIN categories p ON p.id = s.parent_id
                                 WHERE v.new_sub IS NOT NULL AND p.name = ?""", (cat,)).fetchall()
        return [r["id"] for r in rows if sub_key(r["new_sub"]) == key]

    def pairs(self) -> list[tuple[str, str]]:
        """(대분류, 소분류) 전부, 화면 순서대로 — Claude에 주는 분류 목록."""
        with self.conn() as db:
            return [(r["c"], r["s"]) for r in db.execute(
                """SELECT p.name c, s.name s FROM categories s JOIN categories p ON p.id = s.parent_id
                   ORDER BY p.sort, p.id, s.sort, s.id""")]

    def top_tags(self, limit: int = 200) -> list[str]:
        """많이 쓰는 태그(자료마다 최신 정리 기준) — 새 태그를 기존 태그에 맞추는 데 씀(FR-P4)."""
        n: dict[str, int] = {}
        with self.conn() as db:
            for (tj,) in db.execute("SELECT tags_json FROM item_view"):
                for t in json.loads(tj or "[]"):
                    n[t] = n.get(t, 0) + 1
        return [t for t, _ in sorted(n.items(), key=lambda x: (-x[1], x[0]))][:limit]

    def set_override(self, iid: int, field: str, value: str, now: float) -> None:
        kind, summary = {"title": ("item_title", f"제목: {value[:40]}"), "category_id": ("item_move", "분류 옮김"),
                         "summary": ("item_summary", "요약 고침"), "tags": ("item_tags", "태그 고침"),
                         "stale_ok": ("item_fresh", "아직 유효")}.get(field, (f"item_{field}", field))
        with self.op("user", kind, summary, now=now), self.conn() as db:
            self._change(db, "override", iid, field, value)
            if field == "category_id":   # 분류를 직접 고르면 '확인 필요'도 끝
                self._resolve(db, iid, now)

    def _resolve(self, db, iid: int, now: float) -> None:
        if self._get(db, "review", iid, "resolved_at") is None:
            self._change(db, "review", iid, "resolved_at", now)

    def resolve_review(self, iid: int, now: float) -> None:
        with self.op("user", "review_ok", "분류 확인", now=now), self.conn() as db:
            self._resolve(db, iid, now)

    def set_note(self, iid: int, body: str, now: float) -> None:
        with self.op("user", "item_note", "메모 고침", now=now), self.conn() as db:
            self._change(db, "note", iid, "body", body)

    def delete(self, iid: int) -> str | None:
        with self.conn() as db:
            r = db.execute("SELECT file_path FROM contents WHERE item_id = ?", (iid,)).fetchone()
            db.execute("DELETE FROM items_fts WHERE rowid = ?", (iid,))
            if self.bigram:
                db.execute("DELETE FROM items_bi WHERE rowid = ?", (iid,))
            db.execute("DELETE FROM items WHERE id = ?", (iid,))
            return self._abs(r["file_path"]) if r else None

    # ---- 휴지통(FR-E5): 지우면 30일 보관, 그동안 검색·지도·목록에서 빠지고 되살릴 수 있음 ----
    TRASH_DAYS = 30

    def trash(self, iid: int, now: float) -> bool:
        with self.op("user", "item_trash", "휴지통으로", now=now), self.conn() as db:
            r = db.execute("SELECT deleted_at FROM items WHERE id = ?", (iid,)).fetchone()
            if not r or r[0] is not None:
                return False
            self._change(db, "items", iid, "deleted_at", now)
            db.execute("DELETE FROM items_fts WHERE rowid = ?", (iid,))
            if self.bigram:
                db.execute("DELETE FROM items_bi WHERE rowid = ?", (iid,))
        return True

    def restore(self, iid: int, now: float) -> bool:
        with self.op("user", "item_restore", "휴지통에서 되살림", now=now), self.conn() as db:
            r = db.execute("SELECT deleted_at FROM items WHERE id = ?", (iid,)).fetchone()
            if not r or r[0] is None:
                return False
            self._change(db, "items", iid, "deleted_at", None)
        self.reindex(iid)
        return True

    def trashed(self, limit: int = 200) -> list[dict]:
        with self.conn() as db:
            return [dict(r) for r in db.execute(
                """SELECT i.id, i.kind, i.deleted_at, i.created_at, COALESCE(ft.value, NULLIF(c.title, ''), i.source_url, '') AS title, c.file_name
                   FROM items i LEFT JOIN contents c ON c.item_id = i.id
                   LEFT JOIN field_overrides ft ON ft.item_id = i.id AND ft.field = 'title'
                   WHERE i.deleted_at IS NOT NULL ORDER BY i.deleted_at DESC LIMIT ?""", (limit,))]

    def example_items(self) -> list[dict]:
        """프로토 때 --seed로 넣은 예시 자료: 저장 기록이 모두 'seed'인 것(다른 입구로도 넣은 적 있으면 실제로 쓴 것이라 뺌)."""
        with self.conn() as db:
            return [dict(r) for r in db.execute(
                """SELECT v.id, v.title, v.kind FROM item_view v
                   WHERE EXISTS (SELECT 1 FROM captures c WHERE c.item_id = v.id AND c.channel = 'seed')
                     AND NOT EXISTS (SELECT 1 FROM captures c WHERE c.item_id = v.id AND c.channel != 'seed')
                   ORDER BY v.id""")]

    def expired_trash(self, now: float) -> list[int]:
        with self.conn() as db:
            return [r[0] for r in db.execute("SELECT id FROM items WHERE deleted_at IS NOT NULL AND deleted_at < ?",
                                             (now - self.TRASH_DAYS * 86400,))]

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
                total=db.execute("SELECT COUNT(*) FROM items WHERE deleted_at IS NULL").fetchone()[0],
                trash=db.execute("SELECT COUNT(*) FROM items WHERE deleted_at IS NOT NULL").fetchone()[0],
                # 휴지통 자료의 확인은 안 셈(확인 탭 목록에도 안 보임). 되살리면 다시 셈
                review=db.execute("""SELECT COUNT(*) FROM review_queue r JOIN items i ON i.id = r.item_id
                                     WHERE r.resolved_at IS NULL AND i.deleted_at IS NULL""").fetchone()[0],
                working=db.execute("SELECT COUNT(*) FROM items WHERE deleted_at IS NULL AND 'pending' IN (extract_state, ai_state, index_state)").fetchone()[0])

    def unfinished(self) -> list[int]:
        with self.conn() as db:
            return [r[0] for r in db.execute("SELECT id FROM items WHERE deleted_at IS NULL AND 'pending' IN (extract_state, ai_state, index_state) ORDER BY id")]

    # ---- 일정 (provider='local'. iCloud는 2단계에 같은 모양으로) ----
    def add_event(self, title: str, start: float, end: float, all_day: bool, now: float, note: str = "",
                  kind: str = "event", provider: str = "local", external_id: str | None = None, item_id: int | None = None,
                  calendar_id: str | None = None) -> int:
        with self.op("user", "event_add", f"일정 만듦: {title[:40]}", now=now), self.conn() as db:
            eid = db.execute("""INSERT INTO events(title, start_at, end_at, all_day, tz, note_md, kind, provider, external_id, item_id,
                                 calendar_id, created_at, updated_at) VALUES(?,?,?,?,'Asia/Seoul',?,?,?,?,?,?,?,?)""",
                             (title, start, end, int(all_day), note, kind, provider, external_id, item_id, calendar_id, now, now)).lastrowid
            self._rec(db, "events", eid, "*", ABSENT, self._get(db, "events", eid, "*"))
            return eid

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
    on_proposal = None      # 제안이 생기면 부름(자동 허용 규칙 보기)

    def add_proposal(self, action: str, payload: dict, now: float, item_id: int | None = None, dedupe_key: str | None = None,
                     source: str = "ai") -> int | None:
        with self.conn() as db:
            try:
                pid = db.execute("INSERT INTO proposals(action, payload_json, item_id, dedupe_key, created_at, source) VALUES(?,?,?,?,?,?)",
                                 (action, json.dumps(payload, ensure_ascii=False), item_id, dedupe_key, now, source)).lastrowid
            except sqlite3.IntegrityError:
                return None   # 같은 제안은 한 번만
        if self.on_proposal:
            self.on_proposal(pid)
        return pid

    # ---- 자동 허용 규칙 ----
    def auto_rule(self, source: str, action: str) -> dict | None:
        with self.conn() as db:
            r = db.execute("SELECT * FROM auto_rules WHERE source = ? AND action = ? AND enabled = 1", (source, action)).fetchone()
            return dict(r) if r else None

    def add_auto_rule(self, source: str, action: str, now: float) -> int:
        with self.conn() as db:
            db.execute("""INSERT INTO auto_rules(source, action, created_at) VALUES(?,?,?)
                          ON CONFLICT(source, action) DO UPDATE SET enabled = 1""", (source, action, now))
            return db.execute("SELECT id FROM auto_rules WHERE source = ? AND action = ?", (source, action)).fetchone()[0]

    def auto_rules(self) -> list[dict]:
        with self.conn() as db:
            return [dict(r) for r in db.execute("SELECT * FROM auto_rules ORDER BY enabled DESC, last_used_at DESC, id")]

    def set_auto_rule(self, rid: int, enabled: bool) -> None:
        with self.conn() as db:
            db.execute("UPDATE auto_rules SET enabled = ? WHERE id = ?", (int(enabled), rid))

    def used_auto_rule(self, rid: int, now: float) -> None:
        with self.conn() as db:
            db.execute("UPDATE auto_rules SET use_count = use_count + 1, last_used_at = ? WHERE id = ?", (now, rid))

    def auto_runs_since(self, since: float) -> int:
        with self.conn() as db:
            return db.execute("SELECT COUNT(*) FROM ops WHERE auto_rule_id IS NOT NULL AND at >= ?", (since,)).fetchone()[0]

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
        with self.op("user", f"proposal_{status}", {"approved": "제안 승인", "dismissed": "제안 거절"}.get(status, status), now=now), self.conn() as db:
            self._change(db, "proposals", pid, "status", status)
            self._change(db, "proposals", pid, "resolved_at", now)

    EVENT_FIELDS = TRACKED["events"][1]

    def update_event(self, eid: int, now: float, **f) -> None:
        """뜻이 있는 칸(제목·시각·메모·끝냄·지움 …)은 이력에 남기고, 아이폰 사본 표시 같은 살림 칸은 그냥 바꿈."""
        keys = set(f)
        kind = "event_done" if keys == {"done_at"} else "event_delete" if keys == {"deleted_at"} else "event_edit"
        with self.conn() as db:
            t = db.execute("SELECT title FROM events WHERE id = ?", (eid,)).fetchone()
        label = {"event_done": "일정 끝냄" if f.get("done_at") else "일정 다시 열기", "event_delete": "일정 지움"}.get(kind, "일정 고침")
        with self.op("user", kind, f"{label}: {(t[0] if t else '')[:40]}", now=now), self.conn() as db:
            for k, v in f.items():
                if k in self.EVENT_FIELDS:
                    self._change(db, "events", eid, k, v)
            plain = {k: v for k, v in f.items() if k not in self.EVENT_FIELDS}
            cols = "".join(f"{k} = ?, " for k in plain)
            db.execute(f"UPDATE events SET {cols}updated_at = ? WHERE id = ?", (*plain.values(), now, eid))

    def delete_event(self, eid: int, now: float) -> None:
        self.update_event(eid, now, deleted_at=now)

    def get_event(self, eid: int) -> dict | None:
        with self.conn() as db:
            r = db.execute("SELECT * FROM events WHERE id = ? AND deleted_at IS NULL", (eid,)).fetchone()
            return dict(r) if r else None

    def events_between(self, a: float, b: float) -> list[dict]:
        with self.conn() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM events WHERE deleted_at IS NULL AND start_at < ? AND end_at > ? ORDER BY all_day DESC, start_at", (b, a))]

    # ---- Claude 호출 기록 ----
    def record_ai_call(self, at: float, task: str, model: str | None = None, lane: str = "bg", sec: float | None = None,
                       usage: dict | None = None, cost: float | None = None, ok: bool = True, error_kind: str | None = None) -> None:
        u = usage or {}
        with self.conn() as db:
            db.execute("""INSERT INTO ai_calls(task, model, lane, at, sec, input_tokens, output_tokens, cache_read, cost_usd, ok, error_kind)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (task, model, lane, at, sec, u.get("input"), u.get("output"), u.get("cache_read"),
                                                            cost, int(ok), error_kind))

    def ai_calls_by_lane(self, since: float) -> dict[str, int]:
        with self.conn() as db:
            return {r[0]: r[1] for r in db.execute("SELECT lane, COUNT(*) FROM ai_calls WHERE at >= ? GROUP BY lane", (since,))}

    def ai_calls_since(self, since: float, lane: str | None = None) -> int:
        with self.conn() as db:
            q, a = "SELECT COUNT(*) FROM ai_calls WHERE at >= ?", [since]
            if lane:
                q += " AND lane = ?"; a.append(lane)
            return db.execute(q, a).fetchone()[0]

    # ---- 예약 작업 기록 ----
    def record_run(self, job: str, slot: str, status: str, started: float, finished: float | None, note: str = "") -> None:
        with self.conn() as db:
            db.execute("""INSERT INTO schedule_runs(job, slot, status, started_at, finished_at, note) VALUES(?,?,?,?,?,?)
                          ON CONFLICT(job, slot) DO UPDATE SET status=excluded.status, started_at=excluded.started_at,
                          finished_at=excluded.finished_at, note=excluded.note""", (job, slot, status, started, finished, note[:300]))
            # 정해진 시각 일의 오래된 줄은 60개까지만
            db.execute("""DELETE FROM schedule_runs WHERE job = ? AND slot != 'interval' AND id NOT IN
                          (SELECT id FROM schedule_runs WHERE job = ? ORDER BY started_at DESC LIMIT 60)""", (job, job))

    def run_at(self, job: str, slot: str) -> dict | None:
        with self.conn() as db:
            r = db.execute("SELECT * FROM schedule_runs WHERE job = ? AND slot = ?", (job, slot)).fetchone()
            return dict(r) if r else None

    def last_run(self, job: str) -> dict | None:
        with self.conn() as db:
            r = db.execute("SELECT * FROM schedule_runs WHERE job = ? ORDER BY started_at DESC, id DESC LIMIT 1", (job,)).fetchone()
            return dict(r) if r else None

    def last_runs(self) -> list[dict]:
        """일마다 가장 최근 줄."""
        with self.conn() as db:
            return [dict(r) for r in db.execute("""SELECT * FROM schedule_runs s WHERE id = (SELECT id FROM schedule_runs
                                                   WHERE job = s.job ORDER BY started_at DESC, id DESC LIMIT 1)""")]

    # ---- 설정 ----
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self.conn() as db:
            r = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return r["value"] if r else default

    def setting_keys(self, prefix: str) -> list[str]:
        """prefix로 시작하는 설정 이름들(최근 것 먼저 — 날짜가 든 이름이면 날짜 거꾸로)."""
        with self.conn() as db:
            return [r["key"] for r in db.execute(
                "SELECT key FROM settings WHERE substr(key, 1, ?) = ? ORDER BY key DESC", (len(prefix), prefix))]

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
            fields = (it["title"], it["text"] or "", it["summary"] or "", " ".join(it["tags"] + it["phrases"]), it["note"] or "",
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


TRACKING = re.compile(r"^(utm_[a-z]+|fbclid|gclid|igshid|igsh|si|mc_cid|mc_eid|ref_src|spm|from)$", re.I)


def canonical_url(url: str) -> str:
    """같은 링크 알아보기: 대소문자·www·끝 / ·#조각·추적 꼬리(utm_*·fbclid·igshid 등)를 무시."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    try:
        s = urlsplit((url or "").strip())
    except ValueError:
        return (url or "").strip()
    host = (s.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if s.port and s.port not in (80, 443):
        host += f":{s.port}"
    q = urlencode(sorted((k, v) for k, v in parse_qsl(s.query, keep_blank_values=True) if not TRACKING.match(k)))
    path = s.path.rstrip("/") or ""
    return urlunsplit(("https" if s.scheme in ("http", "https") else s.scheme.lower(), host, path, q, ""))


def sub_key(name: str) -> str:
    """새 소분류 이름 비교용: 띄어쓰기·기호·대소문자 무시."""
    import re
    return re.sub(r"[\s\-_·./]", "", unicodedata.normalize("NFC", name or "").lower())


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
    d["phrases"] = json.loads(d.pop("phrases_json", None) or "[]")          # 찾을 말
    d["locs"] = json.loads(d.pop("locs_json", None) or "[]")                # 쪽·슬라이드·시트 이름
    d["alternatives"] = [tuple(a) for a in json.loads(d.pop("alts_json", None) or "[]")]
    d["has_code"] = bool(d.get("has_code"))
    d["has_secret"] = bool(d.get("has_secret"))
    d["working"] = "pending" in (d["extract_state"], d["ai_state"], d["index_state"])
    d["needs_review"] = bool(d["needs_review"])
    d["private"] = bool(d["private"])
    return d
