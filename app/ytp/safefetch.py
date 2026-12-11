"""Fetching from hosts the owner does not control, without becoming a way into the LAN (issue #34).

A podcast feed and the episode files it names live on arbitrary hosts, and a feed can name any
address it likes in its `<enclosure url=...>`, including `http://192.168.178.1/` or
`http://localhost:8000/`. Fetching those from inside the home network would let a hostile feed
probe and read LAN services (SSRF). Everything that fetches from such a host goes through this
module, which enforces:

* **Address syntax.** http or https only, no login in the address (`user:pass@`), a port from a
  short list (80, 443, 8080, 8443), a plain host name or an IP address, at most 2000 characters.
* **Public addresses only.** The host name is resolved HERE and every address it resolves to must
  be a global one. Loopback, private (10/8, 172.16/12, 192.168/16, so the home LAN), link-local,
  carrier-grade NAT (100.64/10), multicast, unspecified, reserved and documentation ranges are
  refused, as are IPv6 forms that wrap an IPv4 address (mapped, NAT64, 6to4, Teredo). If ANY
  address of a name is not public the name is refused (a mixed answer is how rebinding starts).
  IP literals in any spelling (`127.1`, `2130706433`, `0x7f.1`, `[::1]`) are resolved by the same
  system call and so judged by the same rule.
* **Not the home network's own global addresses either.** On a DS-Lite line the LAN has native
  global IPv6 addresses, which count as "global" by the rules above although the devices behind
  them are the home network. With a direct connection (`PODCAST_PROXY=` empty) a feed that names
  such an address, or a name that resolves to it, would reach a LAN device from this VM. So the
  prefixes in `HOME_PUBLIC_IP` and `FETCH_BLOCKED_NETWORKS` (settings) and the global IPv6
  networks of this host's own interfaces (read from `/proc/net/if_inet6`, at least a /64 each,
  refreshed every few minutes) are refused too. Through the VPN proxy such an address could
  not be reached anyway; the rule is for direct mode and costs nothing there.
* **The checked address is the one connected to.** The connection goes to the IP that was
  checked, with the real host name only in the TLS handshake (SNI and certificate check) and the
  `Host` header. A second DNS lookup by someone else cannot change where the request goes.
  Through an HTTP proxy this matters even more: gluetun's proxy can reach the LAN
  (`FIREWALL_OUTBOUND_SUBNETS`), and a proxy that resolved the name itself could be sent there by a
  name that answers a public address first and a private one later. So the proxy is given the IP
  (`CONNECT 93.184.216.34:443`, or an absolute-URI request to the IP), never the name.
* **Every redirect is checked again** from scratch, at most 5 of them.
* **Limits.** Connect and read timeouts, an overall deadline for a download, a size limit
  (checked against `Content-Length` and counted while reading), no compressed transfer
  (`Accept-Encoding: identity`; a compressed answer is refused), and a content-type check per
  kind of thing (feed, media, image) plus a look at the first bytes (an HTML or JSON page
  behind an "mp3" address is refused instead of being filed as an episode). The proxy's CONNECT
  answer and the TLS handshake have their own overall deadline too (#71).
* **Plain URLs.** A non-ASCII path or query is percent-encoded (the host is checked as before),
  so `http.client` never sees a character it cannot write as ASCII (#71).

Residual risk, also in docs/podcasts.md: the host name is looked up by the app's own resolver,
outside the VPN, so the home DNS server sees which podcast hosts are used (not what is fetched);
and a public host the feed points at is trusted to serve what it says. Only the bytes are filed,
never executed, and file names come from our own metadata, never from the server.

Failures are `FetchError(kind, message)`: `invalid` (not a usable address), `blocked` (refused by
the rules above), `network`, `not_found` (404/410), `temporary` (429/5xx), `bad_response`,
`too_large`. The message is safe to show to people.
"""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import logging
import re
import select
import socket
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import SplitResult, quote, urljoin, urlsplit

from . import __version__

