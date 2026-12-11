/* The submission form (issue #25): vanilla JS, no libraries, no external requests. */
(function () {
  "use strict";

  var L = window.Logic;
  var Modal = window.Modal;   // the one open/close of every dialog (modal.js, #140)
  var $ = function (id) { return document.getElementById(id); };
  var I18N = JSON.parse($("i18n").textContent);
  var lang = "en";
  var probeTimer = null;
  var probeSerial = 0;
  var dlg = null;         // the download dialog (dialog.js, #140)
  var dlKind = "";        // what it is for: "video", "channel", "feed", "magnet", or "catalogue" (the question after a subscription)
  var dlLink = "";        // the address that was pasted
  var dlPlaylist = null;  // {playlistId, title} while the playlist subscription dialog is open (#156)
  var dlBusy = false;     // a request of the dialog is running
  var dlCatalogue = null; // {id, text}: the subscription just made, while the back-catalogue question is shown
  var dlAgain = null;     // set while the dialog asks "Already downloaded. Download again?" (#138)
  var dlSearchHit = null; // set while the dialog subscribes to a hit of the search (#140 step B)
  var dlSearchDone = null;   // what to tell the search row when that subscription is made
  var dlFollowed = null;  // {id, run}: the channel of the open video dialog is followed already (#144)
  var subscribeHost = null;  // where the video dialog's subscription block sits while the search holds it
  var feedSerial = 0;
  var dash = null;   // the alert strip and the dashboard (dashboard.js, #38)
  var auth = null;   // sign-in, account menu, accounts page (auth.js, #44)
  var searchPage = null;   // the search page (search.js, #95)
  var mediathek = null;    // the Mediathek subscription dialog (mediathek.js, #154)
  var spotify = null;      // the Spotify playlist dialog (spotify.js, #162)
  var catalogue = null;       // what "all episodes" would do for the feed in the form (#45)
  var allConfirmed = false;   // the question "download N episodes?" has been shown
  var ytDefaultMaxHeight = null;   // the account's effective default resolution (#47, #65)
  var ytCanChoose = true;          // the admin's resolution right for this account (#65)
  var ytChoices = [];              // the resolution choices the server offers (#75)
  var sbMode = "mark";             // what a download without a choice does (the server default, #152)
  var sbChoices = L.SPONSORBLOCK_MODES.slice();

  /* A form of this page is NEVER submitted natively (it would send the pasted link in the address
     and create no job): whatever else fails, this guard is the first thing that runs. */
  document.addEventListener("submit", function (event) { event.preventDefault(); }, true);

  /* ---------------------------------------------------------------- language */

  function t(key, vars) {
    var table = I18N[lang] || I18N.en;
    var text = table[key] != null ? table[key] : (I18N.en[key] != null ? I18N.en[key] : key);
    return vars ? L.format(text, vars) : text;
  }

  function chooseLanguage() {
    var saved = null;
    try { saved = window.localStorage.getItem("ytp-lang"); } catch (e) { saved = null; }
    if (saved === "de" || saved === "en") return saved;
    return /^de/i.test(navigator.language || "") ? "de" : "en";
  }

  function applyLanguage() {
    document.documentElement.lang = lang === "de" ? "de" : "en-GB";
    document.querySelectorAll("[data-i18n]").forEach(function (el) { el.textContent = t(el.dataset.i18n); });
    document.querySelectorAll("[data-i18n-label]").forEach(function (el) {
      el.setAttribute("aria-label", t(el.dataset.i18nLabel));
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach(function (el) {
      el.placeholder = t(el.dataset.i18nPlaceholder);
    });
    refreshResolutionSelects();
    $("lang").textContent = lang === "de" ? "EN" : "DE";
    applyTarget();
    $("lang").setAttribute("aria-label", lang === "de" ? "Switch to English" : "Auf Deutsch umstellen");
    refreshVpnText();
    showCatalogueNote();
    hideAllConfirm();
    renderJobsMini();
    renderSubs();
    renderSettings();
    renderServerDefaults();
    renderExperimentalDefaults();
    if (dash) dash.render();
    if (auth) auth.render();
    if (mediathek) mediathek.refreshLanguage();
    if (spotify) spotify.refreshLanguage();
    if (searchPage) searchPage.render();
  }

  /* ---------------------------------------------------------------- state */

  function mediaType() { return $("media-type").value; }

  /* The values of the magnet fields of the chosen media type (and the two checkboxes). */
  function values() {
    var type = mediaType();
    var box = document.querySelector('.type-fields[data-type="' + type + '"]');
    var result = { pack: $("pack").checked, paket: $("movie-paket").checked };
    if (!box) return result;
    box.querySelectorAll("[data-field]").forEach(function (input) {
      result[input.dataset.field] = input.type === "checkbox" ? input.checked : input.value;
    });
    return result;
  }

  /* ---------------------------------------------------------------- errors */

  /* The input of the dialog that a server or client error key names (null: it has no field of its
     own, the message goes to the line at the top of the dialog). */
  function fieldElement(field) {
    if (dlKind === "video") {
      return { channel: $("f-channel"), title: $("f-yt-title"), album: $("f-yt-album"), backfill: $("yt-backfill") }[field] || null;
    }
    if (dlKind === "channel") return { name: $("ch-name"), backfill: $("ch-backfill") }[field] || null;
    if (dlKind === "show") return { name: $("sh-name"), backfill: $("sh-backfill") }[field] || null;
    if (dlKind === "feed") {
      return { name: $("f-podcast"), episode: $("pc-episode"), key: $("pc-episode"), backfill: $("pc-backfill") }[field] || null;
    }
    if (dlKind === "magnet") {
      if (field === "mediaType") return $("media-type");
      var box = document.querySelector('.type-fields[data-type="' + mediaType() + '"]');
      return box ? box.querySelector('[data-field="' + field + '"]') : null;
    }
    return null;
  }

  function errorElement(input) { return $(input.id + "-error"); }

  function clearErrors() {
    document.querySelectorAll("#form input[aria-invalid], #download-dialog [aria-invalid]").forEach(function (input) { input.removeAttribute("aria-invalid"); });
    document.querySelectorAll("#form .error, #download-dialog .error").forEach(function (el) { el.textContent = ""; });
    $("result").textContent = "";
    $("result").className = "result";
  }

  function message(item) {
    var key = typeof item === "string" && /^pc\./.test(item) ? item
      : "err." + (typeof item === "string" ? item.replace(/^err\./, "") : item.type);
    var vars = { max: new Date().getFullYear() + 1 };
    if (I18N[lang][key] != null) return t(key, vars);
    return item.msg ? item.msg : t("err.other");
  }

  /* Field errors of the open dialog: next to the field, the first field gets the focus. An error
     that names no field of the dialog (the link itself, a general one) is the line at its top. */
  function showFieldErrors(errors) {
    var first = null;
    var lines = [];
    var other = false;
    Object.keys(errors).forEach(function (field) {
      var input = fieldElement(field);
      if (!input) {
        if (field === "link") lines.push(message(errors[field]));
        else other = true;
        return;
      }
      input.setAttribute("aria-invalid", "true");
      errorElement(input).textContent = message(errors[field]);
      first = first || input;
    });
    if (first || other) lines.push(t("result.fix"));
    dlg.setError(lines.join(" "));
    if (first) first.focus();
    return { any: !!first, text: lines.join(" ") };
  }

  /* The result line of the page (what happened after the dialog closed). */
  function showResult(text, ok) {
    $("result").textContent = text;
    $("result").className = "result " + (ok ? "ok" : "bad");
  }


  /* ---------------------------------------------------------------- the server */

  /* Every request to the app goes through here (#44): nothing is sent while nobody is signed in,
     and an answer of 401 means the session ended, so the page shows the sign-in form again. */
  function api(path, options) {
    if (auth && !auth.isIn() && !/^\/api\/auth\//.test(path)) return Promise.reject(new Error("not signed in"));
    return fetch(path, options).then(function (response) {
      if (response.status === 401 && auth && !/^\/api\/auth\/login/.test(path)) auth.expired();
      return response;
    });
  }

  function request(method, path, body) {
    var headers = { "Accept": "application/json" };
    var options = { method: method, credentials: "same-origin", headers: headers };
    if (body !== null && body !== undefined) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    return api(path, options).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        return { status: response.status, data: data };
      });
    });
  }

  function post(path, body) { return request("POST", path, body); }

  /* A request whose body is plain text, not JSON (the YouTube cookies file, #46). */
  function requestText(method, path, text) {
    var options = {
      method: method, credentials: "same-origin",
      headers: { "Accept": "application/json", "Content-Type": "text/plain; charset=utf-8" },
      body: text,
    };
    return api(path, options).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        return { status: response.status, data: data };
      });
    });
  }

  function statusText(status) { return t("status." + status); }

  /* ---------------------------------------------------------------- lookups (the dialog asks the app, never a third party) */

  /* The answer of the lookup, at the top of the dialog; a failure in red. */
  function showProbe(text, failed) { if (dlg) dlg.setLookup(text, failed); }

  /* ---------------------------------------------------------------- podcast feed (#34) */

  function fillEpisodes(episodes) {
    var select = $("pc-episode");
    while (select.options.length > 1) select.remove(1);
    episodes.forEach(function (episode) {
      var option = document.createElement("option");
      option.value = episode.key;
      option.textContent = episode.published + " \u2013 " + episode.title;
      select.appendChild(option);
    });
    select.value = "";
  }

  /* "All episodes" (#45): what it would take, as text. */
  function catalogueVars() {
    var size = catalogue && catalogue.size
      ? t("pc.all_size", { size: L.formatBytes(catalogue.size, lang) })
      : t("pc.all_size_unknown");
    return { n: catalogue ? catalogue.to_download : 0, size: size, skipped: catalogue && catalogue.skipped ? t("pc.all_skipped", { n: catalogue.skipped }) : "" };
  }

  function showCatalogueNote() {
    var note = $("pc-all-note");
    if (!catalogue) { note.textContent = ""; return; }
    note.textContent = catalogue.to_download
      ? t("pc.all_note", catalogueVars())
      : t("pc.all_none");
  }

  function hideAllConfirm() {
    allConfirmed = false;
    $("pc-all-confirm").hidden = true;
    $("pc-all-confirm").textContent = "";
  }

  function runFeedProbe(link) {
    var serial = ++feedSerial;
    catalogue = null;
    hideAllConfirm();
    $("pc-status").textContent = t("pc.looking");
    post("/api/podcasts/probe", { feed: link.trim() }).then(function (reply) {
      if (serial !== feedSerial) return; // a newer paste replaced this one
      if (reply.status === 200) {
        var fill = L.prefillFromProbe("feed", reply.data);
        if (!$("f-podcast").value) $("f-podcast").value = fill.name;
        fillEpisodes(fill.episodes);
        catalogue = fill.catalogue;
        showCatalogueNote();
        $("pc-subscribe").checked = fill.subscribe;
        $("pc-status").textContent = reply.data.episodes.length
          ? t("pc.found", { title: reply.data.title, n: reply.data.episodes.length })
          : t("pc.found_none", { title: reply.data.title });
        return;
      }
      fillEpisodes([]);
      showCatalogueNote();
      if (reply.status === 422) {
        $("pc-status").textContent = "";
        showFieldErrors(L.serverErrors(reply.data.detail));
        return;
      }
      $("pc-status").textContent = failureText(reply, "result.failed") + " " + t("pc.manual");
    }).catch(function () {
      if (serial === feedSerial) $("pc-status").textContent = t("result.network") + " " + t("pc.manual");
    });
  }

  function runProbe(link) {
    var serial = ++probeSerial;
    showProbe(t("dl.looking_video"), false);
    post("/api/youtube/probe", { url: link.trim() }).then(function (reply) {
      if (serial !== probeSerial) return; // the dialog was closed or opened again meanwhile
      if (reply.status === 200) {
        var fill = L.prefillFromProbe("video", reply.data);
        // only what the person has not typed already: the lookup may be slow
        if (!$("f-channel").value) $("f-channel").value = fill.channel;
        if (!$("f-yt-title").value) $("f-yt-title").value = fill.title;
        showProbe(t("probe.ok"), false);
        $("probe-duration").textContent = fill.duration ? t("probe.duration", { value: fill.duration }) : "";
        if (reply.data.channel_id) {
          // is the channel followed already? Then the dialog says so (#144)
          loadFollowed({ channelId: reply.data.channel_id }).then(function (found) {
            if (serial !== probeSerial || !found) return;
            dlFollowed = found;
            refreshDialog();
          });
        }
        return;
      }
      $("probe-duration").textContent = "";
      if (reply.status === 422) {
        showProbe("", false);
        showFieldErrors(L.serverErrors(reply.data.detail));
        return;
      }
      /* Why it failed, in words, and that channel and title can be typed in by hand. */
      var kind = reply.data && reply.data.kind;
      var reason = kind && t("kind." + kind) !== "kind." + kind ? t("kind." + kind) : t("probe.failed");
      showProbe(reason + " " + t("probe.manual"), true);
    }).catch(function () {
      if (serial !== probeSerial) return;
      showProbe(t("result.network") + " " + t("probe.manual"), true);
    });
  }

  /* ---------------------------------------------------------------- YouTube target (#35) */

  function ytTarget() { return $("yt-target").value; }
  function ytAudioOnly() { return ytTarget() !== "video" && $("yt-audio").checked; }

  /* The same two fields mean channel/title for a video and podcast/episode for an episode. */
  var shownTarget = "video";
  var TARGET_TEXT = {
    video: ["yt.channel", "yt.title", "yt.subscribe_note"],
    podcast: ["yt.podcast", "yt.episode", "yt.subscribe_note_podcast"],
    music: ["yt.artist", "yt.track", "yt.subscribe_note"],
  };

  /* What the open dialog shows follows Logic.dialogFields (the table of which part belongs to
     which kind, target and tick); this only applies it. */
  function fieldState() {
    if (dlKind === "playlist") return { target: $("pl-target").value, canChoose: ytCanChoose };   // #156
    if (dlKind === "channel") {
      var chTarget = $("ch-target").value;
      return { target: chTarget, audioOnly: chTarget === "podcast" && $("ch-audio").checked, canChoose: ytCanChoose };
    }
    return {
      target: ytTarget(), audioOnly: ytAudioOnly(), subscribe: $("subscribe").checked,
      mediaType: mediaType(), canChoose: ytCanChoose, followed: dlFollowed,
      playlist: dlKind === "video" && !!(L.playlistOf(dlLink) && L.playlistOf(dlLink).id),   // #156
    };
  }

  function refreshDialog() {
    if (subscribeHost) { refreshSubscribeBlock(); return; }
    if (!dlg || !dlKind || dlKind === "catalogue") return;
    dlg.showFields(L.dialogFields(dlKind, fieldState()));
    if (dlKind === "video") $("yt-run").textContent = followedRunText();
    if (dlKind === "magnet" && !dlBusy && !dlAgain) dlg.setSubmit(t("btn.submit"), mediaType() === "");
  }

  function applyTarget() {
    var target = ytTarget();
    if (target === "video") $("yt-audio").checked = false;
    if (target === "music") $("subscribe").checked = false;
    // A music track is audio by default (a video file does not belong in a music library).
    if (target === "music" && shownTarget !== "music") $("yt-audio").checked = true;
    if (target === "podcast" && shownTarget === "music") $("yt-audio").checked = false;
    shownTarget = target;
    refreshDialog();
    var text = TARGET_TEXT[target];
    var labels = [["yt-channel-label", text[0]], ["yt-title-label", text[1]], ["yt-subscribe-note", text[2]]];
    labels.forEach(function (pair) {
      $(pair[0]).dataset.i18n = pair[1];
      $(pair[0]).textContent = t(pair[1]);
    });
  }

  /* Fill a resolution <select> from the choices the server sent (#75). `firstLabel` adds an
     empty "server default" choice in front; the current value is kept while it is still there. */
  function fillResolutionSelect(select, firstLabel) {
    if (!select) return;
    var keep = select.value;
    select.textContent = "";
    if (firstLabel != null) select.appendChild(optionEl("", firstLabel));
    ytChoices.forEach(function (height) {
      select.appendChild(optionEl(String(height), height === 0 ? t("yt.resolution_best") : resolutionLabel(height)));
    });
    select.value = keep;
  }

  /* A configured default outside the fixed choices stays selectable, so the dropdown always
     names what the account really uses. */
  function ensureResolutionOption(select, height) {
    if (!select || height === null || height === undefined) return;
    var value = String(height);
    var known = Array.prototype.some.call(select.options, function (option) {
      return option.value === value;
    });
    if (!known) {
      var option = document.createElement("option");
      option.value = value;
      option.textContent = t("yt.resolution_default", { value: value });
      select.appendChild(option);
    }
  }

  /* SponsorBlock (#152): a select with the modes the server offers; `firstLabel` adds the empty
     "server default (mark)" choice in front. The current value is kept while it is still there. */
  function fillSponsorSelect(select, firstLabel) {
    if (!select) return;
    var keep = select.value;
    select.textContent = "";
    if (firstLabel != null) select.appendChild(optionEl("", firstLabel));
    sbChoices.forEach(function (mode) { select.appendChild(optionEl(mode, t("sb.mode." + mode))); });
    select.value = keep;
  }

  function sbDefaultLabel() { return t("sb.default_is", { mode: t("sb.mode." + sbMode) }); }

  /* The mode the dialog sends: nothing while it says "server default". */
  function ytSponsorblock() {
    var value = String($("yt-sponsorblock").value);
    return value === "" ? null : value;
  }

  /* The selects that are not rebuilt by their own render function: the input form and the
     subscription row. auth.js refills the two account-menu ones. */
  function refreshResolutionSelects() {
    fillSponsorSelect($("yt-sponsorblock"), sbDefaultLabel());
    fillSponsorSelect($("sub-settings-sponsorblock"), sbDefaultLabel());
    fillResolutionSelect($("yt-resolution"), null);
    ensureResolutionOption($("yt-resolution"), ytDefaultMaxHeight);
    fillResolutionSelect($("yt-sub-resolution"), t("subs.resolution_default"));
    fillResolutionSelect($("ch-resolution"), t("subs.resolution_default"));
    fillResolutionSelect($("pl-resolution"), t("subs.resolution_default"));
  }

  /* The account's effective default resolution and the fixed choices the API accepts (#47, #65).
     The page preselects; it never fetches formats from YouTube. Without the resolution right
     (can_choose false) the dropdown is disabled and a short note says an admin decides. */
  function loadYoutubeOptions() {
    getJson("/api/youtube/options").then(function (data) {
      if (!data || typeof data.max_height !== "number") return;
      ytDefaultMaxHeight = data.max_height;
      ytCanChoose = data.can_choose !== false;
      ytChoices = L.resolutionChoices(data.choices);
      if (data.sponsorblock && typeof data.sponsorblock.mode === "string") {
        sbMode = L.SPONSORBLOCK_MODES.indexOf(data.sponsorblock.mode) >= 0 ? data.sponsorblock.mode : "mark";
        sbChoices = L.sponsorblockModes(data.sponsorblock.choices);
      }
      refreshResolutionSelects();
      $("yt-sponsorblock").disabled = !ytCanChoose;
      var select = $("yt-resolution");
      select.value = String(data.max_height);
      select.disabled = !ytCanChoose;
      $("yt-resolution-note").hidden = ytCanChoose;
      $("yt-sub-resolution").disabled = !ytCanChoose;
      $("ch-resolution").disabled = !ytCanChoose;
      // Refill the resolution selects only: an open Settings window or admin panel keeps
      // every value the user has typed (#109 review). Nothing is re-rendered here.
      fillSettingsResolution();
      fillResolutionSelect($("sd-resolution"), t("sched.initial"));
      if (defaultsData) {
        // before this answer the panel had no heights to pick: show the saved default again
        var custom = defaultsData.custom || {};
        $("sd-resolution").value = custom.max_height ? String(defaultsData.max_height) : "";
      }
      if (auth) auth.refreshResolutionSelects();
      showBackfill();   // the subscription row depends on the right too
    }).catch(function () { /* no answer: the lists stay empty and the server default applies */ });
  }

  /* What the form sends for the resolution: nothing while audio only, and nothing while the
     chosen value is the server default (then the server's own default applies, also when the
     configured default is not one of the fixed choices). */
  function ytMaxHeight() {
    if (ytTarget() === "podcast" || ytAudioOnly()) return null;
    var value = String($("yt-resolution").value);
    if (value === "") return null;
    if (ytDefaultMaxHeight !== null && value === String(ytDefaultMaxHeight)) return null;
    return value;
  }

  /* The resolution chosen for a NEW subscription (#65): empty = the server default. Podcast
     subscriptions have none, and without the right the row is not offered at all. */
  function ytSubscriptionMaxHeight() {
    if (ytTarget() !== "video" || !ytCanChoose) return null;
    var value = String($("yt-sub-resolution").value);
    return value === "" ? null : Number(value);
  }

  /* ---------------------------------------------------------------- the subscription block of a video (#144) */

  /* The account's own subscription of a channel, with its back-catalogue run: by the channel id (the
     input page's lookup knows it) or by the subscription id (the search names it, never the channel).
     null when it is not followed or the list cannot be read: the dialog then offers the checkbox and the
     server answers "already subscribed" if it was. */
  function loadFollowed(match) {
    return getJson("/api/subscriptions").then(function (data) {
      var list = (data && data.subscriptions) || [];
      for (var i = 0; i < list.length; i++) {
        var sub = list[i];
        if (sub.following !== true) continue;
        if ((match.id && sub.id === match.id) || (match.channelId && sub.channel_id === match.channelId)) {
          return { id: sub.id, run: sub.backcatalog || null };
        }
      }
      return null;
    }).catch(function () { return null; });
  }

  function followedRunText() {
    return dlFollowed && dlFollowed.run && L.backcatalogActive(dlFollowed.run) ? catalogueRunText(dlFollowed.run) : "";
  }

  /* The block's parts show by the one table of Logic.dialogFields; in the search it sits inside the
     search dialog and nothing else of the input page's dialog shows. */
  function refreshSubscribeBlock() {
    dlg.showFields(L.dialogFields("video", {
      target: "video", subscribe: $("subscribe").checked, canChoose: ytCanChoose, followed: dlFollowed,
    }));
    $("yt-run").textContent = followedRunText();
  }

  /* The block's values as the video request builder takes them (`subscribe`, `whole`, `backfill`,
     `subMaxHeight`, `followed`), whichever dialog holds it. */
  function subscribeValues() {
    return {
      subscribe: $("subscribe").checked, whole: $("yt-whole").checked, backfill: $("yt-backfill").value,
      subMaxHeight: ytSubscriptionMaxHeight(), followed: dlFollowed,
    };
  }

  function resetSubscribeBlock() {
    $("subscribe").checked = false;
    $("yt-whole").checked = false;
    $("yt-backfill").value = "0";
    $("yt-sub-resolution").value = "";
    $("yt-run").textContent = "";
    $("yt-backfill-error").textContent = "";
    dlFollowed = null;
  }

  /* The search puts the block into the dialog of a single YouTube hit (`host`) and takes it out when the
     dialog is closed or built again. `hit.subscription_id` says the account follows the channel; the run
     is read when the dialog opens, so it is current. */
  function mountSubscribeBlock(host, hit) {
    unmountSubscribeBlock();
    host.appendChild($("yt-subscribe-row"));
    subscribeHost = host;
    resetSubscribeBlock();
    if (hit.subscribed === true && hit.subscription_id) {
      dlFollowed = { id: hit.subscription_id, run: null };
      var mine = host;
      loadFollowed({ id: hit.subscription_id }).then(function (found) {
        if (subscribeHost !== mine || !found) return;
        dlFollowed = found;
        refreshSubscribeBlock();
      });
    }
    refreshSubscribeBlock();
  }

  function unmountSubscribeBlock() {
    if (!subscribeHost) return;
    $("dl-video").appendChild($("yt-subscribe-row"));
    subscribeHost = null;
    resetSubscribeBlock();
  }

  /* ---------------------------------------------------------------- subscribe (#19) */
  /* Subscribing is offered for a video or a podcast episode, not for music (applyTarget). */
  function wantsSubscription() { return ytTarget() !== "music" && $("subscribe").checked; }

  /* "Older videos" and the subscription's own resolution only mean something while "subscribe"
     is ticked. Podcast subscriptions have no resolution (they keep the server default, #47/#65),
     and an account without the resolution right does not get the field at all. */
  function showBackfill() { refreshDialog(); }

  /* ---------------------------------------------------------------- the page and the dialog (#140) */

  /* The text of a request that failed, as one line. */
  function failedText(reply) {
    var kind = reply.data && reply.data.kind;
    var detail = kind && t("kind." + kind) !== "kind." + kind ? t("kind." + kind) : (reply.data && reply.data.detail) || t("result.failed");
    return t("result.failed") + " " + (typeof detail === "string" ? detail : "");
  }

  /* "Continue" on the page (or Enter in the field): what is it? Something the app cannot use is
     a message under the field, never an empty dialog. */
  function onPageSubmit(event) {
    event.preventDefault();
    clearErrors();
    var found = L.classifyInput($("link").value);
    if (found.kind === "empty" || found.kind === "invalid") {
      $("link").setAttribute("aria-invalid", "true");
      $("link-error").textContent = t(found.reason);
      $("link").focus();
      return;
    }
    var link = $("link").value.trim();
    /* A public Spotify playlist opens its own dialog: the tracks, their YouTube matches, "Download" (#162). */
    if (found.kind === "spotify") {
      if (!spotify) return;
      spotify.open(link, $("submit"), function () { pollJobs(); });
      return;
    }
    /* A channel link or a podcast feed link opens the popup with all its videos / episodes directly
       (#150), "Subscribe" at the top; a video link keeps the dialog (with a switch to the popup). */
    if (searchPage && found.kind === "channel") { openChannelPopup(link, $("submit")); return; }
    if (searchPage && found.kind === "feed") { openFeedPopup(link, $("submit")); return; }
    /* A playlist link opens the playlist's popup directly (#156), "Subscribe" at the top; a video link
       that carries a list keeps the dialog, with "Whole playlist" in it. */
    if (found.kind === "playlist") {
      if (searchPage) { openPlaylistPopup(link, $("submit")); return; }
      $("link").setAttribute("aria-invalid", "true");
      $("link-error").textContent = t("err.youtube_other");
      return;
    }
    openDialog(found.kind, link);
  }

  /* The popup of a channel address (a channel link, or the link of one of its videos): the server
     resolves it. "Subscribe" opens the existing channel options with the same address. */
  function openChannelPopup(link, opener) {
    searchPage.openChannel({
      channel: link,
      subscribe: function (from) { openDialog("channel", link, from); },
    }, opener);
  }

  /* The popup of a playlist address (#156): the server checks the address and names the playlist. */
  function openPlaylistPopup(link, opener) {
    searchPage.openChannel({
      kind: "playlist", link: link,
      subscribe: function (from, info) { openPlaylistSubscribe(info, from); },
    }, opener);
  }

  function openFeedPopup(link, opener) {
    searchPage.openChannel({
      kind: "podcast",
      feed: link,
      subscribe: function (from) { openDialog("feed", link, from); },
    }, opener);
  }

  /* The video dialog's "All videos of the channel": the dialog goes, the channel's popup comes. */
  function switchToChannelPopup() {
    var link = dlLink;
    if (!searchPage || !link || dlKind !== "video") return;
    dlg.close();
    window.setTimeout(function () { openChannelPopup(link, $("submit")); }, 0);
  }

  /* The video dialog's "Whole playlist" (the link carries `list=`): the dialog goes, the playlist's popup
     comes (#156). */
  function switchToPlaylistPopup() {
    var link = dlLink;
    if (!searchPage || !link || dlKind !== "video" || !L.playlistOf(link) || !L.playlistOf(link).id) return;
    dlg.close();
    window.setTimeout(function () { openPlaylistPopup(link, $("submit")); }, 0);
  }

  /* A subscription's own popup (#150): all its videos or episodes. */
  function openSubscriptionPopup(sub, opener) {
    if (!searchPage) return;
    var spec = {
      subscription: sub.id,
      subscription_id: sub.id,
      name: subName(sub),
      logo: sub.logo === true,
    };
    if (sub.kind === "podcast") { spec.kind = "podcast"; spec.feed = sub.feed_url; }
    if (sub.kind === "playlist") spec.kind = "playlist";   // asked by the subscription's id (#156)
    searchPage.openChannel(spec, opener);
  }

  function shortLink(link) { return link.length > 90 ? link.slice(0, 87) + "…" : link; }

  /* Every opening starts clean: the dialog's fields are those of a first visit. */
  function resetDialogFields() {
    document.querySelectorAll("#download-dialog input[type=text]").forEach(function (input) { input.value = ""; });
    $("pack").checked = false;
    $("movie-paket").checked = false;
    $("high-priority").checked = false;
    resetSubscribeBlock();
    $("yt-target").value = "video";
    shownTarget = "video";
    $("yt-resolution").value = ytDefaultMaxHeight === null ? "0" : String(ytDefaultMaxHeight);
    $("media-type").value = "";
    $("ch-target").value = "video";
    $("ch-audio").checked = false;
    $("ch-backfill").value = "0";
    $("ch-resolution").value = "";
    $("ch-whole").checked = false;
    $("pl-target").value = "video";
    $("pl-resolution").value = "";
    $("pl-whole").checked = false;
    $("sh-backfill").value = "0";
    $("pc-subscribe").checked = false;
    $("pc-backfill").value = "0";
    $("pc-all").checked = false;
    $("f-episode").disabled = false;
    catalogue = null;
    showCatalogueNote();
    hideAllConfirm();
    fillEpisodes([]);
    $("pc-status").textContent = "";
    $("probe-duration").textContent = "";
    dlCatalogue = null;
    $("dl-catalogue-lines").textContent = "";
    $("dl-catalogue-subscribed").textContent = "";
    clearErrors();
  }

  function openDialog(kind, link, opener) {
    dlKind = kind;
    dlLink = link;
    dlBusy = false;
    probeSerial += 1;   // a lookup of an earlier opening must not fill this one
    feedSerial += 1;
    resetDialogFields();
    dlg.showKind(kind);
    dlg.setTitle(t({ video: "dl.title_video", channel: "dl.title_channel", feed: "dl.title_feed", magnet: "dl.title_magnet" }[kind]));
    dlg.setSource(t("dl.source", { link: shortLink(link) }));
    dlg.setNotice("");
    dlg.setError("");
    dlg.setLookup("", false);
    dlg.setCancelLabel(t("btn.cancel"));
    dlg.setSubmit(t(kind === "channel" ? "dl.subscribe" : "btn.submit"), kind === "magnet");
    applyTarget();
    refreshDialog();
    dlg.open(opener || $("submit"));
    if (kind === "video") runProbe(link);
    if (kind === "feed") runFeedProbe(link);
  }

  /* The dialog was closed (Esc, Cancel, or after success): no lookup or question goes on. */
  function onDialogClosed() {
    if (searchPage) searchPage.dialogClosed();
    unmountSubscribeBlock();
    dlSearchHit = null;
    dlSearchDone = null;
    probeSerial += 1;
    feedSerial += 1;
    dlKind = "";
    dlPlaylist = null;
    dlBusy = false;
    dlCatalogue = null;
    dlAgain = null;
    dlFollowed = null;
    dlg.onCancel(null);
  }

  /* "Already downloaded. Download again?" (#138): the server answered that a finished download
     is already there (`can_redownload`). The question is the dialog's notice; Yes (the primary
     button) repeats the requests with `redownload: true`, No (Cancel, Esc, the cross) leaves
     everything as it is and says what is there. `items` are {request, index}: the request that was
     answered "already downloaded" and the place of its line in `lines`; `finish(lines, queued)`
     closes the dialog the way the flow always does. One helper for the video, magnet and feed
     episode flows; the search has the same question in search_dialog.js. */
  function offerRedownload(items, lines, finish) {
    dlAgain = { items: items, lines: lines, finish: finish };
    dlg.setNotice(L.redownloadNotice(items.length, t));
    dlg.setSubmit(t("redownload.yes"), false);
    dlg.setCancelLabel(t("redownload.no"));
    dlg.onCancel(function () {
      var again = dlAgain;
      dlAgain = null;
      dlg.onCancel(null);
      again.finish(again.lines, false);
    });
  }

  function confirmRedownload() {
    var again = dlAgain;
    var failed = null;
    var queuedOne = false;
    setDialogBusy(true);
    dlg.setError("");
    var steps = Promise.resolve();
    again.items.forEach(function (item) {
      steps = steps.then(function () {
        if (failed) return null;
        return post(item.request.path, L.withRedownload(item.request.body)).then(function (reply) {
          if (reply.status === 201 || reply.status === 200) {
            var vars = { id: reply.data.id, status: statusText(reply.data.status) };
            again.lines[item.index] = t(item.request.role === "episode" ? "pc.queued" : "result.created", vars);
            queuedOne = true;
          } else {
            failed = reply;
          }
        });
      });
    });
    steps.then(function () {
      setDialogBusy(false);
      if (failed) { dlg.setError(failedText(failed)); return; }   // the question stays: try again or No
      dlAgain = null;
      dlg.onCancel(null);
      again.finish(again.lines, queuedOne);
    }).catch(function () {
      setDialogBusy(false);
      dlg.setError(t("result.network"));
    });
  }

  function setDialogBusy(busy) {
    dlBusy = busy;
    dlg.setBusy(busy);
    if (!busy) refreshDialog();
  }

  /* What the open dialog holds, in the shape Logic.dialogRequests and Logic.dialogErrors take. */
  function dialogValues() {
    var highPriority = $("high-priority").checked;
    if (dlKind === "video") {
      return {
        link: dlLink, target: ytTarget(), audioOnly: ytAudioOnly(),
        channel: $("f-channel").value, title: $("f-yt-title").value, album: $("f-yt-album").value,
        maxHeight: ytMaxHeight(), highPriority: highPriority, sponsorblock: ytSponsorblock(),
        subscribe: wantsSubscription(), backfill: $("yt-backfill").value, subMaxHeight: ytSubscriptionMaxHeight(),
        whole: $("yt-whole").checked, followed: dlFollowed,
      };
    }
    if (dlKind === "playlist") {
      var playlistTarget = $("pl-target").value;
      var playlistHeight = playlistTarget === "video" && ytCanChoose ? String($("pl-resolution").value) : "";
      return {
        playlist: dlPlaylist ? dlPlaylist.playlistId : "", target: playlistTarget,
        subMaxHeight: playlistHeight === "" ? null : Number(playlistHeight), whole: $("pl-whole").checked,
      };
    }
    if (dlKind === "channel") {
      var target = $("ch-target").value;
      var height = target === "video" && ytCanChoose ? String($("ch-resolution").value) : "";
      return {
        link: dlLink, name: $("ch-name").value, target: target,
        audioOnly: target === "podcast" && $("ch-audio").checked,
        backfill: $("ch-backfill").value, subMaxHeight: height === "" ? null : Number(height),
      };
    }
    if (dlKind === "feed") {
      return {
        link: dlLink, name: $("f-podcast").value, episode: $("pc-episode").value,
        subscribe: $("pc-subscribe").checked, backfill: $("pc-backfill").value, all: $("pc-all").checked,
        highPriority: highPriority,
      };
    }
    return { link: dlLink, mediaType: mediaType(), fields: values(), highPriority: highPriority };
  }

  /* Subscribing to a playlist from its popup (#156): the same dialog, with Video or Music, the
     resolution where the account may choose, and "Load whole playlist". The page names the playlist
     by the id the server's probe answered; the server lists it (the baseline) and knows its title. */
  function openPlaylistSubscribe(info, opener) {
    if (dlg.isOpen() || !info || !info.playlistId) return;
    dlKind = "playlist";
    dlLink = "";
    dlPlaylist = info;
    dlBusy = false;
    probeSerial += 1;
    feedSerial += 1;
    resetDialogFields();
    dlg.showKind("playlist");
    dlg.setTitle(t("dl.title_playlist"));
    dlg.setSource(info.title || "");
    dlg.setNotice("");
    dlg.setError("");
    dlg.setLookup("", false);
    dlg.setCancelLabel(t("btn.cancel"));
    dlg.setSubmit(t("dl.subscribe"), false);
    refreshDialog();
    dlg.open(opener);
  }

  /* The answer of POST /api/playlist-subscriptions: the dialog closes, the popup behind it asks the
     server again and says "Subscribed", the subscriptions page has a new row. */
  function playlistSubscribed(reply) {
    if (reply.status === 200 || reply.status === 201) {
      var started = reply.data && reply.data.run;
      dlg.close();
      loadSubs();
      if (started) pollJobs();
      return;
    }
    dlg.setError(failedText(reply));
  }

  /* A hit of the search subscribed to in the same dialog (#140 step B): a show (name and older
     episodes) or the channel of a video (the options of the input page's channel variant, the whole
     channel included). The page names the hit only; the server knows the feed or the channel. */
  function openSearchSubscribe(hit, kind, opener, done) {
    if (kind === "mediathek") {   // its own dialog (mediathek.js, #154)
      if (!mediathek) return;   // may sit on top of the download dialog
      mediathek.openSubscribe(hit, opener, function (text, ok) {
        if (ok) loadSubs();
        done(text, ok);
      });
      return;
    }
    if (dlg.isOpen()) return;
    var meta = hit.suggested_metadata || {};
    var name = kind === "channel" ? (meta.channel || hit.title) : (meta.title || hit.title);
    dlSearchHit = hit;
    dlSearchDone = done;
    dlKind = kind === "channel" ? "channel" : "show";
    dlLink = "";
    dlBusy = false;
    probeSerial += 1;
    feedSerial += 1;
    resetDialogFields();
    dlg.showKind(dlKind);
    dlg.setTitle(t(kind === "channel" ? "dl.title_channel" : "dl.title_show"));
    dlg.setSource(hit.title);
    dlg.setNotice("");
    dlg.setError("");
    dlg.setLookup("", false);
    dlg.setCancelLabel(t("btn.cancel"));
    dlg.setSubmit(t("dl.subscribe"), false);
    $(dlKind === "channel" ? "ch-name" : "sh-name").value = name;
    refreshDialog();
    dlg.open(opener);
  }

  function submitSearchSubscribe() {
    clearErrors();
    dlg.setError("");
    var isChannel = dlKind === "channel";
    var data = isChannel ? dialogValues() : {
      name: $("sh-name").value, backfill: $("sh-backfill").value,
    };
    var older = String(data.backfill == null ? "" : data.backfill).trim();
    var max = isChannel ? L.MAX_CHANNEL_BACKFILL : L.MAX_PODCAST_BACKFILL;
    if (older !== "" && (!/^\d+$/.test(older) || +older > max)) {
      showFieldErrors({ backfill: isChannel ? "err.int_out_of_range" : "err.int_out_of_range_20" });
      return;
    }
    var folder = String(data.name || "").trim();
    var body = L.searchSubscribePayload(dlSearchHit, isChannel
      ? { name: folder, backfill: older, target: data.target, audioOnly: data.audioOnly, maxHeight: data.subMaxHeight }
      : { name: folder, backfill: older });
    setDialogBusy(true);
    post("/api/search/subscribe", body).then(function (reply) {
      setDialogBusy(false);
      if (reply.status === 201 || reply.status === 200) {
        if (isChannel) { channelSubscribed(reply, data); return; }
        var key = !reply.data.duplicate ? "pc.subscribed"
          : (reply.data.other_followers > 0 ? "pc.joined" : "pc.already");
        var shown = reply.data.title || folder || dlSearchHit.title;
        finishDialog(t(key, { name: shown, n: reply.data.other_followers }), true, false);
        loadSubs();
        return;
      }
      if (reply.status === 422) { showFieldErrors(L.serverErrors(reply.data.detail)); return; }
      dlg.setError(failedText(reply));
    }).catch(function () {
      setDialogBusy(false);
      dlg.setError(t("result.network"));
    });
  }

  /* The dialog's own button: check, then send what Logic.dialogRequests says. */
  function onDialogSubmit() {
    if (searchPage && searchPage.ownsDialog()) { searchPage.dialogSubmit(); return; }
    if (dlBusy) return;
    if (dlAgain) { confirmRedownload(); return; }
    if (dlKind === "catalogue") { startCatalogue(); return; }
    if (dlSearchHit) { submitSearchSubscribe(); return; }
    clearErrors();
    dlg.setError("");
    var data = dialogValues();
    var problems = L.dialogErrors(dlKind, data, new Date().getFullYear());
    if (Object.keys(problems).length) {
      showFieldErrors(problems);
      return;
    }
    var requests = L.dialogRequests(dlKind, data);
    if (dlKind === "feed") { submitFeed(data, requests); return; }
    setDialogBusy(true);
    post(requests[0].path, requests[0].body).then(function (reply) {
      setDialogBusy(false);
      if (dlKind === "playlist") { playlistSubscribed(reply); return; }
      if (reply.status === 201 || reply.status === 200) {
        if (dlKind === "channel") { channelSubscribed(reply, data); return; }
        var vars = { id: reply.data.id, status: statusText(reply.data.status) };
        var text = t(reply.data.duplicate ? "result.duplicate" : "result.created", vars);
        var follow = requests.filter(function (r) { return r.after === "download"; })[0];
        if (L.isRedownloadable(reply)) {
          offerRedownload([{ request: requests[0], index: 0 }], [text], function (lines, queued) {
            pollJobs();
            afterVideoDownload(follow, lines.join(" "), queued);
          });
          return;
        }
        pollJobs();
        afterVideoDownload(follow, text, !reply.data.duplicate);
        return;
      }
      if (reply.status === 422) {
        showFieldErrors(L.serverErrors(reply.data.detail));
        return;
      }
      dlg.setError(failedText(reply));
    }).catch(function () {
      setDialogBusy(false);
      dlg.setError(t("result.network"));
    });
  }

  /* Close the dialog and say what happened on the page; the link is cleared when something new
     was queued (an answer that says "already there" keeps it, as the form always did). */
  function finishDialog(text, ok, clearLink) {
    var searchDone = dlSearchDone;   // closing forgets it
    dlg.close();
    if (searchDone) { searchDone(text, ok); return; }
    showResult(text, ok);
    if (clearLink) $("link").value = "";
  }

  /* The video is answered (queued, or already there and asked about): the subscription ticked next to
     it comes next (#19, #65). Without "Load whole channel" the dialog closes and the page says both;
     with it the dialog stays and goes on to the question of #137 (#144). */
  function afterVideoDownload(follow, downloadText, clearLink) {
    if (!follow) { finishDialog(downloadText, true, clearLink); return; }
    if (!follow.whole && follow.role !== "catalogue") {
      finishDialog(downloadText, true, clearLink);
      subscribeAfterDownload(follow, downloadText);
      return;
    }
    if (follow.role === "catalogue") { cataloguePanelFor(follow.id, downloadText, clearLink); return; }
    setDialogBusy(true);
    post(follow.path, follow.body).then(function (reply) {
      setDialogBusy(false);
      if (reply.status === 201 || reply.status === 200) {
        channelSubscribed(reply, { whole: true, lead: downloadText, clear: clearLink });
        return;
      }
      finishDialog(downloadText + " " + subscribeFailedText(reply), false, clearLink);
    }).catch(function () {
      setDialogBusy(false);
      finishDialog(downloadText + " " + t("sub.failed") + " " + t("result.network"), false, clearLink);
    });
  }

  /* What failed when a subscription was refused, as the page says it after the video's own line. */
  function subscribeFailedText(reply) {
    var detail = "";
    if (reply.status === 422) {
      var errors = L.serverErrors(reply.data.detail);
      detail = Object.keys(errors).map(function (field) { return message(errors[field]); }).join(" ");
    } else if (reply.data && typeof reply.data.detail === "string") {
      detail = reply.data.detail;
    }
    return t("sub.failed") + (detail ? " " + detail : "");
  }

  /* The subscription of a single YouTube video in the search's download dialog (#144), after the video
     is queued. `follow` is {hit, name, values} (the block's values); `done(text, ok, subscriptionId)` is
     the line for the hit's row. Without "Load whole channel" the dialog closes with that line; with it
     the dialog becomes the question of #137, and the line is said when that is answered. */
  function subscribeFromSearch(follow, lead, done) {
    var values = follow.values;
    if (values.followed) {   // followed already: only the question, no second subscription
      searchPage.releaseDialog();
      dlSearchDone = function (text, ok) { done(text, ok); };
      cataloguePanelFor(values.followed.id, lead, false);
      return;
    }
    var body = L.searchSubscribePayload(follow.hit, {
      name: follow.name, backfill: values.backfill, target: "video", maxHeight: values.subMaxHeight,
    });
    setDialogBusy(true);
    post("/api/search/subscribe", body).then(function (reply) {
      setDialogBusy(false);
      if (reply.status === 201 || reply.status === 200) {
        loadSubs();
        var id = reply.data.id;
        if (values.whole && id) {
          searchPage.releaseDialog();
          dlSearchDone = function (text, ok) { done(text, ok, id); };
          channelSubscribed(reply, { whole: true, lead: lead, clear: false });
          return;
        }
        dlSearchDone = function (text, ok) { done(text, ok, id); };
        finishDialog((lead ? lead + " " : "") + subscribedText(reply), true, false);
        return;
      }
      dlSearchDone = function (text, ok) { done(text, ok); };
      finishDialog((lead ? lead + " " : "") + subscribeFailedText(reply), false, false);
    }).catch(function () {
      setDialogBusy(false);
      dlSearchDone = function (text, ok) { done(text, ok); };
      finishDialog((lead ? lead + " " : "") + t("sub.failed") + " " + t("result.network"), false, false);
    });
  }

  /* A subscription ticked next to a video is sent once the video is queued (#19, #65). */
  function subscribeAfterDownload(request, downloadText) {
    post(request.path, request.body).then(function (reply) {
      if (reply.status === 201 || reply.status === 200) {
        showResult(downloadText + " " + subscribedText(reply), true);
        loadSubs();
        return;
      }
      showResult(downloadText + " " + subscribeFailedText(reply), false);
    }).catch(function () {
      showResult(downloadText + " " + t("sub.failed") + " " + t("result.network"), false);
    });
  }

  function subscribedText(reply) {
    var key = reply.data.duplicate ? (reply.data.other_followers > 0 ? "sub.joined" : "sub.duplicate") : "sub.created";
    return t(key, { name: reply.data.channel_name, n: reply.data.other_followers });
  }

  /* A channel was subscribed. With "Load whole channel" ticked the dialog goes on to the question
     of #137 (how many videos, how much, slowly); otherwise it closes. */
  function channelSubscribed(reply, data) {
    var options = data && data.lead !== undefined ? data : {};
    var text = (options.lead ? options.lead + " " : "") + subscribedText(reply);
    var whole = options.whole !== undefined ? options.whole : $("ch-whole").checked;
    var clear = options.clear !== undefined ? options.clear : true;
    loadSubs();
    if (!whole || !reply.data.id) { finishDialog(text, true, clear); return; }
    cataloguePanelFor(reply.data.id, text, clear);
  }

  /* The question of #137 for a subscription in the dialog: how many videos, how much, slowly. `text` is
     what the page says when the question is answered or left. */
  function cataloguePanelFor(subscriptionId, text, clear) {
    dlKind = "catalogue";
    dlCatalogue = { id: subscriptionId, text: text, count: 0, clear: clear };
    dlg.showKind("catalogue");
    dlg.showFields([]);
    dlg.setTitle(t("dl.title_catalogue"));
    dlg.setSource("");
    dlg.setError("");
    $("dl-catalogue-subscribed").textContent = text;
    cataloguePanel([t("subs.bc_counting")]);
    dlg.setSubmit(t("subs.bc_start"), true);
    dlg.setCancelLabel(t("subs.bc_not_now"));
    dlg.onCancel(function () { finishDialog(text, true, clear); });
    var serial = dlCatalogue;
    post("/api/subscriptions/" + subscriptionId + "/backcatalog/preview").then(function (answer) {
      if (dlCatalogue !== serial) return;
      if (answer.status === 200) {
        dlCatalogue.count = answer.data.count || 0;
        cataloguePanel(L.catalogueQuestion(answer.data, t, lang));
        dlg.setSubmit(t("subs.bc_start"), !dlCatalogue.count);
        if (!dlCatalogue.count) dlg.setCancelLabel(t("subs.bc_close"));
        return;
      }
      cataloguePanel([failureText(answer, "subs.bc_failed")], true);
      dlg.setCancelLabel(t("subs.bc_close"));
    }).catch(function () {
      if (dlCatalogue === serial) {
        cataloguePanel([t("subs.bc_failed") + " " + t("result.network")], true);
        dlg.setCancelLabel(t("subs.bc_close"));
      }
    });
  }

  function cataloguePanel(lines, bad) {
    var box = $("dl-catalogue-lines");
    box.textContent = "";
    lines.forEach(function (line) {
      var p = document.createElement("p");
      p.className = bad ? "error" : "job-note";
      p.textContent = line;
      box.appendChild(p);
    });
  }

  function startCatalogue() {
    var info = dlCatalogue;
    if (!info || !info.count) return;
    setDialogBusy(true);
    post("/api/subscriptions/" + info.id + "/backcatalog").then(function (reply) {
      setDialogBusy(false);
      dlg.setSubmit(t("subs.bc_start"), false);
      if (reply.status === 201) {
        finishDialog(info.text + " " + t("dl.bc_started"), true, info.clear !== false);
        loadSubs();
        return;
      }
      cataloguePanel([failureText(reply, "subs.bc_start_failed")], true);
    }).catch(function () {
      setDialogBusy(false);
      dlg.setSubmit(t("subs.bc_start"), false);
      cataloguePanel([t("subs.bc_start_failed") + " " + t("result.network")], true);
    });
  }

  /* Podcast: a single episode and/or a subscription and/or all episodes, one request each (#34),
     with the question about "all episodes" first (#45). */
  function submitFeed(data, requests) {
    if (data.all && catalogue && !allConfirmed) {
      var confirm = $("pc-all-confirm");
      if (!catalogue.space_ok) {
        confirm.textContent = t("pc.all_nospace", catalogueVars());
        confirm.hidden = false;
        return;
      }
      if (catalogue.to_download) {
        confirm.textContent = t("pc.all_confirm", catalogueVars());
        confirm.hidden = false;
        allConfirmed = true;
        return;
      }
    }
    var lines = [];
    var again = [];   // the episode requests the server answered "already downloaded" (#138)
    var good = true;
    var fieldErrors = null;

    function failed(reply, fallbackKey) {
      good = false;
      if (reply.status === 422) { fieldErrors = L.serverErrors(reply.data.detail); return; }
      lines.push(failureText(reply, fallbackKey));
    }

    var handlers = {
      episode: function (reply, request) {
        if (reply.status === 201 || reply.status === 200) {
          var vars = { id: reply.data.id, status: statusText(reply.data.status) };
          if (L.isRedownloadable(reply)) again.push({ request: request, index: lines.length });
          lines.push(t(reply.data.duplicate ? "pc.queued_again" : "pc.queued", vars));
        } else {
          failed(reply, "result.failed");
        }
      },
      subscribe: function (reply) {
        if (reply.status === 201 || reply.status === 200) {
          var podcastKey = reply.data.duplicate ? (reply.data.other_followers > 0 ? "pc.joined" : "pc.already") : "pc.subscribed";
          lines.push(t(podcastKey, { name: reply.data.title, n: reply.data.other_followers }));
        } else {
          failed(reply, "pc.sub_failed");
        }
      },
      backlog: function (reply) {
        if (reply.status === 201 || reply.status === 200) {
          if (reply.data.joined) lines.push(t("pc.all_joined"));
          else if (!reply.data.started) lines.push(t("pc.all_nothing"));
          else lines.push(t("pc.all_started", { n: reply.data.backlog.total }));
        } else {
          failed(reply, "pc.all_failed");
        }
      },
    };

    setDialogBusy(true);
    var steps = Promise.resolve();
    requests.forEach(function (request) {
      steps = steps.then(function () {
        return post(request.path, request.body).then(function (reply) {
          return handlers[request.role](reply, request);
        });
      });
    });
    steps.then(function () {
      setDialogBusy(false);
      hideAllConfirm();
      if (fieldErrors) {
        var shown = showFieldErrors(fieldErrors);
        dlg.setError(lines.concat([shown.text]).join(" "));
        return;
      }
      if (!good) { dlg.setError(lines.join(" ")); return; }
      function finishFeed(texts, queued) {
        finishDialog(texts.join(" "), true, queued || !again.length);
        pollJobs();
        loadSubs();
      }
      if (again.length) { offerRedownload(again, lines, finishFeed); return; }
      finishFeed(lines, true);
    }).catch(function () {
      setDialogBusy(false);
      dlg.setError(lines.concat([t("result.network")]).join(" "));
    });
  }

  /* ---------------------------------------------------------------- VPN bar (#28) */

  var VPN_POLL_MS = 5000;
  var vpnData = null;       // last answer of /api/vpn; null = never answered
  var vpnStale = false;     // the last request failed: what is shown may be old
  var baseTitle = document.title;

  function refreshVpnText() {
    var info = L.vpnView(vpnStale ? null : vpnData);
    var label = vpnStale ? t("vpn.stale") : t("vpn." + info.view);
    var parts = [];
    var detailKey = vpnStale ? null : L.vpnDetailKey(info);
    if (detailKey) parts.push(t(detailKey));
    if (!vpnStale && info.paused) parts.push(t("vpn.paused"));
    if (!vpnStale && info.since && info.view !== "unknown") {
      var age = L.age(info.since, Date.now());
      if (age) parts.push(t("vpn.since", { when: age.unit === "now" ? t("time.now") : t("time." + age.unit, { n: age.n }) }));
    }
    if (info.country) parts.push(t("vpn.country", { country: info.country }));
    var detail = parts.join(" · ");
    // The dot never changes size, so loading the state only changes its colour (#61).
    var indicator = $("vpn-indicator");
    indicator.className = "vpn-indicator vpn-" + info.view + (vpnStale ? " vpn-stale" : "");
    indicator.setAttribute("aria-label", label + (detail ? " · " + detail : ""));
    indicator.title = indicator.getAttribute("aria-label");
    // Only a real problem gets the unmissable banner at the top.
    var banner = $("vpn");
    banner.hidden = !info.alert;
    banner.className = "vpn-banner vpn-" + info.view + (vpnStale ? " vpn-stale" : "");
    banner.setAttribute("role", info.alert ? "alert" : "status");
    $("vpn-text").textContent = label;
    $("vpn-detail").textContent = detail;
    // The tab shows it too, for when the page is in the background.
    document.title = (info.alert || vpnStale ? "\u26a0 " : "") + baseTitle;
    $("favicon").setAttribute("href", info.alert ? "/static/favicon-alert.svg" : "/static/favicon.svg");
  }
  function pollVpn() {
    api("/api/vpn", { credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function (response) {
        if (!response.ok) throw new Error("status " + response.status);
        return response.json();
      })
      .then(function (data) { vpnData = data; vpnStale = false; })
      .catch(function () { vpnStale = true; })
      .then(refreshVpnText);
  }

  /* ---------------------------------------------------------------- downloads indicator */

  /* The input page shows only a one-line summary of the downloads (how many run, wait and failed,
     with the progress of the running ones); the jobs themselves are on the dashboard (#38). */
  var JOBS_POLL_MS = 5000;
  var jobsData = null;        // the last good answer: {jobs, counts}
  var jobsLoading = false;
  var jobsLoadFailed = false;

  /* The jobs the poll asks for: the 50 newest, or the most the route gives (200) while the search page
     shows the status of the hits it downloaded (#158), so a big selection is all in the answer. */
  var JOBS_LIMIT = 50;
  var JOBS_LIMIT_TRACKING = 200;

  function pollJobs() {
    if (jobsLoading) return;
    jobsLoading = true;
    var tracking = !!(searchPage && searchPage.tracking && searchPage.tracking());
    var limit = tracking ? JOBS_LIMIT_TRACKING : JOBS_LIMIT;
    api("/api/jobs?limit=" + limit, { credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function (response) {
        if (!response.ok) throw new Error("status " + response.status);
        return response.json();
      })
      .then(function (data) {
        jobsData = data;
        jobsLoadFailed = false;
        // only an answer to the poll that asked for enough jobs may end the tracking of a hit
        if (tracking && searchPage && searchPage.onJobs && data && Array.isArray(data.jobs)) searchPage.onJobs(data.jobs);
      })
      .catch(function () { jobsLoadFailed = true; })
      .then(function () { jobsLoading = false; renderJobsMini(); });
  }

  function timeText(iso) {
    var age = L.age(iso, Date.now());
    if (!age) return "";
    return age.unit === "now" ? t("time.now") : t("time." + age.unit, { n: age.n });
  }

  function renderJobsMini() {
    var box = $("jobs-mini");
    var text = $("jobs-mini-text");
    var bar = $("jobs-mini-bar");
    if (jobsLoadFailed && !jobsData) {
      box.className = "jobs-mini jobs-mini-error";
      text.textContent = t("mini.error");
      bar.hidden = true;
      return;
    }
    if (!jobsData) { text.textContent = ""; bar.hidden = true; return; }
    var summary = L.jobsSummary(jobsData);
    var parts = [];
    if (summary.running) parts.push(t("mini.running", { n: summary.running }));
    if (summary.waiting) parts.push(t("mini.waiting", { n: summary.waiting }));
    if (summary.failed) parts.push(t("mini.failed", { n: summary.failed }));
    text.textContent = parts.length ? parts.join(" \u00b7 ") : t("mini.none");
    box.className = "jobs-mini" + (summary.running || summary.waiting ? " jobs-mini-busy" : "")
      + (summary.failed ? " jobs-mini-has-failed" : "");
    bar.hidden = summary.progress === null;
    if (summary.progress !== null) {
      bar.value = summary.progress;
      bar.setAttribute("aria-label", t("jobs.progress", { n: summary.progress }));
    }
  }

  function startJobPolling() {
    pollJobs();
    window.setInterval(function () {
      if (document.visibilityState !== "hidden") pollJobs();
    }, JOBS_POLL_MS);
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") pollJobs();
    });
  }

  /* ---------------------------------------------------------------- subscriptions (#27) */

  var SUBS_POLL_MS = 30000;
  var subsData = null;
  var subsLoading = false;
  var subsLoadFailed = false;
  var subsBusy = {};          // id -> "poll" | "remove" while a request runs
  var subsConfirm = {};       // id -> true after the first click on Remove
  var subsMessages = {};      // id -> {text, ok} shown under the row

  /* Channels and podcasts share one list; the kind says which API a row belongs to. */
  function subKey(sub) { return sub.kind + ":" + sub.id; }
  var SUB_PATHS = { podcast: "/api/podcasts/", mediathek: "/api/mediathek/", playlist: "/api/playlist-subscriptions/" };
  function subPath(sub) { return (SUB_PATHS[sub.kind] || "/api/subscriptions/") + sub.id; }
  function subName(sub) {
    if (sub.kind === "mediathek") return sub.topic + (sub.broadcaster ? " \u00b7 " + sub.broadcaster : "");
    if (sub.kind === "playlist") return sub.title;   // #156
    return sub.kind === "podcast" ? sub.title : sub.channel_name;
  }

  function getJson(path) {
    return api(path, { credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function (response) {
        if (!response.ok) throw new Error("status " + response.status);
        return response.json();
      });
  }

  function loadSubs() {
    if (subsLoading) return;
    subsLoading = true;
    Promise.all([getJson("/api/subscriptions"), getJson("/api/podcasts"), getJson("/api/mediathek"),
      getJson("/api/playlist-subscriptions"), loadDefaults()])
      .then(function (answers) {
        var channels = answers[0].subscriptions.map(function (sub) { sub.kind = "channel"; return sub; });
        var podcasts = answers[1].podcasts;   // these carry kind: "podcast" already
        var programmes = answers[2].mediathek;   // ... and these kind: "mediathek" (#154)
        var playlists = answers[3].playlist_subscriptions;   // ... and these kind: "playlist" (#156)
        subsData = channels.concat(podcasts, programmes, playlists).sort(function (a, b) {
          return subName(a).toLowerCase().localeCompare(subName(b).toLowerCase());
        });
        subsLoadFailed = false;
      })
      .catch(function () { subsLoadFailed = true; })
      .then(function () { subsLoading = false; renderSubs(); renderServerDefaults(); renderExperimentalDefaults(); });
  }

  function subsRequest(method, path, body) { return request(method, path, body); }

  function failureText(reply, fallbackKey) {
    var kind = reply.data && reply.data.kind;
    var known = kind && t("kind." + kind) !== "kind." + kind;
    var detail = reply.data && typeof reply.data.detail === "string" ? reply.data.detail : "";
    return t(fallbackKey) + (known ? " " + t("kind." + kind) : detail ? " " + detail : "");
  }

  // "skipped: 3" with the newest few listed: live streams, premieres and Shorts the poller left
  // out on purpose (not jobs, not failures).
  function skippedDetails(skipped) {
    var details = document.createElement("details");
    details.className = "skipped";
    var summary = document.createElement("summary");
    summary.textContent = t("subs.skipped", { n: skipped.count });
    details.appendChild(summary);
    var list = document.createElement("ul");
    skipped.recent.forEach(function (item) {
      var entry = document.createElement("li");
      var reason = t("subs.skip." + item.reason);
      entry.textContent = (item.title || item.video_id) + " \u00b7 " + reason;
      list.appendChild(entry);
    });
    if (skipped.count > skipped.recent.length) {
      var more = document.createElement("li");
      more.textContent = t("subs.skipped_more", { n: skipped.count - skipped.recent.length });
      list.appendChild(more);
    }
    details.appendChild(list);
    var why = document.createElement("p");
    why.className = "job-meta";
    why.textContent = t("subs.skipped_why");
    details.appendChild(why);
    return details;
  }

  /* The resolution of a channel subscription (#65): what new videos use, or the server default.
     Everyone who follows it sees the value; only an account with the resolution right gets a
     working dropdown (a subscription is shared, so the value applies to all followers). */
  function resolutionLabel(value) {
    if (value === null || value === undefined) return t("subs.resolution_default");
    if (value === 0) return t("yt.resolution_best");
    var key = "yt.resolution_" + value;
    var label = t(key);
    return label === key ? value + "p" : label;
  }

  /* The logo of a subscription (#133): the picture the app stored, or the same circle with the
     first letter of the name. `sub.logo` says whether a stored file exists. The browser never
     asks YouTube or the podcast host: the picture comes from this app's own route. */
  function subLogo(sub) {
    var name = (subName(sub) || "").trim();
    function fallback() {
      var circle = document.createElement("span");
      circle.className = "sub-logo sub-logo-fallback";
      circle.setAttribute("aria-hidden", "true");
      circle.textContent = (Array.from(name)[0] || "?").toUpperCase();
      return circle;
    }
    if (!sub.logo) return fallback();
    var image = document.createElement("img");
    image.className = "sub-logo";
    image.src = subPath(sub) + "/logo";
    image.alt = "";
    image.width = 112;
    image.height = 112;
    image.addEventListener("error", function () {
      if (image.parentNode) image.parentNode.replaceChild(fallback(), image);
    });
    return image;
  }

  /* Loading a channel's whole back catalogue (#137). The panel (counting, the question, an error)
     is kept here, not in the row, because the list is rebuilt every few seconds. */
  var subsCatalogue = {};

  function pausedUntilText(iso) {
    var when = iso ? new Date(iso) : null;
    if (!when || isNaN(when.getTime())) return "";
    return when.toLocaleTimeString(lang === "de" ? "de-DE" : "en-GB", { hour: "2-digit", minute: "2-digit" });
  }

  function catalogueRunText(run, kind) {
    var text = t(L.backcatalogKey(run, kind), {
      done: run.done, total: run.total, when: pausedUntilText(run.paused_until)
    });
    return run.failed ? text + t("subs.bc_failed_count", { n: run.failed }) : text;
  }

  /* The question of "load all" for a Mediathek programme: how many episodes, no size estimate (the
     Mediathek does not tell), and the filters' and the baseline's share of what is left out. */
  function programmePanelText(d) {
    if (!d.count) return [t(L.catalogueKey("nothing", "mediathek"))];
    var lines = [t(L.catalogueKey("ask", "mediathek"), { n: d.count }), t(L.catalogueKey("wait", "mediathek"))];
    var left = 0;
    Object.keys(d.skipped || {}).forEach(function (reason) { left += d.skipped[reason] || 0; });
    if (left || d.known) lines.push(t(L.catalogueKey("skipped", "mediathek"), { n: left, known: d.known || 0 }));
    return lines;
  }

  function cataloguePanelText(panel, kind) {
    if (panel.state === "counting") return [t(L.catalogueKey("counting", kind))];
    if (panel.state === "error") return [panel.reply ? failureText(panel.reply, panel.key) : t(panel.key) + " " + t("result.network")];
    var d = panel.data;
    if (kind === "mediathek") return programmePanelText(d);
    if (!d.count) return [t(L.catalogueKey("nothing", kind))];
    var size = "";
    if (d.estimate_bytes) {
      size = t(d.estimate_partial ? "subs.bc_size_min" : "subs.bc_size", { size: L.formatBytes(d.estimate_bytes, lang) });
    }
    var lines = [t("subs.bc_ask", { n: d.count, size: size, rate: L.formatBytes(d.rate_limit, lang) }), t("subs.bc_wait")];
    var left = (d.skipped.live || 0) + (d.skipped.premiere || 0) + (d.skipped.short || 0);
    if (left || d.known) lines.push(t("subs.bc_skipped", { n: left, known: d.known }));
    if (d.free_bytes != null && d.estimate_bytes && d.estimate_bytes > d.free_bytes * 0.8) {
      lines.push(t("subs.bc_free", { size: L.formatBytes(d.free_bytes, lang) }));
    }
    return lines;
  }

  function appendCatalogueText(li, sub, rowKey) {
    if (sub.backcatalog) {
      var line = document.createElement("div");
      line.className = "job-meta";
      line.textContent = catalogueRunText(sub.backcatalog, sub.kind);
      line.dataset.backcatalog = sub.backcatalog.status;
      li.appendChild(line);
    }
    var panel = subsCatalogue[rowKey];
    if (panel) {
      cataloguePanelText(panel, sub.kind).forEach(function (text) {
        var note = document.createElement("p");
        note.className = panel.state === "error" ? "job-error" : "job-note";
        note.textContent = text;
        li.appendChild(note);
      });
    }
    if (subsConfirm[rowKey + ":bc"]) {
      var ask = document.createElement("p");
      ask.className = "job-note";
      ask.textContent = t(L.catalogueKey("cancel_note", sub.kind));
      li.appendChild(ask);
    }
  }

  function catalogueButton(action, label, danger, handler, busy) {
    var button = document.createElement("button");
    button.type = "button";
    button.setAttribute("data-backcatalog-action", action);
    button.className = "ghost small" + (danger ? " danger" : "");
    button.disabled = !!busy;
    button.textContent = label;
    button.addEventListener("click", handler);
    return button;
  }

  function catalogueButtons(sub, rowKey, busy) {
    var panel = subsCatalogue[rowKey];
    if (panel && panel.state === "counting") return [];
    if (panel && panel.state === "ready" && panel.data.count) {
      return [
        catalogueButton("start", t("subs.bc_start"), false, function () { catalogueStart(sub); }, busy),
        catalogueButton("not-now", t("subs.bc_not_now"), false, function () { delete subsCatalogue[rowKey]; renderSubs(); }, busy)
      ];
    }
    if (panel) {
      return [catalogueButton("close", t("subs.bc_close"), false, function () { delete subsCatalogue[rowKey]; renderSubs(); }, busy)];
    }
    var run = sub.backcatalog;
    if (L.backcatalogActive(run)) {
      var paused = run.status === "paused";
      return [
        catalogueButton(paused ? "continue" : "pause", t(paused ? "subs.bc_continue" : "subs.bc_pause"), false,
          function () { catalogueControl(sub, paused ? "continue" : "pause"); }, busy),
        catalogueButton("cancel", t(subsConfirm[rowKey + ":bc"] ? "subs.bc_cancel_confirm" : L.catalogueKey("cancel", sub.kind)), true,
          function () { catalogueCancel(sub); }, busy)
      ];
    }
    return [catalogueButton("load", t(L.catalogueKey("load", sub.kind)), false, function () { cataloguePreview(sub); }, busy)];
  }

  function cataloguePreview(sub) {
    var key = subKey(sub);
    subsCatalogue[key] = { state: "counting" };
    renderSubs();
    subsRequest("POST", subPath(sub) + "/backcatalog/preview").then(function (reply) {
      subsCatalogue[key] = reply.status === 200
        ? { state: "ready", data: reply.data }
        : { state: "error", key: L.catalogueKey("failed", sub.kind), reply: reply };
    }).catch(function () {
      subsCatalogue[key] = { state: "error", key: L.catalogueKey("failed", sub.kind) };
    }).then(renderSubs);
  }

  function catalogueStart(sub) {
    var key = subKey(sub);
    subsBusy[key] = "bc";
    renderSubs();
    subsRequest("POST", subPath(sub) + "/backcatalog").then(function (reply) {
      if (reply.status === 201) delete subsCatalogue[key];
      else subsCatalogue[key] = { state: "error", key: "subs.bc_start_failed", reply: reply };
    }).catch(function () {
      subsCatalogue[key] = { state: "error", key: "subs.bc_start_failed" };
    }).then(function () { delete subsBusy[key]; loadSubs(); renderSubs(); });
  }

  function catalogueControl(sub, action) {
    var key = subKey(sub);
    subsBusy[key] = "bc";
    renderSubs();
    subsRequest("POST", subPath(sub) + "/backcatalog/" + action).then(function (reply) {
      if (reply.status !== 200) subsCatalogue[key] = { state: "error", key: "subs.bc_action_failed", reply: reply };
    }).catch(function () {
      subsCatalogue[key] = { state: "error", key: "subs.bc_action_failed" };
    }).then(function () { delete subsBusy[key]; loadSubs(); renderSubs(); });
  }

  /* Two clicks, like "Remove": the first asks "Really cancel?", the second cancels. */
  function catalogueCancel(sub) {
    var key = subKey(sub);
    var asked = key + ":bc";
    if (!subsConfirm[asked]) {
      subsConfirm[asked] = true;
      renderSubs();
      window.setTimeout(function () {
        if (subsConfirm[asked]) { delete subsConfirm[asked]; renderSubs(); }
      }, 5000);
      return;
    }
    delete subsConfirm[asked];
    catalogueControl(sub, "cancel");
  }

  /* ---- Mediathek subscriptions on the subscriptions page (#154) */

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  var mtEpisodes = {};   // subscription id -> the answer of GET /api/mediathek/{id}/episodes (or "failed")
  var mtOpen = {};       // subscription id -> true while its episode list is open

  /* A time that lies ahead ("next check"), short and in the page's language. */
  function futureText(iso) {
    var when = new Date(iso);
    if (isNaN(when.getTime())) return "";
    return when.toLocaleString(lang === "de" ? "de-DE" : "en-GB", { dateStyle: "short", timeStyle: "short" });
  }

  function mediathekMeta(sub) {
    var parts = [sub.last_checked ? t("subs.checked", { when: timeText(sub.last_checked) }) : t("subs.never")];
    if (sub.poll_minutes === 0 || sub.enabled === false) parts.push(t("subs.mt_paused"));
    else if (sub.next_check) parts.push(t("subs.mt_next", { when: futureText(sub.next_check) }));
    parts.push(t("subs.mt_quality", { value: t("mt.quality." + (sub.quality || "hd")) }));
    return parts.join(" \u00b7 ");
  }

  function mediathekEpisodeLine(item) {
    var number = item.season != null && item.episode != null
      ? "S" + String(item.season).padStart(2, "0") + "E" + String(item.episode).padStart(item.season >= 1900 ? 4 : 2, "0") + " \u00b7 " : "";
    return number + item.title + " \u00b7 " + t("mt.state." + item.state);
  }

  function fillMediathekEpisodes(list, answer) {
    list.textContent = "";
    if (answer === "failed") { list.appendChild(el("li", "job-error", t("subs.mt_episodes_failed"))); return; }
    if (!answer) return;
    if (!answer.episodes.length) { list.appendChild(el("li", "job-meta", t("subs.mt_episodes_none"))); return; }
    answer.episodes.forEach(function (item) { list.appendChild(el("li", null, mediathekEpisodeLine(item))); });
    var all = L.mediathekTaken(answer.counts);   // what the toggle's number says; the list shows the newest of them
    if (all > answer.episodes.length) {
      list.appendChild(el("li", "job-meta", t("subs.mt_episodes_newest", { shown: answer.episodes.length, n: all })));
    }
  }

  function mediathekExtras(li, sub) {
    var gone = sub.episodes && sub.episodes.gone ? sub.episodes.gone : 0;
    if (gone > 0) li.appendChild(el("p", "job-error mt-gone", t(gone === 1 ? "subs.mt_gone_one" : "subs.mt_gone", { n: gone })));
    var skipped = L.mediathekSkipped(sub.skipped_by);
    if (skipped.length) {
      var what = skipped.map(function (pair) { return t("mt.reason." + pair[0]) + " " + pair[1]; }).join(", ");
      li.appendChild(el("div", "job-meta", t("subs.mt_skipped", { what: what })));
    }
    var taken = L.mediathekTaken(sub.episodes);
    if (!taken) return;
    var details = el("details", "skipped mt-episodes");
    details.id = "mt-episodes-" + sub.id;
    details.open = !!mtOpen[sub.id];
    details.appendChild(el("summary", null, t("subs.mt_episodes", { n: taken })));
    var list = el("ul");
    details.appendChild(list);
    fillMediathekEpisodes(list, mtEpisodes[sub.id]);
    details.addEventListener("toggle", function () {
      mtOpen[sub.id] = details.open;
      if (!details.open || mtEpisodes[sub.id]) return;
      subsRequest("GET", "/api/mediathek/" + sub.id + "/episodes?limit=30").then(function (reply) {
        mtEpisodes[sub.id] = reply.status === 200 ? reply.data : "failed";
        fillMediathekEpisodes(list, mtEpisodes[sub.id]);
      }).catch(function () { mtEpisodes[sub.id] = "failed"; fillMediathekEpisodes(list, "failed"); });
    });
    li.appendChild(details);
  }

  function openMediathekSettings(sub, openerId) {
    if (!mediathek) return;
    mediathek.openSettings(sub, openerId ? $(openerId) : null, function (text) {
      subsMessages[subKey(sub)] = { ok: true, text: function () { return text; } };
      delete mtEpisodes[sub.id];
      loadSubs();
    });
  }

  /* The small line of a playlist's row (#156): Videos or Music, the last check, the resolution of a
     video subscription, what the poller has seen. */
  function playlistMeta(sub, checked) {
    var parts = [t(sub.target === "music" ? "subs.target_playlist_music" : "subs.target_playlist_video"), checked];
    if (sub.source === "spotify") parts.unshift(t("subs.spotify"));
    if (sub.target !== "music") parts.push(t("subs.resolution_meta", { value: resolutionLabel(sub.max_height) }));
    var counts = sub.counts || {};
    var seen = t("subs.playlist_counts", { known: counts.known || 0, queued: counts.queued || 0 });
    if (counts.absent) seen += t("subs.playlist_counts_absent", { absent: counts.absent });
    parts.push(seen);
    return parts.join(" \u00b7 ");
  }

  function subRow(sub) {
    var li = document.createElement("li");
    // A Mediathek row grows tall with its episode list: its logo sits at the top, not in the middle.
    li.className = "job sub-row" + (sub.kind === "mediathek" ? " sub-row-top" : "") + (sub.last_error ? " job-failed" : "");

    var name = document.createElement("span");
    name.className = "job-name";
    name.textContent = subName(sub);
    li.appendChild(name);

    var meta = document.createElement("div");
    meta.className = "job-meta";
    var usual = sub.kind === "mediathek" ? "" : sub.smart && sub.smart.regular ? L.slotsText(sub.smart.slots, lang) : "";
    var metaText = usual
      ? (sub.last_checked
        ? t("subs.usually_checked", { slots: usual, when: timeText(sub.last_checked) })
        : t("subs.usually_never", { slots: usual }))
      : (sub.last_checked
        ? t("subs.checked", { when: timeText(sub.last_checked) })
        : t("subs.never"));
    if (sub.kind === "mediathek") {
      metaText = mediathekMeta(sub);
    } else if (sub.kind === "playlist") {
      metaText = playlistMeta(sub, metaText);
    } else if (sub.target === "podcast") {
      metaText = t(sub.audio_only ? "subs.target_audio" : "subs.target_podcast") + " \u00b7 " + metaText;
    }
    if (sub.kind === "channel") {
      metaText += " \u00b7 " + t("subs.resolution_meta", { value: resolutionLabel(sub.max_height) });
      if (sub.sponsorblock) metaText += " \u00b7 " + t("sb.meta", { value: t("sb.mode." + sub.sponsorblock) });
    }
    if (sub.kind === "channel" || sub.kind === "podcast") metaText += " \u00b7 " + t("subs.schedule_meta", { value: scheduleSummary(sub) });
    meta.textContent = metaText;
    li.appendChild(meta);
    var others = (sub.follower_count || 0) - (sub.following ? 1 : 0);
    if (sub.followers && sub.followers.length) {   // an admin sees who follows
      var who = document.createElement("div");
      who.className = "job-meta";
      who.textContent = t("subs.followers", { names: sub.followers.join(", ") });
      li.appendChild(who);
    } else if (others > 0) {
      var shared = document.createElement("div");
      shared.className = "job-meta";
      shared.textContent = t("subs.shared_note", { n: others });
      li.appendChild(shared);
    }

    if (sub.last_error) {
      var problem = document.createElement("p");
      problem.className = "job-error";
      problem.textContent = sub.last_error;
      li.appendChild(problem);
    }
    if (sub.skipped && sub.skipped.count > 0) li.appendChild(skippedDetails(sub.skipped));
    var rowKey = subKey(sub);
    if (sub.kind === "mediathek") mediathekExtras(li, sub);
    if (sub.kind !== "podcast") appendCatalogueText(li, sub, rowKey);
    if (subsMessages[rowKey]) {
      var note = document.createElement("p");
      note.className = subsMessages[rowKey].ok ? "job-note" : "job-error";
      note.textContent = subsMessages[rowKey].text();
      li.appendChild(note);
    }

    var buttons = document.createElement("div");
    buttons.className = "row-actions";
    var busy = subsBusy[rowKey];
    var poll = document.createElement("button");
    poll.type = "button";
    poll.className = "ghost small";
    poll.disabled = !!busy;
    poll.textContent = t(busy === "poll" ? "subs.polling" : "subs.poll");
    poll.addEventListener("click", function () { pollSub(sub); });
    var remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ghost small danger";
    remove.disabled = !!busy;
    remove.textContent = t(subsConfirm[rowKey] ? "subs.confirm" : "subs.remove");
    remove.addEventListener("click", function () { removeSub(sub); });
    var settings = document.createElement("button");
    settings.type = "button";
    settings.id = "subs-settings-" + sub.kind + "-" + sub.id;
    settings.className = "ghost small";
    settings.disabled = !!busy;
    settings.setAttribute("aria-haspopup", "dialog");
    settings.textContent = t("subs.settings");
    settings.addEventListener("click", function () { openSettings(sub, settings.id); });
    buttons.appendChild(poll);
    if (searchPage && sub.kind !== "mediathek" && sub.source !== "spotify") {
      var all = document.createElement("button");
      all.type = "button";
      all.id = "subs-all-" + sub.kind + "-" + sub.id;
      all.className = "ghost small";
      all.disabled = !!busy;
      all.setAttribute("aria-haspopup", "dialog");
      all.textContent = t(sub.kind === "podcast" ? "popup.all_episodes" : "popup.all_videos_row");
      all.addEventListener("click", function () { openSubscriptionPopup(sub, all); });
      buttons.appendChild(all);
    }
    if (sub.kind !== "podcast" && sub.source !== "spotify") {   // a Spotify playlist has no YouTube listing (#162)
      catalogueButtons(sub, rowKey, busy).forEach(function (button) { buttons.appendChild(button); });
    }
    if (sub.kind !== "playlist") buttons.appendChild(settings);   // a playlist has none: remove and subscribe again (#156)
    buttons.appendChild(remove);
    if (auth && auth.isAdmin() && others > 0) {   // ends it for the others too
      var everyone = document.createElement("button");
      everyone.type = "button";
      everyone.className = "ghost small danger";
      everyone.disabled = !!busy;
      everyone.textContent = t(subsConfirm[rowKey + ":all"] ? "subs.confirm_all" : "subs.remove_all");
      everyone.addEventListener("click", function () { removeSub(sub, true); });
      buttons.appendChild(everyone);
    }
    li.appendChild(buttons);
    // The row is two columns: the circle in its own column (as tall as the row lets it be) and
    // everything else stacked on the right (#133).
    var body = document.createElement("div");
    body.className = "sub-body";
    while (li.firstChild) body.appendChild(li.firstChild);
    li.appendChild(subLogo(sub));
    li.appendChild(body);
    return li;
  }

  function fillSubs(listId, items) {
    var list = $(listId);
    list.textContent = "";
    items.forEach(function (sub) { list.appendChild(subRow(sub)); });
  }

  function renderSubs() {
    $("subs-load-error").textContent = subsLoadFailed ? t("subs.load_error") : "";
    if (!subsData) {
      $("subs-empty").hidden = true;
      $("subs-youtube-group").hidden = true;
      $("subs-podcast-group").hidden = true;
      $("subs-mediathek-group").hidden = true;
      $("subs-playlist-group").hidden = true;
      return;
    }
    var channels = subsData.filter(function (sub) { return sub.kind === "channel"; });
    var podcasts = subsData.filter(function (sub) { return sub.kind === "podcast"; });
    var programmes = subsData.filter(function (sub) { return sub.kind === "mediathek"; });
    var playlists = subsData.filter(function (sub) { return sub.kind === "playlist"; });
    // The rows are rebuilt on every refresh: a focused button of the list keeps the focus.
    var focused = document.activeElement && /^subs-/.test(document.activeElement.id || "")
      ? document.activeElement.id : "";
    fillSubs("subs-youtube-list", channels);
    fillSubs("subs-podcast-list", podcasts);
    fillSubs("subs-playlist-list", playlists);
    fillSubs("subs-mediathek-list", programmes);
    var again = focused ? $(focused) : null;
    if (again && again !== document.activeElement && typeof again.focus === "function") again.focus();
    $("subs-youtube-group").hidden = channels.length === 0;
    $("subs-podcast-group").hidden = podcasts.length === 0;
    $("subs-playlist-group").hidden = playlists.length === 0;
    $("subs-mediathek-group").hidden = programmes.length === 0;
    $("subs-empty").hidden = subsData.length > 0;
  }

  function pollSub(sub) {
    var key = subKey(sub);
    subsBusy[key] = "poll";
    delete subsConfirm[key];
    delete subsMessages[key];
    renderSubs();
    subsRequest("POST", subPath(sub) + "/poll").then(function (reply) {
      if (reply.status === 200) {
        var n = reply.data.queued || 0;
        subsMessages[key] = { ok: true, text: function () { return n ? t("subs.polled", { n: n }) : t("subs.polled_none"); } };
        if (n) pollJobs();
      } else {
        subsMessages[key] = { ok: false, text: function () { return failureText(reply, "subs.poll_failed"); } };
      }
    }).catch(function () {
      subsMessages[key] = { ok: false, text: function () { return t("subs.poll_failed") + " " + t("result.network"); } };
    }).then(function () { delete subsBusy[key]; loadSubs(); renderSubs(); });
  }

  /* Two clicks: the first asks "Really remove?", the second does it; the question lapses. */
  function removeSub(sub, everyone) {
    var key = subKey(sub);
    var asked = everyone ? key + ":all" : key;
    if (!subsConfirm[asked]) {
      subsConfirm[asked] = true;
      renderSubs();
      window.setTimeout(function () {
        if (subsConfirm[asked]) { delete subsConfirm[asked]; renderSubs(); }
      }, 5000);
      return;
    }
    delete subsConfirm[asked];
    subsBusy[key] = "remove";
    renderSubs();
    subsRequest("DELETE", subPath(sub) + (everyone ? "?everyone=1" : "")).then(function (reply) {
      delete subsBusy[key];
      if (reply.status === 204 || reply.status === 404) {
        delete subsMessages[key];
        $("subs-result").textContent = t("subs.removed_note");
        $("subs-result").className = "result ok";
      } else {
        subsMessages[key] = { ok: false, text: function () { return failureText(reply, "subs.remove_failed"); } };
      }
    }).catch(function () {
      delete subsBusy[key];
      subsMessages[key] = { ok: false, text: function () { return t("subs.remove_failed") + " " + t("result.network"); } };
    }).then(function () { loadSubs(); renderSubs(); });
  }

  function startSubs() {
    loadSubs();
    window.setInterval(function () {
      if (document.visibilityState !== "hidden") loadSubs();
    }, SUBS_POLL_MS);
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") loadSubs();
    });
  }

  /* ---------------------------------------------------------------- subscription settings (#79) */

  /* The Settings window of a subscription (resolution, check interval, check time) and the admin's
     server-wide defaults share one set of controls. "Server default" is a real choice: the value
     is null on the wire and follows whatever the admin set (or .env says) at the time. */
  var PRESET_MINUTES = [15, 30, 60, 120, 180, 360, 720, 1440];
  var MINUTES_MAX = 1440;
  var defaultsData = null;       // GET /api/settings/defaults: what "server default" means now

  function loadDefaults() {
    return getJson("/api/settings/defaults").then(function (data) {
      defaultsData = data;
      return data;
    }).catch(function () { return null; });
  }

  function minMinutes(kind) {
    var min = defaultsData && defaultsData.limits && defaultsData.limits.min_minutes
      ? defaultsData.limits.min_minutes[kind === "podcast" ? "podcast" : "channel"] : 0;
    return min || (kind === "podcast" ? 30 : 15);
  }

  function intervalText(minutes) {
    if (minutes === 0) return t("sched.paused");
    var amount = minutes % 60 === 0 ? t("sched.hours", { n: minutes / 60 }) : t("sched.minutes", { n: minutes });
    return t("sched.every", { interval: amount });
  }

  function scheduleText(minutes, at) {
    var text = intervalText(minutes);
    return at && minutes !== 0 ? text + " · " + t("sched.from", { time: at }) : text;
  }

  /* The server's interval and start time for a kind of subscription, or null before they are known. */
  function defaultSchedule(kind) {
    if (!defaultsData) return null;
    var prefix = kind === "podcast" ? "podcast" : "subscription";
    return { minutes: defaultsData[prefix + "_poll_minutes"], at: defaultsData[prefix + "_poll_at"] || null };
  }

  /* The server-wide check mode: "smart" until an admin changes it (#80). */
  function defaultMode() {
    return defaultsData && defaultsData.poll_mode === "fixed" ? "fixed" : "smart";
  }

  function heightText(value) { return value === 0 ? t("yt.resolution_best") : value + "p"; }

  /* The row's summary: what this subscription uses, and that it follows the server if it does. */
  function scheduleSummary(sub) {
    var kind = sub.kind === "podcast" ? "podcast" : "channel";
    var smart = sub.smart || {};
    if ((smart.mode || sub.poll_mode || defaultMode()) === "smart" && sub.poll_minutes !== 0) {
      if (smart.regular) return t("sched.smart_on");
      var fallback = scheduleSummaryFixed(sub, kind);
      return t("sched.smart_learning", { fallback: fallback });
    }
    return scheduleSummaryFixed(sub, kind);
  }

  function scheduleSummaryFixed(sub, kind) {
    var base = defaultSchedule(kind);
    var minutes = sub.poll_minutes == null ? (base ? base.minutes : null) : sub.poll_minutes;
    var at = sub.poll_at == null ? (base ? base.at : null) : (sub.poll_at || null);
    var follows = sub.poll_minutes == null && sub.poll_at == null;
    if (minutes === null) return t("sched.default_unknown");
    var text = scheduleText(minutes, at);
    return follows ? t("sched.default_is", { value: text }) : text;
  }

  function optionEl(value, label) {
    var option = document.createElement("option");
    option.value = value;
    option.textContent = label;
    return option;
  }

  function fieldRow(labelKey, forId) {
    var row = document.createElement("div");
    row.className = "row";
    var label = document.createElement("label");
    label.className = "field";
    label.setAttribute("for", forId);
    label.dataset.i18n = labelKey;
    label.textContent = t(labelKey);
    row.appendChild(label);
    return row;
  }

  /* The interval and check-time controls inside `container`. `server` = the admin's defaults (no
     "server default" choice: empty means the initial .env value). Returns {fill, read, relabel,
     disable}. read() gives {ok, poll_minutes, poll_at} or {ok: false, error, vars}. */
  function scheduleControls(container, prefix, kind, server, showMode) {
    container.textContent = "";
    var intervalId = prefix + "-interval";
    var minutesId = prefix + "-minutes";
    var modeId = prefix + "-at-mode";
    var atId = prefix + "-at";

    var modeRow = fieldRow(server ? "sd.mode" : "sched.mode", prefix + "-mode");
    var modeSelect = document.createElement("select");
    modeSelect.id = prefix + "-mode";
    modeRow.appendChild(modeSelect);
    var modeNote = document.createElement("p");
    modeNote.className = "note";
    modeNote.id = prefix + "-mode-note";

    var intervalRow = fieldRow("sched.interval", intervalId);
    var interval = document.createElement("select");
    interval.id = intervalId;
    var minutes = document.createElement("input");
    minutes.id = minutesId;
    minutes.type = "number";
    minutes.step = "1";
    minutes.hidden = true;
    minutes.setAttribute("aria-label", t("sched.minutes_label"));
    intervalRow.appendChild(interval);
    intervalRow.appendChild(minutes);

    var atRow = fieldRow("sched.at", modeId);
    var mode = document.createElement("select");
    mode.id = modeId;
    var at = document.createElement("input");
    at.id = atId;
    at.type = "time";
    at.hidden = true;
    at.setAttribute("aria-label", t("sched.at"));
    atRow.appendChild(mode);
    atRow.appendChild(at);

    var paused = document.createElement("p");
    paused.className = "note";
    paused.id = prefix + "-paused-note";
    paused.hidden = true;
    modeRow.hidden = showMode === false;   // the admin's panel has one mode for both kinds
    modeNote.hidden = showMode === false;
    container.appendChild(modeRow);
    container.appendChild(modeNote);
    container.appendChild(intervalRow);
    container.appendChild(atRow);
    container.appendChild(paused);

    function defaultLabel() {
      var base = defaultSchedule(kind);
      return base ? t("sched.default_is", { value: scheduleText(base.minutes, base.at) }) : t("sched.default_unknown");
    }

    function show() {
      minutes.hidden = interval.value !== "custom";
      at.hidden = mode.value !== "time";
      paused.hidden = interval.value !== "0";
      var effective = modeSelect.value || defaultMode();
      modeNote.textContent = effective === "smart" ? t("sched.smart_note") : "";
    }

    function relabel() {
      var keepInterval = interval.value;
      var keepMode = mode.value;
      var keepCheckMode = modeSelect.value;
      modeSelect.textContent = "";
      if (!server) {
        modeSelect.appendChild(optionEl("", t("sched.default_is", { value: t("sched.mode_short." + defaultMode()) })));
      }
      modeSelect.appendChild(optionEl("smart", t("sched.mode_smart")));
      modeSelect.appendChild(optionEl("fixed", t("sched.mode_fixed")));
      modeSelect.value = keepCheckMode;
      interval.textContent = "";
      interval.appendChild(optionEl("", server ? t("sched.initial") : defaultLabel()));
      interval.appendChild(optionEl("0", t("sched.paused_option")));
      PRESET_MINUTES.forEach(function (n) {
        if (n >= minMinutes(kind)) interval.appendChild(optionEl(String(n), intervalText(n)));
      });
      interval.appendChild(optionEl("custom", t("sched.custom")));
      interval.value = keepInterval;
      mode.textContent = "";
      if (!server) {
        var base = defaultSchedule(kind);
        mode.appendChild(optionEl("", t("sched.default_is", {
          value: base && base.at ? t("sched.from", { time: base.at }) : t("sched.at_none_short"),
        })));
      }
      mode.appendChild(optionEl("none", t("sched.at_none")));
      mode.appendChild(optionEl("time", t("sched.at_time")));
      mode.value = keepMode;
      minutes.min = String(minMinutes(kind));
      minutes.max = String(MINUTES_MAX);
      paused.textContent = t("sched.paused_note");
      show();
    }
    ["change", "input"].forEach(function (type) {
      interval.addEventListener(type, show);
      mode.addEventListener(type, show);
      modeSelect.addEventListener(type, show);
    });

    function fill(ownMinutes, ownAt, ownMode) {
      modeSelect.value = ownMode || (server ? defaultMode() : "");
      var inPresets = ownMinutes === 0
        || (PRESET_MINUTES.indexOf(ownMinutes) >= 0 && ownMinutes >= minMinutes(kind));
      if (ownMinutes == null) interval.value = "";
      else if (inPresets) interval.value = String(ownMinutes);
      else interval.value = "custom";
      minutes.value = ownMinutes != null && !inPresets ? String(ownMinutes) : "";
      if (server) mode.value = ownAt ? "time" : "none";
      else mode.value = ownAt == null ? "" : (ownAt === "" ? "none" : "time");
      at.value = ownAt || "";
      show();
    }

    function read() {
      var wire = null;
      if (interval.value === "custom") {
        var typed = String(minutes.value).trim();
        var n = Number(typed);
        if (!/^\d+$/.test(typed) || n < minMinutes(kind) || n > MINUTES_MAX) {
          return { ok: false, error: "sched.err_minutes", vars: { min: minMinutes(kind), max: MINUTES_MAX } };
        }
        wire = n;
      } else if (interval.value !== "") {
        wire = Number(interval.value);
      }
      var time = null;
      if (mode.value === "time") {
        if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(String(at.value))) return { ok: false, error: "sched.err_time", vars: {} };
        time = String(at.value);
      } else if (mode.value === "none") {
        time = server ? null : "";
      }
      return { ok: true, poll_minutes: wire, poll_at: time, poll_mode: modeSelect.value || null };
    }

    function disable(off) {
      [modeSelect, interval, minutes, mode, at].forEach(function (control) { control.disabled = off; });
    }

    relabel();
    return { fill: fill, read: read, relabel: relabel, disable: disable, first: interval };
  }

  /* ---- the Settings window of one subscription */

  var settingsFor = null;        // the subscription the open window belongs to
  var settingsOpener = "";       // id of the button that opened it (focus goes back there)
  var settingsControls = null;
  var settingsBusy = false;

  function settingsKind() { return settingsFor && settingsFor.kind === "podcast" ? "podcast" : "channel"; }
  function mayChangeSettings() { return !auth || auth.canChooseResolution(); }

  function fillSettingsResolution() {
    var shown = defaultsData && defaultsData.max_height != null ? heightText(defaultsData.max_height) : "";
    fillResolutionSelect($("sub-settings-resolution"),
      shown ? t("sched.default_is", { value: shown }) : t("subs.resolution_default"));
  }

  function settingsError(text) {
    $("sub-settings-error").textContent = text;
  }

  /* What the smart mode has learned about a subscription: the usual times and the next intensive
     check, or that there is not enough yet (#80). A fixed subscription runs no intensive check,
     so its next window is not announced. */
  function learnedText(sub) {
    var smart = sub && sub.smart;
    if (!smart || !smart.regular) return t("sched.learned_none");
    var text = t("sched.learned_pattern", { slots: L.slotsText(smart.slots, lang) });
    var next = smart.mode === "fixed" ? null : smart.next_window;
    if (next && next.active) return text + " " + t("sched.learned_now");
    var when = next ? L.whenText(next.start, defaultsData && defaultsData.timezone, lang) : "";
    return when ? text + " " + t("sched.learned_next", { when: when }) : text;
  }

  function renderSettings() {
    if (!settingsFor) return;
    var channel = settingsKind() === "channel";
    var may = mayChangeSettings();
    $("sub-settings-title").textContent = t("sched.title", { name: subName(settingsFor) });
    $("sub-settings-resolution-row").hidden = !channel;
    $("sub-settings-sponsorblock-row").hidden = !channel;
    if (channel) fillSettingsResolution();
    settingsControls.relabel();
    $("sub-settings-learned").textContent = learnedText(settingsFor);
    $("sub-settings-tz").textContent = defaultsData && defaultsData.timezone
      ? t("sched.tz", { zone: defaultsData.timezone }) : "";
    $("sub-settings-rule").textContent = t("sched.rule");
    $("sub-settings-readonly").hidden = may;
    $("sub-settings-save").hidden = !may;
    $("sub-settings-resolution").disabled = !may;
    $("sub-settings-sponsorblock").disabled = !may;
    settingsControls.disable(!may);
    $("sub-settings-save").disabled = settingsBusy;
  }

  function openSettings(sub, openerId) {
    if (sub.kind === "mediathek") { openMediathekSettings(sub, openerId); return; }
    if (settingsFor) return;   // one window at a time: a second click while one opens must not rebuild it
    settingsFor = sub;
    settingsOpener = openerId;
    settingsBusy = false;
    loadDefaults().then(function () {
      if (settingsFor !== sub) return;
      var dialog = $("sub-settings");
      if (dialog.open) return;   // already showing: never rebuild the controls under a user
      settingsControls = scheduleControls($("sub-settings-schedule"), "sub-settings", settingsKind(), false);
      if (settingsKind() === "channel") {
        fillSettingsResolution();
        $("sub-settings-resolution").value = sub.max_height == null ? "" : String(sub.max_height);
        fillSponsorSelect($("sub-settings-sponsorblock"), sbDefaultLabel());
        $("sub-settings-sponsorblock").value = sub.sponsorblock == null ? "" : sub.sponsorblock;
      }
      settingsControls.fill(
        sub.poll_minutes == null ? null : sub.poll_minutes,
        sub.poll_at == null ? null : sub.poll_at,
        sub.poll_mode || null);
      settingsError("");
      renderSettings();
      document.body.classList.add("modal-open");   // the page behind does not scroll
      Modal.open(dialog);   // Esc closes it, focus stays inside
      (settingsKind() === "channel" ? $("sub-settings-resolution") : settingsControls.first).focus();
    }).catch(function () {
      settingsFor = null;   // whatever went wrong: the next click must be able to try again
      settingsOpener = "";
    });
  }

  function closeSettings() {
    Modal.close($("sub-settings"));
    settingsClosed();   // at once: the browser's own "close" event comes later (and Esc has only that one)
  }

  /* Whatever closed it (Close, Cancel, Esc, a save): the page scrolls again and the focus goes back
     to the button that opened it (looked up again: the list is rebuilt while the window is open). */
  function settingsClosed() {
    // The "close" event of an earlier closing can arrive after the window was opened again, or
    // after closeSettings() has cleaned up already: neither may undo a newer open.
    if ($("sub-settings").open || !settingsFor) return;
    document.body.classList.remove("modal-open");
    var opener = settingsOpener ? $(settingsOpener) : null;
    settingsFor = null;
    settingsOpener = "";
    if (opener && typeof opener.focus === "function") opener.focus();
  }

  function saveSettings() {
    if (!settingsFor || settingsBusy || !mayChangeSettings()) return;
    var sub = settingsFor;
    var read = settingsControls.read();
    if (!read.ok) { settingsError(t(read.error, read.vars)); return; }
    var body = { poll_minutes: read.poll_minutes, poll_at: read.poll_at, poll_mode: read.poll_mode };
    if (settingsKind() === "channel") {
      var height = $("sub-settings-resolution").value;
      body.max_height = height === "" ? null : Number(height);
      var mode = $("sub-settings-sponsorblock").value;
      body.sponsorblock = mode === "" ? null : mode;
    }
    settingsBusy = true;
    settingsError("");
    $("sub-settings-save").disabled = true;
    subsRequest("PATCH", subPath(sub), body).then(function (reply) {
      if (reply.status === 200) {
        subsMessages[subKey(sub)] = { ok: true, text: function () { return t("subs.settings_saved"); } };
        closeSettings();
        loadSubs();
      } else {
        settingsError(failureText(reply, "sched.save_failed"));
      }
    }).catch(function () {
      settingsError(t("sched.save_failed") + " " + t("result.network"));
    }).then(function () {
      settingsBusy = false;
      $("sub-settings-save").disabled = false;
    });
  }

  function startSettings() {
    var dialog = $("sub-settings");
    $("sub-settings-close").addEventListener("click", closeSettings);
    $("sub-settings-cancel").addEventListener("click", closeSettings);
    $("sub-settings-save").addEventListener("click", saveSettings);
    dialog.addEventListener("close", settingsClosed);
    // A click on the dark area around the window (the dialog element itself) closes it.
    dialog.addEventListener("click", function (event) { if (event.target === dialog) closeSettings(); });
    $("sub-settings-form").addEventListener("submit", function (event) { event.preventDefault(); saveSettings(); });
  }

  /* ---- the admin's server-wide defaults (#79, #80, #103) */

  var SMART_FIELDS = ["smart_before_minutes", "smart_after_minutes", "smart_step_minutes", "smart_base_minutes"];
  var serverForms = null;        // {channel, podcast} controls, built on the first render
  var subsDirty = false;         // the admin is editing the subscription panel
  var smartDirty = false;        // the admin is editing the experimental panel

  /* The SponsorBlock part of the panel (#152): the mode and one checkbox per category (the three that
     are on by default first, then the optional ones). The boxes are rebuilt for the language and keep
     what the admin has ticked while they are editing. */
  function sbCategoryNames() {
    var limits = defaultsData && defaultsData.limits && defaultsData.limits.sponsorblock_categories;
    return limits ? limits.default.concat(limits.optional) : [];
  }

  function checkedSbCategories() {
    var box = $("sd-sb-categories");
    return Array.prototype.filter.call(box.querySelectorAll("input"), function (input) { return input.checked; })
      .map(function (input) { return input.value; });
  }

  function renderSbCategories() {
    var box = $("sd-sb-categories");
    if (!box || !defaultsData) return;
    var names = sbCategoryNames();
    var keep = subsDirty && box.children.length ? checkedSbCategories() : null;
    var chosen = keep || defaultsData.sponsorblock_categories || [];
    box.textContent = "";
    names.forEach(function (name) {
      var label = document.createElement("label");
      label.className = "checkbox";
      label.setAttribute("for", "sd-sb-" + name);
      var input = document.createElement("input");
      input.type = "checkbox";
      input.id = "sd-sb-" + name;
      input.value = name;
      input.checked = chosen.indexOf(name) >= 0;
      var text = document.createElement("span");
      text.textContent = t("sb.cat." + name);
      label.appendChild(input);
      label.appendChild(text);
      box.appendChild(label);
    });
  }

  function fillServerDefaults() {
    if (!defaultsData || !serverForms) return;
    var custom = defaultsData.custom || {};
    $("sd-resolution").value = custom.max_height ? String(defaultsData.max_height) : "";
    $("sd-sponsorblock").value = custom.sponsorblock ? defaultsData.sponsorblock : "";
    renderSbCategories();
    serverForms.channel.fill(
      custom.subscription_poll_minutes ? defaultsData.subscription_poll_minutes : null,
      custom.subscription_poll_at ? defaultsData.subscription_poll_at : null,
      defaultsData.poll_mode);
    serverForms.podcast.fill(
      custom.podcast_poll_minutes ? defaultsData.podcast_poll_minutes : null,
      custom.podcast_poll_at ? defaultsData.podcast_poll_at : null,
      defaultsData.poll_mode);
    $("sd-tz").textContent = defaultsData.timezone ? t("sched.tz", { zone: defaultsData.timezone }) : "";
  }

  function renderServerDefaults() {
    if (!$("server-defaults") || !auth || !auth.isAdmin()) return;
    var first = !serverForms;
    if (first) {
      serverForms = {
        channel: scheduleControls($("sd-channel-schedule"), "sd-channel", "channel", true, false),
        podcast: scheduleControls($("sd-podcast-schedule"), "sd-podcast", "podcast", true, false),
      };
    } else {
      serverForms.channel.relabel();
      serverForms.podcast.relabel();
    }
    fillResolutionSelect($("sd-resolution"), t("sched.initial"));
    fillSponsorSelect($("sd-sponsorblock"), t("sd.sb_factory"));
    $("sd-rule").textContent = t("sched.rule");
    if (first || !subsDirty) fillServerDefaults();
  }

  /* The experimental smart mode (#80, #103): the server default mode and its numbers. */
  function renderExperimentalDefaults() {
    var panel = $("smart-settings");
    if (!panel || !auth || !auth.isAdmin()) return;
    if (!defaultsData) {
      // Never show half-loaded values: the admin can only edit what the server sent.
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    var mode = $("sd-mode");
    if (!mode) return;
    var keepMode = mode.value;
    if (smartDirty) {
      mode.value = keepMode || "smart";
      return;
    }
    mode.value = defaultsData.poll_mode === "fixed" ? "fixed" : "smart";
    SMART_FIELDS.forEach(function (name) {
      $("sd-" + name).value = String(defaultsData[name]);
    });
  }

  function readSmartNumbers() {
    var numbers = {};
    var bad = null;
    SMART_FIELDS.forEach(function (name) {
      var limit = (defaultsData && defaultsData.limits && defaultsData.limits.smart || {})[name] || {};
      var raw = String($("sd-" + name).value).trim();
      var n = Number(raw);
      if (!/^\d+$/.test(raw) || (limit.min != null && n < limit.min) || (limit.max != null && n > limit.max)) {
        bad = bad || { error: "sd.err_smart", vars: { min: limit.min, max: limit.max } };
      }
      numbers[name] = n;
    });
    return { ok: !bad, numbers: numbers, error: bad && bad.error, vars: bad && bad.vars };
  }

  function saveServerDefaults() {
    if (!serverForms) return;
    var channel = serverForms.channel.read();
    var podcast = serverForms.podcast.read();
    var bad = !channel.ok ? channel : (!podcast.ok ? podcast : null);
    var result = $("sd-result");
    if (bad) { result.className = "result bad"; result.textContent = t(bad.error, bad.vars); return; }
    var height = $("sd-resolution").value;
    var chosenMode = $("sd-sponsorblock").value;
    var limits = defaultsData && defaultsData.limits && defaultsData.limits.sponsorblock_categories;
    var body = {
      max_height: height === "" ? null : Number(height),
      sponsorblock: chosenMode === "" ? null : chosenMode,
      sponsorblock_categories: limits
        ? L.sponsorblockCategoriesBody(checkedSbCategories(), limits.default, sbCategoryNames()) : undefined,
      subscription_poll_minutes: channel.poll_minutes,
      subscription_poll_at: channel.poll_at,
      podcast_poll_minutes: podcast.poll_minutes,
      podcast_poll_at: podcast.poll_at,
    };
    $("sd-save").disabled = true;
    request("PATCH", "/api/settings/defaults", body).then(function (reply) {
      if (reply.status === 200) {
        defaultsData = reply.data;
        subsDirty = false;
        if (defaultsData.sponsorblock) sbMode = defaultsData.sponsorblock;   // the dialogs name the new default
        refreshResolutionSelects();
        renderServerDefaults();
        result.className = "result ok";
        result.textContent = t("sd.saved");
        renderSubs();
      } else {
        result.className = "result bad";
        result.textContent = failureText(reply, "sd.failed");
      }
    }).catch(function () {
      result.className = "result bad";
      result.textContent = t("sd.failed") + " " + t("result.network");
    }).then(function () { $("sd-save").disabled = false; });
  }

  function saveExperimentalDefaults() {
    var smart = readSmartNumbers();
    var result = $("sd-smart-result");
    if (!smart.ok) {
      result.className = "result bad";
      result.textContent = t(smart.error, smart.vars);
      return;
    }
    var body = { poll_mode: $("sd-mode").value };
    SMART_FIELDS.forEach(function (name) { body[name] = smart.numbers[name]; });
    $("sd-smart-save").disabled = true;
    request("PATCH", "/api/settings/defaults", body).then(function (reply) {
      if (reply.status === 200) {
        defaultsData = reply.data;
        smartDirty = false;
        renderExperimentalDefaults();
        result.className = "result ok";
        result.textContent = t("sd.smart_saved");
        renderSubs();
      } else {
        result.className = "result bad";
        result.textContent = failureText(reply, "sd.failed");
      }
    }).catch(function () {
      result.className = "result bad";
      result.textContent = t("sd.failed") + " " + t("result.network");
    }).then(function () { $("sd-smart-save").disabled = false; });
  }

  function startServerDefaults() {
    var panel = $("server-defaults");
    if (panel) {
      panel.addEventListener("change", function () { subsDirty = true; $("sd-result").textContent = ""; });
      $("sd-save").addEventListener("click", saveServerDefaults);
      $("sd-form").addEventListener("submit", function (event) { event.preventDefault(); saveServerDefaults(); });
    }
    var smart = $("smart-settings");
    if (smart) {
      smart.addEventListener("change", function () {
        smartDirty = true;
        $("sd-smart-result").textContent = "";
      });
      $("sd-smart-form").addEventListener("submit", function (event) {
        event.preventDefault();
        saveExperimentalDefaults();
      });
    }
  }

  /* ---------------------------------------------------------------- How to guide (#33) */

  function openHowto() {
    Modal.open($("howto"));   // Esc closes it, focus stays inside, then returns here
  }

  function closeHowto() {
    Modal.close($("howto"));
  }

  function startHowto() {
    Modal.attach($("howto"));
    Modal.attach($("sub-settings"));
    $("howto-open").addEventListener("click", openHowto);
    $("howto-close").addEventListener("click", closeHowto);
    // A click on the dark area around the guide (the dialog element itself) closes it.
    $("howto").addEventListener("click", function (event) {
      if (event.target === $("howto")) closeHowto();
    });
  }

  /* ---------------------------------------------------------------- wiring */

  /* Typing in the link field takes its message away (the dialog is only opened by "Continue"). */
  function onLinkChanged() {
    $("link-error").textContent = "";
    $("link").removeAttribute("aria-invalid");
  }

  function init() {
    lang = chooseLanguage();
    try {
      dash = window.Dash ? window.Dash.create({
        t: t,
        $: $,
        lang: function () { return lang; },
        timeText: timeText,
        statusText: statusText,
        getJson: getJson,
        post: post,
        request: request,
        isAdmin: function () { return !auth || auth.isAdmin(); },
        retryJob: function (id) { return post("/api/jobs/" + id + "/retry", {}).catch(function () { return null; }); },
        dismissJob: function (id) { return post("/api/jobs/" + id + "/dismiss", {}).catch(function () { return null; }); },
        restoreJob: function (id) { return request("DELETE", "/api/jobs/" + id + "/dismiss").catch(function () { return null; }); },
        dismissAllFailed: function () { return post("/api/jobs/dismiss-failed", {}).catch(function () { return null; }); },
      }) : null;   // an old cached dashboard.js must not take the form down with it
    } catch (e) { dash = null; }
    try {
      auth = window.Auth ? window.Auth.create({
        t: t, $: $, post: post, request: request, requestText: requestText, getJson: getJson, timeText: timeText,
        resolutionChoices: function () { return ytChoices; },
        refreshSearchSources: function () {
          if (searchPage && searchPage.refreshSources) searchPage.refreshSources();
        },
      }) : null;
    } catch (e) { auth = null; }
    dlg = window.DownloadDialog.create({ $: $ });
    dlg.onSubmit(onDialogSubmit);
    dlg.onClose(onDialogClosed);
    try {
      searchPage = window.Search ? window.Search.create({
        t: t, $: $, lang: function () { return lang; }, getJson: getJson, post: post, request: request,
        refreshJobs: pollJobs, dialog: dlg, openSubscribe: openSearchSubscribe,
        subscribeBlock: {
          mount: mountSubscribeBlock, unmount: unmountSubscribeBlock, values: subscribeValues,
          showError: function (key) { $("yt-backfill-error").textContent = message(key); $("yt-backfill").focus(); },
        },
        subscribeAfter: subscribeFromSearch,
      }) : null;
    } catch (e) { searchPage = null; }
    try {
      mediathek = window.Mediathek ? window.Mediathek.create({ t: t, $: $, request: request }) : null;
    } catch (e) { mediathek = null; }
    try {
      spotify = window.Spotify ? window.Spotify.create({ t: t, $: $, lang: function () { return lang; }, request: request }) : null;
    } catch (e) { spotify = null; }
    /* The short fixed choices are radio groups that behave like the selects they replaced (#160). */
    if (window.Segmented) { window.Segmented.upgradeAll(); window.Segmented.setTranslate(t); }
    applyLanguage();
    $("media-type").addEventListener("change", function () { clearErrors(); refreshDialog(); });
    $("ch-target").addEventListener("change", refreshDialog);
    $("ch-audio").addEventListener("change", refreshDialog);
    $("pl-target").addEventListener("change", refreshDialog);
    $("yt-target").addEventListener("change", applyTarget);
    $("yt-audio").addEventListener("change", applyTarget);
    $("subscribe").addEventListener("change", showBackfill);
    $("yt-all-videos").addEventListener("click", switchToChannelPopup);
    $("yt-whole-playlist").addEventListener("click", switchToPlaylistPopup);
    $("pack").addEventListener("change", function () {
      $("f-episode").disabled = $("pack").checked;
      if ($("pack").checked) $("f-episode").value = "";
    });
    $("pc-all").addEventListener("change", hideAllConfirm);
    $("link").addEventListener("input", onLinkChanged);
    $("form").addEventListener("submit", onPageSubmit);
    $("lang").addEventListener("click", function () {
      lang = lang === "de" ? "en" : "de";
      try { window.localStorage.setItem("ytp-lang", lang); } catch (e) { /* private mode: fine */ }
      applyLanguage();
      clearErrors();
    });
    startHowto();
    startSettings();
    startServerDefaults();
    startVersionCheck();
    if (auth) auth.wire();
    $("js-warning").hidden = true;   // everything above ran: the scripts are alive
    // Who is asking decides what starts: nothing talks to the app before the sign-in (#44).
    if (!auth) { startApp(); return; }
    auth.check().then(function (account) {
      if (account) startApp();
      auth.start(dash ? dash.view() : "input");
      scrollToAnchor();
    });
  }

  /* The browser scrolls to #subscriptions when the page loads, but until the sign-in is known that
     part is hidden and there is nothing to scroll to: do it once it shows. The dashboard's hashes
     are tabs (and an alert, which it brings into view itself): nothing to scroll to there. */
  function scrollToAnchor() {
    if (dash && (dash.view() === "dashboard" || dash.view() === "settings")) return;
    var id = (window.location.hash || "").replace(/^#/, "");
    if (!/^[A-Za-z][\w-]*$/.test(id) || (auth && !auth.isIn())) return;
    var target = document.getElementById(id);
    if (target && !target.hidden && typeof target.scrollIntoView === "function") target.scrollIntoView();
  }

  function startApp() {
    pollVpn();
    loadYoutubeOptions();
    window.setInterval(function () {
      if (document.visibilityState !== "hidden") { pollVpn(); if (dash) dash.refreshAlerts(); }
    }, VPN_POLL_MS);
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") { pollVpn(); if (dash) dash.refreshAlerts(); }
    });
    if (dash) dash.start();
    if (searchPage) searchPage.start();
    startJobPolling();
    startSubs();
  }

  /* ---------------------------------------------------------------- new version (#43) */

  /* The page names its own version (a meta tag); the server says which one it runs now. After an
     update an open page asks for a reload instead of mixing new data with old scripts. */
  function startVersionCheck() {
    var meta = document.querySelector('meta[name="ytp-static-version"]');
    var mine = meta ? meta.getAttribute("content") : "";
    $("update-banner-reload").addEventListener("click", function () { window.location.reload(); });
    function check() {
      fetch("/api/version", { credentials: "same-origin", cache: "no-store" })
        .then(function (response) { return response.ok ? response.json() : null; })
        .then(function (data) {
          if (data && typeof data.version === "string" && mine && data.version !== mine) {
            $("update-banner").hidden = false;
          }
        })
        .catch(function () { /* offline: nothing to say */ });
    }
    window.setTimeout(check, 3000);
    window.setInterval(function () { if (document.visibilityState !== "hidden") check(); }, 60000);
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") check();
    });
  }

  init();
})();
