"""호서대 LMS(무들 코스모스) 모바일 앱 통로: 로그인 한 번으로 앱 열쇠(토큰)를 받고, 그 열쇠로 제출·응시·이수 상태를 읽는다.
읽기만 한다(제출·수정 함수는 부르지 않음). 비밀번호는 로그인할 때 LMS에만 보내고 어디에도 남기지 않는다."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

UA = "Starcompass/0.1 (personal archive; moodle mobile web service)"
# 읽기 전용 함수만 허용(실수로라도 바꾸는 함수를 부르지 않게)
READ_ONLY = {
    "core_webservice_get_site_info",
    "core_calendar_get_calendar_events",
    "core_completion_get_activities_completion_status",
    "mod_assign_get_submission_status",
    "mod_quiz_get_user_attempts",
}


class MoodleError(Exception):
    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


def flatten(params: dict, prefix: str = "") -> list[tuple[str, str]]:
    """무들 REST 꼴: {'events': {'eventids': [1, 2]}} → events[eventids][0]=1, events[eventids][1]=2"""
    out: list[tuple[str, str]] = []
    for k, v in params.items():
        key = f"{prefix}[{k}]" if prefix else str(k)
        if isinstance(v, dict):
            out += flatten(v, key)
        elif isinstance(v, (list, tuple)):
            for i, x in enumerate(v):
                if isinstance(x, dict):
                    out += flatten(x, f"{key}[{i}]")
                else:
                    out.append((f"{key}[{i}]", _s(x)))
        else:
            out.append((key, _s(v)))
    return out


def _s(v) -> str:
    return str(int(v)) if isinstance(v, bool) else str(v)


class MoodleClient:
    def __init__(self, base: str, timeout: float = 20):
        if not base.startswith("https://"):
            raise ValueError("https 주소만 받아요")
        self.base, self.timeout = base.rstrip("/"), timeout

    def _post(self, path: str, form: list[tuple[str, str]]):
        req = urllib.request.Request(self.base + path, data=urllib.parse.urlencode(form).encode(),
                                     headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = r.read(4_000_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raise MoodleError(f"LMS가 {e.code}로 답했어요", "http") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise MoodleError(f"LMS에 닿지 못했어요({getattr(e, 'reason', e)})", "net") from None
        try:
            return json.loads(body)
        except ValueError:
            raise MoodleError("LMS 답을 읽지 못했어요", "parse") from None

    def login(self, username: str, password: str) -> str:
        d = self._post("/login/token.php", [("username", username), ("password", password), ("service", "moodle_mobile_app")])
        if isinstance(d, dict) and d.get("token"):
            return d["token"]
        code = d.get("errorcode", "") if isinstance(d, dict) else ""
        msg = "아이디나 비밀번호가 맞지 않아요" if code == "invalidlogin" else (d.get("error") if isinstance(d, dict) else "") or "로그인하지 못했어요"
        raise MoodleError(msg, code)

    def call(self, token: str, fn: str, **params):
        if fn not in READ_ONLY:
            raise ValueError(f"읽기 전용이 아닌 함수: {fn}")
        d = self._post(f"/webservice/rest/server.php?moodlewsrestformat=json&wsfunction={fn}",
                       [("wstoken", token)] + flatten(params))
        if isinstance(d, dict) and d.get("exception"):
            raise MoodleError(d.get("message") or "LMS 오류", d.get("errorcode", ""))
        return d