logger = logging.getLogger(__name__)

MAX_URL_LENGTH = 2000
ALLOWED_PORTS = frozenset({80, 443, 8080, 8443})
MAX_REDIRECTS = 5
MAX_ADDRESSES_TRIED = 3
CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 20.0
CHUNK = 64 * 1024
DIAL_DEADLINE = 30.0  # the proxy's CONNECT answer and the TLS handshake, overall
HEADER_DEADLINE = 30.0  # the whole wait for the answer's headers, however slowly they trickle
SMALL_DEADLINE = 60.0  # a whole feed or cover
HOST_NAME = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*")
# What stays as it is when the path/query is percent-encoded. "%" keeps existing escapes.
_PATH_SAFE = "/%:@!$&'()*+,;=-._~"
_QUERY_SAFE = "/?%:@!$&'()*+,;=-._~"

# IPv6 ranges that carry an IPv4 address inside: refused whatever they wrap.
_WRAPPED_V6 = tuple(
    ipaddress.ip_network(net)
    for net in ("::ffff:0:0/96", "64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")
)


def _retry_after(value: str | None) -> float | None:
    """A Retry-After header as seconds from now, at most an hour, or None."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return min(float(value), 3600.0)
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return max(0.0, min((when - datetime.now(UTC)).total_seconds(), 3600.0))
    except (TypeError, ValueError):
        return None


class FetchError(Exception):
    def __init__(
        self,
        kind: str,
        message: str,
        *,
        status: int = 0,
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class Target:
    """A checked address: where to connect (after resolving) and what to ask for."""

    scheme: str
    host: str  # ASCII, lower case; an IP literal without brackets
    port: int
    path: str  # path and query, at least "/"
    url: str  # the normalised address without a fragment

    @property
    def default_port(self) -> bool:
        return self.port == (443 if self.scheme == "https" else 80)

    @property
    def host_header(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return host if self.default_port else f"{host}:{self.port}"


def check_url(url: str) -> Target:
    """Syntax rules only (no network). Raises FetchError("invalid" or "blocked")."""
    if not isinstance(url, str):
        raise FetchError("invalid", "the address must be text")
    value = url.strip()
    if not value:
        raise FetchError("invalid", "the address is empty")
    if len(value) > MAX_URL_LENGTH:
        raise FetchError("invalid", f"the address is longer than {MAX_URL_LENGTH} characters")
    if not value.isprintable() or any(ch.isspace() for ch in value):
        raise FetchError("invalid", "the address must be a single line without spaces")
    try:
        parts: SplitResult = urlsplit(value)
        port = parts.port
    except ValueError:
        raise FetchError("invalid", "the address cannot be read") from None
    if parts.scheme not in {"http", "https"}:
        raise FetchError("invalid", "the address must start with http:// or https://")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise FetchError("invalid", "the address must not contain a login")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise FetchError("invalid", "the address has no host name")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            raise FetchError("invalid", "the host name is not valid") from None
        # Anything but letters, digits, hyphens and dots (a spelled-out IP like 0x7f.1 passes
        # this and is judged after resolving, below).
        if not HOST_NAME.fullmatch(host) or len(host) > 253:
            raise FetchError("invalid", "the host name is not valid") from None
    port = port if port is not None else (443 if parts.scheme == "https" else 80)
    if port not in ALLOWED_PORTS:
        raise FetchError("blocked", f"port {port} is not allowed (only 80, 443, 8080, 8443)")
    # http.client writes the request line as ASCII; a non-ASCII path or query would raise
    # UnicodeEncodeError (a ValueError) deep inside it. Percent-encoding here keeps the SSRF
    # checks on the decoded host untouched and gives every caller a plain URL (#71).
    path = quote(parts.path or "/", safe=_PATH_SAFE)
    if parts.query:
        path += "?" + quote(parts.query, safe=_QUERY_SAFE)
    default = port == (443 if parts.scheme == "https" else 80)
    shown_host = f"[{host}]" if ":" in host else host
    normalised = f"{parts.scheme}://{shown_host}{'' if default else f':{port}'}{path}"
    return Target(parts.scheme, host, port, path, normalised)


Network = ipaddress.IPv4Network | ipaddress.IPv6Network
IF_INET6 = Path("/proc/net/if_inet6")
LOCAL_REFRESH_SECONDS = 300.0


def is_public_address(text: str, blocked: tuple[Network, ...] = ()) -> bool:
    """True only for an address on the public internet (see the module description) that is not
    inside one of the `blocked` networks (the home network's own global addresses)."""
    try:
        address = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    if address.version == 6 and any(address in net for net in _WRAPPED_V6):
        return False
    if any(address.version == net.version and address in net for net in blocked):
        return False
    return address.is_global and not address.is_multicast


def local_networks(path: Path = IF_INET6) -> tuple[Network, ...]:
    """The global IPv6 networks of this host's own interfaces, from `/proc/net/if_inet6`.

    Each line is `<32 hex digits> <ifindex> <prefix length> <scope> <flags> <name>`. For every
    global address the network is returned, at least a /64 (a /128 or /80 address says little about
    the LAN around it). Empty if the file is missing or unreadable (no IPv6, not Linux).
    """
    found: list[Network] = []
    try:
        lines = path.read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeDecodeError):
        return ()
    for line in lines:
        fields = line.split()
        if len(fields) < 3 or len(fields[0]) != 32:
            continue
        try:
            address = ipaddress.IPv6Address(int(fields[0], 16))
            prefix = min(int(fields[2], 16), 64)
        except ValueError:
            continue
        if address.is_global and not address.is_multicast:
            network = ipaddress.ip_network((address, prefix), strict=False)
            if network not in found:
                found.append(network)
    return tuple(found)


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


