"""비밀값(LMS 달력 주소의 토큰 등)을 맥 키체인에. DB·로그·저장소에는 남기지 않는다(SRS: 비밀값은 키체인).

keyring의 맥 백엔드는 Security 프레임워크를 바로 불러서, `security -w 값`처럼 명령줄(프로세스 목록)에 비밀값이 드러나지 않는다.
"""
from __future__ import annotations

SERVICE = "starcompass"


class KeychainSecrets:
    def __init__(self, service: str = SERVICE):
        from keyring.backends import macOS   # 맥 백엔드를 직접(설정 파일이 다른 백엔드를 고르지 못하게)
        self.service = service
        self.kr = macOS.Keyring()

    def get(self, name: str) -> str | None:
        return self.kr.get_password(self.service, name)

    def set(self, name: str, value: str) -> None:
        self.kr.set_password(self.service, name, value)

    def delete(self, name: str) -> None:
        from keyring.errors import PasswordDeleteError
        try:
            self.kr.delete_password(self.service, name)
        except PasswordDeleteError:
            pass


class SettingsSecrets:
    """키체인이 없는 곳(시험·맥 아님)용: 예전처럼 DB settings에. 실제 맥 앱에서는 쓰지 않음."""
    def __init__(self, store, prefix: str = ""):
        self.store, self.prefix = store, prefix

    def get(self, name: str) -> str | None:
        return self.store.get_setting(self.prefix + name) or None

    def set(self, name: str, value: str) -> None:
        self.store.set_setting(self.prefix + name, value)

    def delete(self, name: str) -> None:
        with self.store.conn() as db:
            db.execute("DELETE FROM settings WHERE key = ?", (self.prefix + name,))
