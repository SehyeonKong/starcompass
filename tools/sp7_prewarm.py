"""SP-7: 미리 띄운 Claude(stream-json 입력)가 오래 기다려도·잠자기 뒤에도 쓸 수 있는지, 메모리는 얼마인지.

실행: .venv/bin/python tools/sp7_prewarm.py 결과.json [분 분 …]   (기본 30 120 240)
- 시작할 때 Claude를 분 개수만큼 미리 띄워 두고, 각자 그 분이 지나면 짧은 질문 하나(haiku)를 보냄.
- 기다리는 동안 5분마다 메모리(RSS)와 '벽시계 - 단조 시계' 차이(잠자기)를 기록.
- 구독 사용량: 질문 1개당 아주 짧은 haiku 호출 1번.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

OUT = sys.argv[1]
WAITS = [int(x) for x in sys.argv[2:]] or [30, 120, 240]
CLAUDE = os.path.expanduser("~/.local/bin/claude")
CMD = [CLAUDE, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--tools", "",
       "--strict-mcp-config", "--no-session-persistence", "--setting-sources", "", "--model", "haiku",
       "--system-prompt", "숫자만 답해."]
env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
work = tempfile.mkdtemp(prefix="sp7-")
t0, m0 = time.time(), time.monotonic()
procs = []
for w in WAITS:
    p = subprocess.Popen(CMD, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    procs.append(dict(wait=w, p=p, done=False))
res = dict(started=t0, waits=WAITS, samples=[], answers=[])


def rss(pid):
    try:
        return int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True).stdout.strip() or 0) // 1024
    except ValueError:
        return 0


def save():
    with open(OUT, "w") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)


def ask(item):
    p = item["p"]
    q0 = time.time()
    if p.poll() is not None:
        return dict(wait=item["wait"], alive=False, code=p.returncode)
    try:
        p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": "1+1은?"}}) + "\n")
        p.stdin.flush()
        for line in p.stdout:
            d = json.loads(line)
            if d.get("type") == "result":
                return dict(wait=item["wait"], alive=True, ok=not d.get("is_error"), text=str(d.get("result"))[:20],
                            sec=round(time.time() - q0, 2))
    except Exception as e:
        return dict(wait=item["wait"], alive=False, error=f"{type(e).__name__}: {e}"[:200])
    return dict(wait=item["wait"], alive=False, error="출력이 끊김")


last_sample = 0
while not all(i["done"] for i in procs):
    now = time.time()
    if now - last_sample >= 300:
        res["samples"].append(dict(min=round((now - t0) / 60), slept_min=round(((now - t0) - (time.monotonic() - m0)) / 60, 1),
                                   rss_mb=[rss(i["p"].pid) for i in procs if not i["done"]]))
        last_sample = now
        save()
    for i in procs:
        if not i["done"] and now - t0 >= i["wait"] * 60:
            a = ask(i)
            a["slept_min"] = round(((time.time() - t0) - (time.monotonic() - m0)) / 60, 1)
            res["answers"].append(a)
            i["done"] = True
            i["p"].kill()
            save()
    time.sleep(10)
res["finished"] = time.time()
save()
