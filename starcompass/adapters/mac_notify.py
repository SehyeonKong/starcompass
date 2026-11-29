"""맥 알림 센터로 알림(osascript). 설치 없음. 글은 인자로만 넘겨 스크립트에 끼워 넣지 않음."""
from __future__ import annotations

import logging
import subprocess

log = logging.getLogger("starcompass.notify")
SCRIPT = ["-e", "on run argv", "-e",
          "display notification (item 3 of argv) with title (item 1 of argv) subtitle (item 2 of argv) sound name \"default\"",
          "-e", "end run"]


class MacNotifier:
    def notify(self, title: str, body: str, subtitle: str = "") -> None:
        try:
            subprocess.run(["osascript", *SCRIPT, title[:80], subtitle[:120], body[:400]],
                           capture_output=True, timeout=10, check=False)
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("알림 못 보냄: %s", e)