Resolver = Callable[[str, int], list[str]]
Dialer = Callable[[Target, str], socket.socket]


def resolve_public(
    target: Target, resolver: Resolver = system_resolver, blocked: tuple[Network, ...] = ()
) -> list[str]:
    """The addresses to connect to, IPv4 first; raises FetchError("blocked"/"network")."""
    try:
        ipaddress.ip_address(target.host)
        found = [target.host]  # already an address: nothing to look up
    except ValueError:
        found = None
    try:
        if found is None:
            found = resolver(target.host, target.port)
    except OSError:
        raise FetchError(
            "network", f"the name {target.host} could not be found (no such host?)"
        ) from None
    if not found:
        raise FetchError("network", f"the name {target.host} could not be found")
    if not all(is_public_address(address, blocked) for address in found):
        # Not echoed: this may be a private address of the home network.
        logger.warning("refused a non-public address", extra={"host": target.host})
        raise FetchError(
            "blocked", "this address points into a private or local network and is refused"
        )
    return sorted(found, key=lambda a: ":" in a)


# ------------------------------------------------------------------------------ connecting


def _connect_through_proxy(proxy_host: str, proxy_port: int, ip: str, port: int) -> socket.socket:
    """An HTTP proxy tunnel to ip:port (the IP, not the name). Raises OSError on any failure.

    The CONNECT answer is read line by line with a raw file object: it takes exactly the header
    bytes and leaves whatever follows them in the socket, so nothing the origin server sends is
    swallowed (#71). The whole reply has an overall deadline, not just the per-read timeout.
    """
    sock = socket.create_connection((proxy_host, proxy_port), timeout=CONNECT_TIMEOUT)
    try:
        sock.settimeout(READ_TIMEOUT)
        shown = f"[{ip}]" if ":" in ip else ip
        with _Deadline(sock, DIAL_DEADLINE):
            sock.sendall(
                f"CONNECT {shown}:{port} HTTP/1.1\r\nHost: {shown}:{port}\r\n"
                f"User-Agent: youtube-premium/{__version__}\r\n\r\n".encode("ascii")
            )
            head = b""
            # Unbuffered: readline takes one byte at a time and reads nothing past the header.
            reader = sock.makefile("rb", buffering=0)
            try:
                while not head.endswith(b"\r\n\r\n"):
                    line = reader.readline(8192)
                    if not line:
                        raise OSError("the proxy closed the connection")
                    head += line
                    if len(head) > 8192:
                        raise OSError("the proxy sent an oversized reply header")
            finally:
                reader.close()
        status_line = head.split(b"\r\n", 1)[0].decode("latin-1")
        if not re.match(r"HTTP/1\.[01] 200\b", status_line):
            raise OSError(f"the proxy refused the tunnel: {status_line[:80]}")
        return sock
    except BaseException:
        sock.close()
        raise


