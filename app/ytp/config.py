"""Configuration, read once from the environment at startup (issue #8).

Everything the app needs comes from environment variables, so the same image runs in
Compose, in a test and on a laptop with nothing but `env` changing. The names are the ones
in `.env.example`; docker-compose.yml passes the app the ones it needs.

Standard library only: a small frozen dataclass is enough, and it keeps the image small.
All problems are collected and reported together, so a bad .env is fixed in one go.
"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from . import accounts, passwords, resolution
from .egress import parse_networks
from .search import names as search_source_names

LOG_LEVELS = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")

# Media type -> the environment variable naming its library folder (relative to DATA_ROOT).
# Same variables and meaning as .env.example and scripts/host/create-layout.sh.
LIBRARY_VARS = {
    "movies": "MEDIA_DIR_MOVIES",
    "series": "MEDIA_DIR_SERIES",
    "audiobooks": "MEDIA_DIR_AUDIOBOOKS",
    "music": "MEDIA_DIR_MUSIC",
    "podcasts": "MEDIA_DIR_PODCASTS",
    "youtube": "MEDIA_DIR_YOUTUBE",
}

# Every environment name `from_env` reads. One list, so `.env.example`, compose and
# docs/configuration.md can be checked against it (tests/unit/test_app_config.py).
ENV_SETTINGS = (
    "LOG_LEVEL",
    "APP_HOST",
    "APP_PORT",
    "DATA_ROOT",
    "CONFIG_DIR",
    *LIBRARY_VARS.values(),
    "JELLYFIN_URL",
    "JELLYFIN_API_KEY",
    "JELLYFIN_PLAYLIST_USER",
    "QBIT_URL",
    "QBIT_USER",
    "QBIT_PASSWORD",
    "UMASK",
    "WATCHDOG_STATUS_URL",
    "TRUSTED_PROXY",
    "YTDLP_PROXY",
    "YOUTUBE_PROBE_TIMEOUT",
    "YOUTUBE_MAX_HEIGHT",
    "SUBSCRIPTION_POLL_MINUTES",
    "PODCAST_PROXY",
    "PODCAST_POLL_MINUTES",
    "MAGNET_STALL_DAYS",
    "APP_ADMIN_USER",
    "APP_ADMIN_PASSWORD_HASH",
    "INTERNET_CHECK_HOST",
    "INTERNET_CHECK_PORT",
    "HOME_PUBLIC_IP",
    "FETCH_BLOCKED_NETWORKS",
    "SEARCH_SOURCES",
    "SEARCH_DIRECT_MAX_GB",
    "PODCASTINDEX_API_KEY",
    "PODCASTINDEX_API_SECRET",
    "TMDB_READ_TOKEN",
    "BACKCATALOG_RATE_LIMIT",
    "MEDIATHEK_POLL_MINUTES",
    "NOTIFY_URL",
    "NOTIFY_TOKEN",
    "NOTIFY_LINK_BASE",
    "NOTIFY_LANGUAGE",
)
# Development/test-only names: compose never passes them (docs/configuration.md says so).
ENV_DEV_ONLY = frozenset({"APP_HOST", "APP_PORT", "CONFIG_DIR"})


class ConfigError(Exception):
    """The environment is not usable. `problems` lists every reason, one per line."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("invalid configuration:\n  " + "\n  ".join(problems))


MIN_RATE_LIMIT = 10 * 1024  # slower than this and no video would ever finish
_RATE_LIMIT = re.compile(r"(\d{1,6})([KMG]?)", re.IGNORECASE)


def parse_rate_limit(raw: str) -> int | None:
    """`1M`, `500K`, `2G` or a plain number of bytes -> bytes per second (1024 based); None for
    anything else and for a speed below `MIN_RATE_LIMIT`. Whole numbers only: no `1.5M`."""
    match = _RATE_LIMIT.fullmatch(raw.strip())
    if match is None:
        return None
    unit = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}[match.group(2).upper()]
    value = int(match.group(1)) * unit
    return value if value >= MIN_RATE_LIMIT else None


