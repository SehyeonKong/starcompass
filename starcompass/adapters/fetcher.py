"""웹페이지 받기. 내부 주소(사설망·localhost)로는 가지 않음(SRS NFR-5)."""
from __future__ import annotations

import ipaddress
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


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        assert_public(newurl)  # 리다이렉트도 검사
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UrllibFetcher:
    def __init__(self, timeout: float = 8.0):
        self.timeout = timeout
        self.opener = urllib.request.build_opener(_SafeRedirect)

    def fetch(self, url: str) -> tuple[str, str]:
        assert_public(url)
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
