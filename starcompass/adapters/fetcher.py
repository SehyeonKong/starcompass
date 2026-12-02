"""웹페이지 받기. 내부 주소(사설망·localhost)로는 가지 않음(SRS NFR-5).

검사는 실제로 접속하는 순간에 한다: 미리 한 번 찾아 보고 접속할 때 다시 찾으면, 그 사이에 이름이
내부 주소로 바뀌는 수(DNS 리바인딩)가 있어서다. 찾은 주소를 검사하고 바로 그 주소로 붙는다.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import urllib.request
from urllib.parse import urlparse

from ..ports import FetchError

MAX_BYTES = 2_000_000


def assert_public(url: str) -> None:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise FetchError("http·https 주소만 받아요")
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    except socket.gaierror as e:
        raise FetchError(f"주소를 찾지 못함: {p.hostname}") from e
    for info in infos:
        if not is_public_ip(info[4][0]):
            raise FetchError("내부 주소로는 가지 않아요")


_NAT64 = ipaddress.ip_network("64:ff9b::/96")   # IPv6 전용 망(핫스팟 등)이 IPv4 사이트를 감싸 주는 주소


def is_public_ip(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%")[0])
    if ip.version == 6:
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:   # 안에 든 IPv4로 판단
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


def _guarded_create_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, *_, **__):
    """socket.create_connection과 같지만, 이름을 한 번만 찾고 그 주소들이 모두 바깥 주소일 때만 그 주소로 붙음."""
    host, port = address
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise FetchError(f"주소를 찾지 못함: {host}") from e
    if not infos or any(not is_public_ip(sa[0]) for *_, sa in infos):
        raise FetchError("내부 주소로는 가지 않아요")
    err = None
    for af, kind, proto, _, sa in infos:
        sock = None
        try:
            sock = socket.socket(af, kind, proto)
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sa)
            return sock
        except OSError as e:
            err = e
            if sock is not None:
                sock.close()
    raise err


class _GuardedHTTP(http.client.HTTPConnection):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._create_connection = _guarded_create_connection


class _GuardedHTTPS(http.client.HTTPSConnection):   # 인증서 확인 이름은 그대로 원래 이름(SNI)
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._create_connection = _guarded_create_connection


class _GuardedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_GuardedHTTP, req)


class _GuardedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_GuardedHTTPS, req, context=self._context)


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        assert_public(newurl)  # 리다이렉트도 검사
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UrllibFetcher:
    def __init__(self, timeout: float = 8.0):
        self.timeout = timeout
        # 프록시는 안 씀(프록시 주소가 검사 대상이 되어 버림). 접속은 늘 검사하는 연결로
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _GuardedHTTPHandler, _GuardedHTTPSHandler, _SafeRedirect)

    def fetch(self, url: str) -> tuple[str, str]:
        assert_public(url)   # 빨리 알려 주기용. 진짜 막는 곳은 접속하는 순간(_guarded_create_connection)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh) starcompass-proto", "Accept-Language": "ko,en;q=0.8"})
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                ctype = r.headers.get("Content-Type", "")
                raw = r.read(MAX_BYTES)
                charset = r.headers.get_content_charset() or "utf-8"
        except FetchError:
            raise
        except Exception as e:
            raise FetchError(f"페이지를 받지 못함: {type(e).__name__}") from e
        try:
            return ctype, raw.decode(charset, "replace")
        except LookupError:
            return ctype, raw.decode("utf-8", "replace")

    def post_json(self, url: str, payload: dict) -> dict:
        """JSON을 보내고 JSON을 받음(노션 공개 페이지 데이터처럼). 같은 검사하는 연결, 같은 크기 상한."""
        assert_public(url)
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
            "User-Agent": "Mozilla/5.0 (Macintosh) starcompass-proto", "Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                raw = r.read(MAX_BYTES * 4)
        except FetchError:
            raise
        except Exception as e:
            raise FetchError(f"받지 못함: {type(e).__name__}") from e
        try:
            return json.loads(raw)
        except ValueError as e:
            raise FetchError("JSON이 아니에요") from e