def _abort(sock: socket.socket) -> None:
    with contextlib.suppress(OSError):  # already closed
        sock.shutdown(socket.SHUT_RDWR)


class _Deadline:
    """An overall deadline for a blocking socket phase, enforced in real time.

    Checking the clock between reads is not enough: one `response.read(CHUNK)` waits until the
    whole chunk has arrived, and each byte only has to beat the per-read timeout, so a server
    that trickles its body a byte at a time could hold the thread for days. The same is true of
    a TLS handshake or a proxy's CONNECT reply (#71). When the deadline passes, a timer shuts
    the socket down, which ends the blocked call; `expired` then says why (after a shutdown a
    read may look like a normal end of the answer).
    """

    def __init__(self, sock: socket.socket, seconds: float):
        self.expired = threading.Event()

        def expire() -> None:
            self.expired.set()
            _abort(sock)

        self._timer = threading.Timer(max(0.0, seconds), expire)
        self._timer.daemon = True

    def __enter__(self) -> _Deadline:
        self._timer.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._timer.cancel()


def _handshake_with_deadline(sock: ssl.SSLSocket, seconds: float) -> None:
    """Finish the TLS handshake within `seconds` overall, however slowly the peer trickles.

    The socket timeout alone bounds one read: a peer that sends a handshake byte just before
    every timeout could hold the thread for hours (#71). Non-blocking calls with a `select`
    that waits only for the time that is left give a real overall deadline.
    """
    original = sock.gettimeout()
    end = time.monotonic() + seconds
    sock.setblocking(False)
    try:
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise OSError("the TLS handshake did not finish in time")
            try:
                sock.do_handshake()
                return
            except ssl.SSLWantReadError:
                select.select([sock], [], [], remaining)
            except ssl.SSLWantWriteError:
                select.select([], [sock], [], remaining)
    finally:
        sock.settimeout(original)


def make_dialer(proxy: str = "", ssl_context: ssl.SSLContext | None = None) -> Dialer:
    """The real way to reach a checked address: directly, or through an HTTP proxy tunnel."""
    proxy_parts = urlsplit(proxy) if proxy else None

    def dial(target: Target, ip: str) -> socket.socket:
        if proxy_parts is not None and target.scheme == "https":
            raw = _connect_through_proxy(
                proxy_parts.hostname or "", proxy_parts.port or 8888, ip, target.port
            )
        elif proxy_parts is not None:
            # Plain http through the proxy: a normal connection to the proxy; the request itself
            # names the IP (see SafeFetcher._request).
            raw = socket.create_connection(
                (proxy_parts.hostname or "", proxy_parts.port or 8888), timeout=CONNECT_TIMEOUT
            )
        else:
            raw = socket.create_connection((ip, target.port), timeout=CONNECT_TIMEOUT)
        raw.settimeout(READ_TIMEOUT)
        if target.scheme != "https":
            return raw
        context = ssl_context or ssl.create_default_context()
        try:
            wrapped = context.wrap_socket(
                raw, server_hostname=target.host, do_handshake_on_connect=False
            )
        except BaseException:
            raw.close()
            raise
        try:
            _handshake_with_deadline(wrapped, DIAL_DEADLINE)
        except BaseException:
            wrapped.close()
            raise
        return wrapped

    return dial


# ------------------------------------------------------------------------------ content rules

