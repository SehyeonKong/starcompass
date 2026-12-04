"""실행: .venv/bin/python -m starcompass [--seed] [--port 8765] [--data 폴더]
옮기기: .venv/bin/python -m starcompass migrate-data [--from 옛 폴더] [--to 새 폴더]
늘 켜 두기: .venv/bin/python -m starcompass service install | uninstall | status | probe
점검: .venv/bin/python -m starcompass doctor"""
import argparse
import logging
import os
import sys

from .config import LEGACY_DIR, data_dir, default_dir
from .datadir import DataDirError, Lock, migrate, start_problem


def serve(a) -> int:
    if problem := start_problem(a.data, default_dir()):
        print(problem, file=sys.stderr)
        return 2
    try:
        lock = Lock(a.data)   # 한 데이터 폴더에 서버 하나(프로세스가 끝나면 풀림)
    except DataDirError as e:
        print(e, file=sys.stderr)
        return 2
    import uvicorn
    from .service import checks, setup_logging
    from .web.app import create_app
    setup_logging(a.data, service=os.environ.get("STARCOMPASS_SERVICE") == "1")
    log = logging.getLogger("starcompass")
    for ok, msg in checks():
        (log.info if ok else log.warning)("시작 검사: %s", msg)
    # STARCOMPASS_BACKGROUND=0: 받은 폴더·LMS·달력·비서·글자 인식을 끈 시험용 서버(데이터 복사본으로 화면만 볼 때)
    # STARCOMPASS_BACKGROUND=queue: 정리 큐·Claude만 켠 시험 서버(받은 폴더·아이폰 달력·LMS·알림·예약은 끔)
    bg = os.environ.get("STARCOMPASS_BACKGROUND", "1")
    app = create_app(a.data, background=bg != "0", quiet=bg == "queue")
    if a.seed and not app.state.store.counts()["total"]:
        from .seed import seed
        import time
        print("예시 자료", seed(app.state.ingest, time.time()), "개 넣는 중")
    print(f"스타컴퍼스: http://127.0.0.1:{a.port}  (데이터: {a.data})", flush=True)
    try:
        uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")   # 내 맥 안에서만
    finally:
        lock.release()
    return 0


def migrate_cmd(a) -> int:
    try:
        r = migrate(a.src, a.dst)
    except DataDirError as e:
        print("옮기지 않았어요:", e, file=sys.stderr)
        return 1
    c = r["counts"]
    print(f"옮김: {r['src']} → {r['dst']}")
    print(f"  자료 {c['items']}개 · 일정 {c['events']}개 · 분류 {c['categories']}개 · 파일 {r['files']}개({r['bytes'] / 1024:.0f}KB) 모두 같음")
    if r["lost"]:
        print(f"  원본 파일이 옛 폴더에도 없던 자료 {len(r['lost'])}개: {r['lost'][:10]}")
    if r["outside"]:
        print(f"  데이터 폴더 밖 파일을 가리키는 자료 {len(r['outside'])}개(그대로 둠): {r['outside'][:10]}")
    print(f"  옛 폴더는 그대로 남겼어요({r['src']}/MOVED.txt).", "이제 --data 없이 켜면 새 폴더를 써요" if r["dst"] == default_dir()
          else f"켜기: --data {r['dst']}")
    return 0


def service_cmd(a) -> int:
    from . import service
    if a.action == "install":
        if problem := start_problem(a.data, default_dir()):
            print(problem, file=sys.stderr)
            return 2
        hosts = ",".join(h for h in [os.environ.get("STARCOMPASS_ALLOWED_HOSTS", ""), *(a.allow_host or [])] if h)
        path = service.install(a.data, a.port, env={"STARCOMPASS_ALLOWED_HOSTS": hosts} if hosts else None)
        print(f"launchd에 올림: {path}\n  로그인하면 켜지고, 멈추면 다시 켜져요. 로그: {a.data}/logs/")
        return 0
    if a.action == "uninstall":
        print("내림" if service.uninstall() else "설치돼 있지 않아요")
        return 0
    if a.action == "status":
        st = service.status()
        print(("돌고 있음 pid " + str(st["pid"])) if st["running"] else "꺼져 있음", "· 설치됨" if st["installed"] else "· 설치 안 됨",
              f"· 마지막 끝남 {st['last_exit']}" if st["last_exit"] else "")
        return 0
    if a.action == "probe":   # SP-16
        import json
        print(json.dumps(service.probe(a.data, ask_claude=a.claude), ensure_ascii=False, indent=1))
        return 0
    return 1


