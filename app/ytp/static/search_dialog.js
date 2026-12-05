/* The search's downloads in the one download dialog (#140, step B): a hit's Download (the picture's
   icon, the button of a plain row, the icon of an episode) and the selection's "Download (n)" open
   the same window as the input page. This file builds what the search puts in it.

   - One hit: the hit's title, the target list of its kind and the fields of that target, filled
     with what the source suggested; the required ones must be filled.
   - A selection: one section per kind of download (torrent, direct file, YouTube video) with its
     own target list, the optional fields shared by the whole section (empty = each hit's own), the
     numbering of direct series episodes, and the hits that cannot go yet listed with just the
     inputs they miss. A section's hits are only the ones of that kind; a podcast episode never
     is part of a selection.
   - Sending is the same sequential run as the bulk bar had: one `POST /api/search/download` per
     hit, from the snapshot taken when the dialog opened (a slice that arrives later changes
     nothing), with the progress in the dialog and a result line for every hit on the page.

   What is sent is `Logic.searchDialogRequests` (`searchPayload` per hit); the server's routes and
   checks are untouched. Everything a source sent is set with textContent only. */
(function (root) {
  "use strict";

  var L = root.Logic;

  function create(ctx) {
    var t = ctx.t;
    var $ = ctx.$;
    var dialog = ctx.dialog;
    var state = null;   // {sections, running, finished, counts}

    function el(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text != null) node.textContent = text;
      return node;
    }

    function nonEmpty(value) { return String(value == null ? "" : value).trim() !== ""; }

    function targetKey(target) {
      return {
        movies: "type.movies", series: "type.series", audiobooks: "type.audiobooks",
        music: "type.music", video: "yt.target_video",
      }[target] || "search.target";
    }

    function kindTitle(kind, n) {
      var one = n === 1;
      var key = {
        torrent: one ? "search.kind_torrent_one" : "search.kind_torrent",
        direct: one ? "search.kind_direct_one" : "search.kind_direct",
        youtube: one ? "search.kind_youtube_one" : "search.kind_youtube",
      }[kind];
      return t(key, { n: n });
    }

    function isMine() { return !!state; }

    /* A selection from a playlist's popup that is big enough for a paced run (#156): one section of
       YouTube videos, `pacedFrom` videos or more. */
    function pacedApplies() {
      return !!state && !!state.playlist && state.count >= (state.playlist.pacedFrom || 50)
        && state.sections.length === 1 && state.sections[0].kind === "youtube";
    }

    /* ------------------------------------------------------------ opening */

    function newSection(group) {
      return {
        kind: group.kind, hits: group.hits, targets: group.targets, target: group.target,
        shared: {}, overrides: {}, numbers: {}, inputs: {}, node: null,
      };
    }

    /* `hits` is the snapshot: one hit (its own Download) or the selection. `options.playlist`
       ({id, title, pacedFrom}): the hits come from a playlist's popup (#156): from `pacedFrom` videos on,
       Download is a paced run (see `askPaced`) instead of one request per video. */
    function open(hits, opener, options) {
      if (dialog.isOpen()) return;
      state = {
        sections: L.searchDialogGroups(hits).map(newSection),
        count: hits.length, running: false, finished: false,
        counts: { queued: 0, duplicate: 0, failed: 0, reason: "" },
        playlist: options && options.playlist ? options.playlist : null,
      };
      var single = hits.length === 1;
      dialog.showKind("search");
      dialog.showFields([]);   // nothing of the input page's own parts shows
      dialog.setTitle(single ? t("search.dialog_title_one") : t("search.dialog_title_many", { n: hits.length }));
      dialog.setSource(single ? hits[0].title : "");
      dialog.setNotice("");
      dialog.setError("");
      dialog.setLookup("", false);
      dialog.setCancelLabel(t("btn.cancel"));
      render();
      dialog.open(opener);
      focusFirst();
    }

    /* One episode of a podcast (its own icon): nothing to fill in, the dialog names the episode and
       the show and sends it through the podcast flow (`/api/search/episode-download`). */
    function openEpisode(show, episode, opener, report) {
      if (dialog.isOpen()) return;
      state = { mode: "episode", episode: episode, report: report, sections: [], count: 1, running: false, finished: false, counts: { queued: 0, duplicate: 0, failed: 0, reason: "" } };
      dialog.showKind("search");
      dialog.showFields([]);
      dialog.setTitle(t("search.dialog_title_one"));
      dialog.setSource(episode.title);
      dialog.setNotice("");
      dialog.setError("");
      dialog.setLookup("", false);
      dialog.setCancelLabel(t("btn.cancel"));
      var body = $("dl-search-body");
      unmountBlock();
      body.textContent = "";
      body.appendChild(el("p", "note", t("search.dialog_episode_of", { show: show.title })));
      dialog.setSubmit(t("search.download"), false);
      dialog.open(opener);
      var submitButton = $("dl-submit");
      if (submitButton && typeof submitButton.focus === "function") submitButton.focus();
    }

    function sendEpisode() {
      var mine = state;
      var episode = mine.episode;
      mine.running = true;
      dialog.setBusy(true);
      var body = { source: episode.source, item_id: episode.item_id };
      if (mine.askedAgain) body = L.withRedownload(body);
      ctx.post("/api/search/episode-download", body).then(function (reply) {
        mine.running = false;
        var open = state === mine;
        if (open) dialog.setBusy(false);
        if (open && L.isRedownloadable(reply)) {
          // "Already downloaded. Download again?" (#138): the answer of this very dialog
          mine.askedAgain = true;
          mine.againId = reply.data.id;
          dialog.setNotice(L.redownloadNotice(1, t));
          dialog.setSubmit(t("redownload.yes"), false);
          dialog.setCancelLabel(t("redownload.no"));
          dialog.onCancel(function () {
            dialog.onCancel(null);
            mine.report(t("redownload.already", { id: mine.againId }), "ok");
            dialog.close();
          });
          return;
        }
        if (reply.status === 200 || reply.status === 201) {
          var data = reply.data || {};
          var vars = { id: data.id != null ? data.id : "?", status: data.status ? t("status." + data.status) : "?" };
          mine.report(t(data.duplicate === true ? "pc.queued_again" : "pc.queued", vars), "ok");
          if (typeof ctx.refreshJobs === "function") ctx.refreshJobs();
          if (open) dialog.close();
          return;
        }
        if (open) dialog.setError(ctx.errorText(reply, "search.download_failed"));
        else mine.report(ctx.errorText(reply, "search.download_failed"), "bad");
      }).catch(function () {
        mine.running = false;
        var text = t("search.download_failed") + " " + t("result.network");
        if (state === mine) { dialog.setBusy(false); dialog.setError(text); } else mine.report(text, "bad");
      });
    }

    /* The episodes a podcast popup selected (#150): the input page's own episode route, one request
       after another, each tile gets its line, and "already downloaded" is ONE question at the end (the
       search's batch asks the same, #138). The feed address is the page's (a pasted link or a
       subscription's own); the app reads the feed itself and finds each episode by its key. */
    function openEpisodes(podcast, episodes, opener, report) {
      if (dialog.isOpen()) return;
      state = {
        mode: "episodes", podcast: podcast, episodes: episodes.slice(), report: report, sections: [],
        count: episodes.length, running: false, finished: false, name: podcast.title || "",
        counts: { queued: 0, duplicate: 0, failed: 0, reason: "" },
      };
      dialog.showKind("search");
      dialog.showFields([]);
      dialog.setTitle(t("popup.dialog_title", { n: episodes.length }));
      dialog.setSource(podcast.title || "");
      dialog.setNotice("");
      dialog.setError("");
      dialog.setLookup("", false);
      dialog.setCancelLabel(t("btn.cancel"));
      var body = $("dl-search-body");
      unmountBlock();
      body.textContent = "";
      var box = el("section", "search-dialog-section");
      box.appendChild(el("p", "note", t("popup.episodes_of", { n: episodes.length, show: podcast.title || "" })));
      var folder = field(box, "sd-folder", "popup.folder", state.name, function (value) { state.name = value; });
      body.appendChild(box);
      dialog.setSubmit(t("search.download"), false);
      dialog.open(opener);
      if (folder && typeof folder.focus === "function") folder.focus();
    }

    function episodeBody(mine, hit, again) {
      var body = { feed: mine.podcast.feed, key: hit.item_id };
      if (nonEmpty(mine.name)) body.name = mine.name.trim();
      return again ? L.withRedownload(body) : body;
    }

    function sendEpisodes(again) {
      var mine = state;
      var items = again || mine.episodes.map(function (hit) { return { hit: hit }; });
      mine.running = true;
      dialog.setBusy(true);
      if (typeof ctx.onBatchStart === "function") ctx.onBatchStart();
      var asked = [];
      var queued = 0;
      var failed = 0;
      var done = 0;
      var steps = Promise.resolve();
      items.forEach(function (item) {
        steps = steps.then(function () {
          return ctx.post("/api/podcasts/episode", episodeBody(mine, item.hit, !!again)).then(function (reply) {
            done += 1;
            if (state === mine) dialog.setSource(t("popup.progress", { done: done, total: items.length }));
            var data = reply.data || {};
            if (reply.status === 200 && L.isRedownloadable(reply)) {
              asked.push({ hit: item.hit, id: data.id });
            } else if (reply.status === 201 || reply.status === 200) {
              queued += 1;
              var vars = { id: data.id != null ? data.id : "?", status: data.status ? t("status." + data.status) : "?" };
              mine.report(item.hit, t(data.duplicate === true && !again ? "pc.queued_again" : "pc.queued", vars), "ok");
            } else {
              failed += 1;
              mine.report(item.hit, ctx.errorText(reply, "search.download_failed"), "bad");
            }
          }).catch(function () {
            failed += 1;
            mine.report(item.hit, t("search.download_failed") + " " + t("result.network"), "bad");
          });
        });
      });
      steps.then(function () {
        mine.running = false;
        if (typeof ctx.onBatchDone === "function") ctx.onBatchDone({ queued: queued, duplicate: asked.length, failed: failed, reason: "" }, items.length);
        if (typeof ctx.refreshJobs === "function" && queued) ctx.refreshJobs();
        var open = state === mine;
        if (open) { dialog.setBusy(false); dialog.setSource(mine.podcast.title || ""); }
        if (asked.length && open) {
          // ONE question for every episode that is already downloaded (#138)
          mine.again = asked;
          dialog.setNotice(L.redownloadNotice(asked.length, t));
          dialog.setSubmit(t("redownload.yes"), false);
          dialog.setCancelLabel(t("redownload.no"));
          dialog.onCancel(function () {
            dialog.onCancel(null);
            asked.forEach(function (entry) { mine.report(entry.hit, t("redownload.already", { id: entry.id }), "ok"); });
            dialog.close();
          });
          return;
        }
        asked.forEach(function (entry) { mine.report(entry.hit, t("redownload.already", { id: entry.id }), "ok"); });
        if (open) {
          if (failed && !queued) { dialog.setError(t("search.download_failed")); return; }
          dialog.close();
        }
      });
    }

    function focusFirst() {
      var first = $("dl-search").querySelector("select, input");
      if (first && typeof first.focus === "function") first.focus();
    }

    /* ------------------------------------------------------------ the body */

    function valuesOf(section, hit) {
      var key = L.searchSelectionKey(hit);
      return L.searchHitValues(hit, section.target, section.shared, section.overrides[key], section.numbers[key]);
    }

    function field(box, id, labelKey, value, onInput, options) {
      var row = el("div", "search-dialog-field");
      var label = el("label", "field", t(labelKey));
      label.setAttribute("for", id);
      var input = el("input");
      input.id = id;
      input.type = "text";
      input.setAttribute("maxlength", options && options.maxlength ? String(options.maxlength) : "200");
      input.setAttribute("autocomplete", "off");
      if (options && options.numeric) input.setAttribute("inputmode", "numeric");
      if (options && options.placeholder) input.placeholder = options.placeholder;
      input.value = value == null ? "" : value;
      input.addEventListener("input", function () { onInput(input.value); });
      row.appendChild(label);
      row.appendChild(input);
      box.appendChild(row);
      return input;
    }

    function renderSection(section, index) {
      section.subscribeBlock = false;   // decided again for every build (the target may have changed)
      section.subscribeHost = null;
      var box = el("section", "search-dialog-section");
      box.dataset.sectionKind = section.kind;
      section.node = box;
      var many = section.hits.length > 1;
      if (state.sections.length > 1 || many) {
        box.appendChild(el("h3", "search-dialog-heading", kindTitle(section.kind, section.hits.length)));
      }
      section.index = index;
      var id = "sd" + index;
      // the target
      var row = el("div", "search-dialog-field");
      var label = el("label", "field", t("search.target"));
      label.setAttribute("for", id + "-target");
      var select = el("select", "search-dialog-target");
      select.id = id + "-target";
      section.targets.forEach(function (target) {
        var option = el("option", null, t(targetKey(target)));
        option.value = target;
        select.appendChild(option);
      });
      select.value = section.target;
      select.addEventListener("change", function () {
        section.target = select.value;
        section.shared = {};
        section.overrides = {};
        section.numbers = {};
        render();
        var again = $("dl-search").querySelectorAll(".search-dialog-target")[index];
        if (again && typeof again.focus === "function") again.focus();
      });
      row.appendChild(label);
      row.appendChild(select);
      box.appendChild(row);

      if (!many) {
        // one hit: its own fields, filled with the suggestion
        var hit = section.hits[0];
        var key = L.searchSelectionKey(hit);
        var current = valuesOf(section, hit);
        section.inputs = {};
        L.searchFields(hit, section.target).forEach(function (spec) {
          var input = field(box, id + "-f-" + spec[0], spec[1], current[spec[0]], function (value) {
            var own = section.overrides[key] || (section.overrides[key] = L.searchHitValues(hit, section.target, {}, null, null));
            own[spec[0]] = value;
            clearResult();
          });
          input.dataset.field = spec[0];
          section.inputs[spec[0]] = input;
        });
        // A single YouTube video, alone in the dialog: its channel can be followed in the same dialog, the whole
        // channel too (#144). Not a video among other hits of a selection.
        if (typeof ctx.openProgramme === "function" && state.count === 1 && hit.subscribe === "mediathek" && hit.subscribed !== true) {
          var programme = el("div", "search-dialog-subscribe");
          var open = el("button", "ghost small", t("search.subscribe_programme"));
          open.type = "button";
          open.id = id + "-programme";
          open.setAttribute("aria-haspopup", "dialog");
          open.addEventListener("click", function () { ctx.openProgramme(hit, open); });
          programme.appendChild(open);
          box.appendChild(programme);
        }
        if (ctx.subscribeBlock && state.count === 1 && section.kind === "youtube" && section.target === "video" && hit.subscribe === "channel") {
          section.subscribeHost = el("div", "search-dialog-subscribe");
          box.appendChild(section.subscribeHost);
          section.subscribeBlock = true;   // mounted by render(), once the section is in the page
        }
      } else {
        // a selection: what is shared by every hit of the section, once
        section.inputs = {};
        var entries = L.searchSharedFields(section.hits, section.target).filter(function (name) {
          return !(pacedApplies() && name === "title");   // every video keeps its own title in a run
        });
        var labels = {};
        section.hits.forEach(function (hit) {
          L.searchFields(hit, section.target).forEach(function (spec) { labels[spec[0]] = spec[1]; });
        });
        entries.forEach(function (name) {
          var input = field(box, id + "-s-" + name, labels[name] || name, section.shared[name] || "", function (value) {
            section.shared[name] = value;
            section.overrides = {};
            refreshIncomplete(section);
            clearResult();
          }, { placeholder: t("search.bulk_optional") });
          input.dataset.field = name;
          section.inputs[name] = input;
        });
        if (section.kind === "direct" && section.target === "series") renderNumbering(box, section, id);
        var list = el("div", "search-dialog-incomplete");
        list.setAttribute("aria-live", "polite");
        section.incompleteBox = list;
        box.appendChild(list);
        refreshIncomplete(section);
      }
      return box;
    }

    /* The first episode number and the season for the direct-series hits that have none (#101). */
    function renderNumbering(box, section, id) {
      var wrap = el("div", "search-dialog-number");
      wrap.appendChild(el("p", "note", t("search.number_hint")));
      var start = field(wrap, id + "-start", "search.number_start", "1", function () {}, { numeric: true, maxlength: 4 });
      var season = field(wrap, id + "-season", "search.number_season", "1", function () {}, { numeric: true, maxlength: 4 });
      var apply = el("button", "ghost", t("search.number_apply"));
      apply.id = id + "-apply";
      apply.type = "button";
      apply.addEventListener("click", function () {
        var entries = section.hits.map(function (hit) {
          var key = L.searchSelectionKey(hit);
          var values = valuesOf(section, hit);
          var assigned = section.numbers[key];
          var auto = assigned && assigned.episode === assigned.auto;
          return {
            key: key, published: hit.published, season: values.season,
            episode: auto || !nonEmpty(values.episode) ? "" : values.episode,
          };
        });
        var result = L.searchNumbering(entries, start.value, season.value);
        if (result.problem) { dialog.setError(t(result.problem)); return; }
        dialog.setError("");
        Object.keys(result.numbers).forEach(function (key) {
          var number = result.numbers[key];
          section.numbers[key] = { season: number.season, episode: number.episode, auto: number.episode };
          delete section.overrides[key];
        });
        refreshIncomplete(section);
        var keys = Object.keys(result.numbers);
        if (keys.length) {
          var episodes = keys.map(function (key) { return Number(result.numbers[key].episode); });
          setNote(t("search.number_done", { n: keys.length, first: Math.min.apply(null, episodes), last: Math.max.apply(null, episodes) }), "ok");
        }
      });
      wrap.appendChild(apply);
      box.appendChild(wrap);
    }

    function setNote(text, kind) {
      var node = $("dl-search-note");
      node.textContent = text;
      node.className = "result " + (kind || "");
    }

    function clearResult() {
      resetPaced();   // the question was about what the fields said before
      if (state && !state.running && !state.finished) setNote("", "");
    }

    /* A changed choice withdraws the paced run's question (#156): Start would send the old answers. */
    function resetPaced() {
      if (!state || !state.paced) return;
      state.paced = null;
      dialog.setNotice("");
      dialog.setCancelLabel(t("btn.cancel"));
      updateSubmit();
    }

    /* The hits of a selection that cannot go yet, each with just the inputs it misses, and the
       episodes the page numbered, with their season and episode to check and change. */
    function refreshIncomplete(section) {
      var box = section.incompleteBox;
      if (!box) return;
      box.textContent = "";
      var missing = 0;
      var numbered = 0;
      var rows = [];
      section.hits.forEach(function (hit, position) {
        var key = L.searchSelectionKey(hit);
        var values = valuesOf(section, hit);
        var gap = L.searchIncomplete(hit, section.target, values);
        var assigned = !!section.numbers[key];
        if (!gap && !assigned) return;
        var wanted = [];
        if (gap) {
          missing += 1;
          wanted = gap.keys.slice();
          // a direct series that is wrong in its season or episode shows both
          if (gap.episode) ["season", "episode"].forEach(function (name) {
            if (wanted.indexOf(name) < 0) wanted.push(name);
          });
        } else {
          numbered += 1;
          wanted = ["season", "episode"];
        }
        var item = el("div", "search-dialog-hit");
        item.appendChild(el("p", "search-dialog-hit-title", hit.title));
        L.searchFields(hit, section.target).forEach(function (spec) {
          if (wanted.indexOf(spec[0]) < 0) return;
          var input = field(
            item, "sd" + section.index + "-h" + position + "-" + spec[0], spec[1], values[spec[0]],
            function (value) {
              var own = section.overrides[key]
                || (section.overrides[key] = JSON.parse(JSON.stringify(valuesOf(section, hit))));
              own[spec[0]] = value;
              if (section.numbers[key]) section.numbers[key][spec[0]] = value;
            }
          );
          input.dataset.field = spec[0];
          input.dataset.hit = key;
        });
        rows.push(item);
      });
      if (missing) {
        box.appendChild(el("p", "note search-dialog-incomplete-note", t("search.dialog_incomplete", { n: missing })));
      } else if (numbered) {
        box.appendChild(el("p", "note search-dialog-incomplete-note", t("search.dialog_numbered", { n: numbered })));
      }
      rows.forEach(function (item) { box.appendChild(item); });
    }

    function updateSubmit() {
      if (!state || state.running) return;
      if (state.finished) {
        dialog.setSubmit(t("search.dialog_done"), false);
        return;
      }
      dialog.setSubmit(t("search.dialog_go", { n: state.count }), false);
    }

    function render() {
      if (state.paced) { state.paced = null; dialog.setNotice(""); dialog.setCancelLabel(t("btn.cancel")); }
      var holder = $("dl-search-body");
      unmountBlock();   // the video dialog's subscription block must not be emptied away with the body
      holder.textContent = "";
      state.sections.forEach(function (section, index) { holder.appendChild(renderSection(section, index)); });
      // the block's ids are looked up in the page: it moves in only when its place is part of it
      state.sections.forEach(function (section) {
        if (section.subscribeBlock) ctx.subscribeBlock.mount(section.subscribeHost, section.hits[0]);
      });
      updateSubmit();
    }

    /* ------------------------------------------------------------ sending */

    /* `jobId` (a number) and `fresh` (the job was just queued, not an existing one) let the page show the
       job's status under the hit (#158). */
    function showResult(hit, text, kind, jobId, fresh) {
      if (state) state.lead = text;   // the video's own line: the subscription's is added after it (#144)
      if (typeof ctx.onHitResult === "function") ctx.onHitResult(hit, text, kind, jobId, fresh === true);
    }

    function unmountBlock() {
      if (ctx.subscribeBlock) ctx.subscribeBlock.unmount();
    }

    function submit() {
      if (!state || state.running) return;
      if (state.mode === "episode") { dialog.setError(""); sendEpisode(); return; }
      if (state.mode === "episodes") {
        dialog.setError("");
        if (state.again) {
          var again = state.again;
          state.again = null;
          dialog.setNotice("");
          dialog.onCancel(null);
          sendEpisodes(again);
        } else if (state.finished) { dialog.close(); } else sendEpisodes(null);
        return;
      }
      if (state.paced) { startPaced(); return; }
      if (state.again) { sendAgain(); return; }
      if (state.finished) { dialog.close(); return; }
      dialog.setError("");
      // every hit must be complete: the first one that is not gets the focus
      for (var s = 0; s < state.sections.length; s += 1) {
        var section = state.sections[s];
        for (var h = 0; h < section.hits.length; h += 1) {
          var hit = section.hits[h];
          var gap = L.searchIncomplete(hit, section.target, valuesOf(section, hit));
          if (gap) {
            dialog.setError(section.hits.length === 1 ? t(gap.problem) : t(gap.episode ? "search.bulk_missing_episode" : "search.bulk_missing", { title: hit.title }));
            var wanted = section.node.querySelector("input[data-hit]");
            var target = (section.hits.length === 1 ? section.inputs[gap.keys[0]] : null) || wanted;
            if (target && typeof target.focus === "function") target.focus();
            return;
          }
        }
      }
      if (pacedApplies()) { askPaced(); return; }
      var follow = subscriptionWanted();
      if (follow === false) return;   // its "older videos" field is wrong: the block says so
      state.follow = follow;
      var requests = L.searchDialogRequests(state.sections);
      run(requests);
    }

    /* ---- a big playlist as a paced run (#156) ---------------------------------------------------- */

    /* What the dialog confirmed for the whole run: the videos, the target and the one shared folder (or
       artist) and album; the names of the videos are the server's own. */
    function pacedBody(section) {
      var shared = section.shared || {};
      var body = {
        videos: section.hits.map(function (hit) { return hit.item_id; }),
        target: section.target,
      };
      if (section.target === "music") body.audio_only = true;
      if (nonEmpty(shared.channel)) body.channel = String(shared.channel).trim();
      if (section.target === "music" && nonEmpty(shared.album)) body.album = String(shared.album).trim();
      return body;
    }

    function pacedPath(suffix) { return "/api/playlists/" + encodeURIComponent(state.playlist.id) + "/run" + suffix; }

    /* The question: how many videos, how big, how slowly they come; Start / Not now. Nothing is
       queued before Start. */
    function askPaced() {
      var mine = state;
      var body = pacedBody(mine.sections[0]);
      mine.running = true;
      dialog.setBusy(true);
      ctx.post(pacedPath("/preview"), body).then(function (reply) {
        mine.running = false;
        if (state !== mine) return;
        dialog.setBusy(false);
        if (reply.status !== 200) { dialog.setError(ctx.errorText(reply, "search.download_failed")); return; }
        var data = reply.data || {};
        dialog.setNotice(L.catalogueQuestion(data, t, ctx.lang()).join(" "));
        if (!data.count) { dialog.setCancelLabel(t("subs.bc_close")); return; }
        mine.paced = body;
        dialog.setSubmit(t("subs.bc_start"), false);
        dialog.setCancelLabel(t("subs.bc_not_now"));
      }).catch(function () {
        mine.running = false;
        if (state !== mine) return;
        dialog.setBusy(false);
        dialog.setError(t("search.download_failed") + " " + t("result.network"));
      });
    }

    function startPaced() {
      var mine = state;
      mine.running = true;
      dialog.setBusy(true);
      dialog.setError("");
      ctx.post(pacedPath(""), mine.paced).then(function (reply) {
        mine.running = false;
        if (state !== mine) return;
        dialog.setBusy(false);
        if (reply.status === 201) {
          mine.sections[0].hits.forEach(function (hit) { showResult(hit, t("playlist.run_queued"), "ok"); });
          if (typeof ctx.refreshJobs === "function") ctx.refreshJobs();
          dialog.close();
          return;
        }
        var kind = reply.data && reply.data.kind;
        dialog.setNotice("");
        mine.paced = null;
        dialog.setSubmit(t("search.dialog_go", { n: mine.count }), false);
        dialog.setCancelLabel(t("btn.cancel"));
        dialog.setError(kind === "active" ? t("playlist.run_active")
          : kind === "nothing" ? t("subs.bc_nothing") : ctx.errorText(reply, "subs.bc_start_failed"));
      }).catch(function () {
        mine.running = false;
        if (state !== mine) return;
        dialog.setBusy(false);
        dialog.setError(t("subs.bc_start_failed") + " " + t("result.network"));
      });
    }

    /* What the video dialog's subscription block asks for (#144): null (nothing), false (a wrong value,
       shown at the field) or {hit, name, values}. Only one hit has the block, and only then. */
    function subscriptionWanted() {
      var block = ctx.subscribeBlock;
      var section = state.sections.filter(function (item) { return item.subscribeBlock; })[0];
      if (!block || !section) return null;
      var values = block.values();
      var wanted = values.followed ? values.whole && !L.backcatalogActive(values.followed.run) : values.subscribe;
      if (!wanted) return null;
      if (!values.followed) {
        var problem = L.subscribeErrors(values.backfill);
        if (problem.backfill) { block.showError(problem.backfill); return false; }
      }
      var hit = section.hits[0];
      return { hit: hit, name: valuesOf(section, hit).channel, values: values };
    }

    /* The video is queued (or left as it is): now the subscription, and with "Load whole channel" the
       question of #137 in this same dialog. Without a subscription the dialog just closes. */
    function proceed(mine) {
      var follow = mine.follow;
      if (!follow || !ctx.subscribeAfter || state !== mine) { dialog.close(); return; }
      mine.follow = null;
      ctx.subscribeAfter(follow, mine.lead || "", function (text, ok, subscriptionId) {
        showResult(follow.hit, text, ok ? "ok" : "bad");
        if (ok && subscriptionId && typeof ctx.onFollowed === "function") ctx.onFollowed(follow.hit, subscriptionId);
      });
    }

    /* The batch belongs to the dialog it was started in (`mine`). Esc may close that dialog while
       requests are still going: they finish in the background (the rows get their lines, the page its
       summary) and must not touch whatever dialog is open by then. */
    function run(requests, again) {
      var mine = state;
      mine.running = true;
      dialog.setBusy(true);
      if (typeof ctx.onBatchStart === "function") ctx.onBatchStart();
      var counts = mine.counts;
      var asked = [];   // the hits the server answered "already downloaded" (#138)
      var index = 0;
      var progress = $("dl-search-progress");
      progress.hidden = false;

      function next() {
        if (index >= requests.length) { finish(); return; }
        if (state === mine) progress.textContent = t("search.dialog_progress", { done: index, total: requests.length });
        var request = requests[index];
        index += 1;
        ctx.post("/api/search/download", again ? L.withRedownload(request.payload) : request.payload).then(function (reply) {
          if (reply.status === 200 || reply.status === 201) {
            var id = reply.data && reply.data.id != null ? reply.data.id : "?";
            if (!again && L.isRedownloadable(reply)) {
              // not skipped silently: asked about once, after the whole run
              counts.duplicate += 1;
              asked.push(request);
              showResult(request.hit, t("redownload.already", { id: id }), "ok", reply.data.id, false);
            } else if (reply.data && reply.data.duplicate === true) {
              counts.duplicate += 1;
              var stored = reply.data.target ? t(targetKey(reply.data.target)) : "?";
              var status = reply.data.status ? t("status." + reply.data.status) : "?";
              showResult(request.hit, t("search.duplicate", { id: id, target: stored, status: status }), "ok", reply.data.id, false);
            } else if (again) {
              counts.queued += 1;
              counts.duplicate = Math.max(0, counts.duplicate - 1);
              showResult(request.hit, t("redownload.queued", { id: id }), "ok", reply.data.id, true);
            } else {
              counts.queued += 1;
              showResult(request.hit, t("search.queued", { id: id }), "ok", reply.data.id, true);
            }
          } else {
            counts.failed += 1;
            var reason = ctx.errorText(reply, "search.download_failed");
            if (!counts.reason) counts.reason = reason;
            addFailure(mine, request.hit, reason);
            showResult(request.hit, reason, "bad");
          }
          next();
        }).catch(function () {
          counts.failed += 1;
          var reason = t("search.download_failed") + " " + t("result.network");
          if (!counts.reason) counts.reason = reason;
          addFailure(mine, request.hit, reason);
          showResult(request.hit, reason, "bad");
          next();
        });
      }

      function finish() {
        mine.running = false;
        mine.finished = true;
        if ((counts.queued || counts.duplicate) && typeof ctx.refreshJobs === "function") ctx.refreshJobs();
        if (typeof ctx.onBatchDone === "function") ctx.onBatchDone(counts, again ? mine.count : requests.length);
        if (state !== mine) return;   // the dialog was closed meanwhile
        dialog.setBusy(false);
        progress.hidden = true;
        if (asked.length) { offerAgain(mine, asked, counts); return; }
        if (!counts.failed) {
          proceed(mine);
          return;
        }
        // something failed: stay open with the summary and the failed ones, so nothing is lost
        setNote(L.searchSummary(counts, t), "bad");
        dialog.setCancelLabel(t("subs.bc_close"));
        updateSubmit();
      }

      next();
    }

    /* "3 of them already downloaded: download again?" (#138): one question for the whole run, in the
       dialog's notice. Yes sends exactly those hits again with `redownload: true` (the new ones are
       already queued); No (Cancel, Esc, the cross) leaves them as "already downloaded" on their rows. */
    function offerAgain(mine, asked, counts) {
      mine.again = asked;
      mine.finished = false;
      dialog.setNotice(L.redownloadNotice(asked.length, t));
      dialog.setSubmit(t("redownload.yes"), false);
      dialog.setCancelLabel(t("redownload.no"));
      var line = L.searchSummary(counts, t);
      setNote(line, counts.failed ? "bad" : "ok");
      dialog.onCancel(function () {
        dialog.onCancel(null);
        mine.again = null;
        proceed(mine);   // No to the download: a ticked subscription is still made
      });
    }

    function sendAgain() {
      var mine = state;
      var asked = mine.again;
      mine.again = null;
      dialog.onCancel(null);
      dialog.setNotice("");
      dialog.setError("");
      run(asked, true);
    }

    function addFailure(owner, hit, reason) {
      if (state !== owner) return;
      var list = $("dl-search-failed");
      list.hidden = false;
      var item = el("li", null, hit.title + ": " + reason);
      list.appendChild(item);
    }

    function closed() {
      state = null;
      unmountBlock();
      $("dl-search-body").textContent = "";
      $("dl-search-failed").textContent = "";
      $("dl-search-failed").hidden = true;
      $("dl-search-progress").hidden = true;
      setNoteSafe();
    }

    function setNoteSafe() {
      var node = $("dl-search-note");
      node.textContent = "";
      node.className = "result";
    }

    /* The dialog goes on as another one (the question of #137): it is no longer the search's. */
    function release() { state = null; }

    return { open: open, openEpisode: openEpisode, openEpisodes: openEpisodes, submit: submit, closed: closed, isMine: isMine, release: release };
  }

  root.SearchDialog = { create: create };
})(window);
