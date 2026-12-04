/* The channel popup (issue #150): every video of a YouTube channel as tiles, newest first, in a
   `dialog.modal` (docs/design.md, "The dialog" and "The tile grid").

   Everything the server says about a tile is a hit of the search (the same fields), so the tiles go
   into the one download dialog (#140) as they are and nothing here sends a download itself: the
   page names the channel by a subscription or a hit of a recent search, never by a channel id, and
   every picture is the app's own `/api/search/thumb` route (the browser fetches nothing from
   YouTube). The server pages the list (24 tiles, scrolling loads the next page), marks what is
   already downloaded or queued (#138) and says whether the channel has a Streams tab (finished
   live streams): then a switch "Videos | Livestreams" shows, else it stays hidden. Shorts are never
   in the list.

   The same popup shows the episodes of a podcast (`spec.kind === "podcast"`, `POST
   /api/podcast/tiles`): no Videos | Livestreams switch, the show's cover as the logo, and the
   download goes through `downloadEpisodes` (the input page's own episode route, sent one after
   another from the one download dialog, with ONE "already downloaded" question).

   "Subscribe" at the top (when the entry point can: `spec.subscribe(opener)` opens the existing
   subscribe options) turns into "Subscribed" once the account follows it; the popup asks the server
   again when that dialog closes.

   A YouTube playlist (#156, `spec.kind === "playlist"`, `spec.link` the pasted address) is the same
   popup with another source: the tiles come in the playlist's order from `GET /api/playlists/{id}/videos`
   (the id from `POST /api/playlists/probe`, which also checks the address), there is no
   Videos | Livestreams switch, the title is the playlist's, each tile names its own video's channel, and
   "Select all" takes every video of the playlist (it loads the rest first). A selection of
   `pacedFrom` videos or more is handed to the download dialog as a paced run (`o.download`'s third
   argument), below that it is the ordinary selection.

   `create(options)` returns `{open, close, isOpen, onResult, refreshLanguage}`; the search page
   (search.js) owns it and hands it the pieces it shares: `thumb(hit, button)` (the picture box),
   `icon()` (the download arrow), `download(hits, opener)` (the one download dialog) and
   `downloadEpisodes(podcast, hits, opener)`. */
