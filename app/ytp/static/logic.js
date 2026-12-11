/* Pure helpers of the submission form (no DOM), so they can be tested with node. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.Logic = factory();
  }
})(this, function () {
  "use strict";

  var MAX_NUMBER = 9999;
  var MIN_YEAR = 1870;

  function detectMode(text) {
    var value = String(text || "").trim().toLowerCase();
    if (value.indexOf("magnet:") === 0) return "magnet";
    if (/^https?:\/\/([a-z0-9-]+\.)*(youtube\.com|youtu\.be)(\/|$)/.test(value)) return "youtube";
    /* Any other web address is taken for a podcast feed; the server decides whether it is one. */
    if (/^https?:\/\/[^\s\/?#]+/.test(value)) return "podcast";
    return null;
  }

  /* Worth asking YouTube about: a YouTube address that names an 11-character video id. */
  function looksLikeVideoUrl(text) {
    var value = String(text || "").trim();
    return detectMode(value) === "youtube" && /(v=|youtu\.be\/|\/shorts\/|\/embed\/|\/live\/)[A-Za-z0-9_-]{11}/.test(value);
  }

  /* Worth reading as a feed: a web address that is not YouTube. */
  function looksLikeFeedUrl(text) {
    return detectMode(String(text || "").trim()) === "podcast";
  }

  function format(template, vars) {
    return String(template).replace(/\{(\w+)\}/g, function (all, key) {
      return vars && key in vars ? String(vars[key]) : all;
    });
  }

  function toNumber(text) {
    var value = String(text == null ? "" : text).trim();
    return /^\d+$/.test(value) ? parseInt(value, 10) : value;
  }

  /* Seasons (#52): "2", "1-3", "1,2,5" or "1-3,5" -> sorted unique list, or null. Mirrors
     ytp.metadata.parse_seasons; the server stays the judge. */
  var MAX_SEASONS = 50;
  var MAX_SEASON_SPEC_LENGTH = 1000;
  function parseSeasons(text) {
    var spec = String(text == null ? "" : text).trim();
    if (spec === "") return null;
    if (spec.length > MAX_SEASON_SPEC_LENGTH) return null;
    var seen = {};
    var count = 0;
    var parts = spec.split(",");
    for (var i = 0; i < parts.length; i++) {
      var token = parts[i].trim();
      var match = /^([0-9]+)\s*(?:-\s*([0-9]+))?$/.exec(token);
      if (!match) return null;
      var start = parseInt(match[1], 10);
      var end = match[2] === undefined ? start : parseInt(match[2], 10);
      if (start > end) return null;
      for (var season = start; season <= end; season++) {
        if (season > MAX_NUMBER) return null;
        if (!seen[season]) {
          seen[season] = true;
          count += 1;
          if (count > MAX_SEASONS) return null;
        }
      }
    }
    return Object.keys(seen).map(Number).sort(function (a, b) { return a - b; });
  }

  /* values: {title, year, season, episode, pack, paket, author, artist, album} */
  function magnetMetadata(type, values) {
    var text = function (key) { return String(values[key] == null ? "" : values[key]).trim(); };
    if (type === "movies") {
      var movie = { type: type, title: text("title"), year: toNumber(values.year) };
      /* Only send it when it is on: a normal movie stores exactly what it did before (#84). */
      if (values.paket) movie.paket = true;
      return movie;
    }
    if (type === "series") {
      /* The season stays text here: it may be a range or a list, and the server parses it. */
      var meta = { type: type, title: text("title"), season: text("season") };
      if (!values.pack && text("episode") !== "") meta.episode = toNumber(values.episode);
      return meta;
    }
    if (type === "audiobooks") return { type: type, author: text("author"), title: text("title") };
    if (type === "music") return { type: type, artist: text("artist"), album: text("album") };
    throw new Error("unknown type " + type);
  }

  function magnetPayload(link, type, values, highPriority) {
    var body = { magnet: String(link).trim(), metadata: magnetMetadata(type, values) };
    if (highPriority) body.high_priority = true;
    return body;
  }

  /* target: "video" (the default), "podcast" or "music"; audioOnly means nothing for a video.
     maxHeight is the chosen cap (0 = best); audio-only and podcast downloads ignore it.
     highPriority starts the job before normal queued downloads (#51). */
  function youtubePayload(link, channel, title, target, audioOnly, album, maxHeight, highPriority, sponsorblock) {
    var body = { url: String(link).trim(), channel: String(channel).trim(), title: String(title).trim() };
    if (target === "podcast" || target === "music") {
      body.target = target;
      if (audioOnly) body.audio_only = true;
    }
    /* Music: channel is the artist, title the track; an empty album means a single (the server names it). */
    if (target === "music" && album != null && String(album).trim()) body.album = String(album).trim();
    if (target !== "podcast" && !audioOnly && maxHeight != null && String(maxHeight).trim() !== "") {
      body.max_height = toNumber(maxHeight);
    }
    if (sponsorblock) body.sponsorblock = sponsorblock;   // empty = the server default (#152)
    if (highPriority) body.high_priority = true;
    return body;
  }

  /* The body of POST /api/subscriptions for a channel; target "video" sends nothing extra.
     maxHeight is the subscription's own cap for new videos (#65); empty = server default. */
  function subscribePayload(channel, name, backfill, target, audioOnly, maxHeight) {
    var body = { channel: String(channel).trim() };
    if (name && String(name).trim()) body.name = String(name).trim();
    if (backfill != null) body.backfill = backfill;
    if (target === "podcast") {
      body.target = "podcast";
      if (audioOnly) body.audio_only = true;
    }
    if (target !== "podcast" && maxHeight != null && String(maxHeight).trim() !== "") {
      body.max_height = toNumber(maxHeight);
    }
    return body;
  }

  var MAX_PODCAST_BACKFILL = 20;
  var MAX_CHANNEL_BACKFILL = 15;

  /* The requests a podcast form sends: {episode, subscribe}, each null when not wanted.
     values: {name, episode (a key or ""), subscribe (bool), backfill (text)} */
  function podcastPayloads(link, values, highPriority) {
    var feed = String(link).trim();
    var name = String(values.name == null ? "" : values.name).trim();
    var episode = null;
    var subscribe = null;
    if (values.episode) {
      episode = { feed: feed, key: String(values.episode) };
      if (name) episode.name = name;
      if (highPriority) episode.high_priority = true;
    }
    if (values.subscribe) {
      subscribe = { feed: feed, backfill: toNumber(values.backfill === "" ? "0" : values.backfill) };
      if (name) subscribe.name = name;
    }
    var backlog = null;
    if (values.all) {
      backlog = { feed: feed };
      if (name) backlog.name = name;
    }
    return { episode: episode, subscribe: subscribe, backlog: backlog };
  }

  var REQUIRED = {
    movies: ["title", "year"],
    series: ["title", "season"],
    audiobooks: ["author", "title"],
    music: ["artist", "album"],
  };

  /* A first look before sending; the server stays the judge. Returns {field: errorKey}. */
  function clientErrors(mode, type, link, values, nowYear) {
    var errors = {};
    if (!String(link || "").trim()) errors.link = "err.required";
    if (mode === "youtube") {
      if (!String(values.channel || "").trim()) errors.channel = "err.required";
      if (!String(values.title || "").trim()) errors.title = "err.required";
      /* Subscribing with the download: how many older videos to take as well (YouTube shows 15). */
      var older = String(values.backfill == null ? "" : values.backfill).trim();
      if (values.subscribe && older !== "" && (!/^\d+$/.test(older) || +older > MAX_CHANNEL_BACKFILL)) {
        errors.backfill = "err.int_out_of_range";
      }
      return errors;
    }
    if (mode === "podcast") {
      if (!String(values.name || "").trim()) errors.name = "err.required";
      if (!values.episode && !values.subscribe && !values.all) errors.episode = "pc.nothing";
      var back = String(values.backfill == null ? "" : values.backfill).trim();
      if (values.subscribe && back !== "" && (!/^\d+$/.test(back) || +back > MAX_PODCAST_BACKFILL)) {
        errors.backfill = "err.int_out_of_range_20";
      }
      return errors;
    }
    (REQUIRED[type] || []).forEach(function (key) {
      if (!String(values[key] == null ? "" : values[key]).trim()) errors[key] = "err.required";
    });
    if (type === "series") {
      var seasonSpec = String(values.season == null ? "" : values.season).trim();
      var seasons = seasonSpec === "" ? null : parseSeasons(seasonSpec);
      if (seasonSpec !== "" && !seasons) errors.season = "err.season_invalid";
      /* An episode number names one episode of one season; several seasons are a pack. */
      var episode = String(values.episode == null ? "" : values.episode).trim();
      if (!values.pack && seasons && seasons.length > 1 && episode !== "") {
        errors.episode = "err.episode_multi_season";
      }
    }
    var year = String(values.year == null ? "" : values.year).trim();
    if (type === "movies" && year !== "" && /^\d+$/.test(year) && (+year < MIN_YEAR || +year > nowYear + 1)) {
      errors.year = "err.year_out_of_range";
    }
    ["year", "episode"].forEach(function (key) {
      var v = String(values[key] == null ? "" : values[key]).trim();
      if (v !== "" && !/^\d+$/.test(v) && !errors[key]) errors[key] = "err.int_parsing";
    });
    return errors;
  }

  /* FastAPI's 422 detail -> {field: errorType}. "link" is the pasted text itself. */
  function serverErrors(detail) {
    var result = {};
    (Array.isArray(detail) ? detail : []).forEach(function (item) {
      var loc = item.loc || [];
      var last = loc[loc.length - 1];
      var field;
      if (loc[1] === "magnet" || loc[1] === "url" || loc[1] === "feed") field = "link";
      else field = typeof last === "string" ? last : "link";
      if (!(field in result)) result[field] = { type: item.type, msg: item.msg };
    });
    return result;
  }

  /* How long ago an ISO timestamp is: {unit: "now"|"minutes"|"hours"|"days", n}; null if unreadable. */
  function age(iso, nowMs) {
    var then = Date.parse(iso);
    if (isNaN(then)) return null;
    var seconds = Math.max(0, Math.floor((nowMs - then) / 1000));
    if (seconds < 60) return { unit: "now", n: 0 };
    if (seconds < 3600) return { unit: "minutes", n: Math.floor(seconds / 60) };
    if (seconds < 86400) return { unit: "hours", n: Math.floor(seconds / 3600) };
    return { unit: "days", n: Math.floor(seconds / 86400) };
  }

  /* ------------------------------------------------ smart check times (#80) */

  var WEEKDAY_NAMES = {
    en: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    de: ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"],
  };
  var SLOT_WORDS = { en: { and: "and", daily: "daily", more: "\u2026" }, de: { and: "und", daily: "t\u00e4glich", more: "\u2026" } };
  var SLOT_GROUPS = 3;      // at most this many "Tue and Fri 5 pm" groups, then an ellipsis
  var SLOT_TOLERANCE = 20;  // minutes: slots this close on different weekdays share one time

  /* "5 pm" / "5:30 pm" (en), "17 Uhr" / "17:30 Uhr" (de) for a minute of the day. */
  function clockText(minute, lang) {
    var h = Math.floor(minute / 60);
    var m = minute % 60;
    var pad = m < 10 ? "0" + m : String(m);
    if (lang === "de") return m === 0 ? h + " Uhr" : h + ":" + pad + " Uhr";
    var hour12 = h % 12 === 0 ? 12 : h % 12;
    return hour12 + (m === 0 ? "" : ":" + pad) + (h < 12 ? " am" : " pm");
  }

  /* "Mon", "Mon and Fri", "Mon, Wed and Fri", "Mon\u2013Fri" (a run of three or more), "daily". */
  function daysText(days, lang) {
    var names = WEEKDAY_NAMES[lang] || WEEKDAY_NAMES.en;
    var words = SLOT_WORDS[lang] || SLOT_WORDS.en;
    if (days.length === 7) return words.daily;
    var runs = [];
    days.forEach(function (day) {
      var last = runs[runs.length - 1];
      if (last && last[last.length - 1] === day - 1) last.push(day);
      else runs.push([day]);
    });
    var parts = [];
    runs.forEach(function (run) {
      if (run.length >= 3) parts.push(names[run[0]] + "\u2013" + names[run[run.length - 1]]);
      else run.forEach(function (day) { parts.push(names[day]); });
    });
    if (parts.length === 1) return parts[0];
    return parts.slice(0, -1).join(", ") + " " + words.and + " " + parts[parts.length - 1];
  }

  /* The learned slots ([{weekday 0=Mon..6=Sun, minute}]) as a phrase in the page language:
     "Tue and Fri 5 pm", "Mon\u2013Fri 9 am, Sat 11 am", at most three groups, "" for none. Weekdays
     whose times are within 20 minutes of each other share one time. */
  function slotsText(slots, lang) {
    var clean = (Array.isArray(slots) ? slots : []).filter(function (slot) {
      return slot && typeof slot.weekday === "number" && slot.weekday >= 0 && slot.weekday <= 6
        && typeof slot.minute === "number" && slot.minute >= 0 && slot.minute < 1440;
    }).sort(function (a, b) { return a.minute - b.minute || a.weekday - b.weekday; });
    var groups = [];
    clean.forEach(function (slot) {
      var group = groups.filter(function (g) {
        return Math.abs(g.minute - slot.minute) <= SLOT_TOLERANCE && g.days.indexOf(slot.weekday) < 0;
      })[0];
      if (group) group.days.push(slot.weekday);
      else groups.push({ minute: slot.minute, days: [slot.weekday] });
    });
    groups.forEach(function (g) { g.days.sort(function (a, b) { return a - b; }); });
    groups.sort(function (a, b) { return a.days[0] - b.days[0] || a.minute - b.minute; });
    var words = SLOT_WORDS[lang] || SLOT_WORDS.en;
    var text = groups.slice(0, SLOT_GROUPS).map(function (g) {
      return daysText(g.days, lang) + " " + clockText(g.minute, lang);
    }).join(", ");
    return groups.length > SLOT_GROUPS ? text + ", " + words.more : text;
  }

  /* "Tue 4:50 pm" / "Di 16:50 Uhr" for an ISO time, in the server's time zone (the one the slots
     are in); "" if the time or the zone is unreadable. */
  function whenText(iso, zone, lang) {
    var date = new Date(iso);
    if (isNaN(date.getTime())) return "";
    try {
      var parts = {};
      new Intl.DateTimeFormat("en-US", {
        timeZone: zone || undefined, weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
      }).formatToParts(date).forEach(function (part) { parts[part.type] = part.value; });
      var day = WEEKDAY_NAMES.en.indexOf(parts.weekday);
      if (day < 0) return "";
      var names = WEEKDAY_NAMES[lang] || WEEKDAY_NAMES.en;
      return names[day] + " " + clockText(Number(parts.hour) * 60 + Number(parts.minute), lang);
    } catch (e) {
      return "";
    }
  }

  /* The one-line summary of the downloads on the input page, from an /api/jobs answer:
     {running, waiting, failed, progress}. The counts come from the server's totals (the list
     holds only the newest jobs; /api/jobs always sends them); progress is the mean of the
     downloads that report one, rounded, or null when none does. */
  function jobsSummary(data) {
    var jobs = data && Array.isArray(data.jobs) ? data.jobs : [];
    var counts = data && data.counts && typeof data.counts === "object" ? data.counts : {};
    function count(status) {
      return typeof counts[status] === "number" ? counts[status] : 0;
    }
    var shares = jobs.filter(function (job) {
      return job && job.status === "downloading" && typeof job.progress === "number" && isFinite(job.progress);
    }).map(function (job) { return Math.max(0, Math.min(100, job.progress)); });
    var sum = shares.reduce(function (a, b) { return a + b; }, 0);
    return {
      running: count("downloading") + count("organizing"),
      waiting: count("queued"),
      failed: count("failed"),
      progress: shares.length ? Math.round(sum / shares.length) : null,
    };
  }

  /* Which i18n key names a job's kind (the library it ends up in). */
  function kindKey(kind) {
    return { movies: "type.movies", series: "type.series", audiobooks: "type.audiobooks",
             music: "type.music", youtube: "mode.youtube", podcast: "type.podcast" }[kind] || null;
  }

  /* What the VPN bar shows for an /api/vpn answer. `view` is the colour/state, in order of
     priority: down, mismatch (the egress check caught a leak), blind, reconnecting (gluetun says
     running but the tunnel is not connected yet; it has a few minutes to come back, #81), starting,
     unknown, ok. `cause` is why it is down ("tunnel" = the process runs, the tunnel does not).
     `alert` = the bar must be unmissable. Anything unreadable counts as unknown, never as ok. */
  function vpnView(data) {
    var d = data && typeof data === "object" ? data : {};
    var state = ["ok", "down", "blind", "starting"].indexOf(d.state) >= 0 ? d.state : "unknown";
    var view = state;
    if (state === "ok" && d.egress === "mismatch") view = "mismatch";
    if (state === "unknown" && d.egress === "mismatch") view = "mismatch";
    if (view === "ok" && d.tunnel === "reconnecting") view = "reconnecting";
    var tunnel = d.cause === "tunnel" || view === "reconnecting";
    var since = typeof d.since === "string" ? d.since : null;
    if (tunnel && typeof d.tunnel_since === "string") since = d.tunnel_since;
    return {
      view: view,
      cause: view === "down" && typeof d.cause === "string" ? d.cause : "",
      alert: view === "down" || view === "mismatch" || view === "blind",
      paused: d.paused === true,
      since: since,
      country: view === "ok" && d.egress === "ok" && typeof d.egress_country === "string" ? d.egress_country.slice(0, 60) : null,
    };
  }

  /* The i18n key of the explanation under the VPN state, or null if the state needs none. A VPN
     that is down because the tunnel is dead while gluetun runs says so (#81). */
  function vpnDetailKey(info) {
    if (info.view === "down" && info.cause === "tunnel") return "vpn.d.tunnel";
    if (["down", "mismatch", "blind", "starting", "unknown", "reconnecting"].indexOf(info.view) >= 0) {
      return "vpn.d." + info.view;
    }
    return null;
  }

  /* ---------------------------------------------------------------- dashboard (#38) */

  /* "1.5 GB", "320 KB"; null/negative = unknown. The decimal mark follows the language. */
  /* The message key of a back-catalogue run's line on a subscription (#137): running, paused with
     its reason, done or cancelled. "" without a run. */
  /* The text key of the "load all" panel of a subscription row: the YouTube channel's own, or, for a
     Mediathek programme (#154), the "..._programme" one (episodes and programme, not videos and channel). */
  function catalogueKey(name, kind) {
    return "subs.bc_" + name + (kind === "mediathek" ? "_programme" : kind === "playlist" ? "_playlist" : "");
  }

  function backcatalogKey(run, kind) {
    if (!run) return "";
    if (run.status === "paused") {
      var reasons = kind === "mediathek" ? ["manual", "network", "disk"] : ["manual", "bot_check", "network", "disk"];
      return catalogueKey("paused_" + (reasons.indexOf(run.reason) >= 0 ? run.reason : "manual"), kind);
    }
    return catalogueKey(run.status, kind);
  }

  /* A run that still works (it may be paused, continued or cancelled). */
  function backcatalogActive(run) {
    return !!run && (run.status === "running" || run.status === "paused");
  }

  function formatBytes(value, lang) {
    if (typeof value !== "number" || !isFinite(value) || value < 0) return null;
    var units = ["B", "KB", "MB", "GB", "TB"];
    var n = value;
    var i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
    var text = i === 0 || n >= 100 ? String(Math.round(n)) : n.toFixed(1);
    if (lang === "de") text = text.replace(".", ",");
    return text + " " + units[i];
  }

  function formatSpeed(value, lang) {
    var size = formatBytes(value, lang);
    return size === null || !value ? null : size + "/s";
  }

  /* "5 min", "1 h 20 min", "2 d 3 h"; null = unknown (also qBittorrent's "infinity"). */
  function formatEta(seconds) {
    if (typeof seconds !== "number" || !isFinite(seconds) || seconds < 0 || seconds >= 8640000) return null;
    var minutes = Math.round(seconds / 60);
    if (seconds < 60) return "< 1 min";
    if (minutes < 60) return minutes + " min";
    var hours = Math.floor(minutes / 60);
    if (hours < 24) return hours + " h" + (minutes % 60 ? " " + (minutes % 60) + " min" : "");
    var days = Math.floor(hours / 24);
    return days + " d" + (hours % 24 ? " " + (hours % 24) + " h" : "");
  }

  /* The settings page's tabs (#103), in the order the page shows them. `users`, `subscriptions`,
     `sources`, `notifications` and `experimental` are admins only; `account` is for every signed-in account. */
  var SETTINGS_TABS = ["account", "users", "subscriptions", "sources", "notifications", "experimental"];

  /* Which view of the one page is wanted: "dashboard" for /dashboard, "settings" for /settings
     (and the old /accounts, which opens its Users tab), "search" for /search (#95),
     "subscriptions" for /#subscriptions (the list of subscriptions, a view of its own), "input"
     (the form for a pasted link) for /input and for the old input deep links on `/` (#download,
     #input), else the search: it is the start page (#160). */
  function pageView(pathname, hash) {
    var path = String(pathname || "");
    if (/^\/dashboard\/?$/.test(path)) return "dashboard";
    if (/^\/(?:settings|accounts)\/?$/.test(path)) return "settings";
    if (/^\/search\/?$/.test(path)) return "search";
    if (/^\/input\/?$/.test(path)) return "input";
    var anchor = String(hash || "");
    if (anchor === "#subscriptions") return "subscriptions";
    return anchor === "#download" || anchor === "#input" ? "input" : "search";
  }

  /* The settings tab the address asks for. A non-admin always gets the account tab; `/accounts`
     (the old link) opens Users for an admin. An unknown hash falls back to Account. */
  function settingsTab(pathname, hash, admin) {
    if (!admin) return "account";
    if (/^\/accounts\/?$/.test(String(pathname || ""))) return "users";
    var name = String(hash || "").replace(/^#/, "");
    return SETTINGS_TABS.indexOf(name) >= 0 ? name : "account";
  }

  function alertAnchor(id) { return "alert-" + id; }

  /* The alert id named by a location hash ("#alert-12"), or null. */
  function alertIdFromHash(hash) {
    var match = /^#alert-(\d{1,9})$/.exec(String(hash || ""));
    return match ? Number(match[1]) : null;
  }

  /* The text keys of an alert and the values to fill in. `known` says whether a key exists. A
     kind the page has no text for falls back to the English title and detail from the server. */
  function alertTexts(alert, known) {
    var kind = alert && typeof alert.kind === "string" ? alert.kind : "";
    var base = "alert." + kind;
    var params = alert && alert.params && typeof alert.params === "object" ? alert.params : {};
    if (kind && known(base + ".title")) {
      return {
        title: base + ".title",
        what: known(base + ".what") ? base + ".what" : null,
        did: known(base + ".did") ? base + ".did" : null,
        todo: known(base + ".todo") ? base + ".todo" : null,
        params: params,
        fallback: false,
      };
    }
    return { title: null, what: null, did: null, todo: null, params: params, fallback: true };
  }

  /* The newest unread alerts for the strip, at most `max`. */
  function stripAlerts(alerts, max) {
    return (Array.isArray(alerts) ? alerts : []).filter(function (a) { return a && !a.acknowledged; }).slice(0, max);
  }

  /* The resolution choices `/api/youtube/options` sends (#75): whole numbers, 0 = best, in the
     server's order. Anything that is not one is dropped, never invented. */
  function resolutionChoices(choices) {
    return (Array.isArray(choices) ? choices : []).filter(function (value) {
      return typeof value === "number" && value >= 0 && Math.floor(value) === value;
    });
  }

  /* ---------------------------------------------------------------- the search page (#95) */

  /* The targets the search page offers for a hit, in that order. `video` is the YouTube
     library's folder (and the library a plain video file lands in). The server restricts the
     targets per plan kind (`search_download.py`); showing the others only produces 422s. */
  var SEARCH_TARGETS = ["movies", "series", "audiobooks", "music", "video"];
  var TARGETS_BY_KIND = {
    torrent: ["movies", "series", "audiobooks", "music"],
    direct: ["movies", "series", "audiobooks", "music", "video"],
    youtube: ["video", "music"],
  };

  function searchTargets(kind) {
    return (TARGETS_BY_KIND[kind] || SEARCH_TARGETS).slice();
  }

  function cleanHost(host) {
    return String(host == null ? "" : host).trim().toLowerCase().replace(/\.$/, "");
  }

  /* The address a hit may link to: only `https` on one of the source's allowed hosts (or a
     subdomain), never one with credentials in it. Anything else gives null, so no link is
     made. The server applies the same rule to downloads (`SourceSpec.allows_host`). */
  function searchLink(url, allowedHosts) {
    var value = String(url == null ? "" : url);
    var hosts = Array.isArray(allowedHosts) ? allowedHosts : [];
    var parsed;
    try {
      parsed = new URL(value);
    } catch (e) {
      return null;
    }
    if (parsed.protocol !== "https:" || parsed.username || parsed.password) return null;
    var host = cleanHost(parsed.hostname);
    var allowed = hosts.some(function (candidate) {
      var base = cleanHost(candidate);
      return base !== "" && (host === base || host.slice(-(base.length + 1)) === "." + base);
    });
    return allowed ? value : null;
  }

  function searchValue(values, key) {
    return String(values && values[key] != null ? values[key] : "").trim();
  }

  /* The fields a hit needs before `/api/search/download` can take it. The keys are the input
     names on the page; the labels are the existing `field.*` / `yt.*` texts.

     The target's meaning depends on the plan kind:
     - a YouTube "music" track uses the YouTube handoff's `channel`/`title`/`album` metadata
       (the same names as the existing YouTube form), not a torrent's artist/album;
     - a direct series is one episode: exactly one season number and an episode number;
     - a torrent series may be a season pack, so its season is free text and the episode is
       optional. */
  function searchFields(hit, target) {
    var kind = hit && hit.kind;
    if (target === "music" && kind === "youtube") {
      return [["channel", "field.artist"], ["title", "yt.title"], ["album", "field.album"]];
    }
    /* A direct download is one episode, never a season pack: the label must not say that an
       empty field means "the whole season" (#101). */
    if (target === "series" && kind === "direct") {
      return [["title", "field.show"], ["season", "field.season"],
        ["episode", "field.episode_number"]];
    }
    return {
      movies: [["title", "field.title"], ["year", "field.year"]],
      series: [["title", "field.show"], ["season", "field.season"], ["episode", "field.episode"]],
      audiobooks: [["author", "field.author"], ["title", "field.book"]],
      music: [["artist", "field.artist"], ["album", "field.album"]],
      video: [["channel", "yt.channel"], ["title", "yt.title"]],
    }[target] || [];
  }

  /* Which of those fields are required. A torrent season pack may leave the episode empty;
     a direct download names exactly one episode, and a YouTube music track may omit the album
     (the server defaults it to the title). */
  function searchRequired(hit, target) {
    var kind = hit && hit.kind;
    var keys = searchFields(hit, target).map(function (field) { return field[0]; });
    if (kind === "direct" && target === "series") return keys;
    if (kind === "youtube" && target === "music") {
      return keys.filter(function (key) { return key !== "album"; });
    }
    return keys.filter(function (key) { return key !== "episode"; });
  }

  /* A client-side problem the simple "is it empty" check cannot see. Returns an i18n key or
     null. The server stays the judge; this only keeps obvious 422s out of the round trip. */
  function searchProblem(hit, target, values) {
    if (hit && hit.kind === "direct" && target === "series") {
      var season = searchValue(values, "season");
      var episode = searchValue(values, "episode");
      if (!/^\d+$/.test(season) || Number(season) > MAX_NUMBER) return "search.season_single";
      if (!/^\d+$/.test(episode) || Number(episode) < 1 || Number(episode) > MAX_NUMBER) {
        return "search.episode_number";
      }
    }
    return null;
  }

  /* A whole number from a text field: "3" and " 3 " are 3, "", "3.5", "-1" and "x" are null. */
  function searchWhole(text) {
    var value = String(text == null ? "" : text).trim();
    return /^\d{1,5}$/.test(value) ? Number(value) : null;
  }

  /* The episode numbers for direct series hits that have none (#101).

     entries: [{key, published, season, episode}], one per selected direct hit, in any order;
       season and episode are the texts the hit's fields hold now ("" = nothing).
     start: the first number, a text field's value (1-9999); season: the season for a hit that
       has none of its own, a text field's value (0-9999).

     Returns {numbers: {key: {season, episode}}, problem: null} with texts, or {numbers: {},
     problem: "search.number_bad_start" | "search.number_bad_season" | "search.number_range"}.

     - Only entries with an empty episode are numbered; an episode that is there (read from the
       title, or typed by the user) is never changed, and neither is a season that is there.
     - The order is the broadcast time (`published`, ascending); a hit without one comes after
       all the dated ones, and equal times keep their order in `entries`.
     - A number already taken by another hit of the same season is skipped, so two hits never
       get the same episode. */
  function searchNumbering(entries, start, season) {
    var first = searchWhole(start);
    var shared = searchWhole(season);
    var none = function (problem) { return { numbers: {}, problem: problem }; };
    if (first === null || first < 1 || first > MAX_NUMBER) return none("search.number_bad_start");
    if (shared === null || shared > MAX_NUMBER) return none("search.number_bad_season");
    var list = Array.isArray(entries) ? entries : [];
    var seasonOf = function (entry) {
      var own = searchWhole(entry.season);
      return own === null || own > MAX_NUMBER ? shared : own;
    };
    var taken = {};
    var missing = [];
    list.forEach(function (entry, index) {
      if (String(entry.episode == null ? "" : entry.episode).trim() === "") {
        missing.push({ entry: entry, index: index });
      } else {
        var number = searchWhole(entry.episode);
        if (number !== null) taken[seasonOf(entry) + ":" + number] = true;
      }
    });
    var dated = function (item) { return typeof item.entry.published === "number"; };
    missing.sort(function (a, b) {
      if (dated(a) !== dated(b)) return dated(a) ? -1 : 1;
      if (dated(a) && a.entry.published !== b.entry.published) {
        return a.entry.published - b.entry.published;
      }
      return a.index - b.index;
    });
    var numbers = {};
    var next = first;
    for (var i = 0; i < missing.length; i += 1) {
      var entrySeason = seasonOf(missing[i].entry);
      while (taken[entrySeason + ":" + next]) next += 1;
      if (next > MAX_NUMBER) return none("search.number_range");
      taken[entrySeason + ":" + next] = true;
      numbers[missing[i].entry.key] = { season: String(entrySeason), episode: String(next) };
      next += 1;
    }
    return { numbers: numbers, problem: null };
  }

  /* The `metadata` object of POST /api/search/download for one target, from the values the
     prefilled fields hold. Empty fields stay out (the server then says which one is missing). */
  function searchMetadata(hit, target, values) {
    var text = function (key) { return searchValue(values, key); };
    var meta = {};
    if (target === "music" && hit && hit.kind === "youtube") {
      if (text("channel")) meta.channel = text("channel");
      if (text("title")) meta.title = text("title");
      if (text("album")) meta.album = text("album");
      /* a track of a playlist is audio only (tags and cover), the way the input page's music is (#156) */
      if (hit.suggested_metadata && hit.suggested_metadata.audio_only === true) meta.audio_only = true;
      return meta;
    }
    if (target === "movies") {
      if (text("title")) meta.title = text("title");
      if (text("year")) meta.year = toNumber(text("year"));
    } else if (target === "series" && hit && hit.kind === "direct") {
      if (text("title")) meta.title = text("title");
      if (text("season")) meta.season = toNumber(text("season"));
      if (text("episode")) meta.episode = toNumber(text("episode"));
    } else if (target === "series") {
      if (text("title")) meta.title = text("title");
      if (text("season")) meta.season = text("season");
      if (text("episode")) meta.episode = toNumber(text("episode"));
    } else if (target === "audiobooks") {
      if (text("author")) meta.author = text("author");
      if (text("title")) meta.title = text("title");
    } else if (target === "music") {
      if (text("artist")) meta.artist = text("artist");
      if (text("album")) meta.album = text("album");
    } else if (target === "video") {
      if (text("channel")) meta.channel = text("channel");
      if (text("title")) meta.title = text("title");
    }
    return meta;
  }

  /* The body the browser may send: the source and item id only; the server resolves the
     address itself (never a URL from the page). */
  function searchPayload(hit, target, values) {
    var payload = {
      source: String(hit && hit.source ? hit.source : ""),
      item_id: String(hit && hit.item_id ? hit.item_id : ""),
      target: target,
      metadata: searchMetadata(hit, target, values),
    };
    /* a video picked in a playlist's popup (#156): its playlist, so that the finished file becomes a part of
       the playlist's collection / playlist in Jellyfin (the server checks the id and knows the title) */
    if (hit && typeof hit.playlist === "string" && hit.playlist && (target === "video" || target === "music")) {
      payload.playlist = hit.playlist;
    }
    return payload;
  }

  /* "10:35" or "1:02:03" for a hit's duration in seconds; null if the source did not say. */
  function searchDuration(seconds) {
    if (typeof seconds !== "number" || !isFinite(seconds) || seconds < 0) return null;
    var total = Math.round(seconds);
    var hours = Math.floor(total / 3600);
    var minutes = Math.floor((total % 3600) / 60);
    var rest = total % 60;
    var mm = hours ? (minutes < 10 ? "0" : "") + minutes : String(minutes);
    var ss = (rest < 10 ? "0" : "") + rest;
    return (hours ? hours + ":" : "") + mm + ":" + ss;
  }

  /* A whole number with the thousands grouped the way the language writes it: 1.234 / 1,234. */
  function searchCount(value, lang) {
    if (typeof value !== "number" || !isFinite(value) || value < 0) return "0";
    return String(Math.floor(value)).replace(/\B(?=(\d{3})+(?!\d))/g, lang === "de" ? "." : ",");
  }

  /* The day a hit was published (seconds since the epoch, UTC), "14.11.2026" / "14/11/2026";
     null when the source gave none. */
  function searchDate(seconds, lang) {
    if (typeof seconds !== "number" || !isFinite(seconds) || seconds <= 0) return null;
    var date = new Date(seconds * 1000);
    if (isNaN(date.getTime())) return null;
    var day = date.getUTCDate();
    var month = date.getUTCMonth() + 1;
    var parts = [(day < 10 ? "0" : "") + day, (month < 10 ? "0" : "") + month, String(date.getUTCFullYear())];
    return parts.join(lang === "de" ? "." : "/");
  }

  /* The small line of a hit row: size, duration and date, each only when the source gave it. */
  function searchMeta(hit, lang, options) {
    var parts = [];
    var size = typeof hit.size_bytes === "number" ? formatBytes(hit.size_bytes, lang) : null;
    /* A result with a thumbnail shows the duration as a badge on the picture (#135). */
    var duration = options && options.noDuration ? null : searchDuration(hit.duration_s);
    var date = searchDate(hit.published, lang);
    if (size) parts.push(size);
    if (duration) parts.push(duration);
    if (date) parts.push(date);
    return parts.join(" \u00b7 ");
  }

  /* The counter in a source's header (#104): "50 von 1.234" when the source says how many hits
     the query has, "50 \u00b7 weitere verf\u00fcgbar" when only "more" is known, else just "50". */
  function searchCounter(loaded, total, more, lang, t) {
    var n = searchCount(loaded, lang);
    if (typeof total === "number" && isFinite(total) && total >= 0) {
      return t("search.group_counter", { n: n, total: searchCount(Math.max(total, loaded), lang) });
    }
    return more ? t("search.group_counter_more", { n: n }) : n;
  }

  /* ---- the status of a downloaded hit in the result list (#158) ---- */

  var TRACK_MISSES = 3;   // rounds a job may be absent from the answer before it is given up
  var REASON_MAX = 120;

  /* What the row shows for one job of GET /api/jobs: `queued` (starting), `running` with a percent
     or `null` (indeterminate: some torrents and the Mediathek give none), `done`, `failed` with a
     short reason, or `none` (cancelled or unknown: no indicator). */
  function hitDownloadState(job) {
    if (!job || typeof job !== "object") return { state: "none" };
    if (job.status === "queued") return { state: "queued", percent: null };
    if (job.status === "downloading") {
      var p = typeof job.progress === "number" && isFinite(job.progress) ? job.progress : null;
      return { state: "running", percent: p === null ? null : Math.max(0, Math.min(100, Math.round(p))) };
    }
    if (job.status === "organizing") return { state: "running", percent: 100, filing: true };
    if (job.status === "done") return { state: "done" };
    if (job.status === "failed") {
      var reason = String(job.error || job.note || "").replace(/\s+/g, " ").trim();
      if (reason.length > REASON_MAX) reason = reason.slice(0, REASON_MAX - 1) + "\u2026";
      return { state: "failed", reason: reason, canRetry: job.can_retry === true };
    }
    return { state: "none" };
  }

  /* A state that no longer changes by itself (nothing to poll for). */
  function downloadSettled(state) {
    return !state || state.state === "done" || state.state === "failed" || state.state === "none";
  }

  /* One poll answer for one tracked job `{id, state, misses}`: its new state, and whether to stop
     tracking it. A job that is not in the answer is UNKNOWN, never "still queued": it fell off the
     newest jobs the poll asks for (older than every job in the answer) or is gone, so it is dropped at once; a
     job newer than the answer (the poll started before it was queued) gets TRACK_MISSES rounds. */
  function downloadRound(entry, jobs) {
    var found = null;
    var oldest = Infinity;
    (jobs || []).forEach(function (job) {
      if (job.id === entry.id) found = job;
      if (job.id < oldest) oldest = job.id;
    });
    if (found) return { state: hitDownloadState(found), misses: 0, drop: false };
    var misses = (entry.misses || 0) + 1;
    var fellOff = (jobs || []).length > 0 && entry.id < oldest;
    if (fellOff || misses >= TRACK_MISSES) {
      return { state: { state: "none" }, misses: misses, drop: true };
    }
    return { state: entry.state, misses: misses, drop: false };
  }

  /* The summary of a season group from its episodes' states (those that have none are left out). */
  function groupDownloadSummary(states) {
    var sum = { total: 0, done: 0, running: 0, queued: 0, failed: 0, percent: null };
    var parts = [];
    var determinate = true;
    (states || []).forEach(function (state) {
      if (!state || state.state === "none") return;
      sum.total += 1;
      if (state.state === "done") { sum.done += 1; parts.push(100); }
      else if (state.state === "failed") { sum.failed += 1; }
      else if (state.state === "queued") { sum.queued += 1; parts.push(0); }
      else {
        sum.running += 1;
        if (typeof state.percent === "number") parts.push(state.percent); else determinate = false;
      }
    });
    if (sum.total > 0 && determinate && parts.length > 0) {
      sum.percent = Math.round(parts.reduce(function (a, b) { return a + b; }, 0) / parts.length);
    }
    return sum;
  }

  /* A selection key for a hit: a source and item id are unique in one result list. */
  function searchSelectionKey(hit) {
    return String(hit && hit.source != null ? hit.source : "") + "\u0000" +
      String(hit && hit.item_id != null ? hit.item_id : "");
  }

  /* "3 weeks ago" / "vor 3 Wochen" for a moment `then` (seconds), as YouTube words it. The tile dates
     of the channel popup are YouTube's own relative text turned into a moment (#150): coarse, so
     only days, weeks, months and years are used. Without Intl it is the plain date. */
  function relativeDate(then, now, lang) {
    if (typeof then !== "number" || !isFinite(then)) return "";
    var days = Math.max(0, Math.round((now - then) / 86400));
    var value;
    var unit;
    if (days < 7) { value = days; unit = "day"; }
    else if (days < 30) { value = Math.round(days / 7); unit = "week"; }
    else if (days < 365) { value = Math.round(days / 30); unit = "month"; }
    else { value = Math.round(days / 365); unit = "year"; }
    if (typeof Intl === "object" && typeof Intl.RelativeTimeFormat === "function") {
      try {
        return new Intl.RelativeTimeFormat(lang === "de" ? "de" : "en", { numeric: "auto" }).format(-value, unit);
      } catch (e) { /* fall through */ }
    }
    return new Date(then * 1000).toISOString().slice(0, 10);
  }

  /* A view count the short way: 1.2M / 1,2 Mio. */
  function compactCount(n, lang) {
    if (typeof n !== "number" || !isFinite(n)) return "";
    if (typeof Intl === "object" && typeof Intl.NumberFormat === "function") {
      try {
        return new Intl.NumberFormat(lang === "de" ? "de" : "en", { notation: "compact", maximumFractionDigits: 1 }).format(n);
      } catch (e) { /* fall through */ }
    }
    return String(n);
  }

  /* ---- the episodes of a season (#149) ---- */

  /* The `episode` the server recognised in a hit's title, or null when it is missing or odd: a
     string key, a season number, a list of episode numbers and a pack flag. */
  function hitEpisode(hit) {
    var e = hit && typeof hit === "object" ? hit.episode : null;
    if (!e || typeof e !== "object" || typeof e.key !== "string" || e.key === "") return null;
    if (typeof e.season !== "number" || !isFinite(e.season) || e.season < 0) return null;
    var numbers = Array.isArray(e.episodes) ? e.episodes.filter(function (n) {
      return typeof n === "number" && isFinite(n) && n >= 1;
    }) : [];
    var pack = e.pack === true;
    if (!pack && !numbers.length) return null;
    return {
      key: e.key, series: typeof e.series === "string" ? e.series : "", season: e.season,
      episodes: numbers.slice().sort(function (a, b) { return a - b; }), pack: pack,
    };
  }

  /* One source's hits (in the order they are shown) as the rows of the list: a plain hit, or a
     season that two or more hits of one series and season form. A season takes the position of
     its best-ranked (first) hit; the hits that are no episodes keep exactly their order. Inside a
     season the packs come first, then the episodes by their first number, releases of one episode
     side by side in the source's order. `count` is how many different episodes the season has. */
  function searchSeasons(hits) {
    var list = Array.isArray(hits) ? hits : [];
    var seasons = {};
    var rows = [];
    list.forEach(function (hit, index) {
      var e = hitEpisode(hit);
      if (!e) { rows.push({ type: "hit", hit: hit }); return; }
      var id = e.key + "|" + e.season;
      var season = seasons[id];
      if (!season) {
        season = seasons[id] = {
          type: "season", id: id, key: e.key, series: e.series, season: e.season,
          members: [], at: rows.length,
        };
        rows.push(season);
      }
      season.members.push({ hit: hit, episode: e, index: index });
    });
    return rows.map(function (row) {
      if (row.type !== "season") return row;
      if (row.members.length < 2) return { type: "hit", hit: row.members[0].hit };
      var packs = row.members.filter(function (m) { return m.episode.pack; });
      var episodes = row.members.filter(function (m) { return !m.episode.pack; });
      episodes.sort(function (a, b) {
        return a.episode.episodes[0] - b.episode.episodes[0] || a.index - b.index;
      });
      var covered = {};
      episodes.forEach(function (m) {
        m.episode.episodes.forEach(function (n) { covered[n] = true; });
      });
      var series = row.series;
      for (var i = 0; i < row.members.length && !series; i += 1) series = row.members[i].episode.series;
      return {
        type: "season", id: row.id, key: row.key, series: series, season: row.season,
        packs: packs.map(function (m) { return m.hit; }),
        episodes: episodes.map(function (m) { return m.hit; }),
        hits: packs.concat(episodes).map(function (m) { return m.hit; }),
        count: Object.keys(covered).length,
      };
    });
  }

  /* The title of a row inside a season group without the series name the header says (#149):
     "Die.Serie S01E02 HD" under "Die Serie" is "S01E02 HD". Case does not matter, dots, underscores
     and dashes count as the spaces between the words, and a separator after the name goes too.
     When the title does not start with the series name, or nothing would be left, it is kept whole. */
  function searchSeasonRowTitle(title, series) {
    var text = String(title == null ? "" : title);
    var words = String(series == null ? "" : series).split(/[\s._-]+/).filter(function (w) { return w !== ""; });
    if (!words.length) return text;
    var escaped = words.map(function (w) { return w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); });
    var found = new RegExp("^\\s*" + escaped.join("[\\s._-]+") + "(?![0-9A-Za-z\\u00c4\\u00d6\\u00dc\\u00e4\\u00f6\\u00fc\\u00df])[\\s._:\\u2013-]*", "i").exec(text);
    if (!found) return text;
    var rest = text.slice(found[0].length).trim();
    return rest === "" ? text : rest;
  }

  /* "Select the season": one release per episode, the first in the source's order. A double episode
     covers both numbers, so the walk is by episode number. The pack is never part of it. */
  function searchSeasonPick(season) {
    var members = (season && season.episodes ? season.episodes : []).map(function (hit, order) {
      return { hit: hit, numbers: hitEpisode(hit).episodes, order: order };
    });
    var numbers = [];
    members.forEach(function (m) {
      m.numbers.forEach(function (n) { if (numbers.indexOf(n) < 0) numbers.push(n); });
    });
    numbers.sort(function (a, b) { return a - b; });
    var picked = [];
    var done = {};
    numbers.forEach(function (n) {
      if (done[n]) return;
      /* The first release that covers this number and nothing that is already picked; a double
         episode is only taken twice when no other release is left. */
      var best = null;
      var fallback = null;
      members.forEach(function (m) {
        if (m.numbers.indexOf(n) < 0) return;
        if (fallback === null || m.order < fallback.order) fallback = m;
        var overlaps = m.numbers.some(function (x) { return done[x]; });
        if (!overlaps && (best === null || m.order < best.order)) best = m;
      });
      if (best === null) best = fallback;
      if (best === null) return;
      picked.push(best.hit);
      best.numbers.forEach(function (x) { done[x] = true; });
    });
    return picked;
  }

  /* The targets every selected hit can take. Empty when the kinds do not overlap. */
  function searchCommonTargets(hits) {
    if (!Array.isArray(hits) || !hits.length) return [];
    var common = searchTargets(hits[0].kind);
    for (var i = 1; i < hits.length; i += 1) {
      var targets = searchTargets(hits[i].kind);
      common = common.filter(function (target) {
        return targets.indexOf(target) >= 0;
      });
    }
    return common;
  }

  /* Which metadata of a target may be entered once for the whole selection. The per-hit
     fields stay on the hit: a series' season/episode and a hit's own title are never shared.
     Only fields every selected hit really has are listed, in this order. */
  var SEARCH_SHARED_FIELDS = {
    movies: ["title", "year"],
    series: ["title"],
    audiobooks: ["author", "title"],
    music: ["artist", "channel", "album"],
    video: ["channel", "title"],
  };

  function searchSharedFields(hits, target) {
    if (!Array.isArray(hits) || !hits.length) return [];
    var shared = SEARCH_SHARED_FIELDS[target] || [];
    var common = null;
    hits.forEach(function (hit) {
      var keys = searchFields(hit, target).map(function (field) { return field[0]; });
      common = common === null ? keys : common.filter(function (key) {
        return keys.indexOf(key) >= 0;
      });
    });
    return shared.filter(function (key) { return (common || []).indexOf(key) >= 0; });
  }

  /* ------------------------------------------------ the search through the dialog (#140 B) */

  var SEARCH_KIND_ORDER = ["torrent", "direct", "youtube"];

  /* The suggested metadata of a hit for a target, as the dialog's fields hold it: every field of
     the target, the source's suggestion where there is one (a title falls back to the hit's own). */
  function searchMetadataValues(hit, target) {
    var values = {};
    var suggested = hit && hit.suggested_metadata && typeof hit.suggested_metadata === "object"
      ? hit.suggested_metadata : {};
    searchFields(hit, target).forEach(function (field) {
      var key = field[0];
      var value = suggested[key];
      if (value == null && key === "title") value = hit.title;
      /* a music track is filed under its artist: a playlist's tile says it without " - Topic" (#156) */
      if (key === "channel" && target === "music" && hit && hit.kind === "youtube" && suggested.artist) {
        value = suggested.artist;
      }
      values[key] = value == null ? "" : String(value);
    });
    /* A hit the server recognised as an episode of a season (#149) fills in what the source's own
       metadata left empty: the series name, the season and, for a single episode, its number. The
       person can still change every one of them. */
    var episode = target === "series" ? hitEpisode(hit) : null;
    if (episode) {
      if ("title" in values && values.title === hit.title && episode.series) values.title = episode.series;
      if ("season" in values && values.season === "") values.season = String(episode.season);
      if ("episode" in values && values.episode === "" && !episode.pack && episode.episodes.length) {
        values.episode = String(episode.episodes[0]);
      }
    }
    return values;
  }

  /* The selection (or one hit) as the dialog's sections: one per kind of download (torrent,
     direct file, YouTube video), in that order, each with the targets all its hits can take and
     the target it starts with (the one most of its hits suggest, else the first). A podcast
     episode is never part of a selection. Returns [{kind, hits, targets, target}]. */
  function searchDialogGroups(hits) {
    var byKind = {};
    (hits || []).forEach(function (hit) {
      (byKind[hit.kind] = byKind[hit.kind] || []).push(hit);
    });
    return SEARCH_KIND_ORDER.filter(function (kind) { return byKind[kind]; }).map(function (kind) {
      var list = byKind[kind];
      var targets = searchCommonTargets(list);
      var votes = {};
      list.forEach(function (hit) {
        if (targets.indexOf(hit.suggested_target) >= 0) {
          votes[hit.suggested_target] = (votes[hit.suggested_target] || 0) + 1;
        }
      });
      var chosen = targets[0];
      var best = 0;
      targets.forEach(function (target) {
        if ((votes[target] || 0) > best) { best = votes[target]; chosen = target; }
      });
      return { kind: kind, hits: list, targets: targets, target: chosen };
    });
  }

  /* What one hit's fields hold when it is sent: its own typed values (`override`) if the person
     fixed it by hand, else the suggestion with the section's shared values on top (a non-empty
     shared value wins; an empty one leaves the hit's own), and for a direct series the number
     the page assigned (`number` {season, episode}) on top of that. */
  function searchHitValues(hit, target, shared, override, number) {
    var values;
    if (override) {
      values = {};
      Object.keys(override).forEach(function (key) { values[key] = override[key]; });
    } else {
      values = searchMetadataValues(hit, target);
      searchFields(hit, target).forEach(function (field) {
        var value = shared && shared[field[0]];
        if (String(value == null ? "" : value).trim() !== "") values[field[0]] = value;
      });
    }
    if (number && target === "series") {
      values = JSON.parse(JSON.stringify(values));
      values.season = number.season;
      values.episode = number.episode;
    }
    return values;
  }

  /* Why a hit cannot go yet, or null: {keys: the empty required fields, problem: an i18n key,
     episode: true when the only gap is the episode number of a direct series}. */
  function searchIncomplete(hit, target, values) {
    var missing = searchRequired(hit, target).filter(function (key) {
      return searchValue(values, key) === "";
    });
    var problem = searchProblem(hit, target, values);
    if (!missing.length && !problem) return null;
    var episode = hit.kind === "direct" && target === "series" && missing.indexOf("episode") >= 0;
    return {
      keys: missing,
      problem: missing.length
        ? (missing.length === 1 && episode ? "search.episode_number" : "search.required")
        : problem,
      episode: episode || problem === "search.episode_number",
    };
  }

  /* The requests of a confirmed dialog, in order, one per hit: [{hit, target, payload}]. The
     payload is `searchPayload` and nothing else (the same body the inline editor and the bulk bar
     sent), so the server's routes and checks are untouched. `sections` is
     [{target, hits, shared, overrides, numbers}] (overrides/numbers by selection key). */
  function searchDialogRequests(sections) {
    var requests = [];
    (sections || []).forEach(function (section) {
      section.hits.forEach(function (hit) {
        var key = searchSelectionKey(hit);
        var values = searchHitValues(
          hit, section.target, section.shared, (section.overrides || {})[key],
          (section.numbers || {})[key]
        );
        requests.push({
          hit: hit, target: section.target, values: values,
          payload: searchPayload(hit, section.target, values),
        });
      });
    });
    return requests;
  }

  /* ------------------------------------------------ download again (#138) */

  /* The server's answer to a download that is already there and finished: 200, duplicate, and
     `can_redownload` (the same fields on every route). Then the page asks the person. */
  function isRedownloadable(reply) {
    return !!reply && reply.status === 200 && !!reply.data
      && reply.data.duplicate === true && reply.data.can_redownload === true;
  }

  /* The same request again, with the person's yes. A copy: the original body stays as it was. */
  function withRedownload(body) {
    var copy = {};
    Object.keys(body || {}).forEach(function (key) { copy[key] = body[key]; });
    copy.redownload = true;
    return copy;
  }

  /* The one question of every place that asks: one download, or "3 of them" for a selection.
     t(key, vars) is the page's translator. */
  function redownloadNotice(count, t) {
    return count === 1 ? t("redownload.one") : t("redownload.many", { n: count });
  }

  /* "2 queued, 1 duplicate(s), 1 failed (reason)": only the counts that happened, then the
     first failure's reason. `format` is the page's translation function. */
  function searchSummary(counts, format) {
    counts = counts || {};
    var parts = [];
    if (typeof counts.queued === "number" && counts.queued > 0) {
      parts.push(format("search.bulk_queued", { n: counts.queued }));
    }
    if (typeof counts.duplicate === "number" && counts.duplicate > 0) {
      parts.push(format(
        counts.duplicate === 1 ? "search.bulk_duplicate_one" : "search.bulk_duplicate",
        { n: counts.duplicate }
      ));
    }
    if (typeof counts.failed === "number" && counts.failed > 0) {
      parts.push(format("search.bulk_failed", { n: counts.failed }));
    }
    if (!parts.length) return "";
    var text = parts.join(", ");
    if (counts.failed && counts.reason) text += " (" + counts.reason + ")";
    return text;
  }

  /* ------------------------------------------------ the download dialog (#140) */

  var YOUTUBE_HOST = /^https?:\/\/([a-z0-9-]+\.)*(youtube\.com|youtu\.be)(\/|$|\?)/i;
  var YOUTUBE_CHANNEL = /^https?:\/\/([a-z0-9-]+\.)*youtube\.com\/(channel\/UC[A-Za-z0-9_-]{22}|@[A-Za-z0-9_.-]+|c\/[^\/?#\s]+|user\/[^\/?#\s]+)(\/|\?|#|$)/i;

  /* A playlist (#156): the id in `list=` of a YouTube address. Only public and unlisted lists can be
     loaded: ids made by people (PL), a channel's uploads (UU) and YouTube Music albums (OLAK5uy_).
     The automatic mixes (RD...) and the personal lists (Watch later, Liked videos, favourites) cannot,
     each with its own message. The same rules as ytp/playlists.py; the server stays the judge. */
  var PLAYLIST_ID = /^(PL|UU|OLAK5uy_)[A-Za-z0-9_-]{10,60}$/;
  var PLAYLIST_MIX = /^RD[A-Za-z0-9_-]*$/;
  var PLAYLIST_PERSONAL = /^(WL|LL|LM|FL[A-Za-z0-9_-]*)$/;
  var PLAYLIST_PAGE = /^https?:\/\/[^\/?#\s]+\/(playlist|embed\/videoseries)(\?|#|$)/i;

  /* null when the address has no `list=`; {id} for a list that can be loaded; {refused} ("mix",
     "personal" or "invalid") for one that cannot. */
  function playlistOf(text) {
    var value = String(text == null ? "" : text).trim();
    if (!YOUTUBE_HOST.test(value)) return null;
    var match = /[?&]list=([^&#\s]*)/.exec(value);
    if (!match) return null;
    var id = match[1];
    if (PLAYLIST_MIX.test(id)) return { refused: "mix" };
    if (PLAYLIST_PERSONAL.test(id)) return { refused: "personal" };
    return PLAYLIST_ID.test(id) ? { id: id } : { refused: "invalid" };
  }

  /* What the input page was given: {kind, reason}. kind is "empty", "magnet", "video", "playlist",
     "channel", "feed" or "invalid"; `reason` (an err.* key) says why for "invalid". A video link
     that carries a loadable list also says `playlist: <id>` (the dialog then offers "Whole
     playlist", #156). Nothing is asked of the network here; the server stays the judge of what a
     magnet link or a feed really is. */
  var SPOTIFY_HOST = /^https?:\/\/(?:[^\s\/?#@]*\.)?(?:open\.)?spotify\.com(?:[\/?#:]|$)/i;
  var SPOTIFY_PLAYLIST = /^https:\/\/open\.spotify\.com\/(?:intl-[a-z-]+\/)?(?:embed\/)?playlist\/[A-Za-z0-9]{22}\/?(?:[?#]|$)/;

  function classifyInput(text) {
    var value = String(text == null ? "" : text).trim();
    if (value === "") return { kind: "empty", reason: "err.required" };
    if (value.toLowerCase().indexOf("magnet:") === 0) return { kind: "magnet" };
    if (YOUTUBE_HOST.test(value)) {
      var list = playlistOf(value);
      if (PLAYLIST_PAGE.test(value)) {   // before the video test: "/embed/videoseries" looks like an id
        if (list && list.id) return { kind: "playlist", playlist: list.id };
        return { kind: "invalid", reason: "err.playlist_" + (list ? list.refused : "invalid") };
      }
      if (looksLikeVideoUrl(value)) return list && list.id ? { kind: "video", playlist: list.id } : { kind: "video" };
      if (YOUTUBE_CHANNEL.test(value)) return { kind: "channel" };
      return { kind: "invalid", reason: "err.youtube_other" };
    }
    if (SPOTIFY_HOST.test(value)) {   // #162: a public playlist, nothing else of Spotify
      return SPOTIFY_PLAYLIST.test(value) ? { kind: "spotify" } : { kind: "invalid", reason: "err.spotify_other" };
    }
    if (/^https?:\/\/[^\s\/?#]+/i.test(value)) return { kind: "feed" };
    return { kind: "invalid", reason: "err.link_unknown" };
  }

  var MEDIA_TYPES = ["movies", "series", "audiobooks", "music"];

  /* Which parts of the dialog show for a kind and the current choices: an array of names. The
     page keeps one block per name (`data-dlg`) and only hides or shows them, so this table is
     the whole rule. v: {target, audioOnly, subscribe, mediaType, canChoose}. */
  function dialogFields(kind, v) {
    v = v || {};
    var names = [];
    if (kind === "video") {
      var audio = v.target !== "video" && !!v.audioOnly;
      names = ["target", "channel", "allvideos"];
      if (v.playlist) names.push("wholeplaylist");   // the link carries a loadable list (#156)
      names.push("title", "duration");
      if (v.target !== "podcast" && !audio) names.push("resolution");
      names.push("sponsorblock");   // every target: video, podcast and music (#152)
      if (v.target !== "video") names.push("audio");
      if (v.target === "music") names.push("album");
      if (v.target !== "music") {
        names.push("subscribe");
        if (v.followed) {
          // the channel is followed already (#144): no checkbox; its run, or the whole-channel choice
          names.push("followed", backcatalogActive(v.followed.run) ? "run" : "whole");
        } else {
          names.push("follow");
          if (v.subscribe) {
            if (v.target === "video" && v.canChoose !== false) names.push("subResolution");
            names.push("backfill", "whole");
          }
        }
      }
      names.push("priority");
      return names;
    }
    if (kind === "playlist") {
      names = ["plTarget"];
      if (v.target !== "music" && v.canChoose !== false) names.push("plResolution");
      names.push("plWhole");
      return names;
    }
    if (kind === "channel") {
      names = ["name", "target"];
      if (v.target === "podcast") names.push("audio");
      if (v.target !== "podcast" && v.canChoose !== false) names.push("subResolution");
      names.push("backfill", "whole");
      return names;
    }
    if (kind === "feed") return ["status", "name", "episode", "subscribe", "backfill", "all", "priority"];
    if (kind === "magnet") {
      names = ["mediaType"];
      if (MEDIA_TYPES.indexOf(v.mediaType) >= 0) names.push("type:" + v.mediaType, "priority");
      return names;
    }
    return names;
  }

  /* The body of POST /api/playlist-subscriptions (#156): the playlist's id (the server's own answer
     of the probe), Video or Music (audio only), the resolution where the account may choose, and
     "Load whole playlist". Nothing else: the title and the videos are the server's. */
  function playlistSubscribePayload(v) {
    var body = { playlist: String(v.playlist || ""), target: v.target === "music" ? "music" : "video" };
    if (body.target === "video" && typeof v.subMaxHeight === "number") body.max_height = v.subMaxHeight;
    if (v.whole) body.whole = true;
    return body;
  }

  /* A first look at the dialog's values before anything is sent; the server stays the judge.
     values per kind as in dialogRequests. Returns {field: errorKey}. */
  function dialogErrors(kind, values, nowYear) {
    if (kind === "video") {
      return clientErrors("youtube", null, values.link, {
        channel: values.channel, title: values.title, subscribe: values.subscribe, backfill: values.backfill,
      }, nowYear);
    }
    if (kind === "channel") {
      var errors = {};
      var older = String(values.backfill == null ? "" : values.backfill).trim();
      if (older !== "" && (!/^\d+$/.test(older) || +older > MAX_CHANNEL_BACKFILL)) errors.backfill = "err.int_out_of_range";
      return errors;
    }
    if (kind === "feed") {
      return clientErrors("podcast", null, values.link, {
        name: values.name, episode: values.episode, subscribe: values.subscribe, backfill: values.backfill, all: values.all,
      }, nowYear);
    }
    if (kind === "magnet") {
      if (MEDIA_TYPES.indexOf(values.mediaType) < 0) return { mediaType: "err.required" };
      return clientErrors("magnet", values.mediaType, values.link, values.fields || {}, nowYear);
    }
    return {};
  }

  /* The requests a confirmed dialog sends, in order: [{role, path, body, after?}]. `after` names
     the role whose success this one waits for (a subscription ticked next to a video is sent only
     once the video is queued, as the form always did). The bodies are built by the same helpers
     as before the dialog (a test pins every kind and option).
     video:   {link, target, audioOnly, channel, title, album, maxHeight, highPriority, subscribe,
               backfill, subMaxHeight, whole, followed {id, run}}
              A followed channel (#144) sends no subscription; with `whole` the question of #137 follows
              the download (`role: "catalogue"`). `whole` on a subscription request says the same.
     channel: {link, name, target, audioOnly, backfill, subMaxHeight}
     playlist: {playlist, target, subMaxHeight, whole}   (#156: subscribe to a playlist)
     feed:    {link, name, episode, subscribe, backfill, all, highPriority}
     magnet:  {link, mediaType, fields, highPriority} */
  function dialogRequests(kind, v) {
    if (kind === "video") {
      var requests = [{
        role: "download", path: "/api/youtube/download",
        body: youtubePayload(v.link, v.channel, v.title, v.target, v.audioOnly, v.album, v.maxHeight, v.highPriority, v.sponsorblock),
      }];
      if (v.followed && v.target !== "music") {
        if (v.whole && !backcatalogActive(v.followed.run)) {
          requests.push({ role: "catalogue", id: v.followed.id, after: "download" });
        }
      } else if (v.subscribe && v.target !== "music") {
        var older = +(String(v.backfill == null ? "" : v.backfill).trim() || "0");
        var follow = {
          role: "subscribe", path: "/api/subscriptions", after: "download",
          body: subscribePayload(v.link, v.channel, older, v.target, v.audioOnly, v.subMaxHeight),
        };
        if (v.whole) follow.whole = true;
        requests.push(follow);
      }
      return requests;
    }
    if (kind === "channel") {
      var back = +(String(v.backfill == null ? "" : v.backfill).trim() || "0");
      return [{
        role: "subscribe", path: "/api/subscriptions",
        body: subscribePayload(v.link, v.name, back, v.target, v.audioOnly, v.subMaxHeight),
      }];
    }
    if (kind === "playlist") {
      return [{ role: "subscribe", path: "/api/playlist-subscriptions", body: playlistSubscribePayload(v) }];
    }
    if (kind === "feed") {
      var built = podcastPayloads(v.link, v, v.highPriority);
      var list = [];
      if (built.episode) list.push({ role: "episode", path: "/api/podcasts/episode", body: built.episode });
      if (built.subscribe) list.push({ role: "subscribe", path: "/api/podcasts", body: built.subscribe });
      if (built.backlog) list.push({ role: "backlog", path: "/api/podcasts/backlog", body: built.backlog });
      return list;
    }
    if (kind === "magnet") {
      return [{ role: "magnet", path: "/api/magnet", body: magnetPayload(v.link, v.mediaType, v.fields || {}, v.highPriority) }];
    }
    return [];
  }

  /* The body of `POST /api/search/subscribe` for a hit (a video's channel, #144, or the channel
     action of a hit, #136): the page names the hit, the server knows the channel. The one builder
     of the channel dialog and of the video dialog's subscription block.
     o: {name, backfill (text or number), target, audioOnly, maxHeight (number or null)} */
  function searchSubscribePayload(hit, o) {
    var older = String(o.backfill == null ? "" : o.backfill).trim();
    var body = { source: hit.source, item_id: hit.item_id, backfill: older === "" ? 0 : +older };
    var name = String(o.name || "").trim();
    if (name) body.name = name;
    if (o.target) {
      body.target = o.target;
      if (o.audioOnly) body.audio_only = true;
      if (o.maxHeight != null) body.max_height = o.maxHeight;
    }
    return body;
  }

  /* SponsorBlock (#152). The modes the server offers, in its order; unknown ones are dropped. */
  var SPONSORBLOCK_MODES = ["off", "mark", "remove"];
  function sponsorblockModes(choices) {
    var list = Array.isArray(choices) ? choices.filter(function (m) { return SPONSORBLOCK_MODES.indexOf(m) >= 0; }) : [];
    return list.length ? list : SPONSORBLOCK_MODES.slice();
  }

  /* The categories to send for the checked boxes: null (back to the server's own list) when they are
     exactly the default ones, else the list in the fixed order. `all` is the fixed order of every box. */
  function sponsorblockCategoriesBody(checked, defaults, all) {
    var chosen = all.filter(function (name) { return checked.indexOf(name) >= 0; });
    var same = chosen.length === defaults.length && chosen.every(function (name) { return defaults.indexOf(name) >= 0; });
    return same ? null : chosen;
  }

  /* ------------------------------------------------------------------ Mediathek (#154) */

  /* The check intervals the dialog offers, in minutes: null = the server's (every 6 hours by
     default), 0 = paused. The server accepts 0 or 60 to 1440. */
  var MEDIATHEK_INTERVALS = [null, 0, 60, 180, 360, 720, 1440];
  var MEDIATHEK_MAX_WORDS = 20;
  var MEDIATHEK_MAX_WORD = 40;
  var MEDIATHEK_MAX_MINUTES = 600;

  /* "a, b ; c" -> ["a", "b", "c"]: the subscription's own words (commas and semicolons separate,
     white space inside a word collapses, empty ones and repeats (case ignored) are dropped). */
  function mediathekWords(text) {
    var seen = {};
    var words = [];
    String(text == null ? "" : text).split(/[,;]/).forEach(function (raw) {
      var word = raw.replace(/\s+/g, " ").trim();
      var key = word.toLowerCase();
      if (word && !seen[key]) { seen[key] = true; words.push(word); }
    });
    return words;
  }

  /* What is wrong with the dialog's fields: {minutes: key} and/or {words: key}. */
  function mediathekErrors(o) {
    var problems = {};
    var minutes = String(o.minMinutes == null ? "" : o.minMinutes).trim();
    if (!/^\d+$/.test(minutes) || +minutes > MEDIATHEK_MAX_MINUTES) problems.minutes = "mt.err_minutes";
    var words = mediathekWords(o.words);
    if (words.length > MEDIATHEK_MAX_WORDS) problems.words = "mt.err_words_many";
    else if (words.some(function (word) { return word.length > MEDIATHEK_MAX_WORD; })) problems.words = "mt.err_words_long";
    return problems;
  }

  /* The filters and settings as the API takes them (POST /api/mediathek, PATCH /api/mediathek/{id}).
     o: {minMinutes, skipAudioDescription, skipSignLanguage, skipExtras, words (text), quality,
     pollMinutes ("" = the server's, else a number as text)} */
  function mediathekChoices(o) {
    var poll = String(o.pollMinutes == null ? "" : o.pollMinutes).trim();
    return {
      min_minutes: +String(o.minMinutes).trim(),
      skip_audio_description: !!o.skipAudioDescription,
      skip_sign_language: !!o.skipSignLanguage,
      skip_extras: !!o.skipExtras,
      skip_words: mediathekWords(o.words),
      quality: o.quality || "hd",
      poll_minutes: poll === "" ? null : +poll,
    };
  }

  /* The body of "Subscribe to the programme" for a search hit: the hit is named by its id only (the
     server knows the programme and the broadcaster), `anyBroadcaster` takes it from every sender. */
  function mediathekSubscribeBody(hit, o) {
    var body = mediathekChoices(o);
    body.item_id = hit.item_id;
    body.mode = o.mode === "all" ? "all" : "new";
    body.any_broadcaster = !!o.anyBroadcaster;
    return body;
  }

  /* The episodes a subscription has taken, which is what its list can show: queued + waiting + gone
     (filtered and older ones are only counted elsewhere). `counts` is the server's {todo, queued, skipped, gone}. */
  function mediathekTaken(counts) {
    var c = counts || {};
    return (c.queued || 0) + (c.todo || 0) + (c.gone || 0);
  }

  /* The question of the dialog from the preview's answer: {key, vars}. `count` is what the filters
     would take, `truncated` says the programme has more hits than were read (1000 at most). */
  function mediathekQuestion(preview) {
    var n = preview && typeof preview.count === "number" ? preview.count : 0;
    if (preview && preview.truncated) return { key: "mt.available_more", vars: { n: preview.listed || n } };
    if (n === 0) return { key: "mt.available_none", vars: {} };
    return { key: n === 1 ? "mt.available_one" : "mt.available", vars: { n: n } };
  }

  /* The reasons the filters left items out, as [[reason, n], ...] with the most first. */
  function mediathekSkipped(skippedBy) {
    return Object.keys(skippedBy || {}).map(function (reason) { return [reason, skippedBy[reason]]; })
      .filter(function (pair) { return pair[1] > 0; })
      .sort(function (a, b) { return b[1] - a[1] || (a[0] < b[0] ? -1 : 1); });
  }

  /* The interval of a subscription as a choice value of the dialog ("" = the server's). */
  function mediathekIntervalValue(minutes) { return minutes == null ? "" : String(minutes); }

  /* What is wrong with a channel subscription's "older videos" (the field, as text): {backfill: key}. */
  function subscribeErrors(backfill) {
    var older = String(backfill == null ? "" : backfill).trim();
    if (older !== "" && (!/^\d+$/.test(older) || +older > MAX_CHANNEL_BACKFILL)) {
      return { backfill: "err.int_out_of_range" };
    }
    return {};
  }

  /* What a lookup's answer puts into the dialog. video: the probe of /api/youtube/probe; feed: the
     probe of /api/podcasts/probe. A failed lookup (reply null) fills nothing. */
  function prefillFromProbe(kind, reply) {
    if (!reply) return {};
    if (kind === "video") {
      return {
        channel: reply.channel || "", title: reply.title || "",
        duration: reply.duration_text || "",
      };
    }
    if (kind === "feed") {
      var episodes = reply.episodes || [];
      return {
        name: reply.folder || reply.title || "", title: reply.title || "", episodes: episodes,
        subscribe: !reply.subscribed && !episodes.length,
        catalogue: reply.catalogue || null,
      };
    }
    return {};
  }

  /* The lines of the back-catalogue question (#137) for a preview answer: used by the
     subscriptions page and by the channel dialog. t(key, vars) is the page's translator. */
  function catalogueQuestion(d, t, lang) {
    if (!d || !d.count) return [t("subs.bc_nothing")];
    var size = "";
    if (d.estimate_bytes) {
      size = t(d.estimate_partial ? "subs.bc_size_min" : "subs.bc_size", { size: formatBytes(d.estimate_bytes, lang) });
    }
    var lines = [t("subs.bc_ask", { n: d.count, size: size, rate: formatBytes(d.rate_limit, lang) }), t("subs.bc_wait")];
    var skipped = d.skipped || {};
    var left = (skipped.live || 0) + (skipped.premiere || 0) + (skipped.short || 0);
    if (left || d.known) lines.push(t("subs.bc_skipped", { n: left, known: d.known || 0 }));
    if (d.free_bytes != null && d.estimate_bytes && d.estimate_bytes > d.free_bytes * 0.8) {
      lines.push(t("subs.bc_free", { size: formatBytes(d.free_bytes, lang) }));
    }
    return lines;
  }

  return {
    classifyInput: classifyInput,
    playlistOf: playlistOf,
    dialogFields: dialogFields,
    dialogErrors: dialogErrors,
    dialogRequests: dialogRequests,
    playlistSubscribePayload: playlistSubscribePayload,
    prefillFromProbe: prefillFromProbe,
    catalogueQuestion: catalogueQuestion,
    MEDIA_TYPES: MEDIA_TYPES,
    formatBytes: formatBytes,
    backcatalogKey: backcatalogKey,
    catalogueKey: catalogueKey,
    backcatalogActive: backcatalogActive,
    formatSpeed: formatSpeed,
    formatEta: formatEta,
    pageView: pageView,
    settingsTab: settingsTab,
    SETTINGS_TABS: SETTINGS_TABS,
    alertAnchor: alertAnchor,
    alertIdFromHash: alertIdFromHash,
    alertTexts: alertTexts,
    stripAlerts: stripAlerts,
    resolutionChoices: resolutionChoices,
    age: age,
    kindKey: kindKey,
    jobsSummary: jobsSummary,
    slotsText: slotsText,
    whenText: whenText,
    clockText: clockText,
    vpnView: vpnView,
    vpnDetailKey: vpnDetailKey,
    detectMode: detectMode,
    looksLikeVideoUrl: looksLikeVideoUrl,
    looksLikeFeedUrl: looksLikeFeedUrl,
    hitDownloadState: hitDownloadState,
    downloadSettled: downloadSettled,
    downloadRound: downloadRound,
    groupDownloadSummary: groupDownloadSummary,
    TRACK_MISSES: TRACK_MISSES,
    podcastPayloads: podcastPayloads,
    MAX_PODCAST_BACKFILL: MAX_PODCAST_BACKFILL,
    MAX_CHANNEL_BACKFILL: MAX_CHANNEL_BACKFILL,
    format: format,
    parseSeasons: parseSeasons,
    magnetPayload: magnetPayload,
    youtubePayload: youtubePayload,
    subscribePayload: subscribePayload,
    searchSubscribePayload: searchSubscribePayload,
    sponsorblockModes: sponsorblockModes,
    sponsorblockCategoriesBody: sponsorblockCategoriesBody,
    SPONSORBLOCK_MODES: SPONSORBLOCK_MODES,
    MEDIATHEK_INTERVALS: MEDIATHEK_INTERVALS,
    mediathekWords: mediathekWords,
    mediathekErrors: mediathekErrors,
    mediathekChoices: mediathekChoices,
    mediathekSubscribeBody: mediathekSubscribeBody,
    mediathekQuestion: mediathekQuestion,
    mediathekTaken: mediathekTaken,
    mediathekSkipped: mediathekSkipped,
    mediathekIntervalValue: mediathekIntervalValue,
    subscribeErrors: subscribeErrors,
    clientErrors: clientErrors,
    serverErrors: serverErrors,
    SEARCH_TARGETS: SEARCH_TARGETS,
    searchTargets: searchTargets,
    searchProblem: searchProblem,
    searchNumbering: searchNumbering,
    searchLink: searchLink,
    searchFields: searchFields,
    searchRequired: searchRequired,
    searchMetadata: searchMetadata,
    searchPayload: searchPayload,
    searchDuration: searchDuration,
    searchCount: searchCount,
    searchDate: searchDate,
    searchMeta: searchMeta,
    searchCounter: searchCounter,
    searchSelectionKey: searchSelectionKey,
    relativeDate: relativeDate,
    compactCount: compactCount,
    searchSeasons: searchSeasons,
    searchSeasonPick: searchSeasonPick,
    searchSeasonRowTitle: searchSeasonRowTitle,
    searchCommonTargets: searchCommonTargets,
    searchSharedFields: searchSharedFields,
    searchSummary: searchSummary,
    isRedownloadable: isRedownloadable,
    withRedownload: withRedownload,
    redownloadNotice: redownloadNotice,
    SEARCH_KIND_ORDER: SEARCH_KIND_ORDER,
    searchMetadataValues: searchMetadataValues,
    searchDialogGroups: searchDialogGroups,
    searchHitValues: searchHitValues,
    searchIncomplete: searchIncomplete,
    searchDialogRequests: searchDialogRequests,
    MIN_YEAR: MIN_YEAR,
    MAX_NUMBER: MAX_NUMBER,
    MAX_SEASONS: MAX_SEASONS,
    MAX_SEASON_SPEC_LENGTH: MAX_SEASON_SPEC_LENGTH,
  };
});