_FEED_OK = re.compile(r"(xml|rss|atom)$")
_GENERIC_BINARY = {"application/octet-stream", "binary/octet-stream", "application/binary"}
_MEDIA_EXTRA = {"application/ogg"}
_IMAGE_OK = {"image/jpeg", "image/jpg", "image/png", "image/webp"}
_TORRENT_OK = {"application/x-bittorrent"}
_JSON_OK = {"application/json", "text/json", "text/plain"}
_PAGE_OK = {"text/html", "application/xhtml+xml"}
# A JSON API may label its answer application/ld+json, application/problem+json, ...; every
# `+json` suffix is accepted. The body is parsed as JSON by the caller, so a wrong label is
# caught there (#92-#94).


def content_type_ok(kind: str, content_type: str) -> bool:
    """Is this Content-Type plausible for a feed, a media file, an image, a .torrent file or a
    JSON API answer? Empty = unknown = ok (the first bytes are looked at as well)."""
    main = content_type.split(";", 1)[0].strip().lower()
    if not main:
        return True
    if kind == "feed":
        return bool(_FEED_OK.search(main)) or main == "text/plain" or main in _GENERIC_BINARY
    if kind == "media":
        return (
            main.startswith(("audio/", "video/")) or main in _MEDIA_EXTRA or main in _GENERIC_BINARY
        )
    if kind == "image":
        return main in _IMAGE_OK or main in _GENERIC_BINARY
    if kind == "torrent":  # a .torrent file from a search source (#90)
        return main in _TORRENT_OK or main in _GENERIC_BINARY
    if kind == "json":  # a search source's API (#92-#94)
        return main in _JSON_OK or main.endswith("+json") or main in _GENERIC_BINARY
    if kind == "page":  # an HTML page read for its data (the Spotify embed page, #162)
        return main in _PAGE_OK
    return False


def looks_like_markup(head: bytes) -> bool:
    """The start of an HTML, XML or JSON document: never a media file."""
    start = head.lstrip(b"\xef\xbb\xbf \t\r\n")[:1]
    return start in {b"<", b"{", b"["}


def is_jpeg(head: bytes) -> bool:
    return head.startswith(b"\xff\xd8\xff")


def is_png(head: bytes) -> bool:
    return head.startswith(b"\x89PNG\r\n\x1a\n")


def is_webp(head: bytes) -> bool:
    """A WebP file: a RIFF container whose form type is WEBP."""
    return len(head) >= 12 and head.startswith(b"RIFF") and head[8:12] == b"WEBP"


