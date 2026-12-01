"""SP-17: Claude 정리를 --json-schema로 받을지, JSON 글자로 받아 서버가 검사할지 비교(토큰·시간·오류율).

실행: python tools/sp17_enrich_probe.py <starcompass.db> <결과.json> [자료 수=10]
- 비공개 자료는 쓰지 않음. 자료마다 두 방식 한 번씩(haiku). 결과에는 자료 내용 대신 id·분류·수치만.
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from starcompass.enrich_spec import SCHEMA, SYSTEM, EnrichFormatError, Spec, parse_text_json, prompt, prompt_text_json, validate  # noqa: E402

DB, OUT = sys.argv[1], sys.argv[2]
N = int(sys.argv[3]) if len(sys.argv) > 3 else 10
CLAUDE = os.path.expanduser("~/.local/bin/claude")
BASE = [CLAUDE, "-p", "--model", "haiku", "--output-format", "json", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
        "--no-session-persistence", "--disable-slash-commands", "--system-prompt", SYSTEM]
ENV = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
ENV.update(CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")
WORK = tempfile.mkdtemp(prefix="sp17-")

db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
db.row_factory = sqlite3.Row
pairs = [(r["c"], r["s"]) for r in db.execute(
    "SELECT p.name c, s.name s FROM categories s JOIN categories p ON p.id = s.parent_id ORDER BY p.sort, p.id, s.sort, s.id")]
tags = {}
for r in db.execute("SELECT tags_json FROM enrichments"):
    for t in json.loads(r[0] or "[]"):
        tags[t] = tags.get(t, 0) + 1
spec = Spec(pairs, [t for t, _ in sorted(tags.items(), key=lambda x: -x[1])][:200])
rows = db.execute("""SELECT i.id, i.kind, COALESCE(NULLIF(c.title,''), i.source_url, '') title, c.text, c.file_name
                     FROM items i JOIN contents c ON c.item_id = i.id WHERE i.private = 0 AND length(c.text) > 30
                     ORDER BY length(c.text) DESC""").fetchall()
pick = rows[::max(1, len(rows) // N)][:N]      # 길이별로 고르게
fallback = ("기타", "모음") if ("기타", "모음") in pairs else pairs[-1]


def call(args, stdin):
    t = time.time()
    p = subprocess.run(args, input=stdin, capture_output=True, text=True, cwd=WORK, env=ENV, timeout=180)
    sec = round(time.time() - t, 2)
    try:
        d = json.loads(p.stdout)
    except ValueError:
        return dict(sec=sec, error=(p.stderr or p.stdout)[-300:]), None
    u = d.get("usage") or {}
    info = dict(sec=sec, api_ms=d.get("duration_api_ms"), turns=d.get("num_turns"), cost=d.get("total_cost_usd"),
                input=u.get("input_tokens"), cache_create=u.get("cache_creation_input_tokens"), cache_read=u.get("cache_read_input_tokens"),
                output=u.get("output_tokens"), is_error=d.get("is_error"), subtype=d.get("subtype"))
    return info, d


res = dict(n=len(pick), pairs=len(pairs), tags=len(spec.top_tags), items=[])
for r in pick:
    meta = f"파일: {r['file_name']}" if r["file_name"] else f"종류: {r['kind']}"
    row = dict(id=r["id"], chars=len(r["text"] or ""))
    p_a, sent = prompt(spec, r["title"], r["text"], meta, time.strftime("%Y-%m-%d"))
    info, d = call(BASE + ["--json-schema", json.dumps(SCHEMA, ensure_ascii=False)], p_a)
    try:
        v = validate((d or {}).get("structured_output"), spec, fallback)
        info.update(ok=True, cat=f"{v['category']} > {v['sub']}", conf=v["confidence"], review=v["review"], phrases=len(v["search_phrases"]),
                    tags=len(v["tags"]))
    except (EnrichFormatError, TypeError) as e:
        info.update(ok=False, why=str(e)[:120], result=str((d or {}).get("result"))[:200])
    row["schema"] = info
    p_b, _ = prompt_text_json(spec, r["title"], r["text"], meta, time.strftime("%Y-%m-%d"))
    info, d = call(BASE, p_b)
    try:
        v = validate(parse_text_json((d or {}).get("result")), spec, fallback)
        info.update(ok=True, cat=f"{v['category']} > {v['sub']}", conf=v["confidence"], review=v["review"], phrases=len(v["search_phrases"]),
                    tags=len(v["tags"]))
    except (EnrichFormatError, TypeError) as e:
        info.update(ok=False, why=str(e)[:120], result=str((d or {}).get("result"))[:200])
    row["text"] = info
    res["items"].append(row)
    print(row["id"], row["chars"], "schema", row["schema"].get("sec"), row["schema"].get("ok"), "text", row["text"].get("sec"), row["text"].get("ok"),
          flush=True)
    with open(OUT, "w") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)


def total(mode, k):
    return sum((i[mode].get(k) or 0) for i in res["items"])


for mode in ("schema", "text"):
    res[mode + "_sum"] = dict(sec=round(total(mode, "sec"), 1), input=total(mode, "input"), cache_create=total(mode, "cache_create"),
                              cache_read=total(mode, "cache_read"), output=total(mode, "output"), cost=round(total(mode, "cost"), 4),
                              turns=total(mode, "turns"), ok=sum(1 for i in res["items"] if i[mode].get("ok")))
with open(OUT, "w") as f:
    json.dump(res, f, ensure_ascii=False, indent=1)
print(json.dumps({k: res[k] for k in ("schema_sum", "text_sum")}, ensure_ascii=False, indent=1))