(function (root) {
  "use strict";

  var L = root.Logic;
  var Modal = root.Modal;
  var Collapse = root.Collapse;
  var TABS = ["videos", "streams"];
  var PLAYLIST_KINDS = ["mix", "personal", "invalid", "private", "not_found"];

  function create(o) {
    var t = o.t;
    var $ = o.$;
    var dialog = $("channel-popup");
    var state = null;   // the open popup: {spec, tab, tabs, selected, opener, nodes, streams}
    var observer = null;

    function el(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text != null) node.textContent = text;
      return node;
    }

    function keyOf(hit) { return L.searchSelectionKey(hit); }
    function current() { return state.tabs[state.tab]; }

    function newTab() {
      return { hits: [], more: false, loading: false, loaded: false, failed: "", available: true };
    }

    function isOpen() { return !!dialog.open; }
    function isPodcast() { return !!state && state.spec.kind === "podcast"; }
    function isPlaylist() { return !!state && state.spec.kind === "playlist"; }

    /* ------------------------------------------------------------ the header and the footer */

    function setTitle() {
      var name = state.name || "";
      $("cp-title").textContent = name;
      var logo = $("cp-logo");
      var id = state.subscriptionId;
      if (id && state.logo) {
        var path = isPodcast() ? "/api/podcasts/" : "/api/subscriptions/";
        $("cp-logo-img").setAttribute("src", path + encodeURIComponent(id) + "/logo");
        logo.hidden = false;
      } else {
        $("cp-logo-img").removeAttribute("src");
        logo.hidden = true;
      }
    }

    function selectedHits() {
      var hits = [];
      TABS.forEach(function (tab) {
        state.tabs[tab].hits.forEach(function (hit) {
          if (state.selected[keyOf(hit)] === true) hits.push(hit);
        });
      });
      return hits;
    }

    function updateFooter() {
      var n = selectedHits().length;
      var button = $("cp-download");
      button.textContent = t("popup.download_n", { n: n });
      button.disabled = n === 0 || !!state.busy || !!state.filling;
      updateSelectAll();
    }

    function setStatus(text) { $("cp-status").textContent = text || ""; }

    /* "Select all" / "Clear selection" of a playlist: the button says what a click does (#156). */
    function allSelected() {
      var tab = current();
      return tab.hits.length > 0 && !tab.more && tab.hits.every(function (hit) { return state.selected[keyOf(hit)] === true; });
    }

    function updateSelectAll() {
      var button = $("cp-select-all");
      var show = isPlaylist() && current().hits.length > 0;
      button.hidden = !show;
      if (!show) return;
      button.textContent = t(allSelected() ? "popup.select_none" : "popup.select_all");
      button.disabled = !!state.busy || !!state.filling;
    }

    function syncChecks() {
      Object.keys(state.nodes).forEach(function (key) {
        state.nodes[key].check.checked = state.selected[key] === true;
      });
    }

    /* Every page of the playlist, one after another (the server holds at most 1000), so that "select all"
       really means all of it. A failure stops it; what is loaded stays. */
    function loadRest() {
      var mine = state;
      var tab = current();
      function step() {
        if (state !== mine || !tab.more || tab.failed) return Promise.resolve();
        if (tab.loading) {
          return new Promise(function (resolve) { root.setTimeout(resolve, 80); }).then(step);
        }
        var before = tab.hits.length;
        var pending = load("videos");
        setStatus(t("popup.select_loading", { n: before }));   // after load(), which clears the line
        // a page that adds nothing new ends it, whatever the server says about "more"
        return pending.then(function () { if (tab.hits.length > before) return step(); });
      }
      return step();
    }

    function toggleAll() {
      if (!state || state.filling) return;
      var mine = state;
      if (allSelected()) {
        state.selected = {};
        syncChecks();
        updateFooter();
        updateSelectAll();
        return;
      }
      state.filling = true;
      updateSelectAll();
      loadRest().then(function () {
        if (state !== mine) return;
        state.filling = false;
        current().hits.forEach(function (hit) { state.selected[keyOf(hit)] = true; });
        syncChecks();
        statusFor(current());
        updateMore();
        updateFooter();
        updateSelectAll();
      });
    }

    function errorText(reply) {
      var data = reply && reply.data ? reply.data : {};
      if (data.kind === "bot_check") return t("popup.bot_check");
      if (isPlaylist() && PLAYLIST_KINDS.indexOf(data.kind) >= 0) return t("popup.playlist_" + data.kind);
      if (typeof data.detail === "string" && data.detail) return data.detail;
      return t("popup.failed");
    }

    function updateTabs() {
      var show = state.streams === true && !isPlaylist();
      $("cp-tabs").hidden = !show;
      TABS.forEach(function (tab) {
        $("cp-tab-" + tab).setAttribute("aria-pressed", state.tab === tab ? "true" : "false");
      });
      showSubscribe();
    }

    function updateMore() {
      var tab = current();
      $("cp-more").hidden = !tab.more || tab.loading;
      $("cp-more").disabled = tab.loading;
    }

    /* ------------------------------------------------------------ one tile */

    function dateText(hit) {
      if (typeof hit.published !== "number" || !isFinite(hit.published)) return "";
      return L.relativeDate(hit.published, Date.now() / 1000, o.lang());
    }

    /* A tile whose picture has not loaded (yet), has none or failed is not an empty hole: the picture
       box has its own surface (CSS) and shows the cover of the show (a podcast) or the channel's logo
       (a YouTube channel) when the app has stored one, else its first letter, as the subscriptions
       page does. The duration badge and the download icon stay on top of it. The fallback goes away
       when the picture has loaded. */
    function fallbackNode() {
      var holder = el("span", "tile-fallback");
      holder.setAttribute("aria-hidden", "true");
      var name = (state.name || "").trim();
      function letter() {
        var circle = el("span", "sub-logo sub-logo-fallback tile-fallback-letter");
        circle.textContent = (Array.from(name)[0] || "?").toUpperCase();
        return circle;
      }
      if (state.subscriptionId && state.logo) {
        var path = isPodcast() ? "/api/podcasts/" : "/api/subscriptions/";
        var image = el("img", isPodcast() ? "tile-fallback-cover" : "sub-logo tile-fallback-logo");
        image.setAttribute("alt", "");
        image.setAttribute("src", path + encodeURIComponent(state.subscriptionId) + "/logo");
        image.addEventListener("error", function () {
          holder.removeChild(image);
          holder.appendChild(letter());
        });
        holder.appendChild(image);
      } else {
        holder.appendChild(letter());
      }
      return holder;
    }

    function withFallback(box) {
      var image = box.firstChild && box.firstChild.tagName === "IMG" ? box.firstChild : null;
      box.insertBefore(fallbackNode(), image ? image.nextSibling : box.firstChild);
      if (image) {
        var loaded = function () { box.classList.add("tile-loaded"); };
        image.addEventListener("load", loaded);
        if (image.complete === true && image.naturalWidth > 0) loaded();
      }
      return box;
    }

    function buildTile(hit) {
      var key = keyOf(hit);
      var item = el("li", "tile");
      if (hit.state) item.setAttribute("data-state", hit.state);
      var button = el("button", "search-download search-thumb-download");
      button.type = "button";
      button.setAttribute("aria-haspopup", "dialog");
      var label = t("search.download_title", { title: hit.title });
      button.setAttribute("aria-label", label);
      button.title = label;
      button.appendChild(o.icon());
      button.addEventListener("click", function () { o.download([hit], button); });
      var picture = el("div", "tile-picture");
      picture.appendChild(withFallback(o.thumb(hit, button)));
      var box = el("label", "tile-select");
      var check = el("input");
      check.type = "checkbox";
      check.className = "search-select tile-check";
      check.checked = state.selected[key] === true;
      check.setAttribute("aria-label", t("search.select_hit", { title: hit.title }));
      check.addEventListener("change", function () {
        if (check.checked) state.selected[key] = true;
        else delete state.selected[key];
        updateFooter();
      });
      box.appendChild(check);
      picture.appendChild(box);
      item.appendChild(picture);
      var title = el("h3", "tile-title", hit.title);
      title.title = hit.title;
      item.appendChild(title);
      var meta = [];
      if (hit.live === true) meta.push(t("popup.live"));
      /* a playlist mixes channels: each tile says whose video it is */
      var own = hit.suggested_metadata && hit.suggested_metadata.channel;
      if (isPlaylist() && typeof own === "string" && own) meta.push(own);
      var date = dateText(hit);
      if (date) meta.push(date);
      if (typeof hit.views === "number" && isFinite(hit.views)) {
        meta.push(t("popup.views", { n: L.compactCount(hit.views, o.lang()) }));
      }
      var line = el("p", "tile-meta", meta.join(" · "));
      item.appendChild(line);
      var mark = el("p", "tile-state");
      mark.setAttribute("role", "status");
      item.appendChild(mark);
      var runtime = { item: item, check: check, mark: mark, meta: line, hit: hit };
      state.nodes[key] = runtime;
      showMark(runtime);
      return item;
    }

    function showMark(runtime) {
      var hit = runtime.hit;
      runtime.mark.className = "tile-state";
      if (runtime.result) {
        runtime.mark.textContent = runtime.result.text;
        runtime.mark.className = "tile-state result" + (runtime.result.kind ? " " + runtime.result.kind : "");
      } else if (hit.state === "done") {
        runtime.mark.textContent = t("popup.state_done");
      } else if (hit.state === "active") {
        runtime.mark.textContent = t("popup.state_active");
      } else {
        runtime.mark.textContent = "";
      }
    }

    function render() {
      var grid = $("cp-grid");
      grid.textContent = "";
      state.nodes = {};
      var tab = current();
      tab.hits.forEach(function (hit) { grid.appendChild(buildTile(hit)); });
      statusFor(tab);
      updateTabs();
      updateMore();
      updateFooter();
    }

    function statusFor(tab) {
      $("cp-error").textContent = tab.failed || "";
      if (tab.loading && !tab.hits.length) setStatus(t("popup.loading"));
      else if (tab.loaded && !tab.hits.length && !tab.failed) {
        setStatus(t(state.tab === "streams" ? "popup.empty_streams" : "popup.empty"));
      } else setStatus("");
    }

    /* ------------------------------------------------------------ loading */

    function body(tabName) {
      var spec = state.spec;
      var body = {};
      if (spec.subscription != null) body.subscription = spec.subscription;
      else if (spec.feed) body.feed = spec.feed;
      else if (spec.channel) body.channel = spec.channel;
      else { body.source = spec.source; body.item_id = spec.item_id; }
      if (!isPodcast()) body.tab = tabName;
      body.offset = state.tabs[tabName].hits.length;
      body.limit = 24;
      return body;
    }

    /* The page of a playlist: the first time the address is probed (the server checks it and says
       which playlist it is), then the tiles are asked by that id. */
    function playlistTilesUrl(offset, limit) {
      var query = "/videos?offset=" + offset + "&limit=" + limit;
      if (state.spec.subscription != null) {   // opened from a subscription's row: asked by its id
        return "/api/playlist-subscriptions/" + encodeURIComponent(state.spec.subscription) + query;
      }
      return "/api/playlists/" + encodeURIComponent(state.playlistId) + query;
    }

    function askPlaylist(tabName) {
      var offset = state.tabs[tabName].hits.length;
      function tilesOf() { return o.get(playlistTilesUrl(offset, 24)); }
      if (state.spec.subscription != null || state.playlistId) return tilesOf();
      if (state.spec.id) { state.playlistId = state.spec.id; return tilesOf(); }
      return o.post("/api/playlists/probe", { link: state.spec.link }).then(function (probe) {
        if (!probe || probe.status !== 200) return probe;
        state.playlistId = probe.data.playlist_id;
        state.pacedFrom = probe.data.paced_from;
        if (probe.data.title && !state.name) { state.name = probe.data.title; setTitle(); }
        return tilesOf();
      });
    }

    /* The next page of one tab. Resolves when it is in; a failure is the tab's message, the tiles
       that are there stay. */
    function load(tabName) {
      var tab = state.tabs[tabName];
      if (tab.loading) return Promise.resolve();
      var mine = state;
      tab.loading = true;
      tab.failed = "";
      if (state.tab === tabName) { statusFor(tab); updateMore(); }
      var url = isPodcast() ? "/api/podcast/tiles" : "/api/channel/tiles";
      var asked = isPlaylist() ? askPlaylist(tabName) : o.post(url, body(tabName));
      return asked.then(function (reply) {
        if (state !== mine) return;
        tab.loading = false;
        tab.loaded = true;
        var data = reply && reply.data ? reply.data : {};
        if (reply.status !== 200) {
          tab.failed = errorText(reply);
          if (tabName === "streams") { state.streams = false; }
        } else {
          /* a subscription's popup learns the playlist's id from the server's answer (#156) */
          if (isPlaylist() && typeof data.playlist_id === "string" && !state.playlistId) state.playlistId = data.playlist_id;
          var known = {};
          tab.hits.forEach(function (hit) { known[keyOf(hit)] = true; });
          var fresh = (Array.isArray(data.tiles) ? data.tiles : []).filter(function (hit) {
            return hit && typeof hit === "object" && !known[keyOf(hit)];
          });
          /* a tile of a playlist says which one it came from: the download sends it along (#156) */
          if (isPlaylist()) fresh.forEach(function (hit) { hit.playlist = state.playlistId; });
          tab.hits = tab.hits.concat(fresh);
          tab.more = data.more === true;
          tab.available = data.available !== false;
          var info = (isPodcast() ? data.podcast : isPlaylist()
            ? { name: data.title, subscription_id: data.subscription_id } : data.channel);
          info = info && typeof info === "object" ? info : {};
          var named = typeof info.name === "string" ? info.name : (typeof info.title === "string" ? info.title : "");
          if (!state.name && named) state.name = named;
          if (info.subscription_id) { state.subscriptionId = info.subscription_id; state.logo = info.logo === true; }
          setTitle();
          showSubscribe();
          if (tabName === "streams") {
            state.streams = tab.available && (tab.hits.length > 0 || tab.more);
          }
          if (state.tab === tabName) {
            var grid = $("cp-grid");
            fresh.forEach(function (hit) { grid.appendChild(buildTile(hit)); });
            keepFilling();
          }
        }
        if (state.tab === tabName) { statusFor(tab); updateMore(); updateFooter(); }
        updateTabs();
        if (tabName === "videos" && !tab.failed && !state.askedStreams && !isPodcast() && !isPlaylist()) {
          state.askedStreams = true;
          load("streams");   // quietly: only to know whether the switch is shown
        }
      }).catch(function () {
        if (state !== mine) return;
        tab.loading = false;
        tab.failed = t("popup.failed");
        if (state.tab === tabName) { statusFor(tab); updateMore(); }
      });
    }

    function more() {
      var tab = current();
      if (tab.more && !tab.loading) load(state.tab);
    }

    /* The observer only fires when the sentinel comes into view; when a page is too short to push it
       out of view (a wide screen, a few tiles), the next page is asked for at once. */
    function keepFilling() {
      if (typeof root.setTimeout !== "function") return;
      root.setTimeout(function () {
        if (!state || !current().more || current().loading || !isOpen()) return;
        if (sentinelIsNear()) more();
      }, 60);
    }

    /* Is the end of the grid within 240 px of the visible part of the body, now? */
    function sentinelIsNear() {
      var sentinel = $("cp-sentinel");
      var body = $("cp-body");
      if (typeof sentinel.getBoundingClientRect !== "function") return false;
      var box = sentinel.getBoundingClientRect();
      var frame = body.getBoundingClientRect();
      return frame.height > 0 && box.top <= frame.bottom + 240;
    }

    function watch() {
      if (observer) { observer.disconnect(); observer = null; }
      if (typeof root.IntersectionObserver !== "function") return;   // the button does it
      observer = new root.IntersectionObserver(function (entries) {
        // An entry says where the sentinel was when the browser measured, which can be before the first
        // page's tiles were added (the empty grid has its sentinel at the top: "in view"); the answer may
        // have arrived before this callback runs. So the sentinel is measured again now (#151: a second
        // page was loaded without anybody scrolling).
        entries.forEach(function (entry) { if (entry.isIntersecting && state && sentinelIsNear()) more(); });
      }, { root: $("cp-body"), rootMargin: "0px 0px 240px 0px" });
      observer.observe($("cp-sentinel"));
    }

    function switchTab(tabName) {
      if (!state || state.tab === tabName) return;
      state.tab = tabName;
      var tab = current();
      render();
      if (!tab.loaded && !tab.loading) load(tabName);
    }

    /* ------------------------------------------------------------ subscribing */

    function showSubscribe() {
      var button = $("cp-subscribe");
      var done = $("cp-subscribed");
      var followed = !!state.subscriptionId;
      done.hidden = !followed;
      button.hidden = followed || typeof state.spec.subscribe !== "function";
      $("cp-toolbar").hidden = $("cp-tabs").hidden && button.hidden && done.hidden && !isPlaylist();
    }

    /* The subscribe options (the existing dialog) were closed: whether the account follows it now is the
       server's answer, so the first tile is asked for again, quietly. */
    function askFollowed() {
      var mine = state;
      if (!mine || !mine.awaitingSubscribe) return;
      mine.awaitingSubscribe = false;
      if (isPlaylist()) {   // the same page, one tile: its answer names the asker's subscription
        o.get(playlistTilesUrl(0, 1)).then(function (reply) {
          var data = reply && reply.status === 200 && reply.data ? reply.data : {};
          if (state !== mine || !data.subscription_id) return;
          mine.subscriptionId = data.subscription_id;
          setTitle();
          showSubscribe();
        }).catch(function () { /* the button stays; nothing is lost */ });
        return;
      }
      var request = body(isPodcast() ? "videos" : "videos");
      request.offset = 0;
      request.limit = 1;
      var url = isPodcast() ? "/api/podcast/tiles" : "/api/channel/tiles";
      o.post(url, request).then(function (reply) {
        if (state !== mine || !reply || reply.status !== 200) return;
        var data = reply.data || {};
        var info = (isPodcast() ? data.podcast : data.channel) || {};
        if (info.subscription_id) {
          mine.subscriptionId = info.subscription_id;
          mine.logo = info.logo === true;
          setTitle();
          showSubscribe();
        }
      }).catch(function () { /* the button stays; nothing is lost */ });
    }

    /* ------------------------------------------------------------ open and close */

    /* `spec`: {subscription: id} or {source, item_id} (the hit whose channel it is), `name` for the
       header while the first page is loading, `logo` when it has one (a subscription id too). */
    function open(spec, opener) {
      if (isOpen() || !spec) return;
      state = {
        spec: spec, name: spec.name || "", tab: "videos",
        tabs: { videos: newTab(), streams: newTab() }, selected: {}, opener: opener || null,
        nodes: {}, streams: spec.kind === "podcast" || spec.kind === "playlist" ? false : null,
        askedStreams: false, busy: false, filling: false, playlistId: spec.id || "", pacedFrom: 50,
        subscriptionId: spec.subscription_id || spec.subscription || null, logo: spec.logo === true,
        awaitingSubscribe: false,
      };
      setTitle();
      showSubscribe();
      render();
      document.body.classList.add("modal-open");
      Modal.open(dialog);
      watch();
      $("cp-close").focus();
      load("videos");
    }

    function afterClose() {
      if (observer) { observer.disconnect(); observer = null; }
      var back = state && state.opener;
      state = null;
      $("cp-grid").textContent = "";
      document.body.classList.remove("modal-open");
      if (back && typeof back.focus === "function" && document.body.contains(back)) back.focus();
    }

    function close() { Modal.close(dialog); }

    dialog.addEventListener("close", function () { if (state) afterClose(); });
    Modal.attach(dialog);
    $("cp-close").addEventListener("click", close);
    $("cp-cancel").addEventListener("click", close);
    $("cp-more").addEventListener("click", more);
    $("cp-select-all").addEventListener("click", toggleAll);
    TABS.forEach(function (tab) {
      $("cp-tab-" + tab).addEventListener("click", function () { switchTab(tab); });
    });
    $("cp-download").addEventListener("click", function () {
      var hits = selectedHits();
      if (!hits.length) return;
      if (isPodcast()) o.downloadEpisodes({ feed: state.spec.feed, title: state.name }, hits, $("cp-download"));
      else if (isPlaylist()) {
        o.download(hits, $("cp-download"), {
          playlist: { id: state.playlistId, title: state.name, pacedFrom: state.pacedFrom },
        });
      } else o.download(hits, $("cp-download"));
    });
    $("cp-subscribe").addEventListener("click", function () {
      if (!state || typeof state.spec.subscribe !== "function") return;
      state.awaitingSubscribe = true;
      state.spec.subscribe($("cp-subscribe"), { playlistId: state.playlistId, title: state.name });
    });
    /* The download dialog opens on top and unlocks the page behind when it closes; the popup is
       still open then. */
    var downloadDialog = $("download-dialog");
    if (downloadDialog) {
      downloadDialog.addEventListener("close", function () {
        if (state) document.body.classList.add("modal-open");
        if (state) updateFooter();
        askFollowed();
      });
    }

    /* The download dialog wrote a result for a hit (queued, already downloaded, failed). */
    function onResult(hit, text, kind) {
      if (!state) return;
      var runtime = state.nodes[keyOf(hit)];
      if (!runtime) return;
      runtime.result = text ? { text: text, kind: kind } : null;
      showMark(runtime);
    }

    function setBusy(busy) {
      if (!state) return;
      state.busy = !!busy;
      updateFooter();
    }

    function refreshLanguage() {
      if (!state) return;
      setTitle();
      render();
    }

    return {
      open: open, close: close, isOpen: isOpen, onResult: onResult, setBusy: setBusy,
      refreshLanguage: refreshLanguage, selected: function () { return state ? selectedHits() : []; },
    };
  }

  root.ChannelPopup = { create: create };
})(window);
