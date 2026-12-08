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
USER_AGENT = "wiki-fetch/1"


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


def fetch_url(url: str, max_bytes: int, accept: str) -> tuple[bytes, str, str]:
    """Returns the bytes, the address they finally came from, and the Content-Type."""
    for _ in range(MAX_REDIRECTS + 1):
        scheme, host, port, path = check_url(url)
        ip = _resolve(host, port)
        conn = (_PinnedHTTPS if scheme == "https" else _PinnedHTTP)(host, port, ip)
        try:
            conn.request("GET", path, headers={
                "User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "identity"})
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
                raise FetchError(f"That is larger than {max_bytes // (1024 * 1024)} MB.")
            return data, url, resp.getheader("Content-Type") or ""
        except ssl.SSLError:
            raise FetchError("The other site's certificate could not be verified.")
        except (OSError, http.client.HTTPException):
            raise FetchError("The other site could not be reached or did not answer in time.")
        finally:
            conn.close()
    raise FetchError("Too many redirects.")


def fetch_image(url: str, max_bytes: int) -> tuple[bytes, str]:
    """Returns the bytes and the last part of the address, as a file name."""
    data, final, _ = fetch_url(url.strip(), max_bytes, "image/*")
    return data, urlsplit(final).path.rstrip("/").rsplit("/", 1)[-1] or "image"


MAX_HTML = 5 * 1024 * 1024


def fetch_html(url: str) -> tuple[str, str]:
    """A web page as text, and the address it finally came from."""
    data, final, ctype = fetch_url(url.strip(), MAX_HTML, "text/html,application/xhtml+xml")
    if ctype and "html" not in ctype.lower() and "text/plain" not in ctype.lower():
        raise FetchError("That address is not a web page.")
    import re
    m = re.search(r"charset=[\"']?([\w-]+)", ctype, re.I) or \
        re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)".decode(), data[:4096].decode("ascii", "replace"), re.I)
    try:
        return data.decode(m.group(1) if m else "utf-8", "replace"), final
    except LookupError:
        return data.decode("utf-8", "replace"), final