def restore_cmd(a) -> int:
    """백업 되살리기(빈 폴더로): 맥 안 백업 폴더 또는 iCloud의 .dmg(암호를 물음)."""
    import getpass
    from .backup import restore
    pw = getpass.getpass("백업 암호: ") if a.src.endswith(".dmg") else None
    try:
        r = restore(os.path.expanduser(a.src), os.path.abspath(os.path.expanduser(a.to)), pw)
    except RuntimeError as e:
        print("되살리지 못했어요:", e, file=sys.stderr)
        return 1
    print(f"되살림: {r['dst']} · 자료 {r['items']}개 · 파일 {r['files']}개 · DB 검사 {'통과' if r['ok'] else '실패'}")
    print(f"  이 폴더로 켜기: .venv/bin/python -m starcompass --data {r['dst']}")
    return 0 if r["ok"] else 1


def clean_examples_cmd(a) -> int:
    """프로토 때 넣은 예시 자료(--seed)만 휴지통으로. --yes 없이는 무엇을 지울지만 보여 줌."""
    import time
    from .services import trash_examples
    from .store import Store
    db = os.path.join(a.data, "starcompass.db")
    if not os.path.exists(db):
        print("데이터 폴더에 DB가 없어요:", a.data, file=sys.stderr)
        return 1
    store = Store(db)
    items = store.example_items()
    if not items:
        print("예시 자료가 없어요. 지울 것 없음")
        return 0
    print(f"예시 자료 {len(items)}개 (프로토 때 --seed로 넣은 것, 다른 입구로도 넣은 자료는 뺌):")
    for it in items[:80]:
        print("  ·", it["title"] or "(제목 없음)")
    if not a.yes:
        print("\n지우려면 같은 명령에 --yes 를 붙여요. 휴지통으로 가고 30일 안엔 되살릴 수 있어요")
        return 0
    gone, n = trash_examples(store, time.time())
    print(f"휴지통으로 {len(gone)}개" + (f", 그 자료에서 나온 제안 {n}개 거절" if n else "") + ". 화면은 새로 고치면 반영돼요")
    return 0


def shorten_cmd(a) -> int:
    """이미 있는 자료의 한 줄 요약을 Claude(Haiku)로 짧게: --preview 파일(Claude 호출, 바꾸지 않음) → 확인 → --apply 파일."""
    import json
    import time
    from . import shorten
    from .store import Store
    db = os.path.join(a.data, "starcompass.db")
    if not os.path.exists(db):
        print("데이터 폴더에 DB가 없어요:", a.data, file=sys.stderr)
        return 1
    store = Store(db)
    if a.apply:
        with open(a.apply, encoding="utf-8") as f:
            changes = json.load(f)
        r = shorten.apply(store, changes, time.time())
        print(f"{r['n']}개 바꿈" + (f", {r['skipped']}개는 그 사이 다시 정리돼서 건너뜀" if r["skipped"] else "") +
              (f". 되돌리기: 기록 {r['op_id']}번" if r["op_id"] else ""))
        return 0
    from .adapters.claude_cli import ClaudeJsonRunner
    from .outbound import GuardedRunner, Outbound
    runner = GuardedRunner(ClaudeJsonRunner(os.path.join(a.data, "ai")), Outbound(store))   # 비밀값 가리기·비공개 검사
    model = store.get_setting("ai_model_enrich", "haiku")

    def on_call(out: dict) -> None:
        store.record_ai_call(time.time(), "shorten", model, "bg", out.get("sec"), out.get("usage"), out.get("cost"))
    changes = shorten.preview(store, runner, model=model, limit=a.limit, on_call=on_call)
    with open(a.preview, "w", encoding="utf-8") as f:
        json.dump(changes, f, ensure_ascii=False, indent=1)
    for c in changes:
        print(f"  {c['id']:>4}  {c['before']}\n        → {c['after']}")
    print(f"\n{len(changes)}개 미리보기: {a.preview}  (아직 안 바꿈. 바꾸려면 --apply {a.preview})")
    return 0


