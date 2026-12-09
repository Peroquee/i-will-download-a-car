/* The search page (issue #95, overview #86): vanilla JS, no libraries, no external requests.

   Everything a source sent is untrusted: titles, licences and messages are set with textContent
   only, never as markup. The page never sends a download address; it sends the source and the
   item id, and the server resolves the address itself (`POST /api/search/download`).

   A hit's Download button opens the existing metadata fields (title/year, author/title, ...) with
   the source's suggestion filled in; the confirm button sends them. The job list is refreshed
   afterwards.

   Since #100 several hits can be ticked and downloaded together: one shared target and shared
   metadata, each hit keeps its own defaults (an episode's title, season and episode), a hit whose
   details are not recognised asks for them, and the hits are sent one after another through the
   existing route. The summary counts what happened.

   Since #102 the hits are grouped by source (one heading, its warning, its buttons); since #142
   each source arrives in its own NDJSON event as soon as it answers, and the first answer shows
   10 hits. "Load more" adds 25 through `POST /api/search/slice`; the server takes them from the
   cached source page (a whole page is asked only when the slice runs past it). "Load all" repeats
   those slices (the server paces the source) up to the cap it reports, and the user can stop it.
   The licence is not shown: the app is private.

   Since #104 the page is compact: the sources sit in a collapsible "Sources" panel, a hit
   is one line (checkbox, title, small meta, Download), the target and the metadata fields appear
   under the row only after "Download", and each source is a card with a counter ("50 of 1,234")
   and its "load more" buttons at the end of the card. */
