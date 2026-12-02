"""늘 켜 두기(FR-M7): launchd 사용자 에이전트로 서버를 로그인할 때 켜고, 멈추면 다시 켬. 켤 때 검사도 여기.

설치: .venv/bin/python -m starcompass service install   (지금 저장소의 .venv 파이썬 경로를 그대로 적음)
제거: .venv/bin/python -m starcompass service uninstall
"""
from __future__ import annotations

import json
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import time

from .config import ROOT

LABEL = "com.starcompass.server"
PROBE_LABEL = "com.starcompass.probe"
BASE_PATH = ("/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")


def agents_dir() -> str:
    return os.path.expanduser("~/Library/LaunchAgents")


def plist_path(label: str = LABEL) -> str:
    return os.path.join(agents_dir(), f"{label}.plist")


def venv_python() -> str:
    """고정 파이썬 경로: .venv/bin/python(가상 환경 안 이름 그대로). 맥 권한은 실행 파일에 묶여서 경로가 바뀌면 다시 물을 수 있음."""
    p = os.path.join(sys.prefix, "bin", "python")
    return p if os.path.exists(p) else sys.executable


def find_claude() -> str | None:
    return shutil.which("claude") or next((p for p in (os.path.expanduser("~/.local/bin/claude"),) if os.path.exists(p)), None)


def service_env() -> dict:
    """launchd는 PATH가 짧음(/usr/bin:/bin…): claude·swiftc·codesign·open을 찾을 수 있게 적어 둠."""
    dirs = []
    if c := find_claude():
        dirs.append(os.path.dirname(c))
    dirs += [d for d in BASE_PATH if d not in dirs]
    return {"PATH": ":".join(dirs), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "LANG": "ko_KR.UTF-8",
            "STARCOMPASS_SERVICE": "1"}


def make_plist(data: str, port: int, python: str | None = None, root: str = ROOT, label: str = LABEL, args: list[str] | None = None,
               keep_alive: bool = True, env: dict | None = None) -> dict:
    logs = os.path.join(data, "logs")
    d = {
        "Label": label,
        "ProgramArguments": [python or venv_python(), "-m", "starcompass", *(args or ["--port", str(port), "--data", data])],
        "WorkingDirectory": root,
        "EnvironmentVariables": {**service_env(), **(env or {})},
        "RunAtLoad": True,
        "StandardOutPath": os.path.join(logs, "launchd.log"),
        "StandardErrorPath": os.path.join(logs, "launchd.log"),
        "LimitLoadToSessionType": "Aqua",          # 로그인한 화면 세션에서: 키체인·달력·알림 권한을 받을 수 있게
        "ProcessType": "Interactive",
    }
    if keep_alive:
        d["KeepAlive"] = True                       # 죽으면 다시 켬
        d["ThrottleInterval"] = 15                  # 켜자마자 죽으면(설정 문제) 15초마다만 다시
    return d


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, timeout=30)


def _domain() -> str:
    return f"gui/{os.getuid()}"


def install(data: str, port: int = 8765, label: str = LABEL, env: dict | None = None) -> str:
    os.makedirs(os.path.join(data, "logs"), mode=0o700, exist_ok=True)
    os.makedirs(agents_dir(), exist_ok=True)
    path = plist_path(label)
    _launchctl("bootout", f"{_domain()}/{label}")          # 이미 있으면 내리고 새로
    for _ in range(40):                                    # 다 내려갈 때까지(안 기다리면 'Bootstrap failed: 5')
        if _launchctl("print", f"{_domain()}/{label}").returncode != 0:
            break
        time.sleep(0.25)
    with open(path, "wb") as f:
        plistlib.dump(make_plist(data, port, label=label, env=env), f)
    _launchctl("enable", f"{_domain()}/{label}")
    r = _launchctl("bootstrap", _domain(), path)
    if r.returncode != 0:                                  # 한 번 더(launchd가 늦게 정리하는 때)
        time.sleep(2)
        r = _launchctl("bootstrap", _domain(), path)
    if r.returncode != 0:
        raise RuntimeError(f"launchd에 올리지 못했어요: {(r.stderr or r.stdout).strip()}")
    return path