def _size_text(max_bytes: int) -> str:
    """A byte limit the way people read it: whole GiB/MiB/KiB, bytes below that.

    One helper for every "too large" message, so a 512 KiB cover limit is not called
    "0 MiB" (#71).
    """
    for unit, factor in (("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024)):
        if max_bytes and max_bytes % factor == 0:
            return f"{max_bytes // factor} {unit}"
    return f"{max_bytes} bytes"


# ------------------------------------------------------------------------------ the fetcher


@dataclass(frozen=True)
class Fetched:
    url: str  # the address of the final answer (after redirects)
    content_type: str
    body: bytes = b""
    size: int = 0


class SafeFetcher:
    """GET with the rules of this module. `proxy` EMPTY = connect directly."""

    def __init__(
        self,
        proxy: str = "",
        *,
        resolver: Resolver = system_resolver,
        dialer: Dialer | None = None,
        clock: Callable[[], float] = time.monotonic,
        blocked_networks: tuple[Network, ...] = (),
        own_networks: Callable[[], tuple[Network, ...]] = local_networks,
    ):
        self.proxy = proxy.strip()
        self._blocked = tuple(blocked_networks)
        self._own = own_networks
        self._own_cache: tuple[float, tuple[Network, ...]] | None = None
        self._resolver = resolver
        self._dial = dialer or make_dialer(self.proxy)
        self._clock = clock

    def __repr__(self) -> str:
        return f"SafeFetcher(proxy={'set' if self.proxy else 'none'})"

    def _blocked_networks(self) -> tuple[Network, ...]:
        """The configured networks plus this host's own, the latter re-read every few minutes
        (a DS-Lite provider can hand out a new prefix without a restart)."""
        now = self._clock()
        if self._own_cache is None or now - self._own_cache[0] > LOCAL_REFRESH_SECONDS:
            self._own_cache = (now, tuple(self._own()))
        return self._blocked + self._own_cache[1]

    # -- one request, following redirects --------------------------------------------------

    def _request(
        self,
        target: Target,
        ip: str,
        *,
        method: str = "GET",
        body: bytes | None = None,
        content_type: str | None = None,
        user_agent: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse, socket.socket]:
        sock = self._dial(target, ip)
        conn = http.client.HTTPConnection(target.host, target.port, timeout=READ_TIMEOUT)
        conn.sock = sock  # already connected (and TLS-wrapped for https) to the checked address
        headers = {
            "Host": target.host_header,
            "User-Agent": user_agent or f"youtube-premium/{__version__} (podcast fetcher)",
            "Accept": "*/*",
            "Accept-Encoding": "identity",
            "Connection": "close",
        }
        if content_type:
            headers["Content-Type"] = content_type
        if body is not None:
            headers["Content-Length"] = str(len(body))
        if extra_headers:
            headers.update(extra_headers)  # the caller's, for ONE exact host only (see `_open`)
        # Plain http through a proxy is an absolute-URI request, to the IP: the proxy never
        # looks the name up. (https goes through a CONNECT tunnel to the IP, see make_dialer.)
        if self.proxy and target.scheme == "http":
            shown = f"[{ip}]" if ":" in ip else ip
            request_target = f"http://{shown}:{target.port}{target.path}"
        else:
            request_target = target.path
        # A server that sends its headers one byte at a time must not hold this thread for long:
        # the per-read timeout alone would allow that. After the deadline the socket is shut down,
        # which makes the blocked read fail.
        timer = threading.Timer(HEADER_DEADLINE, _abort, args=(sock,))
        timer.daemon = True
        timer.start()
        try:
            conn.request(method, request_target, body=body, headers=headers)
            return conn, conn.getresponse(), sock
        except BaseException:
            conn.close()
            raise
        finally:
            timer.cancel()

    def _open(
        self,
        url: str,
        kind: str,
        *,
        require_https: bool = False,
        allow_host: Callable[[str], bool] | None = None,
        method: str = "GET",
        body: bytes | None = None,
        content_type: str | None = None,
        user_agent: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
        extra_headers_host: str | None = None,
        max_redirects: int = MAX_REDIRECTS,
    ):
        """Follow redirects (each hop fully checked); returns (conn, response, final Target,
        content type, the connected socket). `require_https` refuses a downgrade on any hop
        (used by the search downloads, whose gate allows https only, #91 review).

        `allow_host` is the source's download-host rule: every hop, including the final one,
        must pass it. A checked initial URL is not enough — an allowed host (or an open
        redirect on it) could send the download to an arbitrary public host.

        `method`/`body`/`content_type` are for JSON APIs (#92-#94). A redirect of a non-GET
        request is refused: repeating a POST silently at a new address would hide where the
        request really goes.

        `extra_headers` (an API's credentials, #136) are sent ONLY to `extra_headers_host`, that
        exact host name over https, on every hop: a redirect to any other host (or to http) gets
        none of them. Both must be given together. They are never logged. `max_redirects` lowers
        the limit of redirects (at most `MAX_REDIRECTS`).
        """
        if bool(extra_headers) != bool(extra_headers_host):
            raise ValueError("extra_headers and extra_headers_host belong together")
        limit = max(0, min(int(max_redirects), MAX_REDIRECTS))
        target = check_url(url)
        if require_https and target.scheme != "https":
            raise FetchError("blocked", "the address is not https")
        if allow_host is not None and not allow_host(target.host):
            raise FetchError("blocked", "the address is not one this source may use")
        for _hop in range(limit + 1):
            addresses = resolve_public(target, self._resolver, self._blocked_networks())
            hop_headers = (
                extra_headers
                if extra_headers and target.scheme == "https" and target.host == extra_headers_host
                else None
            )
            conn = response = sock = None
            last_error: Exception | None = None
            for ip in addresses[:MAX_ADDRESSES_TRIED]:
                try:
                    conn, response, sock = self._request(
                        target,
                        ip,
                        method=method,
                        body=body,
                        content_type=content_type,
                        user_agent=user_agent,
                        extra_headers=hop_headers,
                    )
                    break
                except (OSError, http.client.HTTPException, ssl.SSLError) as error:
                    last_error = error
            if response is None or conn is None or sock is None:
                logger.info(
                    "fetch failed",
                    extra={"host": target.host, "error": type(last_error).__name__},
                )
                if isinstance(last_error, ssl.SSLCertVerificationError):
                    # A wrong or expired certificate will not fix itself: say so instead of
                    # "could not be reached", which sounds temporary (#71).
                    raise FetchError(
                        "bad_response", f"{target.host}: the server's certificate was refused"
                    ) from None
                raise FetchError("network", f"{target.host} could not be reached") from None
            status = response.status
            if status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location") or ""
                conn.close()
                if method != "GET":
                    raise FetchError("bad_response", "the API redirected the request")
                if not location:
                    raise FetchError("bad_response", "a redirect without a destination")
                target = check_url(urljoin(target.url, location))
                if require_https and target.scheme != "https":
                    raise FetchError("blocked", "a redirect left https")
                if allow_host is not None and not allow_host(target.host):
                    raise FetchError("blocked", "a redirect left this source's hosts")
                continue
            if status in {404, 410}:
                conn.close()
                raise FetchError(
                    "not_found",
                    f"{target.host} answered: not found (HTTP {status})",
                    status=status,
                )
            if status == 429 or status >= 500:
                retry_after = (
                    _retry_after(response.getheader("Retry-After")) if status == 429 else None
                )
                conn.close()
                raise FetchError(
                    "temporary",
                    f"{target.host} answered HTTP {status}; try later",
                    status=status,
                    retry_after=retry_after,
                )
            if status != 200:
                conn.close()
                raise FetchError(
                    "bad_response", f"{target.host} answered HTTP {status}", status=status
                )
            encoding = (response.getheader("Content-Encoding") or "identity").lower()
            if encoding != "identity":
                conn.close()
                raise FetchError("bad_response", "the server sent a compressed answer")
            content_type = response.getheader("Content-Type") or ""
            if not content_type_ok(kind, content_type):
                conn.close()
                raise FetchError(
                    "bad_response",
                    f"unexpected content type {content_type.split(';')[0][:60]!r}",
                )
            return conn, response, target, content_type, sock
        raise FetchError("bad_response", f"more than {limit} redirects")

    @staticmethod
    def _declared_size(response: http.client.HTTPResponse, max_bytes: int) -> None:
        declared = response.getheader("Content-Length")
        if declared and declared.isdigit() and int(declared) > max_bytes:
            raise FetchError("too_large", f"the file is larger than {_size_text(max_bytes)}")

    # -- the two public ways to use it -------------------------------------------------------

    def fetch_bytes(
        self,
        url: str,
        *,
        kind: str,
        max_bytes: int,
        deadline_seconds: float = SMALL_DEADLINE,
        require_https: bool = False,
        allow_host: Callable[[str], bool] | None = None,
        method: str = "GET",
        body: bytes | None = None,
        content_type: str | None = None,
        user_agent: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
        extra_headers_host: str | None = None,
        max_redirects: int = MAX_REDIRECTS,
        truncate: bool = False,
    ) -> Fetched:
        """A small answer (feed, cover, JSON) in memory, within `deadline_seconds` altogether.

        `truncate`: an answer longer than `max_bytes` is cut there instead of failing (the head of
        an HTML page whose `<meta>` tags are all that is wanted, #162).

        `method`/`body`/`content_type` allow the safe POST that a JSON API like MediathekView
        needs; `user_agent` is the source's honest identification (#92-#94)."""
        conn, response, target, response_type, sock = self._open(
            url,
            kind,
            require_https=require_https,
            allow_host=allow_host,
            method=method,
            body=body,
            content_type=content_type,
            user_agent=user_agent,
            extra_headers=extra_headers,
            extra_headers_host=extra_headers_host,
            max_redirects=max_redirects,
        )
        started = self._clock()
        chunks: list[bytes] = []
        size = 0
        too_slow = FetchError("network", f"{target.host} answered too slowly")
        try:
            if not truncate:
                self._declared_size(response, max_bytes)
            with _Deadline(sock, deadline_seconds) as deadline:
                while True:
                    if deadline.expired.is_set() or self._clock() - started > deadline_seconds:
                        raise too_slow
                    try:
                        chunk = response.read(CHUNK)
                    except (OSError, http.client.HTTPException):
                        if deadline.expired.is_set():
                            raise too_slow from None
                        raise FetchError("network", f"{target.host} stopped answering") from None
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        if truncate:
                            chunks.append(chunk[: len(chunk) - (size - max_bytes)])
                            size = max_bytes
                            break
                        raise FetchError(
                            "too_large", f"the answer is larger than {_size_text(max_bytes)}"
                        )
                    chunks.append(chunk)
                if deadline.expired.is_set():  # the "end" was the shutdown: a cut-off answer
                    raise too_slow
        finally:
            conn.close()
        return Fetched(target.url, response_type, b"".join(chunks), size)

    def download(
        self,
        url: str,
        destination: Path,
        *,
        kind: str,
        max_bytes: int,
        deadline_seconds: float = 3600.0,
        progress: Callable[[int, int | None], None] | None = None,
        require_https: bool = False,
        allow_host: Callable[[str], bool] | None = None,
        user_agent: str | None = None,
    ) -> Fetched:
        """Stream a big answer into `destination` (which must not exist yet)."""
        conn, response, target, content_type, sock = self._open(
            url,
            kind,
            require_https=require_https,
            allow_host=allow_host,
            user_agent=user_agent,
        )
        started = self._clock()
        too_slow = FetchError("network", "the download took too long and was stopped")
        total_text = response.getheader("Content-Length")
        total = int(total_text) if total_text and total_text.isdigit() else None
        written = 0
        try:
            self._declared_size(response, max_bytes)
            out = destination.open("xb")  # FileExistsError here: nothing of ours to clean up
        except BaseException:
            conn.close()
            raise
        try:
            with out, _Deadline(sock, deadline_seconds) as deadline:
                while True:
                    if deadline.expired.is_set() or self._clock() - started > deadline_seconds:
                        raise too_slow
                    try:
                        chunk = response.read(CHUNK)
                    except (OSError, http.client.HTTPException):
                        if deadline.expired.is_set():
                            raise too_slow from None
                        raise FetchError(
                            "network", f"{target.host} stopped answering during the download"
                        ) from None
                    if not chunk:
                        break
                    if written == 0 and looks_like_markup(chunk[:64]):
                        raise FetchError(
                            "bad_response", "the server sent a web page instead of the file"
                        )
                    written += len(chunk)
                    if written > max_bytes:
                        raise FetchError(
                            "too_large", f"the file is larger than {_size_text(max_bytes)}"
                        )
                    out.write(chunk)
                    if progress is not None:
                        progress(written, total)
                if deadline.expired.is_set():  # the "end" was the shutdown: a cut-off file
                    raise too_slow
            if total is not None and written < total:
                raise FetchError("network", "the download ended early")
            if written == 0:
                raise FetchError("bad_response", "the server sent an empty file")
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        finally:
            conn.close()
        return Fetched(target.url, content_type, b"", written)