def _bounded_int(
    raw: str, *, low: int, high: int, default: int, problems: list[str], message: str
) -> int:
    """A whole number in `low..high` from `raw`, or the default and a problem."""
    if raw.isdigit() and low <= int(raw) <= high:
        return int(raw)
    problems.append(message)
    return default


@dataclass(frozen=True)
class Settings:
    log_level: str = "INFO"
    host: str = "0.0.0.0"  # inside the container; compose publishes no port (see docs)
    port: int = 8000
    data_root: Path = Path("/data")
    config_dir: Path = Path("/config")
    # media type -> folder name relative to data_root, e.g. {"audiobooks": "Hörbücher"}
    library_dirs: Mapping[str, str] = field(default_factory=dict)
    jellyfin_url: str = ""
    # A secret: never shown in repr/str, never logged (see logging_setup.redact).
    jellyfin_api_key: str = field(default="", repr=False)
    # The Jellyfin user that owns the playlists the app makes for a YouTube playlist (#156); an API
    # key is no user. Empty = the first administrator.
    jellyfin_playlist_user: str = ""
    # qBittorrent's Web UI, reached over the compose bridge (it lives in gluetun's namespace).
    qbit_url: str = "http://gluetun:8080"
    qbit_user: str = "admin"
    # A secret, like the Jellyfin key: never in repr/str or a log line.
    qbit_password: str = field(default="", repr=False)
    # File mode mask for the folders the organizer creates (UMASK in .env; 002 keeps the group
    # able to write, which the other media users need). Applied once at startup, see __main__.
    # The default matches .env.example (002, group-writable), so a run outside compose behaves
    # like the stack (#73).
    umask: int = 0o002
    # The watchdog's status page (it lives in its own container; the UI badge reads it, #22).
    watchdog_status_url: str = "http://watchdog:8090"
    # The reverse proxy (the compose service "proxy") is the only peer whose X-Forwarded-For is
    # believed, for the login brake (#76). EMPTY = believe no header.
    trusted_proxy: str = "proxy"
    # Where yt-dlp's requests go out: gluetun's HTTP proxy by default, so YouTube is asked
    # through the VPN. EMPTY = ask directly from the home line. See docs/youtube.md.
    ytdlp_proxy: str = "http://gluetun:8888"
    youtube_probe_timeout: float = 25.0
    # Tallest YouTube video to download, in pixels: 0 (best) or one of resolution.MAX_HEIGHTS
    # (the same fixed list the form, the accounts and the database use); a disk-space knob (#73).
    youtube_max_height: int = 1080
    # How often a subscribed channel's feed is looked at, in minutes (0 = never; see #20).
    subscription_poll_minutes: int = 60
    # Where podcast feeds and episodes are fetched through (#34): gluetun's HTTP proxy by default,
    # so the VPN carries them too. EMPTY = fetch directly. Only http:// proxies are supported.
    podcast_proxy: str = "http://gluetun:8888"
    # How often a subscribed podcast's feed is looked at, in minutes (0 = never). Slower than the
    # YouTube channels: a podcast publishes a few times a week at most.
    podcast_poll_minutes: int = 240
    # How often a subscribed Mediathek programme is looked at, in minutes (0 = never; #154). Six
    # hours by default; a programme's own interval overrides it. The source allows one request per
    # second, a look is one request in the common case.
    mediathek_poll_minutes: int = 360
    # Give up on a magnet link with no progress for this many days; 0 = never (#40).
    magnet_stall_days: int = 7
    # The first admin account (#44): created from these at start if it does not exist, and its
    # password is reset to this hash whenever the hash in .env changes (the way to recover a lost
    # admin password). The hash is made by scripts/app/set_admin.py; empty = no bootstrap.
    admin_user: str = "admin"
    admin_password_hash: str = field(default="", repr=False)
    # The dashboard's "internet" check opens a TCP connection to this host:port every 30 s while
    # a dashboard is open (#63). A host the app contacts anyway; EMPTY = check off (reported as
    # "unknown", never "ok"). Only the host name is ever logged.
    internet_check_host: str = "www.youtube.com"
    internet_check_port: int = 443
    # Networks the app never fetches from (podcasts): HOME_PUBLIC_IP plus FETCH_BLOCKED_NETWORKS,
    # i.e. the home network's own global IPv6 prefixes. Semi-secret like HOME_PUBLIC_IP: never in
    # repr/str or a log line, only the count (see `summary`).
    fetch_blocked_networks: tuple = field(default=(), repr=False)
    # The search page (#86): the sources switched on at start, names from ytp.search.REGISTRY
    # only (an unknown name stops the app). EMPTY = every source that is on by default (YouTube
    # is not). An admin's switch in the app wins over this and survives a restart.
    search_sources: tuple[str, ...] = ()
    # The biggest file a direct download from a search result may be, in GB (#86, #91).
    search_direct_max_gb: int = 90
    # The speed limit of every back-catalogue download (#137), in bytes per second. The env value
    # is written like yt-dlp's `--limit-rate`: a number with K, M or G (1024 based), e.g. `1M`.
    backcatalog_rate_limit: int = 1024**2
    # The Podcast Index API (#136), registered by the owner and set in .env only. Without both the
    # source is listed as unavailable ("API key missing"); the app starts normally. Never in a
    # repr, a log line, a message or a test: `repr=False`, and `summary()` only says whether
    # they are set.
    podcastindex_api_key: str = field(default="", repr=False)
    podcastindex_api_secret: str = field(default="", repr=False)
    # Names of the two that were set but not usable (half a pair, or with a space or a control
    # character in it): the start logs these names, never a value.
    podcastindex_problems: tuple[str, ...] = ()
    # The TMDb API Read Access Token (#145), used only for optional Pirate Bay posters. Like
    # the Podcast Index credentials it is never in a repr, a log line or a message. Empty = the
    # feature is off and the source stays compact.
    tmdb_read_token: str = field(default="", repr=False)
    # The name of the variable when it was set but not usable (a space, a control character or
    # an absurd length). The value itself is never kept or logged.
    tmdb_read_token_problems: tuple[str, ...] = ()
    # Push notifications for finished and failed downloads (#153), through the owner's own ntfy
    # server. `notify_url` is the topic URL (EMPTY = off) and works like a password, so it is
    # never in a repr, a log line or an answer; only its host is ever shown. `notify_token` is
    # sent as a bearer token. `notify_link_base` is the app's own LAN address for the link in
    # a message ("" = no link); `notify_language` is the language of the message texts.
    notify_url: str = field(default="", repr=False)
    notify_token: str = field(default="", repr=False)
    notify_link_base: str = ""
    notify_language: str = "de"

    @property
    def notify_configured(self) -> bool:
        return bool(self.notify_url)

    @property
    def podcastindex_configured(self) -> bool:
        return bool(self.podcastindex_api_key and self.podcastindex_api_secret)

    @property
    def tmdb_configured(self) -> bool:
        return bool(self.tmdb_read_token)

    @property
    def search_direct_max_bytes(self) -> int:
        return self.search_direct_max_gb * 1_000_000_000

    @property
    def qbit_configured(self) -> bool:
        return bool(self.qbit_url and self.qbit_user and self.qbit_password)

    @property
    def jellyfin_configured(self) -> bool:
        return bool(self.jellyfin_url and self.jellyfin_api_key)

    @property
    def database_path(self) -> Path:
        """The SQLite file, in the /config bind mount (./config/app on the host)."""
        return self.config_dir / "app.db"

    @property
    def logo_dir(self) -> Path:
        """The stored subscription logos (#133), beside the database in the /config bind mount."""
        return self.config_dir / "logos"

    @property
    def thumb_dir(self) -> Path:
        """The cached search thumbnails (#135): in the /config bind mount, never in /tmp (a tmpfs
        counted against the container's memory limit since #113)."""
        return self.config_dir / "cache" / "thumbs"

    @property
    def downloads_dir(self) -> Path:
        return self.data_root / "downloads"

    def library_path(self, media_type: str) -> Path:
        return self.data_root / self.library_dirs[media_type]

    def summary(self) -> dict[str, object]:
        """A log-safe description of the configuration (no secrets)."""
        return {
            "log_level": self.log_level,
            "data_root": str(self.data_root),
            "libraries": dict(self.library_dirs),
            "jellyfin_url": self.jellyfin_url or None,
            "jellyfin_configured": self.jellyfin_configured,
            "qbit_url": self.qbit_url,
            "qbit_user": self.qbit_user,
            "qbit_configured": self.qbit_configured,
            "trusted_proxy": self.trusted_proxy or None,
            "fetch_blocked_networks": len(self.fetch_blocked_networks),
            "internet_check": (
                f"{self.internet_check_host}:{self.internet_check_port}"
                if self.internet_check_host
                else None
            ),
            "admin_user": self.admin_user,
            "admin_bootstrap": bool(self.admin_password_hash),
            "search_sources": list(self.search_sources) or "default",
            "search_direct_max_gb": self.search_direct_max_gb,
            "backcatalog_rate_limit": self.backcatalog_rate_limit,
            "podcastindex": "configured" if self.podcastindex_configured else "no key",
            "notify": "configured" if self.notify_configured else "off",
            "tmdb": (
                "configured"
                if self.tmdb_configured
                else ("invalid" if self.tmdb_read_token_problems else "no token")
            ),
        }

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if environ is None else environ
        problems: list[str] = []

        def text(name: str, default: str = "") -> str:
            """The trimmed value; unset and empty both mean "use the default"."""
            return env.get(name, "").strip() or default

        log_level = text("LOG_LEVEL", "INFO").upper() or "INFO"
        if log_level not in LOG_LEVELS:
            problems.append(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}, got {log_level!r}")

        # APP_HOST and APP_PORT are for development and tests only: docker-compose.yml never
        # passes them. The image, its health check and the Caddyfile hard-code port 8000
        # (`EXPOSE 8000`, `/health` on 127.0.0.1:8000, `reverse_proxy app:8000`), so changing
        # the port in `.env` would not work anyway (#73).
        raw_port = text("APP_PORT", "8000")
        port = _bounded_int(
            raw_port,
            low=1,
            high=65535,
            default=8000,
            problems=problems,
            message=f"APP_PORT must be a port number (1-65535), got {raw_port!r}",
        )

        # The path INSIDE the container. In `.env` the same name is the HOST path of the media
        # volume: compose mounts that at /data and never passes DATA_ROOT to the app (#73).
        data_root = Path(text("DATA_ROOT", "/data"))
        if not data_root.is_absolute():
            problems.append(f"DATA_ROOT must be an absolute path, got {str(data_root)!r}")
        # CONFIG_DIR is dev-only too: compose always mounts the app's folder at /config.
        config_dir = Path(text("CONFIG_DIR", "/config"))
        if not config_dir.is_absolute():
            problems.append(f"CONFIG_DIR must be an absolute path, got {str(config_dir)!r}")

        library_dirs: dict[str, str] = {}
        for media_type, var in LIBRARY_VARS.items():
            name = text(var)
            if not name:
                problems.append(f"{var} must be set (library folder for {media_type})")
            elif not valid_folder_name(name):
                problems.append(
                    f"{var}={name!r} must be a single folder name relative to DATA_ROOT"
                )
            else:
                library_dirs[media_type] = name
        if len(set(library_dirs.values())) != len(library_dirs):
            problems.append("every library needs its own folder: two MEDIA_DIR_* values are equal")

        jellyfin_url = text("JELLYFIN_URL").rstrip("/")
        if jellyfin_url:
            parsed = urlparse(jellyfin_url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                problems.append(f"JELLYFIN_URL must be an http(s) address, got {jellyfin_url!r}")

        qbit_url = text("QBIT_URL", "http://gluetun:8080").rstrip("/")
        parsed_qbit = urlparse(qbit_url)
        if parsed_qbit.scheme not in {"http", "https"} or not parsed_qbit.hostname:
            problems.append(f"QBIT_URL must be an http(s) address, got {qbit_url!r}")
        elif parsed_qbit.path.strip("/"):
            problems.append(f"QBIT_URL must be host[:port] without a path, got {qbit_url!r}")

        umask = 0o002
        raw_umask = text("UMASK", "002")
        if re.fullmatch(r"0?[0-7]{3}", raw_umask):
            umask = int(raw_umask, 8)
        else:
            problems.append(f"UMASK must be an octal mask like 002, got {raw_umask!r}")

        watchdog_url = text("WATCHDOG_STATUS_URL", "http://watchdog:8090").rstrip("/")
        parsed_watchdog = urlparse(watchdog_url)
        if parsed_watchdog.scheme != "http" or not parsed_watchdog.hostname:
            problems.append(f"WATCHDOG_STATUS_URL must be an http address, got {watchdog_url!r}")
        elif parsed_watchdog.path.strip("/"):
            problems.append(
                f"WATCHDOG_STATUS_URL must be host[:port] without a path, got {watchdog_url!r}"
            )

        raw_trusted = env.get("TRUSTED_PROXY")  # unset = default, set but empty = trust nobody
        trusted_proxy = "proxy" if raw_trusted is None else raw_trusted.strip()
        if trusted_proxy and not valid_host(trusted_proxy):
            problems.append("TRUSTED_PROXY must be a host name or IP address, or empty")

        raw_proxy = env.get("YTDLP_PROXY")  # unset = default, set but empty = no proxy
        proxy = "http://gluetun:8888" if raw_proxy is None else raw_proxy.strip()
        if proxy and urlparse(proxy).scheme not in {"http", "https", "socks5", "socks5h"}:
            problems.append("YTDLP_PROXY must be an http(s) or socks5 address, or empty")
        raw_timeout = text("YOUTUBE_PROBE_TIMEOUT", "25")
        try:
            probe_timeout = float(raw_timeout)
        except ValueError:
            probe_timeout = 25.0
            problems.append(
                f"YOUTUBE_PROBE_TIMEOUT must be a number of seconds, got {raw_timeout!r}"
            )
        else:
            if not 3 <= probe_timeout <= 120:
                problems.append("YOUTUBE_PROBE_TIMEOUT must be between 3 and 120 seconds")

        raw_height = text("YOUTUBE_MAX_HEIGHT", "1080")
        max_height = 1080
        heights = ", ".join(str(height) for height in resolution.MAX_HEIGHTS[1:])
        # The same fixed list as the form, the accounts and the database (#47, #65): a value
        # the rest of the app refuses at request time must be refused at start instead (#73).
        if raw_height.isdigit() and resolution.valid(int(raw_height)):
            max_height = int(raw_height)
        else:
            problems.append(f"YOUTUBE_MAX_HEIGHT must be 0 (best) or one of {heights}")

        raw_poll = text("SUBSCRIPTION_POLL_MINUTES", "60")
        poll_minutes = 60
        if raw_poll.isdigit() and (int(raw_poll) == 0 or 15 <= int(raw_poll) <= 1440):
            poll_minutes = int(raw_poll)
        else:
            problems.append("SUBSCRIPTION_POLL_MINUTES must be 0 (off) or between 15 and 1440")

        raw_podcast_proxy = env.get("PODCAST_PROXY")  # unset = default, set but empty = direct
        podcast_proxy = (
            "http://gluetun:8888" if raw_podcast_proxy is None else raw_podcast_proxy.strip()
        )
        if podcast_proxy:
            parsed_proxy = urlparse(podcast_proxy)
            if parsed_proxy.scheme != "http" or not parsed_proxy.hostname:
                problems.append("PODCAST_PROXY must be an http:// address (host:port), or empty")

        raw_podcast_poll = text("PODCAST_POLL_MINUTES", "240")
        podcast_poll = 240
        if raw_podcast_poll.isdigit() and (
            int(raw_podcast_poll) == 0 or 30 <= int(raw_podcast_poll) <= 1440
        ):
            podcast_poll = int(raw_podcast_poll)
        else:
            problems.append("PODCAST_POLL_MINUTES must be 0 (off) or between 30 and 1440")

        raw_mediathek_poll = text("MEDIATHEK_POLL_MINUTES", "360")
        mediathek_poll = 360
        if raw_mediathek_poll.isdigit() and (
            int(raw_mediathek_poll) == 0 or 60 <= int(raw_mediathek_poll) <= 1440
        ):
            mediathek_poll = int(raw_mediathek_poll)
        else:
            problems.append("MEDIATHEK_POLL_MINUTES must be 0 (off) or between 60 and 1440")

        raw_stall = text("MAGNET_STALL_DAYS", "7")
        stall_days = _bounded_int(
            raw_stall,
            low=0,
            high=365,
            default=7,
            problems=problems,
            message="MAGNET_STALL_DAYS must be 0 (never) or a number of days up to 365",
        )

        admin_user = text("APP_ADMIN_USER", "admin")
        if accounts.check_username(admin_user):
            problems.append("APP_ADMIN_USER must be 3 to 64 characters: letters, digits, . _ -")
        admin_hash = text("APP_ADMIN_PASSWORD_HASH", "")
        if admin_hash == "changeme":
            admin_hash = ""  # the template's placeholder: nothing set yet
        elif admin_hash and not passwords.is_hash(admin_hash):
            problems.append(
                "APP_ADMIN_PASSWORD_HASH is not a hash made by scripts/app/set_admin.py"
            )

        raw_check_host = env.get("INTERNET_CHECK_HOST")  # unset = default, set but empty = off
        check_host = "www.youtube.com" if raw_check_host is None else raw_check_host.strip()
        if check_host and not valid_host(check_host):
            problems.append("INTERNET_CHECK_HOST must be a host name or IP address, or empty")
        raw_check_port = text("INTERNET_CHECK_PORT", "443")
        check_port = _bounded_int(
            raw_check_port,
            low=1,
            high=65535,
            default=443,
            problems=problems,
            message=f"INTERNET_CHECK_PORT must be a port number (1-65535), got {raw_check_port!r}",
        )

        blocked: list = []
        for name in ("HOME_PUBLIC_IP", "FETCH_BLOCKED_NETWORKS"):
            try:
                blocked.extend(parse_networks(env.get(name, "")))
            except ValueError as exc:  # names the entry's position, never its value
                problems.append(f"{name}: {exc}")

        search_sources: list[str] = []
        known = search_source_names()
        for raw_name in text("SEARCH_SOURCES").split(","):
            name = raw_name.strip()
            if not name:
                continue
            if name not in known:
                problems.append(
                    f"SEARCH_SOURCES names {name!r}, which is not a search source of this app"
                    + (f" (known: {', '.join(known)})" if known else " (none is built in yet)")
                )
            elif name not in search_sources:
                search_sources.append(name)
        raw_max_gb = text("SEARCH_DIRECT_MAX_GB", "90")
        direct_max_gb = _bounded_int(
            raw_max_gb,
            low=1,
            high=2000,
            default=90,
            problems=problems,
            message="SEARCH_DIRECT_MAX_GB must be a number of GB between 1 and 2000",
        )

        raw_rate = text("BACKCATALOG_RATE_LIMIT", "1M")
        rate_limit = parse_rate_limit(raw_rate)
        if rate_limit is None:
            rate_limit = 1024**2
            problems.append(
                "BACKCATALOG_RATE_LIMIT must be a speed like 1M or 500K (K, M or G per second, "
                f"at least {MIN_RATE_LIMIT // 1024}K), got {raw_rate!r}"
            )

        # The Podcast Index credentials (#136): usable only as a pair, printable without spaces, at
        # most 200 characters (they go into HTTP headers). Anything else counts as "not set" and
        # is reported by name at start; it never stops the app.
        podcastindex = {
            "PODCASTINDEX_API_KEY": text("PODCASTINDEX_API_KEY"),
            "PODCASTINDEX_API_SECRET": text("PODCASTINDEX_API_SECRET"),
        }
        podcastindex_problems = [
            name
            for name, value in podcastindex.items()
            if value and (len(value) > 200 or not value.isprintable() or " " in value)
        ]
        key = podcastindex["PODCASTINDEX_API_KEY"]
        secret = podcastindex["PODCASTINDEX_API_SECRET"]
        if podcastindex_problems or not (key and secret):
            if (key or secret) and not podcastindex_problems:
                podcastindex_problems = [name for name, value in podcastindex.items() if not value]
            key = secret = ""

        # The optional TMDb read token (#145): a single long JWT-like value. A value with a
        # space, a control character or an absurd length is treated as unset; only its name is
        # kept, never the value itself.
        tmdb_token = text("TMDB_READ_TOKEN")
        tmdb_problems: list[str] = []
        if tmdb_token and (
            len(tmdb_token) > 1000
            or not tmdb_token.isprintable()
            or any(char.isspace() for char in tmdb_token)
        ):
            tmdb_problems = ["TMDB_READ_TOKEN"]
            tmdb_token = ""

        # Push notifications (#153). The URL and the token are secrets: a problem names the
        # variable, never the value.
        notify_url = text("NOTIFY_URL")
        if notify_url:
            parsed_notify = urlparse(notify_url)
            if parsed_notify.scheme not in {"http", "https"} or not parsed_notify.hostname:
                problems.append("NOTIFY_URL must be an http(s) address (its value is not shown)")
        notify_token = text("NOTIFY_TOKEN")
        if notify_token and (not notify_token.isprintable() or " " in notify_token):
            problems.append("NOTIFY_TOKEN must not contain spaces or control characters")
        notify_link_base = text("NOTIFY_LINK_BASE").rstrip("/")
        if notify_link_base:
            parsed_link = urlparse(notify_link_base)
            if (
                parsed_link.scheme not in {"http", "https"}
                or not parsed_link.hostname
                or parsed_link.path.strip("/")
            ):
                problems.append(
                    f"NOTIFY_LINK_BASE must be scheme://host[:port] without a path, "
                    f"got {notify_link_base!r}"
                )
        notify_language = text("NOTIFY_LANGUAGE", "de").lower()
        if notify_language not in {"de", "en"}:
            problems.append(f"NOTIFY_LANGUAGE must be de or en, got {notify_language!r}")

        if problems:
            raise ConfigError(problems)
        return cls(
            notify_url=notify_url,
            notify_token=notify_token,
            notify_link_base=notify_link_base,
            notify_language=notify_language,
            podcastindex_api_key=key,
            podcastindex_api_secret=secret,
            podcastindex_problems=tuple(podcastindex_problems),
            tmdb_read_token=tmdb_token,
            tmdb_read_token_problems=tuple(tmdb_problems),
            log_level=log_level,
            # Dev-only, like APP_PORT (see above): compose never passes this.
            host=text("APP_HOST", "0.0.0.0"),
            port=port,
            data_root=data_root,
            config_dir=config_dir,
            library_dirs=library_dirs,
            jellyfin_url=jellyfin_url,
            jellyfin_api_key=text("JELLYFIN_API_KEY"),
            jellyfin_playlist_user=text("JELLYFIN_PLAYLIST_USER"),
            qbit_url=qbit_url,
            qbit_user=text("QBIT_USER", "admin"),
            qbit_password=text("QBIT_PASSWORD"),
            umask=umask,
            watchdog_status_url=watchdog_url,
            trusted_proxy=trusted_proxy,
            ytdlp_proxy=proxy,
            youtube_probe_timeout=probe_timeout,
            youtube_max_height=max_height,
            subscription_poll_minutes=poll_minutes,
            podcast_proxy=podcast_proxy,
            podcast_poll_minutes=podcast_poll,
            mediathek_poll_minutes=mediathek_poll,
            magnet_stall_days=stall_days,
            admin_user=admin_user,
            admin_password_hash=admin_hash,
            internet_check_host=check_host,
            internet_check_port=check_port,
            fetch_blocked_networks=tuple(blocked),
            search_sources=tuple(search_sources),
            search_direct_max_gb=direct_max_gb,
            backcatalog_rate_limit=rate_limit,
        )


HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def valid_host(value: str) -> bool:
    """A host name (letters, digits, hyphens, dots) or an IP address; no scheme, port or path."""
    try:
        ipaddress.ip_address(value)
    except ValueError:
        pass
    else:
        return True
    return len(value) <= 253 and all(HOST_LABEL.fullmatch(label) for label in value.split("."))


def valid_folder_name(name: str) -> bool:
    """One path component: nothing that could leave DATA_ROOT or be read as an option."""
    return (
        name not in {"", ".", ".."}
        and "/" not in name
        and "\\" not in name
        and not name.startswith("-")
        and name.isprintable()
    )
