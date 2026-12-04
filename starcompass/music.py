"""음악 작업 파일 연결 + 곡 카드 (PRD §6.9, SRS §6.10, v0.2, 결정 D8).

- **연결**: 로직 프로젝트(.logicx 패키지)는 하나에 40~180MB라 복사하지 않고 위치와 정보만 기억함(items.kind='linked').
  음악 작업 폴더(여러 곳, 하위 3단계)를 1분마다 stat만으로 훑고, Finder 빠른 동작은 /api/link로 경로만 보냄.
- **iCloud에만 있는 파일**(SF_DATALESS): 이름·크기·시각만 기억하고 meta_state='waiting_local'. 내용을 읽으면
  내려받기가 일어나거나(launchd 서버는) OSError라서 정보 읽기·지문·복사는 맥에 내려온 뒤에만. 재생을 누르면 그때 받음.
- **정보 읽기**: 로직은 Alternatives/<번호>/MetaData.plist(템포·키·박자·트랙 수·샘플레이트·녹음 파일)와
  편곡 화면 사진(WindowImage.jpg)의 글자(맥 Vision, Claude 안 씀). 음원은 맥 내장 afinfo, 영상은 mdls(추가 설치 없음).
- **위치 추적**: 경로 + 크기·시각 + 앞뒤 1MB 지문. 없어지면 같은 폴더를 다시 훑은 결과 → Spotlight(이름·크기) 순으로
  다시 찾고, 못 찾으면 missing_since('원본 없음'). macOS 북마크는 Swift 도우미가 더 필요해서 이번엔 안 씀(SRS §6.10에 적음).
- **곡 카드**: 이름 규칙(날짜·번호·확장자 떼기, 로직 프로젝트 폴더 안 파일은 그 폴더의 곡)으로 묶을 후보를 찾고
  항상 제안(proposals: group_song / attach_to_song) → 승인. 규칙으로 못 정한 것만 Claude(haiku)에 한 번 물음(group_files).
- **곡 위성**(12/03): 곡 카드 = '음악 › 곡 제목' 소분류. 묶기를 승인하면 소분류를 만들고(같은 이름이 있으면 그걸 씀) 파일을 그리로
  옮김(한 op). 사용자가 음악 아래 소분류를 먼저 만들면 이름이 맞는 파일을 '넣을까?'로 제안. 제목은 소분류 이름을 따름.
- **작은 음원 보관**: 30MB 이하 mp3·m4a는 맥에 내려와 있을 때만 데이터 폴더 files/music/<id>/에 복사(설정에서 끄기).
"""
from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import plistlib
import re
import shutil
import sqlite3
import stat
import subprocess
import threading
import unicodedata
from dataclasses import dataclass, field
from typing import Callable

from .domain import Enrichment, Extracted

log = logging.getLogger("starcompass.music")

KIND_LINKED = "linked"
PROJECT_EXTS = {".logicx", ".band"}
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".aif", ".aiff"}
VIDEO_EXTS = {".mp4"}
MEDIA_EXTS = AUDIO_EXTS | VIDEO_EXTS
LINK_EXTS = PROJECT_EXTS | MEDIA_EXTS
SKIP_DIRS = {"Audio Files", "Freeze Files", "Undo Data.nosync", "Project File Backups", "Samples", "Sampler Instruments"}
PROJECT_MARK = ".musicapps-project-folder"     # 로직 '프로젝트 폴더'로 저장한 곡 폴더(재/재.logicx + 재/Audio Files/)
MAX_DEPTH = 3
SETTLE = 60                    # 로직이 자동 저장하는 중이면 이만큼 조용해진 뒤 한 번만 처리
KEEP_EXTS = {".mp3", ".m4a"}
KEEP_MAX = 30 * 1024 * 1024
HASH_PART = 1024 * 1024
SF_DATALESS = getattr(stat, "SF_DATALESS", 0x40000000)
MIME = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".aif": "audio/aiff", ".aiff": "audio/aiff",
        ".mp4": "video/mp4", ".logicx": "application/x-logic-project", ".band": "application/x-garageband-project"}
FORMAT = {".logicx": "로직 프로젝트", ".band": "개러지밴드 프로젝트", ".mp4": "영상"}
MUSIC_SUB = ("음악", "곡 작업")
SONG_HINT = "곡 ‘{}’의 녹음·프로젝트·가사·메모"     # 곡 위성 설명: Claude 정리가 가사·메모도 이 위성에 넣게
SUB_MAX = 20                                       # 분류 이름 길이(store.add_category)


# ---------------- 파일 보기 (stat만) ----------------
def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def ext_of(path: str) -> str:
    return os.path.splitext(path.rstrip(os.sep))[1].lower()


def display_name(path: str) -> str:
    """Finder에 보이는 이름: 확장자 떼고, 셸의 ':'는 Finder의 '/'(망각4:4버전 = 망각4/4버전)."""
    base = nfc(os.path.basename(path.rstrip(os.sep)))
    return os.path.splitext(base)[0].replace(":", "/")


def is_package(path: str) -> bool:
    return ext_of(path) in PROJECT_EXTS and os.path.isdir(path)


def _flags(path: str) -> int:
    try:
        return getattr(os.stat(path), "st_flags", 0)
    except OSError:
        return 0


def logic_meta_file(path: str) -> str | None:
    """패키지 안 가장 최근 Alternatives/<번호>/MetaData.plist."""
    alt = os.path.join(path, "Alternatives")
    best, t = None, -1.0
    try:
        for n in os.listdir(alt):
            p = os.path.join(alt, n, "MetaData.plist")
            try:
                m = os.stat(p).st_mtime
            except OSError:
                continue
            if m > t:
                best, t = p, m
    except OSError:
        return None
    return best


def is_local(path: str) -> bool:
    """내용이 맥에 내려와 있나(iCloud에만 있으면 False). 패키지는 정보 파일 기준."""
    if is_package(path):
        if ext_of(path) == ".logicx":
            m = logic_meta_file(path)
            return bool(m) and not (_flags(m) & SF_DATALESS)
        p = os.path.join(path, "projectData")
        return os.path.exists(p) and not (_flags(p) & SF_DATALESS)
    return os.path.isfile(path) and not (_flags(path) & SF_DATALESS)


def fingerprint(path: str) -> tuple[int, float] | None:
    """(크기, 수정 시각) — stat만. 패키지는 안의 ProjectData·MetaData.plist 중 최근 것(패키지 폴더 시각은 잘 안 바뀜)."""
    try:
        if not is_package(path):
            s = os.stat(path)
            return s.st_size, s.st_mtime
        size, mt = 0, os.stat(path).st_mtime
        alt = os.path.join(path, "Alternatives")
        for n in (os.listdir(alt) if os.path.isdir(alt) else []):
            for f in ("ProjectData", "MetaData.plist"):
                try:
                    s = os.stat(os.path.join(alt, n, f))
                except OSError:
                    continue
                size += s.st_size
                mt = max(mt, s.st_mtime)
        for f in ("projectData",):            # 개러지밴드
            try:
                s = os.stat(os.path.join(path, f))
                size += s.st_size
                mt = max(mt, s.st_mtime)
            except OSError:
                pass
        return size, mt
    except OSError:
        return None


def readable(path: str) -> bool:
    """폴더 안을 볼 수 있나. 바탕화면·문서처럼 맥이 지키는 곳은 서버(launchd 파이썬)에 권한이 없으면 못 봄."""
    try:
        with os.scandir(path):
            return True
    except OSError:
        return False


