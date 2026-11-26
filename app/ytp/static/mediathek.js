/* The Mediathek subscription dialog (issue #154): "Subscribe to the programme" from a search hit and
   the programme's settings from the subscriptions page. One `dialog.modal` (docs/design.md, "The
   dialog") with two modes.

   subscribe: the hit is named by its id only (the server knows the programme and the broadcaster).
   The dialog asks the server how many episodes there are (`POST /api/mediathek/preview`, which reads
   the programme's listing; this takes a few seconds for a big programme) and offers "only new" (the
   default) or "load all", the broadcaster (this one, or all) and the filters. Nothing is sent before
   the person presses Subscribe. The page never sees an address: the listing's items stay on the
   server.

   settings: the filters, the quality and the interval of an existing subscription.

   `create(options)` returns `{openSubscribe, openSettings, isOpen, refreshLanguage}`.
   options: {t, $, request (method, path, body) -> Promise<{status, data}>}. */
(function (root) {
  "use strict";

  var L = root.Logic;
  var Modal = root.Modal;
  var QUALITIES = ["hd", "normal", "low"];

  function create(o) {
    var t = o.t;
    var $ = o.$;
    var dialog = $("mt-dialog");
    var state = null;   // the open dialog: {mode, hit, sub, opener, done, busy, preview, serial}

    function el(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text != null) node.textContent = text;
      return node;
    }

    function option(value, label) {
      var node = el("option", null, label);
      node.value = value;
      return node;
    }

    function setError(text) { $("mt-error").textContent = text || ""; }

    function setFieldErrors(problems) {
      $("mt-minutes-error").textContent = problems && problems.minutes ? t(problems.minutes) : "";
      $("mt-words-error").textContent = problems && problems.words ? t(problems.words) : "";
    }

    /* The two selects: their texts follow the language, their choice is kept. */
    function fillSelects() {
      var quality = $("mt-quality");
      var keepQuality = quality.value || "hd";
      quality.textContent = "";
      QUALITIES.forEach(function (name) { quality.appendChild(option(name, t("mt.quality." + name))); });
      quality.value = keepQuality;
      var interval = $("mt-interval");
      var keepInterval = interval.textContent === "" ? "" : interval.value;
      interval.textContent = "";
      L.MEDIATHEK_INTERVALS.forEach(function (minutes) {
        var value = L.mediathekIntervalValue(minutes);
        interval.appendChild(option(value, t(minutes == null ? "mt.interval_default" : "mt.interval_" + minutes)));
      });
      interval.value = keepInterval;
    }

    function readChoices() {
      return {
        minMinutes: $("mt-minutes").value,
        skipAudioDescription: $("mt-skip-ad").checked,
        skipSignLanguage: $("mt-skip-sign").checked,
        skipExtras: $("mt-skip-extras").checked,
        words: $("mt-words").value,
        quality: $("mt-quality").value,
        pollMinutes: $("mt-interval").value,
      };
    }

    function writeChoices(sub) {
      $("mt-minutes").value = String(sub ? sub.min_minutes : 10);
      $("mt-skip-ad").checked = sub ? sub.skip_audio_description !== false : true;
      $("mt-skip-sign").checked = sub ? sub.skip_sign_language !== false : true;
      $("mt-skip-extras").checked = sub ? sub.skip_extras !== false : true;
      $("mt-words").value = sub && sub.skip_words ? sub.skip_words.join(", ") : "";
      $("mt-quality").value = sub && sub.quality ? sub.quality : "hd";
      $("mt-interval").value = sub ? L.mediathekIntervalValue(sub.poll_minutes) : "";
    }

    function setBusy(busy) {
      if (state) state.busy = busy;
      $("mt-submit").disabled = busy;
    }

    /* ------------------------------------------------------------------ subscribe: the question */

    function anyBroadcaster() {
      var chosen = dialog.querySelector("input[name=mt-broadcaster]:checked");
      return !!chosen && chosen.value === "any";
    }

    function renderBroadcasters(preview) {
      var box = $("mt-broadcaster");
      var keepAny = anyBroadcaster();
      box.textContent = "";
      var mine = preview.broadcaster || "";
      var names = (preview.broadcasters || []).map(function (item) { return item.name; });
      if (mine && names.indexOf(mine) < 0) names.unshift(mine);
      var offers = [];
      if (mine) offers.push({ value: "one", text: t("mt.broadcaster_one", { name: mine }) });
      offers.push({ value: "any", text: t("mt.broadcaster_any") + (names.length > 1 ? " (" + names.join(", ") + ")" : "") });
      offers.forEach(function (offer, index) {
        var label = el("label", "checkbox");
        label.setAttribute("for", "mt-b-" + offer.value);
        var input = el("input");
        input.type = "radio";
        input.setAttribute("name", "mt-broadcaster");
        input.id = "mt-b-" + offer.value;
        input.value = offer.value;
        input.checked = keepAny ? offer.value === "any" : index === 0;
        input.addEventListener("change", function () { askCount(); });
        label.appendChild(input);
        label.appendChild(el("span", null, offer.text));
        box.appendChild(label);
      });
    }

    function showQuestion(preview) {
      var question = L.mediathekQuestion(preview);
      $("mt-question").textContent = t(question.key, question.vars);
      var all = $("mt-mode-all-text");
      all.textContent = !preview.truncated && typeof preview.count === "number" && preview.count > 0
        ? t("mt.mode_all", { n: preview.count }) : t("mt.mode_all_plain");
    }

    /* Ask the server for the count (again when the broadcaster or a filter changes: it reads the same
       listing, which the server keeps for ten minutes). An answer of an earlier question is ignored. */
    function askCount() {
      if (!state || state.mode !== "subscribe") return;
      var serial = ++state.serial;
      $("mt-question").textContent = t("mt.counting");
      var body = { item_id: state.hit.item_id, any_broadcaster: anyBroadcaster() };
      if (!Object.keys(L.mediathekErrors(readChoices())).length) {
        var choices = L.mediathekChoices(readChoices());
        ["min_minutes", "skip_audio_description", "skip_sign_language", "skip_extras", "skip_words"]
          .forEach(function (key) { body[key] = choices[key]; });
      }
      o.request("POST", "/api/mediathek/preview", body).then(function (reply) {
        if (!state || serial !== state.serial) return;
        if (reply.status === 200 && reply.data) {
          state.preview = reply.data;
          if (!state.broadcastersShown) {
            renderBroadcasters(reply.data);
            state.broadcastersShown = true;
          }
          showQuestion(reply.data);
          return;
        }
        var detail = reply.data && typeof reply.data.detail === "string" ? " " + reply.data.detail : "";
        $("mt-question").textContent = t("mt.count_failed") + detail;
      }).catch(function () {
        if (state && serial === state.serial) $("mt-question").textContent = t("mt.count_failed") + " " + t("result.network");
      });
    }

    /* ------------------------------------------------------------------ opening and closing */

    function show(opener) {
      document.body.classList.add("modal-open");
      Modal.open(dialog);
      var first = state.mode === "subscribe" ? $("mt-mode-new") : $("mt-minutes");
      if (first && typeof first.focus === "function") first.focus();
      if (opener) state.opener = opener;
    }

    function closed() {
      if (dialog.open || !state) return;
      // another window (the download dialog under this one) may still be open
      if (!document.querySelector("dialog[open]")) document.body.classList.remove("modal-open");
      var opener = state.opener;
      state = null;
      if (opener && typeof opener.focus === "function") opener.focus();
    }

    function close() {
      Modal.close(dialog);
      closed();
    }

    function openSubscribe(hit, opener, done) {
      if (state || dialog.open) return;
      state = { mode: "subscribe", hit: hit, opener: opener, done: done, busy: false, preview: null, serial: 0, broadcastersShown: false };
      fillSelects();
      writeChoices(null);
      $("mt-mode-new").checked = true;
      $("mt-title").textContent = t("mt.title_subscribe");
      $("mt-programme").textContent = hit.suggested_metadata && hit.suggested_metadata.title ? hit.suggested_metadata.title : hit.title;
      $("mt-subscribe-part").hidden = false;
      $("mt-broadcaster").textContent = "";
      $("mt-question").textContent = t("mt.counting");
      $("mt-mode-all-text").textContent = t("mt.mode_all_plain");
      $("mt-submit").textContent = t("mt.subscribe");
      $("mt-filters").open = false;
      setError("");
      setFieldErrors(null);
      setBusy(false);
      show(opener);
      askCount();
    }

    function openSettings(sub, opener, done) {
      if (state || dialog.open) return;
      state = { mode: "settings", sub: sub, opener: opener, done: done, busy: false, serial: 0 };
      fillSelects();
      writeChoices(sub);
      $("mt-title").textContent = t("mt.title_settings");
      $("mt-programme").textContent = sub.topic + " · " + (sub.broadcaster || t("subs.mt_any"));
      $("mt-subscribe-part").hidden = true;
      $("mt-submit").textContent = t("mt.save");
      $("mt-filters").open = true;
      setError("");
      setFieldErrors(null);
      setBusy(false);
      show(opener);
    }

    /* ------------------------------------------------------------------ sending */

    function failure(reply, key) {
      var detail = reply.data && typeof reply.data.detail === "string" ? reply.data.detail : "";
      return t(key) + (detail ? " " + detail : "");
    }

    function submit() {
      if (!state || state.busy) return;
      var problems = L.mediathekErrors(readChoices());
      setFieldErrors(problems);
      if (Object.keys(problems).length) return;
      setError("");
      var current = state;
      setBusy(true);
      if (current.mode === "settings") {
        o.request("PATCH", "/api/mediathek/" + current.sub.id, L.mediathekChoices(readChoices())).then(function (reply) {
          setBusy(false);
          if (reply.status === 200) {
            var text = t("mt.settings_saved");
            var done = current.done;
            close();
            if (done) done(text, true);
          } else {
            setError(failure(reply, "mt.settings_failed"));
          }
        }).catch(function () { setBusy(false); setError(t("mt.settings_failed") + " " + t("result.network")); });
        return;
      }
      var all = $("mt-mode-all").checked;
      var body = L.mediathekSubscribeBody(current.hit, Object.assign(readChoices(), {
        mode: all ? "all" : "new",
        anyBroadcaster: anyBroadcaster(),
      }));
      o.request("POST", "/api/mediathek", body).then(function (reply) {
        setBusy(false);
        if (reply.status === 201 || reply.status === 200) {
          var data = reply.data || {};
          var name = data.topic || $("mt-programme").textContent;
          var key = !data.duplicate ? (all && data.candidates ? "mt.subscribed_all" : "mt.subscribed")
            : (data.other_followers > 0 ? "mt.joined" : "mt.already");
          var text = t(key, { name: name, n: key === "mt.joined" ? data.other_followers : data.candidates });
          var done = current.done;
          var id = data.id;
          close();
          if (done) done(text, true, id);
          return;
        }
        setError(failure(reply, "mt.failed"));
      }).catch(function () { setBusy(false); setError(t("mt.failed") + " " + t("result.network")); });
    }

    /* ------------------------------------------------------------------ wiring */

    $("mt-close").addEventListener("click", close);
    $("mt-cancel").addEventListener("click", close);
    $("mt-form").addEventListener("submit", function (event) { event.preventDefault(); submit(); });
    Modal.attach(dialog);
    dialog.addEventListener("close", closed);
    dialog.addEventListener("click", function (event) { if (event.target === dialog) close(); });
    ["mt-minutes", "mt-skip-ad", "mt-skip-sign", "mt-skip-extras", "mt-words"].forEach(function (id) {
      $(id).addEventListener("change", function () { askCount(); });
    });

    return {
      openSubscribe: openSubscribe,
      openSettings: openSettings,
      isOpen: function () { return !!state; },
      /* The language changed: the texts built from data are made again. */
      refreshLanguage: function () {
        fillSelects();
        if (!state) return;
        $("mt-title").textContent = t(state.mode === "subscribe" ? "mt.title_subscribe" : "mt.title_settings");
        $("mt-submit").textContent = t(state.mode === "subscribe" ? "mt.subscribe" : "mt.save");
        if (state.mode === "subscribe" && state.preview) {
          renderBroadcasters(state.preview);
          showQuestion(state.preview);
        }
      },
    };
  }

  root.Mediathek = { create: create };
})(window);
