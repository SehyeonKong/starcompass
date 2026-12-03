"""Finder 빠른 동작 '스타컴퍼스에 넣기' 설치·제거 (12/04 사용자 선택: 우클릭으로 넣기, 서버로 바로).

Finder에서 파일을 고르고 오른쪽 클릭 → 빠른 동작 → 스타컴퍼스에 넣기 → 맥 서버의 /api/files로 하나씩 올림.
넣기 탭에 끌어다 놓은 것과 같음(원본은 그대로, 같은 파일이면 '이미 있음'). iCloud 받은 폴더를 안 거쳐서 사본이 안 쌓임.
서버가 꺼져 있으면 알림만 뜸. 폴더는 건너뜀. 결과는 맥 알림 하나로(파일 이름은 알림에 안 씀).

    ../starcompass/.venv/bin/python tools/finder_quick_action.py install     # ~/Library/Services에 만듦
    ../starcompass/.venv/bin/python tools/finder_quick_action.py uninstall
"""
from __future__ import annotations

import argparse
import plistlib
import shlex
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

NAME = "스타컴퍼스에 넣기"
SERVICES = Path.home() / "Library" / "Services"
URL = "http://127.0.0.1:8765"

# Automator 'Run Shell Script'(zsh, 입력은 인자로)에 들어가는 스크립트. __URL__만 바꿔 끼움.
# SC_QA_ECHO=1이면 알림 대신 출력(시험용).
SCRIPT = r'''# 스타컴퍼스에 넣기 — tools/finder_quick_action.py가 만듦(고치면 다시 install)
url=__URL__
ok=0 dup=0 cal=0 bad=0 dirs=0 down=0
for f in "$@"; do
  if [[ -d $f || ! -f $f ]]; then (( dirs++ )); continue; fi
  name=${f:t}
  nfc=$(print -rn -- "$name" | iconv -f UTF-8-MAC -t UTF-8 2>/dev/null) && [[ -n $nfc ]] && name=$nfc   # 맥 파일 이름(자모 풀림) → 보통 한글
  name=${name//$'\n'/ }; name=${name//$'\r'/ }
  qp=${f//\\/\\\\}; qp=${qp//\"/\\\"}
  qn=${name//\\/\\\\}; qn=${qn//\"/\\\"}
  out=$(curl -sS --max-time 600 -w '\n%{http_code}' -F "files=@\"$qp\";filename=\"$qn\"" "$url/api/files" 2>/dev/null)
  rc=$?
  if (( rc == 7 )); then down=1; break; fi          # 연결 안 됨 = 서버 꺼짐
  code=${out##*$'\n'}; body=${out%$'\n'*}
  if [[ $rc != 0 || $code != 200 ]]; then (( bad++ ))
  elif [[ $body != *'"ids":[]'* ]]; then (( ok++ ))
  elif [[ $body != *'"dups":[]'* ]]; then (( dup++ ))
  elif [[ $body != *'"events":0,'* ]]; then (( cal++ ))
  else (( bad++ )); fi
done
parts=()
(( down )) && parts+=("스타컴퍼스 서버가 꺼져 있어요")
(( ok )) && parts+=("${ok}개 넣었어요")
(( dup )) && parts+=("${dup}개는 이미 있어요")
(( cal )) && parts+=("달력 파일 ${cal}개는 일정으로")
(( bad )) && parts+=("${bad}개는 못 넣었어요")
(( dirs )) && parts+=("폴더 ${dirs}개는 건너뜀")
(( ${#parts} )) || parts=("넣을 파일이 없어요")
msg=${(j: · :)parts}
if [[ -n $SC_QA_ECHO ]]; then print -r -- "$msg"
else osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title "스타컴퍼스"' -e 'end run' "$msg" >/dev/null 2>&1
fi
'''


def script(url: str = URL) -> str:
    return SCRIPT.replace("__URL__", shlex.quote(url.rstrip("/")))


def info_plist(name: str = NAME) -> dict:
    return {"NSServices": [{
        "NSBackgroundColorName": "background",
        "NSIconName": "NSActionTemplate",
        "NSMenuItem": {"default": name},
        "NSMessage": "runWorkflowAsService",
        "NSRequiredContext": {"NSApplicationIdentifier": "com.apple.finder"},
        "NSSendFileTypes": ["public.item"],
    }]}


