"""실행: .venv/bin/python -m starcompass [--seed] [--port 8765] [--data 폴더]
옮기기: .venv/bin/python -m starcompass migrate-data [--from 옛 폴더] [--to 새 폴더]"""
import argparse
import logging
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
    from .web.app import create_app
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = create_app(a.data)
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="starcompass", description="스타컴퍼스")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--data", default=data_dir(), help="데이터 폴더 (기본: STARCOMPASS_DATA_DIR 또는 ~/StarcompassData)")
    ap.add_argument("--seed", action="store_true", help="비어 있으면 예시 자료 넣기")
    sub = ap.add_subparsers(dest="cmd")
    m = sub.add_parser("migrate-data", help="옛 데이터 폴더(.proto-data)를 새 곳으로 복사·검사")
    m.add_argument("--from", dest="src", default=LEGACY_DIR)
    m.add_argument("--to", dest="dst", default=default_dir())
    a = ap.parse_args(argv)
    if a.cmd == "migrate-data":
        return migrate_cmd(a)
    return serve(a)


if __name__ == "__main__":
    sys.exit(main())