(function (root) {
  "use strict";

  var L = root.Logic;
  var Collapse = root.Collapse;
  var MORE_SLICE = 25;   // every "load more" adds this many hits (#142)

  function create(ctx) {
    var t = ctx.t;
    var $ = ctx.$;
    var view = L.pageView(root.location.pathname, root.location.hash);
    var sources = null;        // the last /api/search/sources answer
    var usableSources = 0;     // how many source boxes can be ticked (#159)
    var lastSelected = [];     // its `last_selected`: what this account searched with last (#159)
    var sourcesFailed = false;
    var renderedSources = false;
    var optionsOpen = false;   // the "Sources" panel (closed by default)
    var triedWithoutSource = false;  // searched with nothing ticked: the hint shows until something is (#160)
    var groups = null;         // null = no search yet; else one entry per source with hits or a warning
    var lastQuery = "";        // the query the groups came from (the input may have been edited since)
    var groupRuntime = {};     // source name -> the DOM nodes of its group
    var loadingAll = null;     // {name, cancelled} while "load all" runs
    var lastStatus = null;     // {key, vars, kind}: re-applied after a language switch
    var lastBulkStatus = null; // the same for the selection's summary
    var busy = false;
    var serial = 0;            // unique ids for the fields of the results of one search
    var selected = {};         // selection key -> true
    var bulkRunning = false;   // a download of the dialog is running (nothing else loads meanwhile)
    var sd = null;             // the download dialog's search part (search_dialog.js)
    var popup = null;          // the channel popup (channel_popup.js, #150)
    var hitRuntime = {};       // selection key -> the DOM nodes of one hit
    var seasonRuntime = {};    // source|season id -> the DOM nodes of one season group (#149)
    var tracked = {};          // selection key -> {id, state, misses, settled, fresh}: the job under a hit (#158)
    var batch = { started: 0, done: 0, failed: 0 };   // the jobs of the latest download, for the announcement

    function el(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text != null) node.textContent = text;
      return node;
    }

    function nonEmpty(value) {
      return String(value == null ? "" : value).trim() !== "";
    }

    /* The result line under a hit's row, written by the download dialog for each hit it sends. */
    function onHitResult(hit, text, kind, jobId, fresh) {
      if (popup) popup.onResult(hit, text, kind);   // the channel popup's tile of the same hit (#150)
      if (typeof jobId === "number") trackHit(hit, jobId, fresh === true);
      var runtime = hitRuntime[hitKey(hit)];
      if (!runtime) return;
      runtime.resultNode.textContent = text;
      runtime.resultNode.className = "result search-hit-result" + (kind ? " " + kind : "");
    }

    /* ---- the status of a downloaded hit (#158) ----
       The jobs are the ones GET /api/jobs already lists (app.js polls it and hands every answer to
       `onJobs`); nothing is asked for here. A hit is tracked from the moment the dialog queued its job
       until the job is done, failed or unknown; then nothing is polled for it. */

    function liveSay(text) {
      var node = $("search-download-live");
      if (!node) return;
      node.textContent = "";
      root.setTimeout(function () { node.textContent = text; }, 30);
    }

    function trackHit(hit, jobId, fresh) {
      var key = hitKey(hit);
      tracked[key] = {
        id: jobId, state: fresh ? { state: "queued", percent: null } : { state: "none" },
        misses: 0, settled: false, fresh: fresh,
      };
      if (fresh) batch.started += 1;
      paintHit(key);
      paintSeasons();
    }

    function tracking() {
      return Object.keys(tracked).some(function (key) { return !tracked[key].settled; });
    }

    /* The nodes of a status line: a thin bar (no frame), the words, and "Try again" for a failed job. */
    function makeStatus(withRetry, extraClass) {
      var base = "search-hit-progress" + (extraClass ? " " + extraClass : "");
      var box = el("div", base);
      box.hidden = true;
      var bar = el("span", "search-hit-bar");
      bar.setAttribute("role", "progressbar");
      bar.setAttribute("aria-valuemin", "0");
      bar.setAttribute("aria-valuemax", "100");
      var fill = el("span", "search-hit-bar-fill");
      bar.appendChild(fill);
      var text = el("span", "search-hit-progress-text");
      box.appendChild(bar);
      box.appendChild(text);
      var retry = null;
      if (withRetry) {
        retry = el("button", "ghost small search-hit-retry", t("jobs.retry"));
        retry.type = "button";
        retry.hidden = true;
        box.appendChild(retry);
      }
      return { box: box, base: base, bar: bar, fill: fill, text: text, retry: retry };
    }

    function stateText(state) {
      if (state.state === "queued") return t("status.queued");
      if (state.state === "done") return t("popup.state_done");
      if (state.state === "failed") return t("status.failed") + (state.reason ? ": " + state.reason : "");
      if (state.filing) return t("status.organizing");
      return t("status.downloading") + (typeof state.percent === "number" ? " \u00b7 " + state.percent + " %" : "");
    }

    /* `percent`: a number for a determinate bar, null for the sliding one; `show`: is there a bar at all. */
    function paintParts(parts, kind, text, show, percent) {
      parts.box.hidden = false;
      parts.box.className = parts.base + " is-" + kind;
      parts.text.textContent = text;
      parts.bar.hidden = !show;
      parts.bar.classList.toggle("indeterminate", show && percent === null);
      if (show && percent !== null) {
        parts.bar.setAttribute("aria-valuenow", String(percent));
        parts.fill.style.width = percent + "%";
      } else {
        parts.bar.removeAttribute("aria-valuenow");
        parts.fill.style.width = "";
      }
      parts.bar.setAttribute("aria-label", text);
    }

    function paintHit(key) {
      var runtime = hitRuntime[key];
      if (!runtime || !runtime.status) return;
      var entry = tracked[key];
      var parts = runtime.status;
      if (!entry || entry.state.state === "none") { parts.box.hidden = true; return; }
      var state = entry.state;
      var active = state.state === "queued" || state.state === "running";
      paintParts(parts, state.state, stateText(state), active, state.state === "running" ? state.percent : null);
      parts.retry.hidden = !(state.state === "failed" && state.canRetry);
    }

    function retryHit(key) {
      var entry = tracked[key];
      if (!entry || entry.state.state !== "failed") return;
      ctx.post("/api/jobs/" + entry.id + "/retry", {}).then(function (reply) {
        if (!reply || (reply.status !== 200 && reply.status !== 201 && reply.status !== 202)) return;
        entry.state = { state: "queued", percent: null };
        entry.misses = 0;
        entry.settled = false;
        entry.fresh = true;
        batch.started += 1;
        paintHit(key);
        paintSeasons();
        if (typeof ctx.refreshJobs === "function") ctx.refreshJobs();
      }).catch(function () { /* the line stays: the job list has the same button */ });
    }

    /* A season group says how its episodes are doing (the episodes show their own state). */
    function paintSeason(rt) {
      if (!rt.status) return;
      var states = rt.entry.hits.map(function (hit) {
        var entry = tracked[hitKey(hit)];
        return entry ? entry.state : null;
      });
      var sum = L.groupDownloadSummary(states);
      if (sum.total === 0) { rt.status.box.hidden = true; return; }
      var parts = [t("search.dl_group_done", { n: sum.done, total: sum.total })];
      if (sum.running) parts.push(sum.running + " " + t("status.downloading"));
      if (sum.queued) parts.push(sum.queued + " " + t("status.queued"));
      if (sum.failed) parts.push(sum.failed + " " + t("status.failed"));
      var active = sum.running + sum.queued > 0;
      paintParts(rt.status, sum.failed && !active ? "failed" : (active ? "running" : "done"),
        parts.join(" \u00b7 "), active, active ? sum.percent : null);
    }

    function paintSeasons() {
      Object.keys(seasonRuntime).forEach(function (id) { paintSeason(seasonRuntime[id]); });
    }

    /* One answer of GET /api/jobs (app.js, every 5 s): move every tracked hit on, and say when the
       latest download is over. */
    function onJobs(jobs) {
      var was = tracking();
      Object.keys(tracked).forEach(function (key) {
        var entry = tracked[key];
        if (entry.settled) return;
        var round = L.downloadRound(entry, jobs);
        entry.misses = round.misses;
        if (round.drop) {
          delete tracked[key];   // unknown (older than the answer, or gone): no status, no tracking
        } else {
          entry.state = round.state;
          if (L.downloadSettled(round.state)) {
            entry.settled = true;
            if (entry.fresh && round.state.state === "done") batch.done += 1;
            if (entry.fresh && round.state.state === "failed") batch.failed += 1;
          }
        }
        paintHit(key);
      });
      paintSeasons();
      if (was && !tracking() && (batch.done || batch.failed)) {
        var said = [];
        if (batch.done) said.push(t("search.dl_live_done", { n: batch.done }));
        if (batch.failed) said.push(t("search.dl_live_failed", { n: batch.failed }));
        liveSay(said.join(". "));
        batch = { started: 0, done: 0, failed: 0 };
      }
    }

    /* A channel was followed from the video's download dialog (#144): the row's own action says so too. */
    function onFollowed(hit, subscriptionId) {
      var runtime = hitRuntime[hitKey(hit)];
      if (runtime && runtime.markFollowed) runtime.markFollowed(subscriptionId);
    }

    /* `options.playlist` ({id, title, pacedFrom}): the selection comes from a playlist's popup, so a big
       one can go as a paced run (#156). */
    function openDownload(hits, opener, options) {
      if (!sd || bulkRunning) return;
      hits.forEach(function (hit) { onHitResult(hit, "", ""); });
      sd.open(hits, opener, options);
    }

    function statusNode() { return $("search-status"); }

    function setStatusText(text, kind) {
      var node = statusNode();
      node.textContent = text;
      node.className = "result search-status" + (kind ? " " + kind : "");
      lastStatus = { text: text, kind: kind };
    }

    function setStatus(key, vars, kind) {
      setStatusText(t(key, vars), kind);
      lastStatus = { key: key, vars: vars, kind: kind };
    }

    function setBulkText(text, kind) {
      var node = $("search-bulk-result");
      node.textContent = text;
      node.className = "result search-bulk-result" + (kind ? " " + kind : "");
      lastBulkStatus = { text: text, kind: kind };
    }

    function setBulkStatus(key, vars, kind) {
      setBulkText(t(key, vars), kind);
      lastBulkStatus = { key: key, vars: vars, kind: kind };
    }

    /* The counts are kept, not the sentence, so a language switch translates the summary. */
    function setBulkSummary(counts) {
      var kind = counts.failed ? "bad" : "ok";
      setBulkText(L.searchSummary(counts, t), kind);
      lastBulkStatus = { summary: counts, kind: kind };
    }

    function clearBulkResult() {
      lastBulkStatus = null;
      var node = $("search-bulk-result");
      node.textContent = "";
      node.className = "result search-bulk-result";
    }

    /* ------------------------------------------------------------ the sources */

    function sourceByName(name) {
      for (var i = 0; i < (sources || []).length; i += 1) {
        if (sources[i].name === name) return sources[i];
      }
      return null;
    }

    /* The names the user ticked, in the order of the list. */
    function checkedNames() {
      var boxes = $("search-sources").querySelectorAll("input");
      var names = [];
      for (var i = 0; i < boxes.length; i += 1) {
        if (boxes[i].checked && !boxes[i].disabled) names.push(boxes[i].value);
      }
      return names;
    }

    /* The panel's button: open/closed, and while it is closed how many sources are ticked. */
    function renderOptions() {
      Collapse.set($("search-options-toggle"), $("search-options-panel"), optionsOpen);
      $("search-options").className = "search-options" + (optionsOpen ? " open" : "");
      /* No visible count (#157); tests and scripts read how many sources are ticked from here. */
      $("search-options-toggle").setAttribute("data-count", String(checkedNames().length));
    }

    function setOptionsOpen(open) {
      optionsOpen = open;
      renderOptions();
    }

    /* The checkboxes from GET /api/search/sources. A source an admin switched off stays
       visible, disabled, with the reason next to it. */
    /* Why a source cannot be used at all (a missing API key, #136): a hint, not an error. */
    function unavailableText(reason) {
      return reason === "api_key_missing" ? t("search.source_no_key") : t("search.source_off");
    }

    /* The required TMDb attribution (#145) is visible only while a source that can actually
       serve TMDb pictures is ticked. No token means no provider in the source view, so the
       note stays hidden. */
    function updateAttribution() {
      var note = $("search-attribution");
      if (!note) return;
      var shown = checkedNames().some(function (name) {
        var source = sourceByName(name);
        return source !== null && source.thumbnail_provider === "tmdb";
      }) || document.querySelector(".search-thumb-poster") !== null;
      note.hidden = !shown;
    }

    function renderSources() {
      var box = $("search-sources");
      var error = $("search-sources-error");
      var previous = renderedSources ? checkedNames() : null;
      box.textContent = "";
      if (sourcesFailed) {
        error.textContent = t("search.load_sources_failed");
        renderedSources = false;
        syncSourceChoice();
        renderOptions();
        updateAttribution();
        return;
      }
      error.textContent = "";
      if (!sources || sources.length === 0) {
        error.textContent = t("search.no_sources");
        renderedSources = true;
        syncSourceChoice();
        renderOptions();
        updateAttribution();
        return;
      }
      (sources || []).forEach(function (source) {
        var label = el(
          "label", "checkbox search-source" + (source.enabled ? "" : " search-source-disabled")
        );
        var input = el("input");
        input.type = "checkbox";
        input.value = source.name;
        /* Nothing is ticked for an account that has not searched yet; otherwise the sources of its
           last submitted search (#159), or what is ticked now when the list is drawn again. */
        input.checked = source.enabled === true
          && (previous === null ? lastSelected : previous).indexOf(source.name) >= 0;
        input.disabled = !source.enabled;
        var why = source.available === false ? unavailableText(source.unavailable_reason) : t("search.source_off");
        if (!source.enabled) input.title = why;
        input.addEventListener("change", function () {
          syncSourceChoice();
          renderOptions();
          updateAttribution();
        });
        label.appendChild(input);
        label.appendChild(el("span", "search-source-label", source.label || source.name));
        if (!source.enabled) {
          label.appendChild(el("span", "search-source-off", why));
        }
        box.appendChild(label);
      });
      renderedSources = true;
      syncSourceChoice();
      renderOptions();
      updateAttribution();
    }

    /* "Select all" of the sources (#159): ticked when every switched-on source is, half-ticked
       (indeterminate) when only some are, off when none is. Sources that are switched off or
       unavailable are not counted and never touched. With nothing ticked there is nothing to
       search; the hint says so only after the user tried (#160), and goes as soon as a box is ticked. */
    function syncSourceChoice() {
      var all = $("search-sources-all");
      var boxes = $("search-sources").querySelectorAll("input");
      var usable = 0;
      var ticked = 0;
      for (var i = 0; i < boxes.length; i += 1) {
        if (boxes[i].disabled) continue;
        usable += 1;
        if (boxes[i].checked) ticked += 1;
      }
      usableSources = usable;
      all.disabled = usable === 0;
      all.checked = usable > 0 && ticked === usable;
      all.indeterminate = ticked > 0 && ticked < usable;
      if (ticked > 0) triedWithoutSource = false;
      $("search-sources-hint").hidden = !(triedWithoutSource && usable > 0 && ticked === 0);
      updateSubmit();
    }

    function setSourcesTicked(on) {
      var boxes = $("search-sources").querySelectorAll("input");
      for (var i = 0; i < boxes.length; i += 1) {
        if (!boxes[i].disabled) boxes[i].checked = on;
      }
      syncSourceChoice();
      renderOptions();
      updateAttribution();
    }

    /* The search button is off only while a search runs. With no source ticked it stays on, so the
       attempt is possible and answers with the hint (#160); the server still rejects an empty list. */
    function updateSubmit() {
      $("search-submit").disabled = busy;
    }

    /* A search without a source: show the hint, open the sources and put the focus on "Select all". */
    function askForASource() {
      triedWithoutSource = true;
      syncSourceChoice();
      setOptionsOpen(true);
      var all = $("search-sources-all");
      if (typeof all.focus === "function") all.focus();
      if (typeof all.scrollIntoView === "function") all.scrollIntoView({ block: "nearest" });
    }

    function loadSources() {
      return ctx.getJson("/api/search/sources").then(function (data) {
        sources = Array.isArray(data.sources) ? data.sources : [];
        lastSelected = Array.isArray(data.last_selected) ? data.last_selected : [];
        sourcesFailed = false;
      }).catch(function () {
        sources = null;
        sourcesFailed = true;
      }).then(renderSources);
    }

    /* ------------------------------------------------------------ the selection */

    /* Every loaded hit, in the order the page shows them: group by group. */
    /* A podcast hit is a show: it is subscribed or opened to its episodes, never selected or
       downloaded as one file (#136). */
    function isShow(hit) { return hit.kind === "podcast"; }

    sd = window.SearchDialog && ctx.dialog ? window.SearchDialog.create({
      t: t, $: $, dialog: ctx.dialog, post: ctx.post, refreshJobs: ctx.refreshJobs,
      lang: function () { return ctx.lang(); },
      errorText: errorText, onHitResult: onHitResult,
      subscribeBlock: ctx.subscribeBlock, subscribeAfter: ctx.subscribeAfter, onFollowed: onFollowed,
      /* A Mediathek episode alone in the download dialog: "Subscribe to programme" opens the
         programme's own dialog on top (#154); the row says "Subscribed" afterwards. */
      openProgramme: typeof ctx.openSubscribe === "function" ? function (hit, opener) {
        ctx.openSubscribe(hit, "mediathek", opener, function (text, ok, id) {
          if (ok) onFollowed(hit, id);
          onHitResult(hit, text, ok ? "ok" : "bad");
        });
      } : null,
      onBatchStart: function () {
        bulkRunning = true;
        if (popup) popup.setBusy(true);
        updateGroupControls();
        updateBulk();
      },
      onBatchDone: function (counts, total) {
        bulkRunning = false;
        if (batch.started > 0) liveSay(t("search.dl_live_started", { n: batch.started }));
        if (popup) popup.setBusy(false);
        updateGroupControls();
        updateBulk();
        if (total > 1) setBulkSummary(counts);
      },
    }) : null;

    function resultHits() {
      var hits = [];
      (groups || []).forEach(function (group) {
        shownHits(group).forEach(function (hit) { if (!isShow(hit)) hits.push(hit); });
      });
      return hits;
    }

    function hitKey(hit) { return L.searchSelectionKey(hit); }

    function selectedHits() {
      return resultHits().filter(function (hit) { return selected[hitKey(hit)] === true; });
    }

    function selectedCount() { return selectedHits().length; }

    function resetSelection() {
      selected = {};
      hitRuntime = {};
      seasonRuntime = {};
      /* A running batch keeps its summary: a new search must not wipe it. */
      if (!bulkRunning) clearBulkResult();
    }

    /* The slim selection row (select all / none, the count, the summary of the last download) and
       the floating "Download (n)" button: present only while something is selected. The options of
       a selection live in the dialog that the button opens (#140). */
    function updateBulk() {
      var hits = resultHits();
      var count = selectedCount();
      $("search-bulk").hidden = !hits.length && !bulkRunning && !lastBulkStatus;
      $("search-selection-count").textContent = t("search.selected_count", { n: count });
      (groups || []).forEach(showPicked);
      syncSeasons();
      var float = $("search-float-download");
      float.hidden = count === 0;
      float.textContent = t("search.float_download", { n: count });
      float.disabled = bulkRunning;
      $("search").classList.toggle("has-selection", count > 0);
    }

    function onSelectionChange() {
      /* The summary of the last download belongs to it, not to the new selection. */
      if (!bulkRunning) clearBulkResult();
      updateBulk();
    }

    function setAllSelected(value) {
      selected = {};
      var hits = resultHits();
      if (value) hits.forEach(function (hit) { selected[hitKey(hit)] = true; });
      hits.forEach(function (hit) {
        var runtime = hitRuntime[hitKey(hit)];
        if (runtime) runtime.checkbox.checked = value;
      });
      onSelectionChange();
    }

    /* ------------------------------------------------------------ one hit */

    function allowedHosts(sourceName) {
      var source = sourceByName(sourceName);
      return source && Array.isArray(source.allowed_hosts) ? source.allowed_hosts : [];
    }

    function errorText(reply, fallbackKey) {
      var detail = reply && reply.data ? reply.data.detail : null;
      if (typeof detail === "string" && detail) return detail;
      return t(fallbackKey);
    }

    /* The picture of a hit with a thumbnail: the app's own route (the browser never sees an address
       of the source), loaded lazily; a picture that fails leaves the box, with the download icon
       still on it, so the row does not jump (#135). The duration is a badge on the picture. */
    function buildThumb(hit, button) {
      var box = el(
        "div",
        "search-thumb" + (hit.thumb_shape === "poster" ? " search-thumb-poster" : "")
      );
      if (hit.thumb === true) {
        var image = el("img");
        image.setAttribute("alt", "");
        image.setAttribute("loading", "lazy");
        image.setAttribute("decoding", "async");
        image.addEventListener("error", function () { box.classList.add("search-thumb-missing"); });
        image.addEventListener("load", function () { image.classList.add("search-thumb-loaded"); });
        image.setAttribute(
          "src",
          "/api/search/thumb?source=" + encodeURIComponent(hit.source) +
            "&item_id=" + encodeURIComponent(hit.item_id)
        );
        if (image.complete) image.classList.add("search-thumb-loaded");
        box.appendChild(image);
      } else {
        box.classList.add("search-thumb-missing");   // a show without artwork: the neutral box
      }
      var duration = L.searchDuration(hit.duration_s);
      if (duration) box.appendChild(el("span", "search-thumb-duration", duration));
      if (button) box.appendChild(button);
      return box;
    }

    /* A downward arrow into a tray, drawn here (no file to load, nothing the CSP has to allow). */
    function downloadIcon() {
      var ns = "http://www.w3.org/2000/svg";
      var svg = document.createElementNS(ns, "svg");
      svg.setAttribute("viewBox", "0 0 24 24");
      svg.setAttribute("width", "18");
      svg.setAttribute("height", "18");
      svg.setAttribute("aria-hidden", "true");
      svg.setAttribute("focusable", "false");
      var path = document.createElementNS(ns, "path");
      path.setAttribute("d", "M12 4v10m0 0l-4-4m4 4l4-4M5 19h14");
      path.setAttribute("fill", "none");
      path.setAttribute("stroke", "currentColor");
      path.setAttribute("stroke-width", "2");
      path.setAttribute("stroke-linecap", "round");
      path.setAttribute("stroke-linejoin", "round");
      svg.appendChild(path);
      return svg;
    }

    /* The channel popup (#150): every video of a YouTube channel as tiles, from a hit's channel name
       (here), the subscriptions page and the input page (app.js, through `openChannel`). It shares
       the picture box, the icon and the one download dialog with the results above. */
    popup = window.ChannelPopup && $("channel-popup") ? window.ChannelPopup.create({
      t: t, $: $, lang: function () { return ctx.lang(); }, post: ctx.post,
      get: function (path) { return ctx.request("GET", path); },
      thumb: buildThumb, icon: downloadIcon, download: openDownload,
      downloadEpisodes: function (podcast, hits, opener) {
        if (!sd || bulkRunning) return;
        hits.forEach(function (hit) { popup.onResult(hit, "", ""); });
        sd.openEpisodes(podcast, hits, opener, function (hit, text, kind) { popup.onResult(hit, text, kind); });
      },
    }) : null;

    /* ------------------------------------------------ podcasts and subscriptions (#136) */

    /* "Subscribe" (a podcast) / "Subscribe to channel" (a YouTube video), and "Subscribed" when the
       account already follows it. The button opens the same dialog as the input page's channel and
       feed variants (#140); the page only names the hit: the server knows the feed or the channel,
       and the subscription is made by the same code as the subscription pages (#136). `host` is
       where the action sits in the text column. */
    function attachSubscribe(hit, hitId, item, host) {
      var kind = hit.subscribe;
      var holder = el("span", "search-subscribe");
      host.appendChild(holder);
      var resultClass = "result search-hit-result search-sub-result";
      var result = el("p", resultClass);
      result.setAttribute("role", "status");
      result.setAttribute("aria-live", "polite");
      result.setAttribute("tabindex", "-1");
      item.appendChild(result);
      var button = null;

      function who() {
        var meta = hit.suggested_metadata || {};
        return (kind === "channel" ? (meta.channel || hit.title) : (meta.title || hit.title)) || "";
      }

      function render() {
        holder.textContent = "";
        if (hit.subscribed === true) {
          var done = el("span", "search-subscribed", t("search.subscribed"));
          holder.appendChild(done);
          button = null;
          return;
        }
        var key = kind === "channel" ? "search.subscribe_channel"
          : kind === "mediathek" ? "search.subscribe_programme" : "search.subscribe";
        button = el("button", "ghost small search-subscribe-button", t(key));
        button.type = "button";
        button.id = "search-subscribe-" + hitId;
        button.setAttribute("aria-label", t(key + "_title", { title: who() }));
        button.setAttribute("aria-haspopup", "dialog");
        button.addEventListener("click", function () {
          if (typeof ctx.openSubscribe !== "function") return;
          ctx.openSubscribe(hit, kind, button, function (text, ok) {
            result.textContent = text;
            result.className = resultClass + (ok ? " ok" : " bad");
            if (ok) {
              hit.subscribed = true;
              render();
            }
            if (typeof result.focus === "function") result.focus();
          });
        });
        holder.appendChild(button);
      }

      render();
      return function (subscriptionId) {
        hit.subscribed = true;
        if (subscriptionId) hit.subscription_id = subscriptionId;
        render();
      };
    }

    /* The episodes of a podcast hit: a toggle that opens a list, the newest 5 first and then 20
       more per click (#136). An episode is a picture row with the download icon (the pattern of #135) and
       is downloaded through the podcast flow; the page names it by {source, item_id} only. */
    function attachEpisodes(hit, hitId, item, host) {
      var panelId = "search-episodes-" + hitId;
      var toggle = el("button", "search-group-toggle search-episodes-toggle");
      toggle.type = "button";
      toggle.id = "search-episodes-toggle-" + hitId;
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-controls", panelId);
      toggle.setAttribute("aria-label", t("search.episodes_of", { title: hit.title }));
      var arrow = el("span", "search-options-arrow");
      arrow.setAttribute("aria-hidden", "true");
      toggle.appendChild(arrow);
      toggle.appendChild(el("span", null, t("search.episodes")));
      host.appendChild(toggle);

      var panel = el("div", "search-episodes");
      panel.id = panelId;
      panel.hidden = true;
      var list = el("ul", "search-episode-list");
      var status = el("p", "note search-episodes-status");
      status.setAttribute("role", "status");
      status.setAttribute("aria-live", "polite");
      var more = el("button", "ghost small search-episodes-more", t("search.episodes_more"));
      more.type = "button";
      more.id = "search-episodes-more-" + hitId;
      more.hidden = true;
      panel.appendChild(list);
      panel.appendChild(status);
      panel.appendChild(more);
      item.appendChild(panel);

      var state = { loaded: false, loading: false, offset: 0, more: false, rows: 0 };

      function load() {
        if (state.loading) return;
        state.loading = true;
        more.disabled = true;
        status.textContent = t("search.episodes_loading");
        var limit = state.offset === 0 ? 5 : 20;
        ctx.post("/api/search/episodes", {
          source: hit.source, item_id: hit.item_id, offset: state.offset, limit: limit,
        }).then(function (reply) {
          state.loading = false;
          more.disabled = false;
          if (reply.status !== 200) {
            status.textContent = errorText(reply, "search.episodes_failed");
            more.hidden = !state.loaded || !state.more;
            return;
          }
          var episodes = Array.isArray(reply.data.episodes) ? reply.data.episodes : [];
          var firstNew = null;
          episodes.forEach(function (episode) {
            state.rows += 1;
            var row = buildEpisode(hit, episode, hitId + "-" + state.rows);
            if (!firstNew) firstNew = row;
            list.appendChild(row);
          });
          state.offset += episodes.length;
          state.loaded = true;
          state.more = reply.data.more === true;
          more.hidden = !state.more;
          status.textContent = state.rows === 0 ? t("search.episodes_empty") : "";
          if (state.offset > episodes.length && firstNew) {
            var icon = firstNew.querySelector("button");
            if (icon && typeof icon.focus === "function") icon.focus();
          }
        }).catch(function () {
          state.loading = false;
          more.disabled = false;
          status.textContent = t("search.episodes_failed") + " " + t("result.network");
        });
      }

      toggle.addEventListener("click", function () {
        var open = toggle.getAttribute("aria-expanded") !== "true";
        Collapse.set(toggle, panel, open);
        if (open && !state.loaded) load();
      });
      more.addEventListener("click", load);
    }

    /* One episode: the picture (its own, or the show's) with the duration and the download icon,
       the title, the date and size, and what the directory says about it. */
    function buildEpisode(show, episode, rowId) {
      var item = el("li", "search-episode");
      var row = el("div", "search-hit-row");
      var button = el("button", "search-download search-thumb-download");
      button.type = "button";
      button.id = "search-episode-download-" + rowId;
      var label = t("search.download_title", { title: episode.title });
      button.setAttribute("aria-label", label);
      button.title = label;
      button.appendChild(downloadIcon());
      row.appendChild(buildThumb(episode, button));
      var main = el("div", "search-hit-main");
      var head = el("div", "search-hit-head");
      head.appendChild(el("h4", "search-hit-title search-episode-title", episode.title));
      main.appendChild(head);
      var meta = L.searchMeta(episode, ctx.lang(), { noDuration: true });
      if (meta) {
        var sub = el("div", "search-hit-sub");
        sub.appendChild(el("p", "search-hit-meta", meta));
        main.appendChild(sub);
      }
      if (typeof episode.description === "string" && episode.description) {
        main.appendChild(el("p", "search-hit-description", episode.description));
      }
      row.appendChild(main);
      item.appendChild(row);
      var result = el("p", "result search-hit-result");
      result.setAttribute("role", "status");
      result.setAttribute("aria-live", "polite");
      item.appendChild(result);
      button.addEventListener("click", function () {
        result.textContent = "";
        result.className = "result search-hit-result";
        if (!sd) return;
        sd.openEpisode(show, episode, button, function (text, kind) {
          result.textContent = text;
          result.className = "result search-hit-result" + (kind ? " " + kind : "");
        });
      });
      return item;
    }

    /* A podcast hit: its artwork, the text, and the two actions (Subscribe, Episodes). No
       checkbox and no download: a show is not a file. */
    function buildShow(hit) {
      serial += 1;
      var hitId = serial;
      var item = el("li", "search-hit search-hit-with-thumb search-hit-show");
      var row = el("div", "search-hit-row");
      row.appendChild(buildThumb(hit, null));
      var main = el("div", "search-hit-main");
      var head = el("div", "search-hit-head");
      var title = el("h3", "search-hit-title", hit.title);
      title.id = "search-hit-title-" + hitId;
      title.title = hit.title;
      head.appendChild(title);
      main.appendChild(head);
      var sub = el("div", "search-hit-sub");
      var parts = [];
      var meta = hit.suggested_metadata || {};
      if (typeof meta.author === "string" && meta.author) parts.push(meta.author);
      if (typeof hit.episode_count === "number") {
        parts.push(t("search.episode_count", { n: L.searchCount(hit.episode_count, ctx.lang()) }));
      }
      var line = L.searchMeta({ published: hit.published }, ctx.lang(), { noDuration: true });
      if (line) parts.push(t("search.updated", { date: line }));
      if (parts.length) sub.appendChild(el("p", "search-hit-meta", parts.join(" · ")));
      var href = L.searchLink(hit.page_url, allowedHosts(hit.source));
      if (href) {
        var link = el("a", "search-hit-link", t("search.source_link"));
        link.href = href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        sub.appendChild(link);
      }
      if (sub.firstChild) main.appendChild(sub);
      if (typeof hit.description === "string" && hit.description) {
        main.appendChild(el("p", "search-hit-description", hit.description));
      }
      var actions = el("div", "search-hit-actions");
      main.appendChild(actions);
      row.appendChild(main);
      item.appendChild(row);
      if (hit.subscribe === "podcast") attachSubscribe(hit, hitId, item, actions);
      if (hit.episodes === true) attachEpisodes(hit, hitId, item, actions);
      return item;
    }

    /* One hit is one line: checkbox, title (cut with an ellipsis), the small meta, the link to
       the source and "Download". The target list and the metadata fields are not on the page
       until "Download" is clicked; then they open under the row (#104). */
    function buildHit(hit) {
      if (isShow(hit)) return buildShow(hit);
      serial += 1;
      var hitId = serial;
      var key = hitKey(hit);
      /* A hit with a thumbnail (#135) is a taller row: the picture on the left with the download
         icon over it, the text on the right. The server says so (`thumb`); the picture is always
         the app's own `/api/search/thumb`, never an address of the source. */
      var withThumb = hit.thumb === true;
      var item = el("li", "search-hit" + (withThumb ? " search-hit-with-thumb" : ""));
      var row = el("div", "search-hit-row");

      var selectLabel = el("label", "search-hit-select");
      var checkbox = el("input");
      checkbox.type = "checkbox";
      checkbox.className = "search-select";
      checkbox.checked = selected[key] === true;
      checkbox.setAttribute("aria-label", t("search.select_hit", { title: hit.title }));
      checkbox.addEventListener("change", function () {
        if (checkbox.checked) selected[key] = true;
        else delete selected[key];
        onSelectionChange();
      });
      selectLabel.appendChild(checkbox);
      if (!withThumb) row.appendChild(selectLabel);   // with a thumbnail it heads the text column

      /* The source is the group's heading; the licence is not shown (#102). */
      var main = el("div", "search-hit-main");
      var title = el("h3", "search-hit-title", hit.title);
      title.id = "search-hit-title-" + hitId;
      title.title = hit.title;   // the whole title, for the one that was cut
      if (withThumb) {
        var head = el("div", "search-hit-head");
        head.appendChild(selectLabel);
        head.appendChild(title);
        main.appendChild(head);
      } else {
        main.appendChild(title);
      }
      /* The small line: size, duration and date, then the link to the source. */
      var sub = el("div", "search-hit-sub");
      if (hit.kind === "torrent" && typeof hit.seeders === "number"
          && isFinite(hit.seeders) && hit.seeders >= 0) {
        var count = L.searchCount(hit.seeders, ctx.lang());
        var seeders = el(
          "span",
          "search-seeders" + (hit.seeders === 0 ? " search-seeders-zero" : ""),
          "▲ " + count
        );
        seeders.title = t("search.seeders_tip", { n: count });
        seeders.setAttribute("aria-label", t("search.seeders_tip", { n: count }));
        sub.appendChild(seeders);
      }
      var extra = L.searchMeta(hit, ctx.lang(), { noDuration: withThumb });
      /* The creator of a hit, when the source named one (a YouTube video's channel, #139): plain
         text from the server, set with textContent like every other field. The channel of a YouTube
         video is a button that opens the channel's popup with all its videos (#150). */
      var who = hit.suggested_metadata
        && (hit.suggested_metadata.channel || hit.suggested_metadata.author);
      var channelLink = null;
      if (typeof who === "string" && who && popup && hit.subscribe === "channel") {
        channelLink = el("button", "search-channel-link", who);
        channelLink.type = "button";
        channelLink.id = "search-channel-" + hitId;
        channelLink.setAttribute("aria-haspopup", "dialog");
        channelLink.setAttribute("aria-label", t("popup.open_title", { name: who }));
        channelLink.addEventListener("click", function () {
          popup.open({
            source: hit.source, item_id: hit.item_id, name: who,
            subscription_id: hit.subscribed === true ? hit.subscription_id : null,
            subscribe: typeof ctx.openSubscribe === "function" ? function (opener) {
              ctx.openSubscribe(hit, "channel", opener, function (text, ok) {
                if (!ok) return;
                hit.subscribed = true;
                var runtime = hitRuntime[hitKey(hit)];
                if (runtime && runtime.markFollowed) runtime.markFollowed();
              });
            } : null,
          }, channelLink);
        });
        sub.appendChild(channelLink);
      } else if (typeof who === "string" && who) {
        extra = extra ? who + " \u00b7 " + extra : who;
      }
      if (extra) sub.appendChild(el("p", "search-hit-meta", extra));

      /* Only a page address on the source's own, allowed hosts becomes a link. */
      var href = L.searchLink(hit.page_url, allowedHosts(hit.source));
      if (href) {
        var link = el("a", "search-hit-link", t("search.source_link"));
        link.href = href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        sub.appendChild(link);
      }
      if (sub.firstChild) main.appendChild(sub);
      if (withThumb && nonEmpty(hit.description) && typeof hit.description === "string") {
        main.appendChild(el("p", "search-hit-description", hit.description));   // textContent only
      }
      row.appendChild(main);

      var button = el(
        "button",
        withThumb ? "search-download search-thumb-download" : "primary search-download",
        withThumb ? "" : t("search.download")
      );
      button.type = "button";
      button.id = "search-download-" + hitId;
      button.setAttribute("aria-haspopup", "dialog");
      if (withThumb) {
        /* An icon has no text: its name is "Download: <title>", and the same as a tooltip. */
        var label = t("search.download_title", { title: hit.title });
        button.setAttribute("aria-label", label);
        button.title = label;
        button.appendChild(downloadIcon());
        row.insertBefore(buildThumb(hit, button), row.firstChild);
      } else {
        button.setAttribute("aria-describedby", title.id);
        /* The button's wrapper carries the larger hit area (CSS, ::before); a click on that area,
           outside the button itself, is a click on the button. */
        var hitArea = el("span", "search-download-hit");
        hitArea.appendChild(button);
        hitArea.addEventListener("click", function (event) {
          if (event.target === hitArea) button.click();
        });
        row.appendChild(hitArea);
      }
      item.appendChild(row);
      /* A video of a YouTube hit can also be followed as a channel (#136), an episode of a Mediathek
         programme as the programme (#154). */
      var channelHost = null;
      if (hit.subscribe === "channel" || hit.subscribe === "mediathek") {
        if (withThumb) {
          channelHost = el("div", "search-hit-actions");
          main.appendChild(channelHost);
        } else {
          channelHost = sub;
          if (!sub.parentNode) main.appendChild(sub);
        }
      }

      var resultNode = el("p", "result search-hit-result");
      resultNode.setAttribute("role", "status");
      resultNode.setAttribute("aria-live", "polite");

      /* The download of one hit is the same dialog as the selection's (#140). */
      button.addEventListener("click", function () { openDownload([hit], button); });
      item.appendChild(resultNode);
      var status = makeStatus(true);
      item.appendChild(status.box);
      status.retry.addEventListener("click", function () { retryHit(key); });
      var markFollowed = channelHost ? attachSubscribe(hit, hitId, item, channelHost) : null;
      hitRuntime[key] = {
        item: item,
        hitId: hitId,
        checkbox: checkbox,
        resultNode: resultNode,
        markFollowed: markFollowed,
        titleNode: title,
        status: status,
      };
      paintHit(key);
      return item;
    }

    /* ------------------------------------------------------------ the results */

    /* ---- the groups (#102) ---- */

    function sourceLabel(name) {
      var source = sourceByName(name);
      return source && source.label ? source.label : name;
    }

    /* The hits of a group as they are shown: oldest first when every hit says when it was
       published (a season is then in episode order), else in the order the source gave them. */
    function shownHits(group) {
      var hits = group.hits.slice();
      var dated = hits.length > 0 && hits.every(function (hit) {
        return typeof hit.published === "number" && isFinite(hit.published);
      });
      if (!dated) return hits;
      return hits.map(function (hit, index) { return { hit: hit, index: index }; })
        .sort(function (a, b) {
          return a.hit.published - b.hit.published || a.index - b.index;
        })
        .map(function (entry) { return entry.hit; });
    }

    /* How many hits the whole query has, only when the source said so (#104). */
    function knownTotal(value) {
      return typeof value === "number" && isFinite(value) && value >= 0 ? value : null;
    }

    /* One entry per source that has hits or a warning, in the order the server asked them. */
    function makeGroups(data) {
      var results = Array.isArray(data.results) ? data.results : [];
      var warnings = Array.isArray(data.warnings) ? data.warnings : [];
      var more = data.more && typeof data.more === "object" ? data.more : {};
      var capped = data.capped && typeof data.capped === "object" ? data.capped : {};
      var totals = data.total && typeof data.total === "object" ? data.total : {};
      var names = Array.isArray(data.sources) ? data.sources : [];
      var made = [];
      names.forEach(function (name) {
        var hits = results.filter(function (hit) { return hit.source === name; });
        var warning = warnings.filter(function (item) { return item.source === name; })[0];
        if (!hits.length && !warning) return;
        made.push({
          name: name,
          hits: hits,
          more: more[name] === true,
          capped: capped[name] === true,
          total: knownTotal(totals[name]),
          warning: warning ? String(warning.message) : "",
          status: null,   // {key, vars, kind}: re-applied after a language switch
          collapsed: false,   // only the header is shown (#130); a new search opens every section
          loading: false,
        });
      });
      return made;
    }

    /* The sections of the sources that are still being asked (#142): one quiet "loading …" line
       each, in the registry order the page got from GET /api/search/sources. */
    function makeLoadingGroups(names) {
      return names.map(function (name) {
        return {
          name: name, hits: [], more: false, capped: false, total: null, warning: "",
          status: null, collapsed: false, loading: true,
        };
      });
    }

    function groupByName(name) {
      for (var i = 0; i < (groups || []).length; i += 1) {
        if (groups[i].name === name) return groups[i];
      }
      return null;
    }

    function dropGroup(group) {
      var run = groupRuntime[group.name];
      if (run && run.section.parentNode) run.section.parentNode.removeChild(run.section);
      delete groupRuntime[group.name];
      Object.keys(seasonRuntime).forEach(function (id) {
        if (seasonRuntime[id].group === group) delete seasonRuntime[id];
      });
      var index = groups.indexOf(group);
      if (index >= 0) groups.splice(index, 1);
    }

    function setGroupStatus(group, key, vars, kind) {
      group.status = key ? { key: key, vars: vars, kind: kind } : null;
      var run = groupRuntime[group.name];
      if (!run) return;
      run.status.textContent = key ? t(key, vars) : "";
      run.status.className = "result search-group-status" + (kind ? " " + kind : "");
      syncFoot(run);
    }

    /* The card's last row (load more / load all / stop, and what they report) is only there while
       it has something to show. */
    function syncFoot(run) {
      run.foot.hidden = run.more.hidden && run.all.hidden && run.cancel.hidden
        && run.status.textContent === "";
    }

    function totalHits() { return resultHits().length; }

    /* Which of a group's buttons make sense now: the load buttons need a next page, and nothing
       loads while another load, a search, a prompt or a running batch holds the one request. */
    function updateGroupControls() {
      var blocked = busy || bulkRunning;
      (groups || []).forEach(function (group) {
        var run = groupRuntime[group.name];
        if (!run) return;
        var loading = loadingAll !== null && loadingAll.name === group.name;
        run.more.hidden = !group.more || loading;
        run.all.hidden = !group.more || loading;
        run.cancel.hidden = !loading;
        run.more.disabled = blocked;
        run.all.disabled = blocked;
        run.cancel.disabled = false;
        run.select.disabled = bulkRunning;
        run.select.hidden = group.hits.length > 0 && group.hits.every(isShow);   // shows: nothing to select
        syncFoot(run);
      });
      updateSubmit();
    }

    /* ---- the episodes of a season, grouped (#149) ---- */

    function hitRow(hit, series) {
      var runtime = hitRuntime[hitKey(hit)];
      var item = runtime ? runtime.item : buildHit(hit);
      var made = hitRuntime[hitKey(hit)];   // a show (podcast) row has no runtime and no title to shorten
      var node = made ? made.titleNode : null;
      /* Inside a season group the row drops the series name the header already says, so a narrow
         phone shows "S01E02 HD" instead of an identical cut-off "Die Serie S01E02 ..." (#149); the
         whole title stays its tooltip and its accessible name. */
      var shown = series ? L.searchSeasonRowTitle(hit.title, series) : hit.title;
      if (node && node.textContent !== shown) {
        node.textContent = shown;
        if (shown !== hit.title) node.setAttribute("aria-label", hit.title);
        else node.removeAttribute("aria-label");
      }
      return item;
    }

    /* The list of one source: a plain row per hit, and one season group where two or more hits are
       episodes of the same series and season. Rows that are already on the page keep their state
       (selection, editor, result line); only their place is set again, so a group grows when more
       hits arrive and a group of one that gets a second hit moves into its group. */
    function renderRows(group, run) {
      var seen = {};
      L.searchSeasons(shownHits(group)).forEach(function (entry) {
        if (entry.type === "hit") { run.list.appendChild(hitRow(entry.hit)); return; }
        var id = group.name + "|" + entry.id;
        seen[id] = true;
        var rt = seasonRuntime[id] || (seasonRuntime[id] = buildSeason(group, entry, id));
        rt.entry = entry;
        run.list.appendChild(rt.item);
        updateSeason(rt);
        entry.packs.forEach(function (hit) { rt.packList.appendChild(hitRow(hit, entry.series)); });
        entry.episodes.forEach(function (hit) { rt.list.appendChild(hitRow(hit, entry.series)); });
      });
      Object.keys(seasonRuntime).forEach(function (id) {
        var rt = seasonRuntime[id];
        if (rt.group === group && !seen[id]) {
          if (rt.item.parentNode) rt.item.parentNode.removeChild(rt.item);
          delete seasonRuntime[id];
        }
      });
    }

    /* The header of a season group: a checkbox that selects one release per episode and a text
       button that opens and closes it (the pattern of the source sections, #130, #139). */
    function buildSeason(group, entry, id) {
      serial += 1;
      var domId = "search-season-" + serial;
      var item = el("li", "search-season");
      item.id = domId;
      var head = el("div", "search-season-head");
      var selectLabel = el("label", "search-hit-select");
      var check = el("input");
      check.type = "checkbox";
      check.className = "search-select search-season-select";
      check.id = domId + "-select";
      selectLabel.appendChild(check);
      head.appendChild(selectLabel);
      var title = el("h3", "search-season-title");
      var toggle = el("button", "search-group-toggle search-season-toggle");
      toggle.type = "button";
      toggle.id = domId + "-toggle";
      toggle.setAttribute("aria-expanded", "true");
      toggle.setAttribute("aria-controls", domId + "-body");
      var arrow = el("span", "search-options-arrow");
      arrow.setAttribute("aria-hidden", "true");
      toggle.appendChild(arrow);
      var label = el("span", "search-season-name");
      toggle.appendChild(label);
      title.appendChild(toggle);
      head.appendChild(title);
      item.appendChild(head);
      var seasonStatus = makeStatus(false, "search-season-progress");
      item.appendChild(seasonStatus.box);
      var body = el("div", "search-season-body");
      body.id = domId + "-body";
      var packHead = el("p", "search-season-pack-head", t("search.season_pack"));
      packHead.hidden = true;
      body.appendChild(packHead);
      var packList = el("ol", "search-season-hits search-season-packs");
      body.appendChild(packList);
      var list = el("ol", "search-season-hits");
      body.appendChild(list);
      item.appendChild(body);
      var rt = {
        group: group, id: id, item: item, check: check, label: label, toggle: toggle, body: body,
        packHead: packHead, packList: packList, list: list, entry: entry, collapsed: false,
        status: seasonStatus,
      };
      toggle.addEventListener("click", function () {
        rt.collapsed = !rt.collapsed;
        Collapse.set(toggle, body, !rt.collapsed, { animate: true });
      });
      check.addEventListener("change", function () { selectSeason(rt, check.checked); });
      return rt;
    }

    function seasonTitle(entry) {
      var parts = [entry.series || "?",
        t("search.season_number", { season: entry.season })];
      parts.push(t(entry.count === 1 ? "search.season_episodes_one" : "search.season_episodes", { n: entry.count }));
      return parts.join(" \u00b7 ");
    }

    function updateSeason(rt) {
      var entry = rt.entry;
      rt.label.textContent = seasonTitle(entry);
      rt.packHead.hidden = entry.packs.length === 0;
      rt.check.setAttribute("aria-label", t("search.season_select", {
        series: entry.series || "?", season: entry.season,
      }));
      syncSeason(rt);
      paintSeason(rt);
    }

    /* One release per episode is selected, or nothing is: the box is ticked when every episode
       has its release selected, mixed when only some of the season's hits are. */
    function syncSeason(rt) {
      var picks = L.searchSeasonPick(rt.entry);
      var all = picks.length > 0 && picks.every(function (hit) { return selected[hitKey(hit)] === true; });
      var any = rt.entry.hits.some(function (hit) { return selected[hitKey(hit)] === true; });
      rt.check.checked = all;
      rt.check.indeterminate = !all && any;
    }

    function selectSeason(rt, value) {
      var hits = value ? L.searchSeasonPick(rt.entry) : rt.entry.hits;
      hits.forEach(function (hit) {
        var key = hitKey(hit);
        if (value) selected[key] = true;
        else delete selected[key];
        var runtime = hitRuntime[key];
        if (runtime) runtime.checkbox.checked = value;
      });
      onSelectionChange();
    }

    function syncSeasons() {
      Object.keys(seasonRuntime).forEach(function (id) { syncSeason(seasonRuntime[id]); });
    }

    function refreshGroup(group) {
      var run = groupRuntime[group.name];
      if (!run) return;
      run.loading.hidden = !group.loading;
      run.loading.textContent = group.loading ? t("search.loading_line") : "";
      run.count.textContent = group.loading ? "" : L.searchCounter(
        group.hits.length, group.total, group.more, ctx.lang(), t
      );
      var known = !group.loading && group.total !== null && group.total > 0;
      run.progress.hidden = !known;
      if (known) {
        var max = Math.max(group.total, group.hits.length);
        run.progress.setAttribute("max", String(max));
        run.progress.setAttribute("value", String(group.hits.length));
      }
      run.warning.textContent = group.warning
        ? t("search.source_error", { label: sourceLabel(group.name), message: group.warning })
        : "";
      run.select.hidden = group.loading || group.hits.length === 0;
      /* A hit that is already on the page keeps its row (selection, editor, result line); only
         the order is set again, which also puts a newly loaded older episode in its place. */
      renderRows(group, run);
      if (group.status) setGroupStatus(group, group.status.key, group.status.vars, group.status.kind);
      showPicked(group);
      updateGroupControls();
    }

    /* On a phone the header has no room for "Select all of this source" next to the name and the
       counter (it is one line, #130), so it says "Select all" there; the full text stays its
       accessible name. */
    var narrow = typeof root.matchMedia === "function" ? root.matchMedia("(max-width: 520px)") : null;

    function labelGroupSelect(run) {
      var short = narrow !== null && narrow.matches;
      run.select.textContent = t(short ? "search.select_all" : "search.group_select");
      if (short) run.select.setAttribute("aria-label", t("search.group_select"));
      else run.select.removeAttribute("aria-label");
    }

    if (narrow !== null && typeof narrow.addEventListener === "function") {
      narrow.addEventListener("change", function () {
        (groups || []).forEach(function (group) {
          if (groupRuntime[group.name]) labelGroupSelect(groupRuntime[group.name]);
        });
      });
    }

    /* Open or close one section (#130). Only the header stays; the hits, the message and the
       load buttons are hidden, and a selection in them is kept (it lives in `selected`, not in
       the rows). The header says how many of its hits are selected while it is closed. */
    function setCollapsed(group, value, animate) {
      group.collapsed = value;
      var run = groupRuntime[group.name];
      if (!run) return;
      Collapse.set(run.toggle, run.body, !value, { animate: animate !== false });
      run.section.className = "search-group" + (value ? " collapsed" : "");
      showPicked(group);
    }

    function showPicked(group) {
      var run = groupRuntime[group.name];
      if (!run) return;
      var n = shownHits(group).filter(function (hit) { return selected[hitKey(hit)] === true; }).length;
      run.picked.textContent = group.collapsed && n > 0 ? t("search.selected_count", { n: n }) : "";
    }

    /* A source is a card: a header with its name, the counter (and a thin progress bar when the
       total is known) and "select all of this source", the hits, and a last row with "load more",
       "load all" and "stop" (#104). */
    function buildGroup(group) {
      var section = el("section", "search-group");
      section.id = "search-group-" + group.name;
      var head = el("div", "search-group-head");
      head.id = "search-group-" + group.name + "-head";
      /* The name is the toggle (#130): a real button inside the heading, so a click on the name or on
         the arrow opens and closes the section, and Enter / Space work as on any button. It is
         drawn as text, not as a button (#139). */
      var title = el("h2", "search-group-title");
      var toggle = el("button", "search-group-toggle");
      toggle.type = "button";
      toggle.id = "search-group-" + group.name + "-toggle";
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-controls", "search-group-" + group.name + "-body");
      var arrow = el("span", "search-options-arrow");
      arrow.setAttribute("aria-hidden", "true");
      toggle.appendChild(arrow);
      toggle.appendChild(el("span", "search-group-name", sourceLabel(group.name)));
      title.appendChild(toggle);
      head.appendChild(title);
      var counter = el("div", "search-group-counter");
      var count = el("span", "search-group-count");
      count.id = "search-group-" + group.name + "-count";
      var picked = el("span", "search-group-picked");
      picked.id = "search-group-" + group.name + "-picked";
      var progress = el("progress", "search-group-progress");
      progress.setAttribute("aria-hidden", "true");
      progress.hidden = true;
      counter.appendChild(count);
      counter.appendChild(picked);
      counter.appendChild(progress);
      head.appendChild(counter);
      function button(parent, className, key) {
        var node = el("button", "ghost " + className, t(key));
        node.type = "button";
        node.id = "search-group-" + group.name + "-" + className.replace("search-group-", "");
        parent.appendChild(node);
        return node;
      }
      var headActions = el("div", "search-group-actions");
      var select = button(headActions, "search-group-select", "search.group_select");
      head.appendChild(headActions);
      section.appendChild(head);
      /* Everything under the header: what a collapsed section hides. */
      var body = el("div", "search-group-body");
      body.id = "search-group-" + group.name + "-body";
      section.appendChild(body);
      var warning = el("p", "search-group-warning");
      warning.id = "search-group-" + group.name + "-warning";
      warning.setAttribute("role", "alert");
      body.appendChild(warning);
      var loading = el("p", "note search-group-loading");
      loading.id = "search-group-" + group.name + "-loading";
      loading.setAttribute("role", "status");
      body.appendChild(loading);
      var list = el("ol", "search-group-hits");
      list.id = "search-group-" + group.name + "-hits";
      body.appendChild(list);
      var foot = el("div", "search-group-foot");
      foot.id = "search-group-" + group.name + "-foot";
      var footActions = el("div", "search-group-actions");
      var more = button(footActions, "search-group-more", "search.group_more");
      var all = button(footActions, "search-group-all", "search.group_all");
      var cancel = button(footActions, "search-group-cancel", "search.group_cancel");
      foot.appendChild(footActions);
      var status = el("p", "result search-group-status");
      status.id = "search-group-" + group.name + "-status";
      status.setAttribute("role", "status");
      status.setAttribute("aria-live", "polite");
      foot.appendChild(status);
      body.appendChild(foot);
      groupRuntime[group.name] = {
        section: section, count: count, picked: picked, progress: progress, select: select,
        more: more, all: all, cancel: cancel, status: status, warning: warning, list: list,
        loading: loading, foot: foot, toggle: toggle, body: body,
      };
      toggle.addEventListener("click", function () { setCollapsed(group, !group.collapsed); });
      setCollapsed(group, group.collapsed, false);
      labelGroupSelect(groupRuntime[group.name]);
      select.addEventListener("click", function () { selectGroup(group); });
      more.addEventListener("click", function () { loadMore(group); });
      all.addEventListener("click", function () { loadAll(group); });
      cancel.addEventListener("click", function () {
        if (loadingAll && loadingAll.name === group.name) loadingAll.cancelled = true;
      });
      return section;
    }

    function selectGroup(group) {
      group.hits.forEach(function (hit) {
        if (isShow(hit)) return;
        selected[hitKey(hit)] = true;
        var runtime = hitRuntime[hitKey(hit)];
        if (runtime) runtime.checkbox.checked = true;
      });
      onSelectionChange();
    }

    /* ---- loading more ---- */

    /* The next 25 hits of one source (#142): resolves {ok, added}. The server takes them from
       the cached source page when it can; only when that slice runs past it is the source asked
       for another whole page. A failure is the group's status (and its warning when the source
       said why); the loaded hits stay. */
    function loadPage(group) {
      var offset = group.hits.length;
      return ctx.post("/api/search/slice", {
        query: lastQuery, sources: [group.name], offset: offset, limit: MORE_SLICE,
      }).then(function (reply) {
          if (reply.status !== 200 || !reply.data || typeof reply.data !== "object") {
            setGroupStatus(group, null);
            group.warning = errorText(reply, "search.group_failed");
            return { ok: false, added: 0 };
          }
          var data = reply.data;
          var warning = (data.warnings || []).filter(function (item) {
            return item.source === group.name;
          })[0];
          if (warning) {
            group.warning = String(warning.message);
            return { ok: false, added: 0 };
          }
          group.warning = "";
          var known = {};
          group.hits.forEach(function (hit) { known[hitKey(hit)] = true; });
          var added = 0;
          (data.results || []).forEach(function (hit) {
            if (hit.source !== group.name || known[hitKey(hit)]) return;
            known[hitKey(hit)] = true;
            group.hits.push(hit);
            added += 1;
          });
          group.loading = false;
          group.more = data.more && data.more[group.name] === true;
          group.capped = data.capped && data.capped[group.name] === true;
          if (data.total && typeof data.total === "object") {
            var total = knownTotal(data.total[group.name]);
            if (total !== null) group.total = total;
          }
          return { ok: true, added: added };
        })
        .catch(function () {
          group.warning = t("search.group_failed") + " " + t("result.network");
          return { ok: false, added: 0 };
        });
    }

    function startLoading() {
      busy = true;
      $("search-results").setAttribute("aria-busy", "true");
      updateGroupControls();
    }

    function endLoading(group) {
      busy = false;
      $("search-results").setAttribute("aria-busy", "false");
      refreshGroup(group);
      setStatus("search.hits", { n: totalHits() }, "ok");
      updateBulk();
    }

    function finishedStatus(group, mode) {
      if (!group.more && group.capped) {
        setGroupStatus(group, "search.group_capped", { n: group.hits.length }, "");
      } else if (mode === "all" && !group.more) {
        setGroupStatus(group, "search.group_done", { n: group.hits.length }, "ok");
      } else {
        setGroupStatus(group, "search.group_loaded", { n: group.hits.length }, "ok");
      }
    }

    function loadMore(group) {
      if (busy || !group.more) return;
      startLoading();
      setGroupStatus(group, "search.group_loading", { label: sourceLabel(group.name) }, "");
      loadPage(group).then(function (outcome) {
        if (outcome.ok) finishedStatus(group, "more");
        else setGroupStatus(group, null);
        endLoading(group);
      });
    }

    /* Page after page until the source has no more, the cap stops it, an error comes or the user
       cancels. The requests follow each other (the next starts when the last answered), and the
       server holds each one for the source's rate limit, so the source is never hurried. */
    function loadAll(group) {
      if (busy || !group.more) return;
      loadingAll = { name: group.name, cancelled: false };
      startLoading();
      var state = loadingAll;

      function next() {
        setGroupStatus(group, "search.group_progress", { n: group.hits.length }, "");
        loadPage(group).then(function (outcome) {
          refreshGroup(group);
          if (!outcome.ok) {
            setGroupStatus(group, null);
            finish();
          } else if (state.cancelled) {
            setGroupStatus(group, "search.group_stopped", { n: group.hits.length }, "");
            finish();
          } else if (group.more) {
            next();
          } else {
            finishedStatus(group, "all");
            finish();
          }
        });
      }

      function finish() {
        loadingAll = null;
        endLoading(group);
      }

      next();
    }

    function renderResults() {
      var list = $("search-results");
      list.textContent = "";
      serial = 0;
      hitRuntime = {};
      seasonRuntime = {};
      groupRuntime = {};
      (groups || []).forEach(function (group) {
        list.appendChild(buildGroup(group));
        refreshGroup(group);
      });
      updateBulk();
    }


    /* ------------------------------------------------------------ the search */

    /* The old JSON answer (the node harness and a cached page use it) as the events of the stream:
       one start, one source per answer, done (#142). This keeps the page working when the response
       has no readable body (the test DOM) and makes the transition from the old route harmless. */
    function legacyEvents(data) {
      data = data && typeof data === "object" ? data : {};
      var results = Array.isArray(data.results) ? data.results : [];
      var warnings = Array.isArray(data.warnings) ? data.warnings : [];
      var names = Array.isArray(data.sources) ? data.sources.slice() : [];
      results.forEach(function (hit) {
        if (names.indexOf(hit.source) < 0) names.push(hit.source);
      });
      warnings.forEach(function (warning) {
        if (names.indexOf(warning.source) < 0) names.push(warning.source);
      });
      var more = data.more && typeof data.more === "object" ? data.more : {};
      var capped = data.capped && typeof data.capped === "object" ? data.capped : {};
      var totals = data.total && typeof data.total === "object" ? data.total : {};
      var events = [{ type: "start", sources: names, offset: 0, limit: 10 }];
      names.forEach(function (name) {
        var warning = warnings.filter(function (item) { return item.source === name; })[0];
        var event = {
          type: "source",
          source: name,
          results: results.filter(function (hit) { return hit.source === name; }),
          more: more[name] === true,
          capped: capped[name] === true,
          total: knownTotal(totals[name]),
        };
        if (warning) event.warning = String(warning.message);
        events.push(event);
      });
      events.push({ type: "done" });
      return events;
    }

    /* The first answer of one search as NDJSON (#142): a fast source's section appears while a
       slow one still says "loading …". */
    function streamSearch(query, names, onEvent) {
      return fetch("/api/search", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Accept": "application/x-ndjson", "Content-Type": "application/json" },
        body: JSON.stringify({ query: query, sources: names }),
      }).then(function (response) {
        if (response.status !== 200) {
          return response.json().catch(function () { return {}; }).then(function (data) {
            var error = new Error("search failed");
            error.reply = { status: response.status, data: data };
            throw error;
          });
        }
        if (!response.body || typeof response.body.getReader !== "function") {
          return response.json().then(function (data) {
            legacyEvents(data).forEach(onEvent);
          });
        }
        var reader = response.body.getReader();
        var decoder = new TextDecoder();
        var buffer = "";
        function pump() {
          return reader.read().then(function (part) {
            if (part.done) {
              buffer += decoder.decode();
              if (buffer.trim()) onEvent(JSON.parse(buffer));
              return null;
            }
            buffer += decoder.decode(part.value, { stream: true });
            var lines = buffer.split("\n");
            buffer = lines.pop();
            lines.forEach(function (line) {
              line = line.trim();
              if (line) onEvent(JSON.parse(line));
            });
            return pump();
          });
        }
        return pump();
      });
    }

    function loadingGroup(name) { return makeLoadingGroups([name])[0]; }

    /* One event of the stream: a section appears, fills, or says why it cannot (#142). */
    function applyStreamEvent(event) {
      if (!event || typeof event !== "object") return;
      if (!groups) groups = [];
      if (event.type === "start") {
        var wanted = Array.isArray(event.sources) ? event.sources : [];
        var same = groups.length === wanted.length && wanted.every(function (name, index) {
          return groups[index] && groups[index].name === name;
        });
        if (!same) {
          var previous = groups;
          groups = wanted.map(function (name) {
            for (var i = 0; i < previous.length; i += 1) {
              if (previous[i].name === name) return previous[i];
            }
            return loadingGroup(name);
          });
          renderResults();
        }
        return;
      }
      if (event.type !== "source") return;
      var group = groupByName(event.source);
      if (!group) {
        group = loadingGroup(event.source);
        groups.push(group);
      }
      group.loading = false;
      group.warning = event.warning ? String(event.warning) : "";
      group.hits = event.warning ? [] : (Array.isArray(event.results) ? event.results : []);
      group.more = event.warning ? false : event.more === true;
      group.capped = event.warning ? false : event.capped === true;
      group.total = event.warning ? null : knownTotal(event.total);
      if (!group.hits.length && !group.warning) dropGroup(group);
      else refreshGroup(group);
      updateBulk();
      var count = totalHits();
      if (count) setStatus("search.hits", { n: count }, "ok");
    }

    function finishSearch() {
      busy = false;
      updateSubmit();
      $("search-results").setAttribute("aria-busy", "false");
      updateGroupControls();
      var count = totalHits();
      if (count) setStatus("search.hits", { n: count }, "ok");
      else setStatus("search.none", null, "bad");
      if (typeof statusNode().focus === "function") statusNode().focus();
    }

    function failSearch(text) {
      busy = false;
      updateSubmit();
      $("search-results").setAttribute("aria-busy", "false");
      updateGroupControls();
      setStatusText(text, "bad");
      if (typeof statusNode().focus === "function") statusNode().focus();
    }

    function onSubmit(event) {
      event.preventDefault();
      if (busy) return;
      var query = String($("search-query").value || "").trim();
      if (query.length < 2 || query.length > 120) {
        setStatus("search.query_length", null, "bad");
        $("search-query").focus();
        return;
      }
      var names = checkedNames();
      if (!names.length && usableSources > 0) {
        askForASource();
        return;
      }
      if (!names.length) {
        setStatus(
          sources && sources.length === 0 ? "search.no_sources" : "search.no_source", null, "bad"
        );
        return;
      }
      var list = $("search-results");
      busy = true;
      updateSubmit();
      list.setAttribute("aria-busy", "true");
      groups = makeLoadingGroups(names);
      groupRuntime = {};
      serial = 0;
      hitRuntime = {};
      tracked = {};   // the hits are new: no status carries over (#158)
      batch = { started: 0, done: 0, failed: 0 };
      resetSelection();
      lastQuery = query;
      renderResults();
      updateBulk();
      setStatus("search.searching", null, "");
      if (typeof statusNode().focus === "function") statusNode().focus();
      streamSearch(query, names, applyStreamEvent).then(finishSearch).catch(function (error) {
        var reply = error && error.reply;
        failSearch(reply ? errorText(reply, "search.failed")
          : t("search.failed") + " " + t("result.network"));
      });
    }

    /* ------------------------------------------------------------ wiring */

    function render() {
      if (sources !== null || sourcesFailed) renderSources();
      else renderOptions();
      if (groups) renderResults();
      else updateBulk();
      if (popup) popup.refreshLanguage();
      if (lastStatus && lastStatus.key) setStatus(lastStatus.key, lastStatus.vars, lastStatus.kind);
      else if (lastStatus) setStatusText(lastStatus.text, lastStatus.kind);
      if (lastBulkStatus && lastBulkStatus.summary) {
        setBulkSummary(lastBulkStatus.summary);
      } else if (lastBulkStatus && lastBulkStatus.key) {
        setBulkStatus(lastBulkStatus.key, lastBulkStatus.vars, lastBulkStatus.kind);
      } else if (lastBulkStatus) {
        setBulkText(lastBulkStatus.text, lastBulkStatus.kind);
      }
      /* The text of an open metadata editor follows the language on its next open. */
    }

    function start() {
      if (view !== "search") return;
      renderOptions();
      loadSources();
    }

    $("search-form").addEventListener("submit", onSubmit);
    $("search-options-toggle").addEventListener("click", function () {
      setOptionsOpen(!optionsOpen);
    });
    $("search-sources-all").addEventListener("change", function () {
      setSourcesTicked($("search-sources-all").checked);
    });
    $("search-select-all").addEventListener("click", function () { setAllSelected(true); });
    $("search-select-none").addEventListener("click", function () { setAllSelected(false); });
    $("search-float-download").addEventListener("click", function () {
      var hits = selectedHits();
      if (hits.length) openDownload(hits, $("search-float-download"));
    });

    return {
      start: start, render: render, refreshSources: loadSources, onJobs: onJobs, tracking: tracking, view: function () { return view; },
      /* the one download dialog asks the search page for these (app.js) */
      dialogSubmit: function () { if (sd) sd.submit(); },
      dialogClosed: function () { if (sd) sd.closed(); },
      releaseDialog: function () { if (sd) sd.release(); },
      ownsDialog: function () { return !!sd && sd.isMine(); },
      /* the channel popup for the other pages (#150): {subscription: id} or {source, item_id} */
      openChannel: function (spec, opener) { if (popup) popup.open(spec, opener); },
    };
  }

  root.Search = { create: create };
})(window);