def uninstall(label: str = LABEL) -> bool:
    _launchctl("bootout", f"{_domain()}/{label}")
    path = plist_path(label)
    if os.path.exists(path):
        os.remove(path)
        return True
    return False


def status(label: str = LABEL) -> dict:
    """launchd가 보는 상태: 설치됨·돌고 있음·pid·마지막 끝난 코드."""
    r = _launchctl("print", f"{_domain()}/{label}")
    out = dict(installed=os.path.exists(plist_path(label)), loaded=r.returncode == 0, running=False, pid=None, last_exit=None)
    for raw in r.stdout.splitlines():
        if raw.startswith("\t\t"):   # 안쪽 묶음(endpoints 등)의 state는 다른 뜻
            continue
        line = raw.strip()
        if line.startswith("pid = "):
            out["pid"] = int(line.split("=")[1])
        elif line.startswith("state = "):
            out["running"] = line.split("=")[1].strip() == "running"
        elif line.startswith("last exit code = "):
            out["last_exit"] = line.split("=", 1)[1].strip()
    return out


# ---------- 로그 ----------
LOG_BYTES = 2 * 1024 * 1024      # 파일 하나 2MB
LOG_KEEP = 4                     # 지난 파일 4개(최대 약 10MB)


def setup_logging(data: str, service: bool = False) -> str:
    """로그는 데이터 폴더 logs/starcompass.log에 돌려 씀(크기 제한). launchd로 켜면 화면(stderr)엔 안 씀:
    launchd.log는 돌려 쓰지 못해서, 죽을 때 남는 글만 가게. 검색어·자료 내용은 로그에 남기지 않음(NFR-28)."""
    from logging.handlers import RotatingFileHandler
    import logging
    logs = os.path.join(data, "logs")
    os.makedirs(logs, mode=0o700, exist_ok=True)
    trim(os.path.join(logs, "launchd.log"))
    path = os.path.join(logs, "starcompass.log")
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_starcompass", False):
            root.removeHandler(h)
            h.close()
    fh = RotatingFileHandler(path, maxBytes=LOG_BYTES, backupCount=LOG_KEEP, encoding="utf-8")
    fh.setFormatter(fmt)
    fh._starcompass = True
    root.addHandler(fh)
    if not service:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        sh._starcompass = True
        root.addHandler(sh)
    root.setLevel(logging.INFO)
    return path


def trim(path: str, limit: int = LOG_BYTES, keep: int = 256 * 1024) -> bool:
    """돌려 쓰지 못하는 파일(launchd.log)은 켤 때 너무 크면 뒤쪽만 남김."""
    try:
        if os.path.getsize(path) <= limit:
            return False
        with open(path, "rb") as f:
            f.seek(-keep, os.SEEK_END)
            tail = f.read()
        with open(path, "wb") as f:
            f.write("... (앞부분 잘라 냄)\n".encode() + tail[tail.find(b"\n") + 1:])
        return True
    except OSError:
        return False


# ---------- 켤 때 검사 ----------
def checks() -> list[tuple[bool, str]]:
    """(괜찮음, 설명). 서버는 멈추지 않고 로그에 남김(데이터 폴더 위치·잠금은 datadir에서 멈춤)."""
    out = []
    sv = sqlite3.sqlite_version_info
    out.append((sv >= (3, 43), f"SQLite {sqlite3.sqlite_version}" + ("" if sv >= (3, 43) else " — 3.43 미만이라 2글자 색인 대신 느린 찾기(LIKE)")))
    out.append((sys.version_info >= (3, 12), f"Python {sys.version.split()[0]}" + ("" if sys.version_info >= (3, 12) else " — 3.12 이상이 필요해요")))
    c = find_claude()
    out.append((bool(c), f"Claude Code: {c}" if c else "Claude Code(claude)를 찾지 못했어요 — 묻기·브리핑·정리가 안 돼요"))
    return out


def claude_version(binary: str | None = None) -> str | None:
    b = binary or find_claude()
    if not b:
        return None
    try:
        r = subprocess.run([b, "--version"], capture_output=True, text=True, timeout=30)
        return r.stdout.strip().split()[0] if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, subprocess.SubprocessError):
        return None