def scan(root: str, max_depth: int = MAX_DEPTH) -> list[str]:
    """지원 형식만(바탕화면처럼 섞인 폴더도 됨). 로직 패키지는 파일 하나로 보고 안으로 안 들어감. 녹음 조각(Audio Files)은 자료로 안 만듦."""
    out: list[str] = []

    def walk(d: str, depth: int) -> None:
        try:
            entries = list(os.scandir(d))
        except OSError:
            return
        for e in entries:
            n = e.name
            if n.startswith("."):
                continue
            ext = os.path.splitext(n)[1].lower()
            try:
                if e.is_dir(follow_symlinks=False):
                    if ext in PROJECT_EXTS:
                        out.append(e.path)
                    elif n not in SKIP_DIRS and depth < max_depth:
                        walk(e.path, depth + 1)
                elif e.is_file(follow_symlinks=False) and ext in MEDIA_EXTS:
                    out.append(e.path)
            except OSError:
                continue

    walk(root, 0)
    return sorted(out)


def quick_hash(path: str) -> str | None:
    """앞뒤 1MB + 크기(맥에 내려와 있을 때만 부름). 패키지는 가장 최근 ProjectData."""
    target = path
    if is_package(path):
        m = logic_meta_file(path)
        target = os.path.join(os.path.dirname(m), "ProjectData") if m else os.path.join(path, "projectData")
    if _flags(target) & SF_DATALESS:          # 안 파일이 iCloud에만 있으면 읽지 않음(내려받기를 일으키지 않게)
        return None
    try:
        size = os.path.getsize(target)
        h = hashlib.sha256(str(size).encode())
        with open(target, "rb") as f:
            h.update(f.read(HASH_PART))
            if size > 2 * HASH_PART:
                f.seek(-HASH_PART, os.SEEK_END)
                h.update(f.read(HASH_PART))
        return h.hexdigest()[:32]
    except OSError:
        return None


def project_folder(path: str, stop: str | None = None) -> str | None:
    """이 파일이 로직 '프로젝트 폴더'(표시 파일 .musicapps-project-folder) 안에 있으면 그 폴더."""
    d = os.path.dirname(path.rstrip(os.sep))
    stop = os.path.realpath(stop) if stop else None
    for _ in range(MAX_DEPTH + 1):
        if os.path.exists(os.path.join(d, PROJECT_MARK)):
            return d
        if not d or d == os.path.dirname(d) or (stop and os.path.realpath(d) == stop):
            return None
        d = os.path.dirname(d)
    return None


# ---------------- 정보 읽기 ----------------
def _run(cmd: list[str], timeout: float = 15) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


@dataclass
class Probe:
    """맥에 내려와 있는 파일만 읽음(부르는 쪽이 is_local로 거름)."""
    run: Callable[[list[str]], str] = _run
    ocr: object | None = None            # VisionOCR.read(path) — 편곡 화면 사진 속 트랙 이름

    def read(self, path: str) -> dict:
        ext = ext_of(path)
        if ext == ".logicx":
            return self.logic(path)
        if ext == ".band":
            return dict(format="개러지밴드 프로젝트")
        if ext in VIDEO_EXTS:
            return self.video(path)
        return self.audio(path)

    def logic(self, path: str) -> dict:
        out: dict = dict(format="로직 프로젝트")
        m = logic_meta_file(path)
        if m:
            try:
                with open(m, "rb") as f:
                    d = plistlib.load(f)
            except Exception:
                d = {}
            if d.get("BeatsPerMinute"):
                out["bpm"] = round(float(d["BeatsPerMinute"]), 2)
            if d.get("SongKey"):
                out["song_key"] = f"{d['SongKey']} {d.get('SongGenderKey', '')}".strip()
            if d.get("SongSignatureNumerator") and d.get("SongSignatureDenominator"):
                out["signature"] = f"{d['SongSignatureNumerator']}/{d['SongSignatureDenominator']}"
            if d.get("NumberOfTracks"):
                out["track_count"] = int(d["NumberOfTracks"])
            if d.get("SampleRate"):
                out["sample_rate"] = int(d["SampleRate"])
            used = [nfc(os.path.basename(a)) for a in d.get("AudioFiles") or []]
            img = os.path.join(os.path.dirname(m), "WindowImage.jpg")
            if self.ocr and os.path.exists(img) and not (_flags(img) & SF_DATALESS):
                try:
                    txt = self.ocr.read(img) or ""
                    names = [ln.strip() for ln in txt.splitlines() if 2 <= len(ln.strip()) <= 40]
                    out["track_names"] = list(dict.fromkeys(names))[:40]
                except Exception:
                    log.warning("편곡 화면 글자 읽기 실패 %s", path, exc_info=True)
        else:
            used = []
        files = set(used)
        for d in (os.path.join(path, "Media", "Audio Files"),       # 이름만 봄(listdir은 내용을 안 받음)
                  os.path.join(os.path.dirname(path), "Audio Files") if os.path.exists(os.path.join(os.path.dirname(path), PROJECT_MARK)) else None):
            if d and os.path.isdir(d):
                files |= {nfc(n) for n in os.listdir(d) if not n.startswith(".")}
        if files:
            out["audio_files"] = sorted(files)
        return out

    def audio(self, path: str) -> dict:
        out: dict = dict(format=ext_of(path).lstrip(".").upper())
        txt = self.run(["afinfo", path])
        m = re.search(r"estimated duration:\s*([\d.]+)", txt)
        if m:
            out["duration_s"] = round(float(m.group(1)), 1)
        m = re.search(r"(\d{4,6}) Hz", txt)
        if m:
            out["sample_rate"] = int(m.group(1))
        return out

    def video(self, path: str) -> dict:
        out: dict = dict(format="영상")
        txt = self.run(["mdls", "-name", "kMDItemDurationSeconds", "-name", "kMDItemPixelWidth", "-name", "kMDItemPixelHeight", path])
        for key, name in (("kMDItemDurationSeconds", "duration_s"), ("kMDItemPixelWidth", "width"), ("kMDItemPixelHeight", "height")):
            m = re.search(rf"{key}\s*=\s*([\d.]+)", txt)
            if m:
                out[name] = round(float(m.group(1)), 1) if name == "duration_s" else int(float(m.group(1)))
        return out


def kind_label(path: str) -> str:
    """자료 종류(제목 아래 칸): 확장자(MP3)와 겹치지 않게."""
    ext = ext_of(path)
    return FORMAT.get(ext) or ("음원" if ext in AUDIO_EXTS else "")


def mmss(sec: float | None) -> str:
    if not sec:
        return ""
    s = int(round(sec))
    return f"{s // 60}:{s % 60:02d}"


def describe(name: str, path: str, meta: dict, local: bool, song: str | None = None) -> tuple[str, str]:
    """(한 줄 요약, 검색용 글). 템포·키·트랙 이름·녹음 파일 이름으로 찾게."""
    fmt = meta.get("format") or FORMAT.get(ext_of(path)) or ext_of(path).lstrip(".").upper()
    bits = [fmt]
    if meta.get("duration_s"):
        bits.append(mmss(meta["duration_s"]))
    if meta.get("bpm"):
        bits.append(f"{meta['bpm']:g} BPM")
    if meta.get("song_key"):
        bits.append(f"{meta['song_key']} 키")
    if meta.get("signature"):
        bits.append(f"{meta['signature']}박자")
    if meta.get("track_count"):
        bits.append(f"트랙 {meta['track_count']}개")
    if not local and not meta.get("duration_s") and not meta.get("bpm"):
        bits.append("iCloud에만 있음")
    summary = " · ".join(bits)
    folder = nfc(os.path.basename(os.path.dirname(path.rstrip(os.sep))))
    lines = [name, summary, f"폴더: {folder}", f"파일: {nfc(os.path.basename(path.rstrip(os.sep)))}"]
    if song:
        lines.append(f"곡: {song}")
    if meta.get("track_names"):
        lines.append("트랙: " + ", ".join(meta["track_names"]))
    if meta.get("audio_files"):
        lines.append("녹음 파일: " + ", ".join(meta["audio_files"][:60]))
    return summary, "\n".join(lines)