def document(url: str = URL) -> dict:
    """이 맥의 'Claude로 보내기' 빠른 동작(Automator 2.10)과 같은 모양의 Run Shell Script 한 단계."""
    arg = lambda i, name, default: {"default value": default, "name": name, "required": "0", "type": "0", "uuid": str(i)}
    action = {
        "AMAccepts": {"Container": "List", "Optional": True, "Types": ["com.apple.cocoa.string"]},
        "AMActionVersion": "2.0.3",
        "AMApplication": ["Automator"],
        "AMParameterProperties": {k: {} for k in ("COMMAND_STRING", "CheckedForUserDefaultShell", "inputMethod", "shell", "source")},
        "AMProvides": {"Container": "List", "Types": ["com.apple.cocoa.string"]},
        "ActionBundlePath": "/System/Library/Automator/Run Shell Script.action",
        "ActionName": "Run Shell Script",
        "ActionParameters": {"COMMAND_STRING": script(url), "CheckedForUserDefaultShell": True,
                             "inputMethod": 1, "shell": "/bin/zsh", "source": ""},
        "BundleIdentifier": "com.apple.RunShellScript",
        "CFBundleVersion": "2.0.3",
        "CanShowSelectedItemsWhenRun": False,
        "CanShowWhenRun": True,
        "Category": ["AMCategoryUtilities"],
        "Class Name": "RunShellScriptAction",
        "InputUUID": str(uuid.uuid4()).upper(),
        "Keywords": ["Shell", "Script", "Command", "Run", "Unix"],
        "OutputUUID": str(uuid.uuid4()).upper(),
        "UUID": str(uuid.uuid4()).upper(),
        "UnlocalizedApplications": ["Automator"],
        "arguments": {"0": arg(0, "inputMethod", 0), "1": arg(1, "CheckedForUserDefaultShell", False),
                      "2": arg(2, "source", ""), "3": arg(3, "COMMAND_STRING", ""), "4": arg(4, "shell", "/bin/sh")},
        "isViewVisible": 1,
        "location": "309.000000:305.000000",
        "nibPath": "/System/Library/Automator/Run Shell Script.action/Contents/Resources/Base.lproj/main.nib",
    }
    return {
        "AMApplicationBuild": "534", "AMApplicationVersion": "2.10", "AMDocumentVersion": "2",
        "actions": [{"action": action, "isViewVisible": 1}],
        "connectors": {},
        "workflowMetaData": {
            "applicationBundleIDsByPath": {}, "applicationPaths": [],
            "inputTypeIdentifier": "com.apple.Automator.fileSystemObject",
            "outputTypeIdentifier": "com.apple.Automator.nothing",
            "presentationMode": 15, "processesInput": False,
            "serviceApplicationBundleID": "com.apple.finder",
            "serviceApplicationPath": "/System/Library/CoreServices/Finder.app",
            "serviceInputTypeIdentifier": "com.apple.Automator.fileSystemObject",
            "serviceOutputTypeIdentifier": "com.apple.Automator.nothing",
            "serviceProcessesInput": False, "systemImageName": "NSActionTemplate",
            "useAutomaticInputType": False,
            "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
        },
    }


def build(folder: Path, url: str = URL, name: str = NAME) -> Path:
    """folder 안에 '<name>.workflow' 묶음을 새로 만들고 경로를 돌려줌."""
    wf = folder / f"{name}.workflow"
    if wf.exists():
        shutil.rmtree(wf)
    (wf / "Contents").mkdir(parents=True)
    (wf / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info_plist(name)))
    (wf / "Contents" / "document.wflow").write_bytes(plistlib.dumps(document(url)))
    return wf


def refresh_services() -> None:
    subprocess.run(["/System/Library/CoreServices/pbs", "-update"], capture_output=True, timeout=30, check=False)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("action", choices=["install", "uninstall", "script"])
    p.add_argument("--url", default=URL, help="스타컴퍼스 서버 주소(기본 %(default)s)")
    a = p.parse_args(argv)
    if a.action == "script":
        print(script(a.url), end="")
        return 0
    wf = SERVICES / f"{NAME}.workflow"
    if a.action == "uninstall":
        if wf.exists():
            shutil.rmtree(wf)
            refresh_services()
            print("지움:", wf)
        else:
            print("설치돼 있지 않아요")
        return 0
    SERVICES.mkdir(parents=True, exist_ok=True)
    build(SERVICES, a.url)
    refresh_services()
    print(f"만듦: {wf}\n  Finder에서 파일 오른쪽 클릭 → 빠른 동작 → {NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
