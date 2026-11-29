"""구독 Claude(claude -p)로 답하기. 도구는 하나도 주지 않는다(읽고 답만) — 자료 속 글이 무언가를 시킬 수 없게."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading

from ..ports import AnswerError


class ClaudeCliAnswerer:
    def __init__(self, workdir: str, binary: str | None = None, timeout: float = 240, model: str | None = None):
        self.workdir = workdir
        os.makedirs(workdir, exist_ok=True)   # 빈 폴더에서 실행 → 다른 프로젝트 설정·메모를 끌어오지 않음
        self.binary = binary or shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
        self.timeout = timeout
        self.model = model or os.environ.get("STARCOMPASS_CLAUDE_MODEL") or None

    def command(self, system: str) -> list[str]:
        cmd = [self.binary, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
               "--tools", "", "--strict-mcp-config", "--no-session-persistence", "--setting-sources", "",
               "--system-prompt", system]
        return cmd + (["--model", self.model] if self.model else [])

    def answer(self, system: str, prompt: str, on_text) -> str:
        if not os.path.exists(self.binary):
            raise AnswerError("claude 명령을 찾지 못했어요")
        # API 키가 있으면 종량 과금으로 빠지므로 빼고 → 로그인한 구독으로만
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        with tempfile.TemporaryFile("w+", encoding="utf-8") as err_f:
            p = subprocess.Popen(self.command(system), cwd=self.workdir, env=env, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=err_f, text=True, encoding="utf-8")
            timer = threading.Timer(self.timeout, p.kill)
            timer.start()
            parts, final, err = [], None, None
            try:
                p.stdin.write(prompt)
                p.stdin.close()
                for line in p.stdout:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    t = d.get("type")
                    if t == "stream_event":
                        ev = d.get("event") or {}
                        delta = ev.get("delta") or {}
                        if ev.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                            parts.append(delta.get("text", ""))
                            on_text(delta.get("text", ""))
                    elif t == "result":
                        if d.get("is_error") or d.get("subtype") != "success":
                            err = str(d.get("result") or d.get("subtype") or "실패")
                        else:
                            final = d.get("result")
                p.wait()
            finally:
                timer.cancel()
            if err:
                raise AnswerError(err[:300])
            if p.returncode != 0 and not parts:
                err_f.seek(0)
                raise AnswerError((err_f.read().strip() or f"claude가 멈췄어요({p.returncode})")[:300])
        return final if final is not None else "".join(parts)