# ---------------- 곡 이름 규칙 ----------------
_TAIL = [
    re.compile(r"\s*[\(\[]\s*\d{2}[.\-/]\d{1,2}[.\-/]\d{1,2}\s*[\)\]]\s*$"),   # (26.11.20)
    re.compile(r"[\s_\-]+\d{6}$"),                                           # 땅거미 261124
    re.compile(r"\s*[\(\[]\s*\d{1,3}\s*[\)\]]\s*$"),                         # (9) (1)
    re.compile(r"[\s_\-]*(?:first|take|ver|v|mix|demo|bounce|master)\s*\d*$", re.I),   # _first1
    re.compile(r"[\s_\-]+\d{1,3}$"),                                         # ' 3', '_2'
    re.compile(r"\s*#\s*\d+$"),                                              # 오디오 6#02
]


def song_title(name: str) -> str:
    """곡 제목 후보: 확장자·날짜·번호를 뗀 이름(대소문자는 그대로). 'Heart Attack 3 (1).m4a' → 'Heart Attack'."""
    s = nfc(name).replace(":", "/")
    base, ext = os.path.splitext(s)
    if ext.lower() in LINK_EXTS:
        s = base
    s = s.strip()
    for _ in range(4):
        before = s
        for r in _TAIL:
            t = r.sub("", s).strip()
            if t:
                s = t
        if s == before:
            break
    return " ".join(s.split())


def song_key(name: str) -> str:
    """같은 곡 후보를 찾는 열쇠: 곡 제목 후보를 소문자로. 'Heart Attack 3 (1)' = 'Heart Attack_first2' = 'heart attack'."""
    return song_title(name).lower()


def loose(key: str) -> str:
    """띄어쓰기만 다른 이름도 같은 곡: '구인류의사랑' = '구인류의 사랑'."""
    return "".join((key or "").lower().split())


def sub_name(title: str) -> str:
    return " ".join(title.split())[:SUB_MAX].strip()


def version_label(name: str) -> str:
    """같은 버전의 다른 형식(Heart Attack_first1.mp3·.wav)을 한 줄로: 확장자만 뗀 이름."""
    return display_name(name)


def role_of(path: str) -> str:
    ext = ext_of(path)
    if ext in PROJECT_EXTS:
        return "project"
    if ext in VIDEO_EXTS:
        return "memo"
    n = nfc(os.path.basename(path)).lower()
    return "demo" if ("데모" in n or "demo" in n) else "bounce"


ROLE_LABEL = {"project": "프로젝트", "bounce": "음원", "demo": "데모", "memo": "영상", "lyrics": "가사", "reference": "참고곡"}


# ---------------- 저장소(표) ----------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS watched_folders(
  id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, purpose TEXT NOT NULL DEFAULT 'music', exts_json TEXT,
  max_depth INTEGER NOT NULL DEFAULT 3, enabled INTEGER NOT NULL DEFAULT 1, created_at REAL);
CREATE TABLE IF NOT EXISTS linked_files(
  item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE, path TEXT NOT NULL, folder_id INTEGER,
  size INTEGER, mtime REAL, quick_hash TEXT, is_package INTEGER NOT NULL DEFAULT 0, is_local INTEGER NOT NULL DEFAULT 0,
  meta_state TEXT NOT NULL DEFAULT 'waiting_local', kept_copy_path TEXT, missing_since REAL, checked_at REAL);
