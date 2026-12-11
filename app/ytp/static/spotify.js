/* The Spotify playlist dialog (issue #162): a public playlist link from the input page becomes music
   downloads. One `dialog.modal` (docs/design.md, "The dialog").

   The page only asks; the server does the work and keeps the playlist in memory between the calls
   (`ytp/spotify_api.py`): it reads the playlist from Spotify's public page (unofficial, at most 100
   tracks, and it can break), then this dialog asks for the YouTube match of a few tracks at a time
   (so the list fills in and the progress shows), and "Download" queues what was found as audio-only
   music. A track with no confident match says "not found"; nothing is guessed.

   `create(options)` returns `{open, isOpen, refreshLanguage}`.
   From `paced_from` matched tracks on (the owner's #156 rule) the download is a paced run: the dialog
   first asks the server what it would take (`/api/spotify/import/preview`: how many, how big, how
   slowly) and only "Start" queues it; below that the tracks are queued at once.

   options: {t, $, lang () -> "de"|"en", request (method, path, body) -> Promise<{status, data}>}. */
(function (root) {
  "use strict";

  var Modal = root.Modal;
  var L = root.Logic;
  var CHUNK = 5;   // tracks per match call (the server takes at most 10)

  function create(o) {
    var t = o.t;
    var $ = o.$;
    var dialog = $("sp-dialog");
    var state = null;   // {opener, done, serial, playlist, rows, found, busy}

    function el(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text != null) node.textContent = text;
      return node;
    }

    function minutes(seconds) {
      if (typeof seconds !== "number" || !isFinite(seconds)) return "";
      var total = Math.round(seconds);
      var s = total % 60;
      return Math.floor(total / 60) + ":" + (s < 10 ? "0" : "") + s;
    }

    function setError(text) { $("sp-error").textContent = text || ""; }
    function setStatus(text) { $("sp-status").textContent = text || ""; }

    function setBusy(busy) {
      if (state) state.busy = busy;
      $("sp-submit").disabled = busy || !state || state.found === 0;
    }

    function failure(reply, key) {
      var data = reply.data || {};
      if (data.kind === "expired") return t("sp.expired");
      var detail = typeof data.detail === "string" ? data.detail : "";
      return t(key) + (detail ? " " + detail : "");
    }

    /* ------------------------------------------------------------------ the list */

    function rowText(row) {
      var track = row.track;
      var who = track.artists.length ? track.artists.join(", ") : "";
      return (who ? who + " – " : "") + track.title;
    }

    function renderRow(row) {
      var match = row.match;
      row.status.className = "sp-status";
      if (!match) {
        row.status.textContent = t("sp.waiting");
        return;
      }
      if (match.video) {
        row.status.classList.add("sp-found");
        var facts = [match.video.channel, minutes(match.video.duration)].filter(Boolean).join(", ");
        row.status.textContent = match.video.title + (facts ? " (" + facts + ")" : "")
          + (match.album ? " \u00b7 " + match.album : "");
      } else if (match.error) {
        row.status.classList.add("sp-missing");
        row.status.textContent = t("sp.search_failed");
      } else {
        row.status.classList.add("sp-missing");
        row.status.textContent = t("sp.not_found");
      }
    }

    function buildList(playlist) {
      var list = $("sp-tracks");
      list.textContent = "";
      state.rows = playlist.tracks.map(function (track) {
        var li = el("li", "sp-track");
        li.appendChild(el("span", "sp-name", ""));
        var status = el("span", "sp-status", "");
        li.appendChild(status);
        list.appendChild(li);
        var row = { track: track, match: null, status: status, name: li.firstChild };
        row.name.textContent = rowText(row);
        renderRow(row);
        return row;
      });
    }

    function countFound() {
      return state.rows.filter(function (row) { return row.match && row.match.video; }).length;
    }

    function summary() {
      var total = state.rows.length;
      var found = state.found;
      return t("sp.summary", { found: found, total: total, missing: total - found });
    }

    function playlistLine(playlist) {
      var parts = [playlist.name];
      if (playlist.owner) parts.push(playlist.owner);
      parts.push(t("sp.tracks", { n: playlist.tracks.length }));
      return parts.join(" · ");
    }

    function sizeNote(playlist) {
      if (playlist.truncated) return t("sp.cut", { n: playlist.tracks.length, total: playlist.total });
      if (playlist.tracks.length >= playlist.limit) return t("sp.limit", { n: playlist.limit });
      return "";
    }

    /* ------------------------------------------------------------------ matching, one chunk after the other */

    function matchFrom(start, serial) {
      if (!state || serial !== state.serial) return;
      if (start >= state.rows.length) {
        state.found = countFound();
        setStatus(summary());
        setBusy(false);
        return;
      }
      var chunk = state.rows.slice(start, start + CHUNK);
      setStatus(t("sp.matching", { done: start, total: state.rows.length }));
      o.request("POST", "/api/spotify/match", {
        playlist: state.playlist.playlist,
        tracks: chunk.map(function (row) { return row.track.id; }),
      }).then(function (reply) {
        if (!state || serial !== state.serial) return;
        if (reply.status !== 200) {
          setError(failure(reply, "sp.match_failed"));
          state.found = countFound();
          setStatus(summary());
          setBusy(false);
          return;
        }
        var byId = {};
        (reply.data.matches || []).forEach(function (match) { byId[match.track_id] = match; });
        chunk.forEach(function (row) {
          if (byId[row.track.id]) { row.match = byId[row.track.id]; renderRow(row); }
        });
        state.found = countFound();
        matchFrom(start + CHUNK, serial);
      }).catch(function () {
        if (!state || serial !== state.serial) return;
        setError(t("sp.match_failed") + " " + t("result.network"));
        state.found = countFound();
        setStatus(summary());
        setBusy(false);
      });
    }

    /* ------------------------------------------------------------------ opening and closing */

    function closed() {
      if (dialog.open || !state) return;
      if (!document.querySelector("dialog[open]")) document.body.classList.remove("modal-open");
      var opener = state.opener;
      state = null;
      if (opener && typeof opener.focus === "function") opener.focus();
    }

    function close() {
      if (state) state.serial += 1;   // stops the matching in flight
      Modal.close(dialog);
      closed();
    }

    function open(link, opener, done) {
      if (state || dialog.open) return;
      state = { opener: opener, done: done, serial: 1, playlist: null, rows: [], found: 0, busy: true, paced: false };
      var serial = state.serial;
      $("sp-title").textContent = t("sp.title");
      $("sp-playlist").textContent = "";
      $("sp-size").textContent = "";
      $("sp-subscribe").checked = false;
      $("sp-subscribe-row").hidden = true;
      $("sp-subscribe-note").textContent = "";
      $("sp-tracks").textContent = "";
      $("sp-submit").textContent = t("sp.download");
      $("sp-cancel").textContent = t("btn.cancel");
      setError("");
      setStatus(t("sp.reading"));
      setBusy(true);
      document.body.classList.add("modal-open");
      Modal.open(dialog);
      $("sp-close").focus();
      o.request("POST", "/api/spotify/playlist", { link: link }).then(function (reply) {
        if (!state || serial !== state.serial) return;
        if (reply.status !== 200) {
          setStatus("");
          setError(failure(reply, "sp.read_failed"));
          setBusy(false);
          return;
        }
        state.playlist = reply.data;
        $("sp-playlist").textContent = playlistLine(reply.data);
        $("sp-size").textContent = sizeNote(reply.data);
        var canFollow = reply.data.tracks.length < reply.data.limit;
        $("sp-subscribe-row").hidden = !canFollow;
        $("sp-subscribe-note").textContent = canFollow ? "" : t("sp.subscribe_big");
        buildList(reply.data);
        if (!reply.data.tracks.length) {
          setStatus(t("sp.empty"));
          setBusy(false);
          return;
        }
        matchFrom(0, serial);
      }).catch(function () {
        if (!state || serial !== state.serial) return;
        setStatus("");
        setError(t("sp.read_failed") + " " + t("result.network"));
        setBusy(false);
      });
    }

    function pacedFrom() { return (state.playlist && state.playlist.paced_from) || 50; }

    /* The question of a big import: how many, how big, how slowly; Start / Not now. Nothing is queued
       before Start. */
    function askPaced() {
      var current = state;
      setError("");
      setBusy(true);
      o.request("POST", "/api/spotify/import/preview", { playlist: current.playlist.playlist }).then(function (reply) {
        if (state !== current) return;
        if (reply.status !== 200) {
          setBusy(false);
          setError(failure(reply, "sp.import_failed"));
          return;
        }
        var data = reply.data || {};
        if (data.count < (data.paced_from || pacedFrom())) { sendImport(current); return; }   // the rest is known already
        setStatus(L.catalogueQuestion(data, t, o.lang()).join(" "));
        current.paced = true;
        $("sp-submit").textContent = t("subs.bc_start");
        $("sp-cancel").textContent = t("subs.bc_not_now");
        setBusy(false);
      }).catch(function () {
        if (state !== current) return;
        setBusy(false);
        setError(t("sp.import_failed") + " " + t("result.network"));
      });
    }

    function submit() {
      if (!state || state.busy || !state.found) return;
      if (state.found >= pacedFrom() && !state.paced) { askPaced(); return; }
      sendImport(state);
    }

    function sendImport(current) {
      setError("");
      setBusy(true);
      o.request("POST", "/api/spotify/import", { playlist: current.playlist.playlist }).then(function (reply) {
        if (state !== current) return;
        if (reply.status === 201) {
          var data = reply.data || {};
          var text = data.paced ? t("playlist.run_queued")
            : t(data.duplicates ? "sp.queued_dup" : "sp.queued", { n: data.queued, dup: data.duplicates, name: data.playlist });
          var follow = !$("sp-subscribe-row").hidden && $("sp-subscribe").checked;
          var done = current.done;
          if (!follow) { close(); if (done) done(text, true); return; }
          o.request("POST", "/api/spotify/subscribe", { playlist: current.playlist.playlist }).then(function (followed) {
            var ok = followed.status === 200 || followed.status === 201;
            if (state === current) close();
            if (done) done(text + " " + t(ok ? "sp.subscribed" : "sp.subscribe_failed"), ok);
          }).catch(function () {
            if (state === current) close();
            if (done) done(text + " " + t("sp.subscribe_failed"), false);
          });
          return;
        }
        setBusy(false);
        var kind = reply.data && reply.data.kind;
        setError(kind === "active" ? t("playlist.run_active") : failure(reply, "sp.import_failed"));
      }).catch(function () {
        if (state !== current) return;
        setBusy(false);
        setError(t("sp.import_failed") + " " + t("result.network"));
      });
    }

    $("sp-close").addEventListener("click", close);
    $("sp-cancel").addEventListener("click", close);
    $("sp-form").addEventListener("submit", function (event) { event.preventDefault(); submit(); });
    Modal.attach(dialog);
    dialog.addEventListener("close", closed);
    dialog.addEventListener("click", function (event) { if (event.target === dialog) close(); });

    return {
      open: open,
      isOpen: function () { return !!state; },
      /* The language changed: the texts built from data are made again. */
      refreshLanguage: function () {
        if (!state) return;
        $("sp-title").textContent = t("sp.title");
        $("sp-submit").textContent = t(state.paced ? "subs.bc_start" : "sp.download");
        $("sp-cancel").textContent = t(state.paced ? "subs.bc_not_now" : "btn.cancel");
        if (state.playlist) {
          $("sp-subscribe-note").textContent = $("sp-subscribe-row").hidden ? t("sp.subscribe_big") : "";
          $("sp-playlist").textContent = playlistLine(state.playlist);
          $("sp-size").textContent = sizeNote(state.playlist);
          state.rows.forEach(renderRow);
          if (!state.busy) setStatus(summary());
        }
      },
    };
  }

  root.Spotify = { create: create };
})(window);
