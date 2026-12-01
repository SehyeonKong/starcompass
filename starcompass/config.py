import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEGACY_DIR = os.path.join(ROOT, ".proto-data")    # 프로토타입 때 데이터(저장소 안). 옮긴 뒤엔 MOVED.txt만 남김
DEFAULT_DIR = "~/StarcompassData"


def default_dir() -> str:
    return os.path.abspath(os.path.expanduser(DEFAULT_DIR))


def data_dir() -> str:
    """데이터 폴더: STARCOMPASS_DATA_DIR, 없으면 ~/StarcompassData. 이 폴더 하나만 복사하면 다른 맥으로 옮겨짐."""
    return os.path.abspath(os.path.expanduser(os.environ.get("STARCOMPASS_DATA_DIR") or DEFAULT_DIR))