CREATE UNIQUE INDEX IF NOT EXISTS linked_path ON linked_files(path);
-- 영구 삭제한 연결 파일은 다시 훑어도 새로 만들지 않음
CREATE TABLE IF NOT EXISTS linked_ignored(path TEXT PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS linked_gone AFTER DELETE ON linked_files
  BEGIN INSERT OR IGNORE INTO linked_ignored(path) VALUES(old.path); END;
CREATE TABLE IF NOT EXISTS media_meta(
  item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE, format TEXT, duration_s REAL, bpm REAL, song_key TEXT,
  signature TEXT, track_count INTEGER, sample_rate INTEGER, width INTEGER, height INTEGER, track_names_json TEXT, audio_files_json TEXT);
CREATE TABLE IF NOT EXISTS collections(
  id INTEGER PRIMARY KEY, type TEXT NOT NULL DEFAULT 'song', title TEXT NOT NULL, note_md TEXT, song_key TEXT,
  created_at REAL NOT NULL, deleted_at REAL);
CREATE TABLE IF NOT EXISTS collection_members(
  id INTEGER PRIMARY KEY, collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE, role TEXT, version_label TEXT, added_at REAL NOT NULL,
  UNIQUE(collection_id, item_id));
CREATE INDEX IF NOT EXISTS collection_members_item ON collection_members(item_id);
"""
# 곡 위성(12/03): 곡 카드가 이어진 '음악 › 곡 제목' 소분류, 승인이 만든 소분류인가(풀면 지움)
COLLECTION_COLS = (("sub_id", "INTEGER"), ("own_sub", "INTEGER NOT NULL DEFAULT 0"))
# 곡 카드 제목 = 이어진 소분류 이름(소분류를 바꾸면 곡 제목도)
SONG_SELECT = """SELECT c.id, c.type, COALESCE(s.name, c.title) AS title, c.note_md, c.song_key, c.created_at, c.deleted_at,
  s.id AS sub_id, c.own_sub FROM collections c LEFT JOIN categories s ON s.id = c.sub_id"""
META_COLS = ("format", "duration_s", "bpm", "song_key", "signature", "track_count", "sample_rate", "width", "height")

GROUP_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["groups"],
    "properties": {"groups": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["title", "ids"],
        "properties": {"title": {"type": "string"}, "ids": {"type": "array", "items": {"type": "integer"}}}}}},
}
GROUP_SYSTEM = ("밴드 작업 파일 이름 목록을 보고 같은 곡끼리 묶는다. 이름이 줄임말·띄어쓰기·버전 표시만 다른 것(예: '점점시'='점과 점 사이의 거리', "
                "'망각'과 '망각4/4버전')은 같은 곡. 확실하지 않으면 묶지 않는다. 이미 있는 곡 제목과 같은 곡이면 그 제목을 그대로 쓴다. "
                "한 곡에 파일이 하나뿐이어도 이미 있는 곡에 붙는 것이면 넣는다. 결과는 JSON만.")


@dataclass
class Music:
    store: object
    clock: object
    files_dir: str
    probe: Probe = field(default_factory=Probe)
    finder: Callable[[str, int | None], list[str]] | None = None     # Spotlight로 다시 찾기(이름, 크기) → 경로들
    downloader: Callable[[str], None] | None = None                  # iCloud 내려받기 부탁
    runner: object | None = None                                     # Claude(group_files). 없으면 규칙만
    on_call: Callable[[dict], None] | None = None
    on_tree: Callable[[], None] | None = None                        # 분류가 바뀜(곡 위성 만듦·지움·이름) → 낱말 규칙 맞추기
    model: str = "haiku"
    pending_settle: dict = field(default_factory=dict)               # 아직 저장 중인 패키지: 경로 → 처음 본 시각
    fetching: dict = field(default_factory=dict)                     # iCloud 받기를 부탁한 자료 → 부탁한 시각
    _busy: threading.Lock = field(default_factory=threading.Lock, repr=False)   # 1분 예약과 '지금 훑기'가 겹치면 같은 파일을 두 번 연결하려 함
    _link_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)   # 폴더 훑기와 Finder 연결이 같은 파일을 동시에(12/03 빈 자료 196)

    def __post_init__(self):
        with self.store.conn() as db:
            db.executescript(SCHEMA)
            have = {r[1] for r in db.execute("PRAGMA table_info(collections)")}
            for col, ddl in COLLECTION_COLS:
                if col not in have:
                    db.execute(f"ALTER TABLE collections ADD COLUMN {col} {ddl}")

    # ---- 음악 작업 폴더 ----
    def folders(self) -> list[dict]:
        with self.store.conn() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM watched_folders WHERE purpose = 'music' ORDER BY id")]
            for r in rows:
                r["n"] = db.execute("""SELECT COUNT(*) FROM linked_files l JOIN items i ON i.id = l.item_id
                                       WHERE l.folder_id = ? AND i.deleted_at IS NULL""", (r["id"],)).fetchone()[0]
                r["shown"] = r["path"].replace(os.path.expanduser("~"), "~")
        return rows

    def add_folder(self, path: str) -> int:
        p = os.path.realpath(os.path.expanduser((path or "").strip()))
        if not os.path.isdir(p):
            raise ValueError("없는 폴더예요")
        home = os.path.realpath(os.path.expanduser("~")) + os.sep
        if not p.startswith(home):
            raise ValueError("내 홈 폴더 안만 지정할 수 있어요")
        with self.store.conn() as db:
            db.execute("INSERT OR IGNORE INTO watched_folders(path, purpose, exts_json, max_depth, created_at) VALUES(?, 'music', ?, ?, ?)",
                       (p, json.dumps(sorted(LINK_EXTS)), MAX_DEPTH, self.clock.now()))
            return db.execute("SELECT id FROM watched_folders WHERE path = ?", (p,)).fetchone()[0]

    def remove_folder(self, fid: int) -> None:
        """감시만 멈춤(이미 연결한 자료는 그대로)."""
        with self.store.conn() as db:
            db.execute("DELETE FROM watched_folders WHERE id = ?", (fid,))
            db.execute("UPDATE linked_files SET folder_id = NULL WHERE folder_id = ?", (fid,))

    def keep_copies(self) -> bool:
        return self.store.get_setting("music_keep", "1") != "0"

    # ---- 훑기 ----
    def scan_all(self) -> str | None:
        """5분마다(stat만, 12/04에 1분→5분). 새 파일 연결 · 바뀐 것 다시 읽기 · 내려온 것 읽기 · 없어진 것 다시 찾기 → 곡 카드 제안.
        이미 훑는 중이면 그냥 넘어감."""
        if not self._busy.acquire(blocking=False):
            return None
        try:
            return self._scan_all()
        finally:
            self._busy.release()

    def _scan_all(self) -> str | None:
        now = self.clock.now()
        made = changed = moved = lost = 0
        known, ignored = self._links(), self._ignored()
        seen: dict[str, int] = {}
        blocked: list[str] = []
        for f in self.folders():
            if not f["enabled"] or not os.path.isdir(f["path"]):
                continue
            if not readable(f["path"]):
                blocked.append(f["path"])      # 권한이 없을 뿐 → 안의 자료를 '원본 없음'으로 만들지 않음
                continue
            for p in scan(f["path"], f["max_depth"]):
                seen[p] = f["id"]
        new = [p for p in seen if p not in known and p not in ignored]
        known = {p: r for p, r in known.items() if not r["trashed"]
                 and not any(p.startswith(b + os.sep) for b in blocked)}   # 휴지통에 있는 건 그대로 둠(다시 만들지도 않음)
        # 없어진 것: 새로 보인 파일 중 이름·크기가 같으면 옮긴 것, 아니면 Spotlight
        for path, row in known.items():
            if os.path.exists(path):
                if row["missing_since"]:
                    self._set_link(row["item_id"], missing_since=None)
                continue
            to = self._refind(path, row, new)
            if to:
                if to in new:
                    new.remove(to)
                self._move(row["item_id"], path, to, seen.get(to, row["folder_id"]))
                moved += 1
            elif not row["missing_since"]:
                self._set_link(row["item_id"], missing_since=now)
                lost += 1
        known = {p: r for p, r in self._links().items() if not r["trashed"]
                 and not any(p.startswith(b + os.sep) for b in blocked)}
        for p in new:
            if self._settling(p, now):
                continue
            self.link(p, folder_id=seen[p], channel="music")
            made += 1
        for p, row in known.items():
            if p in seen and row["folder_id"] != seen[p]:
                self._set_link(row["item_id"], folder_id=seen[p])
            if not os.path.exists(p):
                continue
            fp = fingerprint(p)
            local = is_local(p)
            if (fp and (fp[0] != row["size"] or abs(fp[1] - (row["mtime"] or 0)) > 1)) or (local and row["meta_state"] == "waiting_local"):
                if self._settling(p, now):
                    continue
                self.refresh(row["item_id"])
                changed += 1
        proposed = self.propose()
        parts = [f"{n}{w}" for n, w in ((made, "개 연결"), (changed, "개 다시 읽음"), (moved, "개 옮겨진 곳 찾음"),
                                        (lost, "개 원본 없음"), (proposed, "개 곡 카드 제안")) if n]
        note = " · ".join(parts) or None
        last = json.loads(self.store.get_setting("music_last", "{}") or "{}")
        self.store.set_setting("music_last", json.dumps(dict(at=now, note=note or last.get("note"), blocked=blocked,
                                                             changed_at=now if note else last.get("changed_at")), ensure_ascii=False))
        if blocked:
            log.warning("음악 폴더를 못 열어요(맥 권한): %s", ", ".join(blocked))
        return note

    def last(self) -> dict:
        """⚙에 보일 마지막 훑기: 시각 + 마지막으로 뭔가 바뀐 때의 내용."""
        return json.loads(self.store.get_setting("music_last", "{}") or "{}")

    def _links(self) -> dict[str, dict]:
        with self.store.conn() as db:
            return {r["path"]: dict(r) for r in db.execute(
                "SELECT l.*, i.deleted_at IS NOT NULL AS trashed FROM linked_files l JOIN items i ON i.id = l.item_id")}

    def _ignored(self) -> set[str]:
        with self.store.conn() as db:
            return {r[0] for r in db.execute("SELECT path FROM linked_ignored")}

    def _settling(self, path: str, now: float) -> bool:
        """로직이 저장 중이면(패키지 안이 60초 안에 바뀜) 이번엔 건너뜀."""
        if not is_package(path):
            return False
        fp = fingerprint(path)
        if fp and now - fp[1] < SETTLE:
            self.pending_settle.setdefault(path, now)
            return True
        self.pending_settle.pop(path, None)
        return False

    def _refind(self, path: str, row: dict, new: list[str]) -> str | None:
        name = os.path.basename(path.rstrip(os.sep))
        size = row["size"] if not row["is_package"] else None
        same = [p for p in new if nfc(os.path.basename(p)) == nfc(name)]
        if size is not None:
            same = [p for p in same if (fingerprint(p) or (None,))[0] == size]
        if len(same) == 1:
            return same[0]
        # 이름을 바꾼 것: 이름만 바꾸면 크기·수정 시각(패키지는 안의 파일)이 그대로 → 감시 폴더에 새로 보인 것 중 하나뿐이면 그것
        if row["size"] is not None and row["mtime"]:
            twins = [p for p in new if ext_of(p) == ext_of(path) and (fp := fingerprint(p))
                     and fp[0] == row["size"] and abs(fp[1] - row["mtime"]) <= 1]
            if len(twins) > 1 and row["quick_hash"]:
                twins = [p for p in twins if quick_hash(p) == row["quick_hash"]]
            if len(twins) == 1:
                return twins[0]
        if self.finder:
            try:
                hits = [p for p in self.finder(name, size) if p != path and os.path.exists(p) and not self._known(p)]
            except Exception:
                hits = []
            if len(hits) == 1:
                return hits[0]
        return None

    def _known(self, path: str) -> bool:
        with self.store.conn() as db:
            return bool(db.execute("SELECT 1 FROM linked_files WHERE path = ?", (path,)).fetchone())

    def _move(self, iid: int, old: str, new: str, folder_id: int | None) -> None:
        log.info("연결 파일이 옮겨짐: %s → %s", old, new)
        with self.store.conn() as db:
            db.execute("UPDATE linked_files SET path = ?, folder_id = ?, missing_since = NULL WHERE item_id = ?", (new, folder_id, iid))
            db.execute("UPDATE contents SET file_path = ?, file_name = ? WHERE item_id = ?", (new, nfc(os.path.basename(new.rstrip(os.sep))), iid))
            title = (db.execute("SELECT title FROM contents WHERE item_id = ?", (iid,)).fetchone() or [None])[0]
        if display_name(new) != display_name(old) and title == display_name(old):
            # 파일 이름을 따라온 제목만 바꿈(직접 고친 제목은 따로 저장돼 있어 그대로 보임). 이력에 남아 되돌릴 수 있음
            with self.store.op("system", "file_rename", f"파일 이름 바뀜: {display_name(old)[:30]} → {display_name(new)[:30]}",
                               now=self.clock.now()), self.store.conn() as db:
                self.store._change(db, "content", iid, "title", display_name(new))
        self.refresh(iid)
        self.store.reindex(iid)

    def _set_link(self, iid: int, **cols) -> None:
        with self.store.conn() as db:
            db.execute(f"UPDATE linked_files SET {', '.join(f'{k} = ?' for k in cols)} WHERE item_id = ?", (*cols.values(), iid))

    # ---- 연결 ----
    def link(self, path: str, folder_id: int | None = None, channel: str = "finder") -> int:
        """경로만 기억하는 자료 하나. 이미 연결한 경로면 그 자료."""
        path = os.path.abspath(path).rstrip(os.sep)
        if ext_of(path) not in LINK_EXTS:
            raise ValueError("로직 프로젝트·음원(mp3·m4a·wav·aif)·영상(mp4)만 연결할 수 있어요")
        if not os.path.exists(path):
            raise ValueError("없는 파일이에요")
        # '이미 있나 보기 → 자료 만들기 → 경로 적기'를 한 번에(12/03): 폴더 훑기와 Finder 연결이 같은 파일을 동시에 넣으면
        # 둘 다 '없음'을 보고 자료를 만든 뒤 뒤쪽은 경로 중복으로 실패 → 경로 없는 빈 자료가 '정리 중'에 영원히 남았음
        with self._link_lock:
            with self.store.conn() as db:
                r = db.execute("SELECT item_id FROM linked_files WHERE path = ?", (path,)).fetchone()
                if r:
                    return r[0]
                db.execute("DELETE FROM linked_ignored WHERE path = ?", (path,))   # 직접 다시 연결하면 다시 봄
            now = self.clock.now()
            name = display_name(path)
            fp = fingerprint(path) or (0, 0.0)
            iid = self.store.create_item(KIND_LINKED, now, channel, raw=path)
            try:
                with self.store.conn() as db:
                    db.execute("""INSERT INTO linked_files(item_id, path, folder_id, size, mtime, is_package, is_local, meta_state, checked_at)
                                  VALUES(?,?,?,?,?,?,?, 'waiting_local', ?)""", (iid, path, folder_id, fp[0], fp[1], int(is_package(path)), 0, now))
            except sqlite3.IntegrityError:   # 다른 프로세스가 먼저 연결함 → 방금 만든 빈 자료는 치우고 그 자료를 돌려줌
                self.store.set_state(iid, now, extract_state="failed", ai_state="skipped", index_state="done")
                self.store.trash(iid, now)
                with self.store.conn() as db:
                    r = db.execute("SELECT item_id FROM linked_files WHERE path = ?", (path,)).fetchone()
                if r:
                    return r[0]
                raise
        self.store.save_content(iid, Extracted(name, name, "linked"), now, path, nfc(os.path.basename(path)),
                                MIME.get(ext_of(path)) or mimetypes.guess_type(path)[0] or "application/octet-stream", fp[0])
        self.refresh(iid, first=True)
        return iid

    def refresh(self, iid: int, first: bool = False) -> None:
        """정보 다시 읽기(맥에 내려와 있을 때만 내용을 읽음) → 요약·검색 글 · 분류(음악 › 곡 작업)."""
        row = self.link_row(iid)
        if not row:   # 경로 없이 남은 자료(12/03 동시 연결 사고): 다시 읽을 게 없으니 '정리 중'에서 빼 줌(지도 갱신을 막고 있었음)
            it = self.store.get(iid) or {}
            if "pending" in (it.get("extract_state"), it.get("ai_state"), it.get("index_state")):
                log.warning("경로 정보가 없는 연결 자료 %s — 정리 중에서 뺌", iid)
                self.store.set_state(iid, self.clock.now(), error="연결한 파일 경로가 없어요", extract_state="failed", ai_state="skipped", index_state="done")
            return
        path, now = row["path"], self.clock.now()
        fp = fingerprint(path) or (row["size"] or 0, row["mtime"] or 0.0)
        local = os.path.exists(path) and is_local(path)
        meta = self.meta(iid) or {}
        if local:
            try:
                meta = self.probe.read(path)
            except Exception:
                log.warning("음악 파일 정보 읽기 실패 %s", path, exc_info=True)
                meta = {"format": FORMAT.get(ext_of(path)) or ext_of(path).lstrip(".").upper()}
        else:
            meta.setdefault("format", FORMAT.get(ext_of(path)) or ext_of(path).lstrip(".").upper())
        qh = quick_hash(path) if local else row["quick_hash"]
        kept = row["kept_copy_path"]
        if local and self.keep_copies() and ext_of(path) in KEEP_EXTS and fp[0] <= KEEP_MAX:
            kept = self._keep(iid, path) or kept
        with self.store.conn() as db:
            db.execute("""UPDATE linked_files SET size = ?, mtime = ?, quick_hash = ?, is_local = ?, meta_state = ?, kept_copy_path = ?,
                          checked_at = ? WHERE item_id = ?""",
                       (fp[0], fp[1], qh, int(local), "done" if local else "waiting_local", self.store._rel(kept) if kept else None, now, iid))
            db.execute(f"""INSERT OR REPLACE INTO media_meta(item_id, {', '.join(META_COLS)}, track_names_json, audio_files_json)
                           VALUES(?, {', '.join('?' * len(META_COLS))}, ?, ?)""",
                       (iid, *[meta.get(c) for c in META_COLS], json.dumps(meta.get("track_names") or [], ensure_ascii=False),
                        json.dumps(meta.get("audio_files") or [], ensure_ascii=False)))
        self._write_text(iid, meta=meta, local=local, first=first)

    def _write_text(self, iid: int, meta: dict | None = None, local: bool | None = None, first: bool = False) -> None:
        row = self.link_row(iid)
        if not row:
            return
        meta = meta if meta is not None else (self.meta(iid) or {})
        local = bool(row["is_local"]) if local is None else local
        song = self.song_of(iid)
        name = display_name(row["path"])
        summary, text = describe(name, row["path"], meta, local, song["title"] if song else None)
        now = self.clock.now()
        self.store.save_content(iid, Extracted(name, text, "linked"), now)
        it = self.store.get(iid) or {}
        if first or it.get("summary") != summary:
            self.store.save_enrichment(iid, Enrichment(MUSIC_SUB[0], MUSIC_SUB[1], 1.0, summary, [meta.get("format") or ""],
                                               model="music", item_type=kind_label(row["path"])), now)
        self.store.set_state(iid, now, extract_state="done", ai_state="skipped", index_state="done")
        self.store.reindex(iid)

    def _keep(self, iid: int, path: str) -> str | None:
        """작은 음원 사본(원본을 지워도 들을 수 있게). 맥에 내려와 있는 것만."""
        d = os.path.join(self.files_dir, "music", str(iid))
        dst = os.path.join(d, nfc(os.path.basename(path)))
        try:
            s = os.stat(path)
            if os.path.exists(dst) and os.path.getsize(dst) == s.st_size and os.stat(dst).st_mtime >= s.st_mtime:
                return dst
            os.makedirs(d, exist_ok=True)
            for n in os.listdir(d):                 # 이름이 바뀐 예전 사본
                if n != os.path.basename(dst):
                    os.remove(os.path.join(d, n))
            shutil.copy2(path, dst)
            return dst
        except OSError:
            log.warning("작은 음원 보관 실패 %s", path, exc_info=True)
            return None

    # ---- 읽기 ----
    def link_row(self, iid: int) -> dict | None:
        with self.store.conn() as db:
            r = db.execute("SELECT * FROM linked_files WHERE item_id = ?", (iid,)).fetchone()
            return dict(r) if r else None

    def meta(self, iid: int) -> dict | None:
        with self.store.conn() as db:
            r = db.execute("SELECT * FROM media_meta WHERE item_id = ?", (iid,)).fetchone()
        if not r:
            return None
        d = {k: r[k] for k in META_COLS if r[k] is not None}
        d["track_names"] = json.loads(r["track_names_json"] or "[]")
        d["audio_files"] = json.loads(r["audio_files_json"] or "[]")
        return d

    def view(self, iid: int) -> dict | None:
        """자료 창에 보일 것: 형식·길이·템포…, 재생할 수 있나, iCloud에만 있나, 원본 없음, 곡 카드."""
        row = self.link_row(iid)
        if not row:
            return None
        meta = self.meta(iid) or {}
        path = row["path"]
        exists = os.path.exists(path)
        kept = self.store._abs(row["kept_copy_path"]) if row["kept_copy_path"] else None
        kept = kept if kept and os.path.exists(kept) else None
        local = exists and is_local(path)
        playable = ext_of(path) in MEDIA_EXTS and (local or bool(kept))
        facts = [(k, v) for k, v in (("길이", mmss(meta.get("duration_s"))), ("템포", f"{meta['bpm']:g} BPM" if meta.get("bpm") else ""),
                                     ("키", meta.get("song_key") or ""), ("박자", meta.get("signature") or ""),
                                     ("트랙", f"{meta['track_count']}개" if meta.get("track_count") else ""),
                                     ("샘플레이트", f"{meta['sample_rate'] / 1000:g}kHz" if meta.get("sample_rate") else ""),
                                     ("화면", f"{meta['width']}×{meta['height']}" if meta.get("width") else "")) if v]
        return dict(path=path, shown=path.replace(os.path.expanduser("~"), "~"), exists=exists, local=local, kept=bool(kept),
                    missing=bool(row["missing_since"]) and not exists, package=bool(row["is_package"]), playable=playable,
                    media=ext_of(path) in MEDIA_EXTS, video=ext_of(path) in VIDEO_EXTS, project=ext_of(path) in PROJECT_EXTS,
                    facts=facts, tracks=meta.get("track_names") or [], audio_files=meta.get("audio_files") or [],
                    song=self.song_of(iid), mime=MIME.get(ext_of(path), "application/octet-stream"))

    def media_file(self, iid: int) -> tuple[str, str] | None:
        """재생할 파일: 맥에 있는 원본 → 없으면 보관한 사본. 둘 다 없으면 None."""
        row = self.link_row(iid)
        if not row or ext_of(row["path"]) not in MEDIA_EXTS:
            return None
        mime = MIME.get(ext_of(row["path"]), "application/octet-stream")
        if os.path.isfile(row["path"]) and is_local(row["path"]):
            return row["path"], mime
        kept = self.store._abs(row["kept_copy_path"]) if row["kept_copy_path"] else None
        if kept and os.path.isfile(kept):
            return kept, mime
        return None

    def fetch(self, iid: int) -> bool:
        """재생·열기를 누름: iCloud에만 있으면 내려받기 부탁(True = 받는 중)."""
        row = self.link_row(iid)
        if not row or not os.path.exists(row["path"]) or is_local(row["path"]):
            return False
        if self.downloader:
            self.downloader(row["path"])
        self.fetching[iid] = self.clock.now()
        return True

    def poll(self, iid: int) -> bool:
        """받는 중인가(10분까지 기다림). 다 받았으면 바로 정보를 읽음(1분 훑기를 기다리지 않고)."""
        row = self.link_row(iid)
        if not row or iid not in self.fetching:
            return False
        if os.path.exists(row["path"]) and is_local(row["path"]):
            self.fetching.pop(iid, None)
            if row["meta_state"] == "waiting_local":
                self.refresh(iid)
            return False
        if self.clock.now() - self.fetching[iid] > 600:
            self.fetching.pop(iid, None)
            return False
        return True

    # ---- 곡 카드 ----
    def song_of(self, iid: int) -> dict | None:
        with self.store.conn() as db:
            r = db.execute(f"""SELECT * FROM ({SONG_SELECT}) c WHERE c.deleted_at IS NULL
                               AND c.id IN (SELECT collection_id FROM collection_members WHERE item_id = ?) ORDER BY c.id LIMIT 1""",
                           (iid,)).fetchone()
            return dict(id=r["id"], title=r["title"], sub_id=r["sub_id"]) if r else None

    def songs(self) -> list[dict]:
        with self.store.conn() as db:
            rows = [dict(r) for r in db.execute(f"""SELECT c.*, COUNT(v.id) n FROM ({SONG_SELECT}) c
                       LEFT JOIN collection_members m ON m.collection_id = c.id LEFT JOIN item_view v ON v.id = m.item_id
                       WHERE c.deleted_at IS NULL GROUP BY c.id ORDER BY c.title""")]
        return rows

    def song(self, cid: int) -> dict | None:
        with self.store.conn() as db:
            c = db.execute(f"SELECT * FROM ({SONG_SELECT}) c WHERE c.id = ? AND c.deleted_at IS NULL", (cid,)).fetchone()
            if not c:
                return None
            mem = [dict(r) for r in db.execute("""SELECT m.item_id, m.role, m.version_label, m.added_at, v.title, v.file_name
                      FROM collection_members m JOIN item_view v ON v.id = m.item_id WHERE m.collection_id = ?""", (cid,))]
        order = {"project": 0, "bounce": 1, "demo": 2, "memo": 3}
        lines: dict[str, dict] = {}
        for m in mem:
            row = self.link_row(m["item_id"]) or {}
            m["mtime"] = row.get("mtime") or 0
            m["view"] = self.view(m["item_id"])
            key = (m["role"], m["version_label"] or m["title"])
            ln = lines.setdefault(key, dict(role=m["role"], role_label=ROLE_LABEL.get(m["role"], m["role"]), label=key[1], files=[], mtime=0))
            ln["files"].append(m)
            ln["mtime"] = max(ln["mtime"], m["mtime"])
        out = sorted(lines.values(), key=lambda x: (order.get(x["role"], 9), -x["mtime"]))
        for ln in out:
            ln["files"].sort(key=lambda f: (0 if ext_of(f["file_name"] or "") in KEEP_EXTS else 1, f["file_name"] or ""))
        meta = next((m["view"] for m in mem if m["role"] == "project" and m["view"] and m["view"]["facts"]), None)
        return dict(c, lines=out, n=len(mem), facts=meta["facts"] if meta else [])

    def song_by_sub(self, sub_id: int) -> int | None:
        """이 소분류에 이어진 곡 카드 id."""
        with self.store.conn() as db:
            r = db.execute("SELECT id FROM collections WHERE sub_id = ? AND deleted_at IS NULL ORDER BY id LIMIT 1", (sub_id,)).fetchone()
            return r[0] if r else None

    def song_subs(self) -> dict[str, dict]:
        """곡 카드를 기다리는 곡 위성: 음악 아래 사용자가 만든 소분류 중 곡 카드와 이어진 적이 없는 것 → {느슨한 열쇠: 소분류}.
        (이어졌다가 푼 것은 빼서 다시 묻지 않음)"""
        with self.store.conn() as db:
            rows = db.execute("""SELECT s.id, s.name FROM categories s JOIN categories p ON p.id = s.parent_id
                                 WHERE p.parent_id IS NULL AND p.name = ? AND s.created_by = 'user'
                                 AND NOT EXISTS (SELECT 1 FROM collections c WHERE c.sub_id = s.id) ORDER BY s.id""",
                              (MUSIC_SUB[0],)).fetchall()
        out: dict[str, dict] = {}
        for r in rows:
            out.setdefault(loose(song_key(r["name"])), dict(id=r["id"], name=r["name"]))
        return out

    def _song_sub(self, title: str, want: int | None, now: float) -> tuple[int | None, bool]:
        """곡 위성 정하기: 제안이 가리킨 소분류 → 이름이 맞는 기다리는 위성 → 같은 이름 소분류 → 새로 만듦. (소분류 id, 새로 만들었나)"""
        name = sub_name(title)
        with self.store.conn() as db:
            top = db.execute("SELECT id FROM categories WHERE parent_id IS NULL AND name = ?", (MUSIC_SUB[0],)).fetchone()
            if not top:
                return None, False                     # '음악' 대분류를 지웠으면 곡 카드만
            if want and db.execute("SELECT 1 FROM categories WHERE id = ? AND parent_id = ?", (want, top[0])).fetchone():
                return want, False
            same = db.execute("SELECT id FROM categories WHERE parent_id = ? AND name = ?", (top[0], name)).fetchone()
        waiting = self.song_subs().get(loose(song_key(title)))
        if waiting:
            return waiting["id"], False
        if same:
            return same[0], False
        made = self.store.add_category(name, top[0], now, hint=SONG_HINT.format(name))
        return made["id"], True

    def _pending_items(self) -> set[int]:
        out: set[int] = set()
        for p in self.store.proposals():
            if p["action"] in ("group_song", "attach_to_song"):
                out |= {m["item_id"] for m in p["payload"].get("members", [])}
        return out

    def _free(self) -> list[dict]:
        """곡 카드에 아직 안 들어갔고 제안 중도 아닌 연결 자료."""
        busy = self._pending_items()
        with self.store.conn() as db:
            rows = [dict(r) for r in db.execute("""SELECT l.item_id, l.path, l.folder_id FROM linked_files l JOIN items i ON i.id = l.item_id
                       WHERE i.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM collection_members m JOIN collections c ON c.id = m.collection_id
                       WHERE m.item_id = l.item_id AND c.deleted_at IS NULL) ORDER BY l.item_id""")]
        return [r for r in rows if r["item_id"] not in busy]

    def _folder_root(self, folder_id: int | None) -> str | None:
        if folder_id is None:
            return None
        with self.store.conn() as db:
            r = db.execute("SELECT path FROM watched_folders WHERE id = ?", (folder_id,)).fetchone()
            return r[0] if r else None

    def _key(self, r: dict) -> tuple[str, str]:
        """(열쇠, 곡 제목): 로직 프로젝트 폴더 안이면 그 폴더 이름, 아니면 이름 규칙."""
        pf = project_folder(r["path"], self._folder_root(r["folder_id"]))
        title = song_title(display_name(pf) if pf else display_name(r["path"]))
        return song_title(title).lower(), title

    def propose(self) -> int:
        """곡 카드 제안: 있는 곡 카드와 열쇠가 같으면 '붙일까?', 아니면 2개 이상 모인 열쇠마다 '묶을까?'.
        규칙으로 못 묶은 것(혼자인 것)은 Claude에 한 번 물음(물어본 자료는 다시 안 물음)."""
        free = self._free()
        if not free:
            return 0
        now, made = self.clock.now(), 0
        songs: dict[str, dict] = {}
        for c in self.songs():
            for k in (c.get("song_key"), song_key(c["title"])):
                if k:
                    songs.setdefault(loose(k), c)
        subs = self.song_subs()
        groups: dict[str, dict] = {}
        for r in free:
            k, title = self._key(r)
            g = groups.setdefault(loose(k), dict(title=title, rows=[]))
            g["rows"].append(r)
            if is_package(r["path"]) or len(title) < len(g["title"]):    # 프로젝트 이름 → 가장 짧은 이름을 곡 제목으로
                g["title"] = title
        alone: list[dict] = []
        for k, g in groups.items():
            if k in songs:
                made += self._propose_attach(songs[k], g["rows"], now)
            elif k in subs:                                 # 사용자가 만든 곡 위성: 파일 하나여도 '넣을까?'
                made += self._propose_group(subs[k]["name"], k, g["rows"], now, sub=subs[k])
            elif len(g["rows"]) >= 2:
                made += self._propose_group(g["title"], k, g["rows"], now)
            else:
                alone.extend(g["rows"])
        made += self._ask_claude(alone, now, subs)
        return made

    def _members(self, rows: list[dict]) -> list[dict]:
        return [dict(item_id=r["item_id"], role=role_of(r["path"]), version=version_label(os.path.basename(r["path"])),
                     name=nfc(os.path.basename(r["path"]))) for r in rows]

    def _propose_group(self, title: str, key: str, rows: list[dict], now: float, source: str = "음악 폴더", sub: dict | None = None) -> int:
        ids = ",".join(str(i) for i in sorted(r["item_id"] for r in rows))
        pl = dict(title=title, key=key, members=self._members(rows))
        if sub:                                      # 이미 있는 곡 위성에 넣기
            pl["sub_id"] = sub["id"]
        pid = self.store.add_proposal("group_song", pl, now,
                                      dedupe_key=f"songsub:{sub['id']}:{ids}" if sub else "song:" + ids,   # 같은 파일 묶음이면 이름이 달라도 한 번만
                                      source=source)
        return 1 if pid else 0

    def _propose_attach(self, song: dict, rows: list[dict], now: float, source: str = "음악 폴더") -> int:
        pid = self.store.add_proposal("attach_to_song", dict(collection_id=song["id"], title=song["title"], members=self._members(rows)), now,
                                      dedupe_key=f"attach:{song['id']}:{','.join(str(r['item_id']) for r in rows)}", source=source)
        return 1 if pid else 0

    def _ask_claude(self, alone: list[dict], now: float, subs: dict[str, dict] | None = None) -> int:
        subs = subs or {}
        asked = set(json.loads(self.store.get_setting("music_asked", "[]") or "[]"))
        names = {s["name"] for s in subs.values()}
        told = set(json.loads(self.store.get_setting("music_asked_subs", "[]") or "[]"))
        if names - told:
            asked = set()                            # 새 곡 위성이 생김 → 혼자 남은 파일을 그 이름과 함께 한 번 더 물음
        todo = [r for r in alone if r["item_id"] not in asked]
        if not self.runner or not todo:
            return 0
        titles = sorted({c["title"] for c in self.songs()} | names |
                        {p["payload"]["title"] for p in self.store.proposals() if p["action"] == "group_song"})
        lines = [f"{r['item_id']}: {nfc(os.path.basename(r['path']))} (폴더: {nfc(os.path.basename(os.path.dirname(r['path'])))})" for r in todo]
        prompt = ("이미 있는 곡 제목:\n" + ("\n".join(f"- {t}" for t in titles) or "(없음)") + "\n\n묶을 파일(id: 이름):\n" + "\n".join(lines) +
                  "\n\n같은 곡끼리 groups로. 이미 있는 곡이면 title을 그 제목 그대로.")
        try:
            out = self.runner.run_json(GROUP_SYSTEM, prompt, GROUP_SCHEMA, self.model, 120)
            if self.on_call:
                self.on_call(dict(task="group_files", model=self.model, **{k: out.get(k) for k in ("sec", "usage", "cost")}))
            groups = out["data"]["groups"]
        except Exception as e:
            log.warning("곡 묶기 Claude 실패: %s", e)
            return 0
        self.store.set_setting("music_asked", json.dumps(sorted(asked | {r["item_id"] for r in todo})))
        self.store.set_setting("music_asked_subs", json.dumps(sorted(names | told), ensure_ascii=False))
        by_id = {r["item_id"]: r for r in todo}
        songs = {c["title"]: c for c in self.songs()}
        made = 0
        for g in groups:
            rows = [by_id[i] for i in dict.fromkeys(g.get("ids") or []) if i in by_id]
            title = " ".join((g.get("title") or "").split())[:60]
            if not rows or not title:
                continue
            for r in rows:
                by_id.pop(r["item_id"], None)
            if title in songs:
                made += self._propose_attach(songs[title], rows, now, source="Claude 묶기")
                continue
            if (sub := subs.get(loose(song_key(title)))) is not None:
                made += self._propose_group(sub["name"], loose(song_key(title)), rows, now, source="Claude 묶기", sub=sub)
                continue
            pend = next((p for p in self.store.proposals() if p["action"] == "group_song" and p["payload"]["title"] == title), None)
            if pend:                                         # 규칙으로 만든 제안에 더함
                pl = pend["payload"]
                pl["members"] += [m for m in self._members(rows) if m["item_id"] not in {x["item_id"] for x in pl["members"]}]
                with self.store.conn() as db:
                    db.execute("UPDATE proposals SET payload_json = ? WHERE id = ?", (json.dumps(pl, ensure_ascii=False), pend["id"]))
                made += 1
            elif len(rows) >= 2:
                made += self._propose_group(title, song_key(title), rows, now, source="Claude 묶기")
        return made

    def approve(self, pid: int) -> int:
        """곡 카드 묶기·붙이기 승인(한 op로 되돌릴 수 있음): 곡 위성(음악 › 곡 제목)을 만들고 파일을 그리로 옮김. 곡 카드 id."""
        p = self.store.get_proposal(pid)
        if not p or p["status"] != "pending" or p["action"] not in ("group_song", "attach_to_song"):
            raise ValueError("없는 제안이에요")
        pl, now = p["payload"], self.clock.now()
        target = pl.get("collection_id")
        free = [m for m in pl["members"] if not (s := self.song_of(m["item_id"])) or s["id"] == target]   # 다른 곡 카드에 이미 든 파일은 빼기
        if not free:
            self.dismiss(pid)
            raise ValueError("이미 다른 곡 카드에 들어간 파일이에요")
        label = f"곡 위성 {'만듦' if p['action'] == 'group_song' else '에 붙임'}: {pl['title']}"
        made_sub = False
        with self.store.op("user", "proposal_approve", label, now=now, proposal_id=pid, meta=dict(items=[m["item_id"] for m in pl["members"]])):
            if p["action"] == "group_song":
                sub, made_sub = self._song_sub(pl["title"], pl.get("sub_id"), now)
            with self.store.conn() as db:
                if p["action"] == "group_song":
                    cid = db.execute("INSERT INTO collections(type, title, song_key, created_at, sub_id, own_sub) VALUES('song', ?, ?, ?, ?, ?)",
                                     (pl["title"], pl.get("key") or song_key(pl["title"]), now, sub, int(made_sub))).lastrowid
                    self.store._rec(db, "collections", cid, "*", _absent(), self.store._get(db, "collections", cid, "*"))
                else:
                    cid = pl["collection_id"]
                    c = db.execute(f"SELECT * FROM ({SONG_SELECT}) c WHERE c.id = ? AND c.deleted_at IS NULL", (cid,)).fetchone()
                    if not c:
                        raise ValueError("곡 카드가 없어졌어요")
                    sub = c["sub_id"]
                moved = []
                for m in free:
                    if not db.execute("SELECT 1 FROM items WHERE id = ? AND deleted_at IS NULL", (m["item_id"],)).fetchone():
                        continue
                    moved.append(m["item_id"])
                    mid = db.execute("""INSERT OR IGNORE INTO collection_members(collection_id, item_id, role, version_label, added_at)
                                        VALUES(?,?,?,?,?)""", (cid, m["item_id"], m["role"], m["version"], now)).lastrowid
                    if mid:
                        self.store._rec(db, "collection_members", mid, "*", _absent(), self.store._get(db, "collection_members", mid, "*"))
                self.store._change(db, "proposals", pid, "status", "approved")
                self.store._change(db, "proposals", pid, "resolved_at", now)
            if sub:
                for iid in moved:                       # 파일을 곡 위성으로(직접 옮긴 것처럼 → 다시 정리해도 그대로)
                    self.store.set_override(iid, "category_id", str(sub), now)
        for m in free:
            self._write_text(m["item_id"])          # 검색 글에 '곡: …'
        for q in self.pending():                    # 같은 파일을 다른 이름으로 묶자던 제안은 닫음
            if all(self.song_of(m["item_id"]) for m in q["payload"]["members"]):
                self.dismiss(q["id"])
        if made_sub and self.on_tree:
            self.on_tree()
        return cid

    def dismiss(self, pid: int) -> None:
        self.store.resolve_proposal(pid, "dismissed", self.clock.now())

    def pending(self) -> list[dict]:
        return [p for p in self.store.proposals() if p["action"] in ("group_song", "attach_to_song")]

    def remove_song(self, cid: int) -> dict:
        """곡 카드 풀기. 승인이 만든 곡 위성이면 위성도 지우고 그 안 자료는 '음악 › 곡 작업'으로(사용자가 만든 위성은 그대로).
        한 op로 남아 되돌릴 수 있음."""
        now = self.clock.now()
        with self.store.op("user", "song_remove", "곡 위성 풂", now=now):
            with self.store.conn() as db:
                c = db.execute(f"SELECT * FROM ({SONG_SELECT}) c WHERE c.id = ? AND c.deleted_at IS NULL", (cid,)).fetchone()
                if not c:
                    raise ValueError("이미 풀린 곡 카드예요")
                self.store._change(db, "collections", cid, "deleted_at", now)
                ids = [r[0] for r in db.execute("SELECT item_id FROM collection_members WHERE collection_id = ?", (cid,))]
            gone = None
            if c["sub_id"] and c["own_sub"]:
                dest = self.store.sub_id(*MUSIC_SUB)
                if dest != c["sub_id"]:
                    gone = self.store.delete_category(c["sub_id"], now, into=dest)
        for iid in ids:
            self._write_text(iid)
        if gone and self.on_tree:
            self.on_tree()
        return dict(title=c["title"], moved_to=gone["to"] if gone else None)

    def rename_song(self, cid: int, title: str) -> None:
        title = " ".join((title or "").split())[:60]
        if not title:
            raise ValueError("곡 제목을 써 주세요")
        now = self.clock.now()
        with self.store.op("user", "song_rename", f"곡 제목 바꿈: {title}", now=now):
            with self.store.conn() as db:
                c = db.execute(f"SELECT * FROM ({SONG_SELECT}) c WHERE c.id = ?", (cid,)).fetchone()
            if c and c["sub_id"]:
                self.store.rename_category(c["sub_id"], title, now)    # 곡 위성 이름 = 곡 제목(20자까지)
            with self.store.conn() as db:
                self.store._change(db, "collections", cid, "title", title)
                ids = [r[0] for r in db.execute("SELECT item_id FROM collection_members WHERE collection_id = ?", (cid,))]
        for iid in ids:
            self._write_text(iid)
        if c and c["sub_id"] and self.on_tree:
            self.on_tree()


def _absent():
    from .store import ABSENT
    return ABSENT


def spotlight_finder(name: str, size: int | None) -> list[str]:
    """Spotlight로 이름(·크기)이 같은 파일 찾기. 홈 폴더 안만."""
    q = name.replace("\\", "\\\\").replace('"', '\\"')
    expr = f'kMDItemFSName == "{q}"' + (f" && kMDItemFSSize == {int(size)}" if size else "")
    out = _run(["mdfind", "-onlyin", os.path.expanduser("~"), expr], timeout=20)
    return [nfc(p) for p in out.splitlines() if p.strip()]
