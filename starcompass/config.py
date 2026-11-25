import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir() -> str:
    # 프로토타입은 저장소 안 .proto-data/ (지워도 됨). 실제 서비스는 ~/StarcompassData
    return os.path.abspath(os.path.expanduser(os.environ.get("STARCOMPASS_DATA_DIR", os.path.join(ROOT, ".proto-data"))))