# ---------- SP-16: launchd로 켠 프로세스가 맥 기능을 쓸 수 있는지 ----------
def probe_run(data: str, out_path: str, ask_claude: bool = False) -> dict:
    """launchd 안에서 한 번 돌려 결과를 JSON으로. 내용은 남기지 않고 되는지·글자 수만."""
    from .adapters.mac_calendar import MacCalendar
    from .adapters.vision_ocr import VisionOCR
    from .inbox import default_dir
    res: dict = {"at": time.time(), "pid": os.getpid(), "python": sys.executable, "PATH": os.environ.get("PATH", "")}

    def run(name, fn):
        t = time.time()
        try:
            res[name] = dict(ok=True, value=fn())
        except Exception as e:   # 무엇이 안 되는지가 결과
            res[name] = dict(ok=False, error=f"{type(e).__name__}: {str(e)[:200]}")
        res[name]["sec"] = round(time.time() - t, 2)

    inbox = default_dir()
    run("icloud_inbox", lambda: len(os.listdir(inbox)) if inbox else "iCloud Drive 없음")
    run("keychain", _probe_keychain)
    bin_dir = os.path.join(data, "bin")
    run("calendar_status", lambda: MacCalendar(bin_dir).status())
    img = _probe_image(data)
    run("ocr", lambda: len(VisionOCR(bin_dir).read(img) or "") if img else "시험할 사진 없음")
    run("claude_version", claude_version)
    if ask_claude:
        run("claude_call", _probe_claude)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    return res


def _probe_keychain() -> str:
    import keyring
    keyring.set_password("starcompass-probe", "probe", "x")
    ok = keyring.get_password("starcompass-probe", "probe") == "x"
    keyring.delete_password("starcompass-probe", "probe")
    return "쓰기·읽기·지우기 됨" if ok else "읽은 값이 달라요"


def _probe_image(data: str) -> str | None:
    for d, _, fs in os.walk(os.path.join(data, "files")):
        for f in fs:
            if f.lower().endswith((".png", ".jpg", ".jpeg")):
                return os.path.join(d, f)
    return None


def _probe_claude() -> str:
    from .adapters.claude_cli import ClaudeCliAnswerer
    import tempfile
    a = ClaudeCliAnswerer(tempfile.mkdtemp(prefix="sc-probe-"), model="haiku", timeout=90)
    return a.answer("숫자만 답해.", "1+1은?", lambda t: None).strip()[:20]


def probe(data: str, timeout: float = 120, ask_claude: bool = False) -> dict:
    """SP-16: 잠깐 launchd 일을 하나 올려 probe_run을 돌리고 결과를 읽은 뒤 내림. 맥 허용 창이 뜨면 사용자가 눌러야 함."""
    out = os.path.join(data, "logs", f"probe-{int(time.time())}.json")
    os.makedirs(os.path.dirname(out), mode=0o700, exist_ok=True)
    args = ["probe-run", "--data", data, "--out", out] + (["--claude"] if ask_claude else [])
    path = plist_path(PROBE_LABEL)
    with open(path, "wb") as f:
        plistlib.dump(make_plist(data, 0, label=PROBE_LABEL, args=args, keep_alive=False), f)
    _launchctl("bootout", f"{_domain()}/{PROBE_LABEL}")
    try:
        r = _launchctl("bootstrap", _domain(), path)
        if r.returncode != 0:
            raise RuntimeError(f"launchd에 올리지 못했어요: {(r.stderr or r.stdout).strip()}")
        end = time.time() + timeout
        while time.time() < end and not os.path.exists(out):
            time.sleep(1)
        if not os.path.exists(out):
            return dict(timeout=True, note="시간 안에 끝나지 않았어요. 맥 허용 창이 떠 있는지 봐 주세요")
        with open(out, encoding="utf-8") as f:
            return json.load(f)
    finally:
        _launchctl("bootout", f"{_domain()}/{PROBE_LABEL}")
        if os.path.exists(path):
            os.remove(path)