def doctor(a) -> int:
    from . import service
    for ok, msg in service.checks():
        print("✓" if ok else "✗", msg)
    print("✓" if not (p := start_problem(a.data, default_dir())) else "✗", "데이터 폴더", a.data, "" if not p else "— " + p.splitlines()[0])
    print("· Claude Code 버전:", service.claude_version() or "모름")
    st = service.status()
    print("· launchd:", "돌고 있음 pid " + str(st["pid"]) if st["running"] else "꺼져 있음", "(설치됨)" if st["installed"] else "(설치 안 됨)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="starcompass", description="스타컴퍼스")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--data", default=data_dir(), help="데이터 폴더 (기본: STARCOMPASS_DATA_DIR 또는 ~/StarcompassData)")
    ap.add_argument("--seed", action="store_true", help="비어 있으면 예시 자료 넣기")
    sub = ap.add_subparsers(dest="cmd")
    common = argparse.ArgumentParser(add_help=False)   # 명령 뒤에 써도 되게(service install --data …)
    common.add_argument("--port", type=int, default=argparse.SUPPRESS)
    common.add_argument("--data", default=argparse.SUPPRESS)
    m = sub.add_parser("migrate-data", help="옛 데이터 폴더(.proto-data)를 새 곳으로 복사·검사")
    m.add_argument("--from", dest="src", default=LEGACY_DIR)
    m.add_argument("--to", dest="dst", default=default_dir())
    sv = sub.add_parser("service", help="launchd로 늘 켜 두기", parents=[common])
    sv.add_argument("action", choices=["install", "uninstall", "status", "probe"])
    sv.add_argument("--claude", action="store_true", help="probe: 구독 Claude 짧은 호출도 시험")
    sv.add_argument("--allow-host", action="append", help="install: 폰 접속용 이름(tailscale의 …ts.net). 여러 번 써도 됨")
    pr = sub.add_parser("probe-run", help=argparse.SUPPRESS, parents=[common])
    pr.add_argument("--out", required=True)
    pr.add_argument("--claude", action="store_true")
    sub.add_parser("doctor", help="켤 수 있는지 점검", parents=[common])
    ce = sub.add_parser("clean-examples", help="프로토 때 넣은 예시 자료만 휴지통으로(--yes 없으면 목록만)", parents=[common])
    ce.add_argument("--yes", action="store_true")
    sh = sub.add_parser("shorten-summaries", help="이미 있는 자료의 한 줄 요약을 Claude(Haiku)로 짧게(--preview 파일 → 확인 → --apply 파일)",
                        parents=[common])
    g = sh.add_mutually_exclusive_group(required=True)
    g.add_argument("--preview", metavar="파일", help="Claude가 쓴 결과를 파일로(자료는 안 바꿈)")
    g.add_argument("--apply", metavar="파일", help="미리보기 파일대로 바꿈(기록 하나 = 한 번에 되돌리기)")
    sh.add_argument("--limit", type=int, help="앞에서 몇 개만(시험)")
    rs = sub.add_parser("restore", help="백업 되살리기(빈 폴더로)")
    rs.add_argument("src", help="backups/날짜 폴더 또는 iCloud의 Starcompass-….dmg")
    rs.add_argument("--to", required=True, help="되살릴 빈 폴더")
    a = ap.parse_args(argv)
    a.data = os.path.abspath(os.path.expanduser(a.data))
    if a.cmd == "migrate-data":
        return migrate_cmd(a)
    if a.cmd == "service":
        return service_cmd(a)
    if a.cmd == "probe-run":
        from .service import probe_run
        probe_run(a.data, a.out, a.claude)
        return 0
    if a.cmd == "doctor":
        return doctor(a)
    if a.cmd == "restore":
        return restore_cmd(a)
    if a.cmd == "clean-examples":
        return clean_examples_cmd(a)
    if a.cmd == "shorten-summaries":
        return shorten_cmd(a)
    return serve(a)


if __name__ == "__main__":
    sys.exit(main())
