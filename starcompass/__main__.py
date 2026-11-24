"""실행: .venv/bin/python -m starcompass [--seed] [--port 8765]"""
import argparse
import logging

import uvicorn

from .config import data_dir
from .web.app import create_app


def main():
    ap = argparse.ArgumentParser(description="스타컴퍼스 프로토타입")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--data", default=data_dir(), help="데이터 폴더 (기본: 저장소 안 .proto-data)")
    ap.add_argument("--seed", action="store_true", help="비어 있으면 예시 자료 넣기")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = create_app(a.data)
    if a.seed and not app.state.store.counts()["total"]:
        from .seed import seed
        import time
        print("예시 자료", seed(app.state.ingest, time.time()), "개 넣는 중")
    print(f"스타컴퍼스 프로토타입: http://127.0.0.1:{a.port}  (데이터: {a.data})")
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")   # 내 맥 안에서만


if __name__ == "__main__":
    main()
