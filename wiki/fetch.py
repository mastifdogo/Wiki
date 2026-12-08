"""Download one image from the public web, when the owner asks for it.

The wiki sits inside a home network, so this refuses every address that is
not on the public internet, checks each redirect the same way, and connects
to the exact address it checked."""
from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urljoin, urlsplit

MAX_REDIRECTS = 5
TIMEOUT = 15
USER_AGENT = "wiki-image-fetch/1"


class FetchError(Exception):
    pass


def _public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global


def _resolve(host: str, port: int) -> str:
    """One public address for the host; refuses if any of its addresses is private."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise FetchError(f"The name {host} could not be found.")
    ips = [info[4][0] for info in infos]
    if not ips or not all(_public(ip) for ip in ips):
        raise FetchError("That address is on a private network. Only addresses on the"
                         " public internet can be downloaded.")
    return ips[0]


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, port, ip):
        super().__init__(host, port, timeout=TIMEOUT)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPS(_PinnedHTTP):
    default_port = 443

    def connect(self):
        super().connect()
        self.sock = ssl.create_default_context().wrap_socket(
            self.sock, server_hostname=self.host)


def check_url(url: str) -> tuple[str, str, int, str]:
    if any(c.isspace() or c in "<>\"'\\" or ord(c) < 32 for c in url):
        raise FetchError("That is not a web address.")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError("The address must start with http:// or https://.")
    if parts.username or parts.password:
        raise FetchError("Addresses with a user name or password in them are not downloaded.")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise FetchError("That is not a web address.")
    path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    return parts.scheme, parts.hostname, port, path


def fetch_image(url: str, max_bytes: int) -> tuple[bytes, str]:
    """Returns the bytes and the last part of the address, as a file name."""
    for _ in range(MAX_REDIRECTS + 1):
        scheme, host, port, path = check_url(url)
        ip = _resolve(host, port)
        conn = (_PinnedHTTPS if scheme == "https" else _PinnedHTTP)(host, port, ip)
        try:
            conn.request("GET", path, headers={
                "User-Agent": USER_AGENT, "Accept": "image/*", "Accept-Encoding": "identity"})
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                target = resp.getheader("Location")
                if not target:
                    raise FetchError("The other site answered with a redirect to nowhere.")
                url = urljoin(url, target)
                continue
            if resp.status != 200:
                raise FetchError(f"The other site answered {resp.status}.")
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise FetchError("That file is larger than 20 MB.")
            name = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1] or "image"
            return data, name
        except ssl.SSLError:
            raise FetchError("The other site's certificate could not be verified.")
        except (OSError, http.client.HTTPException):
            raise FetchError("The other site could not be reached or did not answer in time.")
        finally:
            conn.close()
    raise FetchError("Too many redirects.")
