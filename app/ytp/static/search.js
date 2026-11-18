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

   Since #104 the page is compact: the sources sit in a collapsible "Search options" panel, a hit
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
    var sourcesFailed = false;
    var renderedSources = false;
    var optionsOpen = false;   // the "Search options" panel (closed by default)
    var groups = null;         // null = no search yet; else one entry per source with hits or a warning
    var lastQuery = "";        // the query the groups came from (the input may have been edited since)
    var groupRuntime = {};     // source name -> the DOM nodes of its group
    var loadingAll = null;     // {name, cancelled} while "load all" runs
    var lastStatus = null;     // {key, vars, kind}: re-applied after a language switch
    var lastBulkStatus = null; // the same for the selection's summary
    var busy = false;
    var serial = 0;            // unique ids for the fields of the results of one search
    var selected = {};         // selection key -> true
    var bulkTarget = "";       // the shared target of the selection
    var bulkValues = {};       // target -> {field: value} entered once for the selection
    var bulkOverrides = {};    // selection key -> {field: value} the user fixed per hit
    var bulkNumbers = {};      // selection key -> {season, episode, auto}: numbered by the page (#101)
    var bulkRunning = false;
    var bulkPrompting = false;
    var hitRuntime = {};       // selection key -> the DOM nodes of one hit

    function el(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text != null) node.textContent = text;
      return node;
    }

    function nonEmpty(value) {
      return String(value == null ? "" : value).trim() !== "";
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
      $("search-options-summary").textContent = L.searchOptionsSummary(checkedNames().length, t);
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

    function renderSources() {
      var box = $("search-sources");
      var error = $("search-sources-error");
      var previous = renderedSources ? checkedNames() : null;
      box.textContent = "";
      if (sourcesFailed) {
        error.textContent = t("search.load_sources_failed");
        renderedSources = false;
        renderOptions();
        return;
      }
      error.textContent = "";
      if (!sources || sources.length === 0) {
        error.textContent = t("search.no_sources");
        renderedSources = true;
        renderOptions();
        return;
      }
      (sources || []).forEach(function (source) {
        var label = el(
          "label", "checkbox search-source" + (source.enabled ? "" : " search-source-disabled")
        );
        var input = el("input");
        input.type = "checkbox";
        input.value = source.name;
        input.checked = source.enabled === true
          && (previous === null || previous.indexOf(source.name) >= 0);
        input.disabled = !source.enabled;
        var why = source.available === false ? unavailableText(source.unavailable_reason) : t("search.source_off");
        if (!source.enabled) input.title = why;
        input.addEventListener("change", renderOptions);
        label.appendChild(input);
        label.appendChild(el("span", "search-source-label", source.label || source.name));
        if (!source.enabled) {
          label.appendChild(el("span", "search-source-off", why));
        }
        box.appendChild(label);
      });
      renderedSources = true;
      renderOptions();
    }

    function loadSources() {
      return ctx.getJson("/api/search/sources").then(function (data) {
        sources = Array.isArray(data.sources) ? data.sources : [];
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
      bulkTarget = "";
      bulkValues = {};
      bulkOverrides = {};
      bulkNumbers = {};
      hitRuntime = {};
      /* A running batch keeps its summary: a new search must not wipe it. */
      if (!bulkRunning) clearBulkResult();
    }

    /* The label of each shared field comes from the same table the per-hit editor uses. */
    function sharedFieldEntries(hits, target) {
      var labels = {};
      hits.forEach(function (hit) {
        L.searchFields(hit, target).forEach(function (field) { labels[field[0]] = field[1]; });
      });
      return L.searchSharedFields(hits, target).map(function (key) {
        return [key, labels[key] || key];
      });
    }

    function captureBulkValues() {
      if (!bulkTarget) return;
      var values = bulkValues[bulkTarget] || (bulkValues[bulkTarget] = {});
      var inputs = $("search-bulk-fields").querySelectorAll("input[data-field]");
      for (var i = 0; i < inputs.length; i += 1) {
        values[inputs[i].dataset.field] = inputs[i].value;
      }
    }

    function renderBulkTarget(targets) {
      var select = $("search-bulk-target");
      select.textContent = "";
      targets.forEach(function (target) {
        var option = el("option", null, t(targetOptionKey(target)));
        option.value = target;
        select.appendChild(option);
      });
      select.value = bulkTarget;
    }

    function renderBulkFields() {
      var box = $("search-bulk-fields");
      box.textContent = "";
      var values = bulkValues[bulkTarget] || (bulkValues[bulkTarget] = {});
      var entries = sharedFieldEntries(selectedHits(), bulkTarget);
      entries.forEach(function (entry) {
        var key = entry[0];
        var id = "search-bulk-field-" + key;
        var field = el("div", "search-bulk-field");
        var label = el("label", "field", t(entry[1]));
        label.setAttribute("for", id);
        var input = el("input");
        input.id = id;
        input.type = "text";
        input.setAttribute("maxlength", "200");
        input.setAttribute("autocomplete", "off");
        input.dataset.field = key;
        input.placeholder = t("search.bulk_optional");
        input.value = values[key] || "";
        input.addEventListener("input", function () {
          values[key] = input.value;
          bulkOverrides = {};
          refreshNumberEditors();
          if (!bulkRunning) clearBulkResult();
        });
        input.addEventListener("keydown", function (event) {
          if (event.key === "Enter") {
            event.preventDefault();
            startBulk();
          }
        });
        field.appendChild(label);
        field.appendChild(input);
        box.appendChild(field);
      });
      box.hidden = entries.length === 0;
    }

    function updateBulk() {
      var hits = resultHits();
      var count = selectedCount();
      /* The result line sits outside the options so a running batch's summary survives a new
         search (the reviewer's owner decision, #100). */
      $("search-bulk").hidden = !hits.length && !bulkRunning && !bulkPrompting
        && !lastBulkStatus;
      $("search-selection-count").textContent = t("search.selected_count", { n: count });
      (groups || []).forEach(showPicked);
      if (!hits.length || count === 0) {
        $("search-bulk-options").hidden = true;
        return;
      }
      var targets = L.searchCommonTargets(selectedHits());
      if (!targets.length) {
        $("search-bulk-options").hidden = false;
        $("search-bulk-target-row").hidden = true;
        $("search-bulk-fields").hidden = true;
        $("search-bulk-download").hidden = true;
        setBulkStatus("search.bulk_no_common", null, "bad");
        return;
      }
      captureBulkValues();
      $("search-bulk-options").hidden = false;
      $("search-bulk-target-row").hidden = false;
      $("search-bulk-fields").hidden = false;
      $("search-bulk-download").hidden = false;
      if (targets.indexOf(bulkTarget) < 0) {
        bulkTarget = targets[0];
        bulkOverrides = {};
        forgetNumbers();
      }
      renderBulkTarget(targets);
      renderBulkFields();
      renderNumbering();
      var button = $("search-bulk-download");
      button.textContent = t("search.download_selected", { n: count });
      button.disabled = bulkRunning || bulkPrompting;
    }

    function setBulkControlsDisabled(disabled) {
      ["search-select-all", "search-select-none", "search-bulk-target",
       "search-bulk-download", "search-bulk-number-start", "search-bulk-number-season",
       "search-bulk-number-apply"].forEach(function (id) { $(id).disabled = disabled; });
      var boxes = $("search-results").querySelectorAll(".search-select");
      for (var i = 0; i < boxes.length; i += 1) boxes[i].disabled = disabled;
      var perHit = $("search-results").querySelectorAll(
        ".search-download, .search-target, .search-group-select"
      );
      for (var k = 0; k < perHit.length; k += 1) perHit[k].disabled = disabled;
      var inputs = $("search-bulk-fields").querySelectorAll("input");
      for (var j = 0; j < inputs.length; j += 1) inputs[j].disabled = disabled;
      updateGroupControls();
    }

    function onSelectionChange() {
      bulkOverrides = {};
      forgetNumbers();
      /* The running batch's status/summary belongs to it, not to the new selection. */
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

    function metadataValues(hit, target) {
      var values = {};
      var suggested = hit.suggested_metadata && typeof hit.suggested_metadata === "object"
        ? hit.suggested_metadata : {};
      L.searchFields(hit, target).forEach(function (field) {
        var key = field[0];
        var value = suggested[key];
        if (value == null && key === "title") value = hit.title;
        if (value == null && key === "channel") value = suggested.channel;
        values[key] = value == null ? "" : String(value);
      });
      return values;
    }

    function valuesFromInputs(inputs) {
      var values = {};
      inputs.forEach(function (field) { values[field.key] = field.input.value; });
      return values;
    }

    /* Which text says a required field is empty. A direct series hit whose only gap is the
       episode gets the one that says why it must be there (#101). */
    function episodeMissing(hit, target, missing) {
      return hit.kind === "direct" && target === "series" && missing.indexOf("episode") >= 0;
    }

    function missingKey(hit, target, missing) {
      return missing.length === 1 && episodeMissing(hit, target, missing)
        ? "search.episode_number" : "search.required";
    }

    function errorText(reply, fallbackKey) {
      var detail = reply && reply.data ? reply.data.detail : null;
      if (typeof detail === "string" && detail) return detail;
      return t(fallbackKey);
    }

    /* The prefilled fields of one target. `options` adds initial values, a confirm label and
       a cancel callback for the selection's per-hit prompt (#100), `onInput(inputs)` for a
       live copy of what is typed, `focus: false` to leave the focus where it is, and, for a
       hit's own Download (#104), `targets` + `target` + `onTarget(value)`: the target list is the
       first thing in the editor, so it is only on the page after "Download" was clicked
       (`focusTarget` puts the focus back on it after the fields were rebuilt for a new target). */
    function buildEditor(editor, hit, target, hitId, trigger, onConfirm, options) {
      options = options || {};
      editor.textContent = "";
      editor.setAttribute("data-mode", options.targets ? "hit" : "bulk");
      var values = options.values || metadataValues(hit, target);
      var inputs = [];
      var targetSelect = null;
      if (options.targets) {
        var targetRow = el("div", "search-editor-target");
        var targetId = "search-target-" + hitId;
        var targetLabel = el("label", "field", t("search.target"));
        targetLabel.setAttribute("for", targetId);
        targetSelect = el("select", "search-target");
        targetSelect.id = targetId;
        options.targets.forEach(function (value) {
          var option = el("option", null, t(targetOptionKey(value)));
          option.value = value;
          targetSelect.appendChild(option);
        });
        targetSelect.value = target;
        targetSelect.addEventListener("change", function () { options.onTarget(targetSelect.value); });
        targetSelect.addEventListener("keydown", function (event) {
          if (event.key === "Escape") {
            event.preventDefault();
            cancelEditor();
          }
        });
        targetRow.appendChild(targetLabel);
        targetRow.appendChild(targetSelect);
        editor.appendChild(targetRow);
      }
      L.searchFields(hit, target).forEach(function (field) {
        var key = field[0];
        var id = "search-field-" + hitId + "-" + key;
        var label = el("label", "field", t(field[1]));
        label.setAttribute("for", id);
        var input = el("input");
        input.id = id;
        input.type = "text";
        input.setAttribute("maxlength", "200");
        input.setAttribute("autocomplete", "off");
        input.value = values[key] || "";
        if (typeof options.onInput === "function") {
          input.addEventListener("input", function () { options.onInput(inputs); });
        }
        /* Enter in the editor means "download this", not "run the search form again". */
        input.addEventListener("keydown", function (event) {
          if (event.key === "Enter") {
            event.preventDefault();
            onConfirm(inputs, confirm);
          } else if (event.key === "Escape") {
            event.preventDefault();
            cancelEditor();
          }
        });
        editor.appendChild(label);
        editor.appendChild(input);
        inputs.push({ key: key, input: input });
      });
      var actions = el("div", "actions search-editor-actions");
      var cancel = el("button", "ghost search-cancel", t("search.cancel"));
      cancel.type = "button";
      cancel.addEventListener("click", cancelEditor);
      var confirm = el("button", "primary search-confirm", t(options.confirmKey || "search.download"));
      confirm.type = "button";
      confirm.addEventListener("click", function () { onConfirm(inputs, confirm); });

      function cancelEditor() {
        Collapse.set(trigger, editor, false);
        if (typeof options.onCancel === "function") options.onCancel();
        if (trigger && typeof trigger.focus === "function") trigger.focus();
      }

      actions.appendChild(cancel);
      actions.appendChild(confirm);
      editor.appendChild(actions);
      Collapse.set(trigger, editor, true);
      if (options.focusTarget && targetSelect && typeof targetSelect.focus === "function") {
        targetSelect.focus();
      } else if (options.focus !== false && inputs.length
        && typeof inputs[0].input.focus === "function") {
        inputs[0].input.focus();
      }
    }

    function downloadHit(hit, target, editor, resultNode, inputs, button, onQueued) {
      var values = valuesFromInputs(inputs);
      var missing = L.searchRequired(hit, target).filter(function (key) {
        return !nonEmpty(values[key]);
      });
      if (missing.length) {
        resultNode.textContent = t(missingKey(hit, target, missing));
        resultNode.className = "result search-hit-result bad";
        var first = inputs.filter(function (field) { return field.key === missing[0]; })[0];
        if (first && typeof first.input.focus === "function") first.input.focus();
        return;
      }
      var problem = L.searchProblem(hit, target, values);
      if (problem) {
        resultNode.textContent = t(problem);
        resultNode.className = "result search-hit-result bad";
        return;
      }
      button.disabled = true;
      resultNode.textContent = t("search.searching");
      resultNode.className = "result search-hit-result";
      var payload = L.searchPayload(hit, target, values);
      ctx.post("/api/search/download", payload).then(function (reply) {
        button.disabled = false;
        if (reply.status === 200 || reply.status === 201) {
          var id = reply.data && reply.data.id != null ? reply.data.id : "?";
          if (reply.data && reply.data.duplicate === true) {
            var stored = reply.data.target ? t(targetOptionKey(reply.data.target)) : "?";
            var state = reply.data.status ? t("status." + reply.data.status) : "?";
            resultNode.textContent = t("search.duplicate", { id: id, target: stored, status: state });
          } else {
            resultNode.textContent = t("search.queued", { id: id });
          }
          resultNode.className = "result search-hit-result ok";
          if (typeof ctx.refreshJobs === "function") ctx.refreshJobs();
          if (typeof onQueued === "function") onQueued();
          return;
        }
        resultNode.textContent = errorText(reply, "search.download_failed");
        resultNode.className = "result search-hit-result bad";
      }).catch(function () {
        button.disabled = false;
        resultNode.textContent = t("search.download_failed") + " " + t("result.network");
        resultNode.className = "result search-hit-result bad";
      });
    }

    /* The picture of a hit with a thumbnail: the app's own route (the browser never sees an address
       of the source), loaded lazily; a picture that fails leaves the box, with the download icon
       still on it, so the row does not jump (#135). The duration is a badge on the picture. */
    function buildThumb(hit, button) {
      var box = el("div", "search-thumb");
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

    /* ------------------------------------------------ podcasts and subscriptions (#136) */

    var MAX_BACKFILL = { podcast: 20, channel: 15 };

    /* A text field with its label, inside an editor. */
    function editorField(editor, id, labelKey, input) {
      var label = el("label", "field", t(labelKey));
      label.setAttribute("for", id);
      input.id = id;
      editor.appendChild(label);
      editor.appendChild(input);
      return input;
    }

    /* "Subscribe" (a podcast) / "Subscribe to channel" (a YouTube video) with its small editor
       under the row, and "Subscribed" when the account already follows it. The page only names the
       hit: the server knows the feed or the channel, and the subscription is made by the same
       code as the subscription pages (#136). `host` is where the action sits in the text column. */
    function attachSubscribe(hit, hitId, item, host) {
      var kind = hit.subscribe;
      var holder = el("span", "search-subscribe");
      host.appendChild(holder);
      var editor = el("div", "search-hit-editor search-subscribe-editor");
      editor.id = "search-sub-editor-" + hitId;
      editor.hidden = true;
      var resultClass = "result search-hit-result search-sub-result";
      var result = el("p", resultClass);
      result.setAttribute("role", "status");
      result.setAttribute("aria-live", "polite");
      result.setAttribute("tabindex", "-1");
      item.appendChild(editor);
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
        var key = kind === "channel" ? "search.subscribe_channel" : "search.subscribe";
        button = el("button", "ghost small search-subscribe-button", t(key));
        button.type = "button";
        button.id = "search-subscribe-" + hitId;
        button.setAttribute("aria-label", t(key + "_title", { title: who() }));
        button.setAttribute("aria-expanded", "false");
        button.setAttribute("aria-controls", editor.id);
        button.addEventListener("click", function () {
          if (button.getAttribute("aria-expanded") === "true") closeEditor(); else openEditor();
        });
        holder.appendChild(button);
      }

      function closeEditor() {
        Collapse.set(button, editor, false);
      }

      function openEditor() {
        editor.textContent = "";
        var isChannel = kind === "channel";
        var name = editorField(editor, "search-sub-name-" + hitId,
          isChannel ? "search.sub_name" : "pc.folder", el("input"));
        name.type = "text";
        name.setAttribute("maxlength", "200");
        name.setAttribute("autocomplete", "off");
        name.value = who();
        var older = editorField(editor, "search-sub-older-" + hitId,
          isChannel ? "subs.backfill" : "pc.backfill", el("input", "narrow"));
        older.type = "text";
        older.setAttribute("inputmode", "numeric");
        older.setAttribute("maxlength", "2");
        older.setAttribute("autocomplete", "off");
        older.value = "0";
        var type = null;
        var audio = null;
        var audioRow = null;
        if (isChannel) {
          type = editorField(editor, "search-sub-type-" + hitId, "yt.target", el("select"));
          ["video", "podcast"].forEach(function (value) {
            var option = el("option", null, t(value === "video" ? "yt.target_video" : "yt.target_podcast"));
            option.value = value;
            type.appendChild(option);
          });
          audioRow = el("label", "checkbox");
          audio = el("input");
          audio.type = "checkbox";
          audio.id = "search-sub-audio-" + hitId;
          audioRow.appendChild(audio);
          audioRow.appendChild(el("span", null, t("yt.audio")));
          audioRow.hidden = true;
          editor.appendChild(audioRow);
          type.addEventListener("change", function () {
            audioRow.hidden = type.value !== "podcast";
            if (audioRow.hidden) audio.checked = false;
          });
        }
        var error = el("p", "error");
        error.setAttribute("role", "alert");
        editor.appendChild(error);
        var actions = el("div", "actions search-editor-actions");
        var cancel = el("button", "ghost search-cancel", t("search.cancel"));
        cancel.type = "button";
        var confirm = el("button", "primary search-confirm", t(isChannel ? "search.subscribe_channel" : "search.subscribe"));
        confirm.type = "button";
        actions.appendChild(cancel);
        actions.appendChild(confirm);
        editor.appendChild(actions);

        function cancelEditor() {
          closeEditor();
          if (button && typeof button.focus === "function") button.focus();
        }

        function submit() {
          var text = String(older.value).trim();
          var max = MAX_BACKFILL[kind];
          if (text !== "" && (!/^\d{1,2}$/.test(text) || Number(text) > max)) {
            error.textContent = t("search.sub_backfill_bad", { max: max });
            if (typeof older.focus === "function") older.focus();
            return;
          }
          error.textContent = "";
          var payload = { source: hit.source, item_id: hit.item_id, backfill: text === "" ? 0 : Number(text) };
          var folder = String(name.value).trim();
          if (folder) payload.name = folder;
          if (isChannel) {
            payload.target = type.value;
            if (type.value === "podcast" && audio.checked) payload.audio_only = true;
          }
          confirm.disabled = true;
          ctx.post("/api/search/subscribe", payload).then(function (reply) {
            confirm.disabled = false;
            if (reply.status === 200 || reply.status === 201) {
              var data = reply.data || {};
              var shown = data.title || data.channel_name || who();
              var prefix = isChannel ? "sub" : "pc";
              var key = !data.duplicate ? (isChannel ? "sub.created" : "pc.subscribed")
                : (data.other_followers > 0 ? prefix + ".joined" : (isChannel ? "sub.duplicate" : "pc.already"));
              result.textContent = t(key, { name: shown, n: data.other_followers });
              result.className = resultClass + " ok";
              hit.subscribed = true;
              closeEditor();
              render();
              if (typeof result.focus === "function") result.focus();
              return;
            }
            error.textContent = errorText(reply, "sub.failed");
          }).catch(function () {
            confirm.disabled = false;
            error.textContent = t("sub.failed") + " " + t("result.network");
          });
        }

        cancel.addEventListener("click", cancelEditor);
        confirm.addEventListener("click", submit);
        [name, older].forEach(function (input) {
          input.addEventListener("keydown", function (event) {
            if (event.key === "Enter") {
              event.preventDefault();
              submit();
            } else if (event.key === "Escape") {
              event.preventDefault();
              cancelEditor();
            }
          });
        });
        Collapse.set(button, editor, true);
        if (typeof name.focus === "function") name.focus();
      }

      render();
    }

    /* The episodes of a podcast hit: a toggle that opens a list, the newest 5 first and then 20
       more per click (#136). An episode is a picture row with the download icon (the pattern of #135) and
       is downloaded through the podcast flow; the page names it by {source, item_id} only. */
    function attachEpisodes(hit, hitId, item, host) {
      var panelId = "search-episodes-" + hitId;
      var toggle = el("button", "ghost small search-episodes-toggle");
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
        button.disabled = true;
        result.textContent = t("search.searching");
        result.className = "result search-hit-result";
        ctx.post("/api/search/episode-download", {
          source: episode.source, item_id: episode.item_id,
        }).then(function (reply) {
          button.disabled = false;
          if (reply.status === 200 || reply.status === 201) {
            var data = reply.data || {};
            var vars = { id: data.id != null ? data.id : "?", status: data.status ? t("status." + data.status) : "?" };
            result.textContent = t(data.duplicate === true ? "pc.queued_again" : "pc.queued", vars);
            result.className = "result search-hit-result ok";
            if (typeof ctx.refreshJobs === "function") ctx.refreshJobs();
            return;
          }
          result.textContent = errorText(reply, "search.download_failed");
          result.className = "result search-hit-result bad";
        }).catch(function () {
          button.disabled = false;
          result.textContent = t("search.download_failed") + " " + t("result.network");
          result.className = "result search-hit-result bad";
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
         text from the server, set with textContent like every other field. */
      var who = hit.suggested_metadata
        && (hit.suggested_metadata.channel || hit.suggested_metadata.author);
      if (typeof who === "string" && who) extra = extra ? who + " \u00b7 " + extra : who;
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

      var targets = L.searchTargets(hit.kind);
      var chosen = targets.indexOf(hit.suggested_target) >= 0 ? hit.suggested_target : targets[0];
      var button = el(
        "button",
        withThumb ? "search-download search-thumb-download" : "primary search-download",
        withThumb ? "" : t("search.download")
      );
      button.type = "button";
      button.id = "search-download-" + hitId;
      button.setAttribute("aria-expanded", "false");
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
      /* A video of a YouTube hit can also be followed as a channel (#136). */
      var channelHost = null;
      if (hit.subscribe === "channel") {
        if (withThumb) {
          channelHost = el("div", "search-hit-actions");
          main.appendChild(channelHost);
        } else {
          channelHost = sub;
          if (!sub.parentNode) main.appendChild(sub);
        }
      }

      var editor = el("div", "search-hit-editor");
      editor.id = "search-editor-" + hitId;
      editor.hidden = true;
      button.setAttribute("aria-controls", editor.id);
      var resultNode = el("p", "result search-hit-result");
      resultNode.setAttribute("role", "status");
      resultNode.setAttribute("aria-live", "polite");

      function closeEditor() {
        Collapse.set(button, editor, false);
      }

      /* Is the editor open for this hit's own download (not for a numbered or prompted batch)? */
      function ownEditorOpen() {
        return button.getAttribute("aria-expanded") === "true"
          && editor.getAttribute("data-mode") === "hit";
      }

      function openEditor(focusTarget) {
        buildEditor(editor, hit, chosen, hitId, button, function (fields, confirm) {
          downloadHit(hit, chosen, editor, resultNode, fields, confirm, function () {
            closeEditor();
            if (typeof button.focus === "function") button.focus();
          });
        }, {
          targets: targets,
          onTarget: function (value) {
            chosen = value;
            resultNode.textContent = "";
            resultNode.className = "result search-hit-result";
            openEditor(true);
          },
          focusTarget: focusTarget === true,
          onCancel: function () { button.setAttribute("aria-expanded", "false"); },
        });
        button.setAttribute("aria-expanded", "true");
      }

      button.addEventListener("click", function () {
        if (ownEditorOpen()) {
          closeEditor();
          return;
        }
        openEditor(false);
      });
      item.appendChild(editor);
      item.appendChild(resultNode);
      if (channelHost) attachSubscribe(hit, hitId, item, channelHost);
      hitRuntime[key] = {
        item: item,
        hitId: hitId,
        checkbox: checkbox,
        editor: editor,
        resultNode: resultNode,
      };
      return item;
    }

    function targetOptionKey(target) {
      return {
        movies: "type.movies",
        series: "type.series",
        audiobooks: "type.audiobooks",
        music: "type.music",
        video: "yt.target_video",
      }[target] || "type.movies";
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
      var blocked = busy || bulkRunning || bulkPrompting;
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
        run.select.disabled = bulkRunning || bulkPrompting;
        run.select.hidden = group.hits.length > 0 && group.hits.every(isShow);   // shows: nothing to select
        syncFoot(run);
      });
      $("search-submit").disabled = busy;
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
      shownHits(group).forEach(function (hit) {
        var key = hitKey(hit);
        var runtime = hitRuntime[key];
        run.list.appendChild(runtime ? runtime.item : buildHit(hit));
      });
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
      if (bulkPrompting) {
        /* A language switch rebuilds the rows; the open per-hit prompt is gone. */
        bulkPrompting = false;
        clearBulkResult();
      }
      var list = $("search-results");
      list.textContent = "";
      serial = 0;
      hitRuntime = {};
      groupRuntime = {};
      (groups || []).forEach(function (group) {
        list.appendChild(buildGroup(group));
        refreshGroup(group);
      });
      refreshNumberEditors();
      updateBulk();
    }

    /* ------------------------------------------------------------ the shared download */

    function sharedValuesFor(hit, target) {
      var shared = bulkValues[target] || {};
      var applied = {};
      L.searchFields(hit, target).forEach(function (field) {
        if (nonEmpty(shared[field[0]])) applied[field[0]] = shared[field[0]];
      });
      return applied;
    }

    function mergedValues(hit, target) {
      var values = metadataValues(hit, target);
      var applied = sharedValuesFor(hit, target);
      Object.keys(applied).forEach(function (key) { values[key] = applied[key]; });
      return values;
    }

    /* What the hit's fields hold: the user's per-hit values or the merged ones, with the
       numbers the page assigned (and the user may since have changed) on top. */
    function valuesForHit(hit, target) {
      var key = hitKey(hit);
      var values = bulkOverrides[key] || mergedValues(hit, target);
      var number = bulkNumbers[key];
      if (number && target === "series") {
        values = copyValues(values);
        values.season = number.season;
        values.episode = number.episode;
      }
      return values;
    }

    /* ------------------------------------------------ numbering the missing episodes (#101) */

    function directHits() {
      return selectedHits().filter(function (hit) { return hit.kind === "direct"; });
    }

    /* An episode field is open for numbering while a number is empty, or is still exactly the
       one the page assigned (the user has not typed another). */
    function needsNumber(hit) {
      var key = hitKey(hit);
      var number = bulkNumbers[key];
      if (number && number.episode === number.auto) return true;
      return !nonEmpty(valuesForHit(hit, bulkTarget).episode);
    }

    function renderNumbering() {
      var show = bulkTarget === "series" && directHits().some(function (hit) {
        return needsNumber(hit) || bulkNumbers[hitKey(hit)] !== undefined;
      });
      $("search-bulk-number").hidden = !show;
    }

    function hideNumberEditors() {
      Object.keys(bulkNumbers).forEach(function (key) {
        var runtime = hitRuntime[key];
        if (runtime) {
          Collapse.set(null, runtime.editor, false, { animate: false });
          runtime.editor.textContent = "";
        }
      });
    }

    /* The selection, the target or a new search changed: the numbers belong to the old one. */
    function forgetNumbers() {
      hideNumberEditors();
      bulkNumbers = {};
    }

    /* Show the numbers in each numbered hit's own fields; typing there changes the number the
       batch sends, so nothing is sent that the page has not shown. */
    function refreshNumberEditors() {
      var hits = selectedHits();
      hits.forEach(function (hit) {
        var key = hitKey(hit);
        var number = bulkNumbers[key];
        var runtime = hitRuntime[key];
        if (!number || !runtime || bulkPrompting) return;
        function keep(inputs) {
          var values = valuesFromInputs(inputs);
          bulkOverrides[key] = values;
          number.season = values.season;
          number.episode = values.episode;
        }
        buildEditor(runtime.editor, hit, bulkTarget, runtime.hitId, runtime.checkbox,
          function (inputs) {
            keep(inputs);
            var values = valuesFromInputs(inputs);
            var problem = L.searchProblem(hit, bulkTarget, values);
            if (problem) {
              runtime.resultNode.textContent = t(problem);
              runtime.resultNode.className = "result search-hit-result bad";
              return;
            }
            runtime.resultNode.textContent = "";
            runtime.resultNode.className = "result search-hit-result";
            Collapse.set(runtime.checkbox, runtime.editor, false);
          },
          {
            values: valuesForHit(hit, bulkTarget),
            confirmKey: "search.bulk_apply",
            focus: false,
            onInput: keep,
            onCancel: function () {
              delete bulkNumbers[key];
              delete bulkOverrides[key];
              runtime.resultNode.textContent = "";
              runtime.resultNode.className = "result search-hit-result";
              renderNumbering();
            },
          });
      });
    }

    function applyNumbering() {
      if (bulkRunning || bulkPrompting) return;
      var hits = directHits();
      var entries = hits.map(function (hit) {
        var values = valuesForHit(hit, bulkTarget);
        return {
          key: hitKey(hit),
          published: hit.published,
          season: values.season,
          /* A number this page assigned and nobody changed is renumbered; any other stays. */
          episode: needsNumber(hit) ? "" : values.episode,
        };
      });
      var result = L.searchNumbering(
        entries, $("search-bulk-number-start").value, $("search-bulk-number-season").value
      );
      if (result.problem) {
        setBulkStatus(result.problem, null, "bad");
        return;
      }
      var keys = Object.keys(result.numbers);
      if (!keys.length) return;
      keys.forEach(function (key) {
        var assigned = result.numbers[key];
        bulkNumbers[key] = {
          season: assigned.season, episode: assigned.episode, auto: assigned.episode
        };
      });
      var episodes = keys.map(function (key) { return Number(result.numbers[key].episode); });
      refreshNumberEditors();
      renderNumbering();
      setBulkStatus("search.number_done", {
        n: keys.length,
        first: Math.min.apply(null, episodes),
        last: Math.max.apply(null, episodes),
      }, "ok");
    }

    /* The first selected hit that still needs an answer (or has an impossible value). */
    function incompleteHit(hits, target) {
      for (var i = 0; i < hits.length; i += 1) {
        var hit = hits[i];
        var values = valuesForHit(hit, target);
        var missing = L.searchRequired(hit, target).filter(function (key) {
          return !nonEmpty(values[key]);
        });
        var problem = L.searchProblem(hit, target, values);
        if (missing.length || problem) {
          return {
            hit: hit,
            values: values,
            problem: missing.length ? missingKey(hit, target, missing) : problem,
            episode: episodeMissing(hit, target, missing) || problem === "search.episode_number",
          };
        }
      }
      return null;
    }

    /* One hit without enough data: open its editor with the shared values merged in, and only
       start the batch once every hit is complete. */
    function promptForHit(found, target) {
      var runtime = hitRuntime[hitKey(found.hit)];
      if (!runtime) return;
      bulkPrompting = true;
      setBulkControlsDisabled(true);
      $("search-bulk-download").disabled = true;
      setBulkStatus(
        found.episode ? "search.bulk_missing_episode" : "search.bulk_missing",
        { title: found.hit.title },
        "bad"
      );
      runtime.resultNode.textContent = t(found.problem);
      runtime.resultNode.className = "result search-hit-result bad";
      buildEditor(
        runtime.editor,
        found.hit,
        target,
        runtime.hitId,
        runtime.checkbox,
        function (fields) {
          var values = valuesFromInputs(fields);
          var missing = L.searchRequired(found.hit, target).filter(function (key) {
            return !nonEmpty(values[key]);
          });
          var problem = L.searchProblem(found.hit, target, values);
          if (missing.length || problem) {
            runtime.resultNode.textContent = t(
              missing.length ? missingKey(found.hit, target, missing) : problem
            );
            runtime.resultNode.className = "result search-hit-result bad";
            return;
          }
          bulkOverrides[hitKey(found.hit)] = values;
          if (bulkNumbers[hitKey(found.hit)]) {
            bulkNumbers[hitKey(found.hit)].season = values.season;
            bulkNumbers[hitKey(found.hit)].episode = values.episode;
          }
          Collapse.set(runtime.checkbox, runtime.editor, false);
          runtime.resultNode.textContent = "";
          runtime.resultNode.className = "result search-hit-result";
          bulkPrompting = false;
          setBulkControlsDisabled(false);
          startBulk();
        },
        {
          values: found.values,
          confirmKey: "search.bulk_apply",
          onCancel: function () {
            bulkPrompting = false;
            runtime.resultNode.textContent = "";
            runtime.resultNode.className = "result search-hit-result";
            setBulkControlsDisabled(false);
            clearBulkResult();
            updateBulk();
          },
        }
      );
      if (typeof runtime.editor.scrollIntoView === "function") {
        runtime.editor.scrollIntoView({ block: "nearest" });
      }
    }

    function copyValues(values) {
      var copy = {};
      Object.keys(values).forEach(function (key) { copy[key] = values[key]; });
      return copy;
    }

    function runBatch(hits, target) {
      /* The batch is independent of the page: snapshot the hits, their target and their
         metadata now, so a new search or a re-render cannot change what it sends (#100 review). */
      var steps = hits.map(function (hit) {
        return {
          hit: hit,
          values: copyValues(valuesForHit(hit, target)),
          runtime: hitRuntime[hitKey(hit)] || null,
        };
      });
      hideNumberEditors();
      bulkRunning = true;
      setBulkControlsDisabled(true);
      setBulkStatus("search.bulk_working", null, "");
      var counts = { queued: 0, duplicate: 0, failed: 0, reason: "" };
      var index = 0;

      /* Only the row that is still on the page shows the result; the counts never depend on it. */
      function currentRuntime(step) {
        return step.runtime && hitRuntime[hitKey(step.hit)] === step.runtime ? step.runtime : null;
      }

      function next() {
        if (index >= steps.length) {
          finish();
          return;
        }
        var step = steps[index];
        index += 1;
        var payload = L.searchPayload(step.hit, target, step.values);
        ctx.post("/api/search/download", payload).then(function (reply) {
          var runtime = currentRuntime(step);
          if (reply.status === 200 || reply.status === 201) {
            var id = reply.data && reply.data.id != null ? reply.data.id : "?";
            if (reply.data && reply.data.duplicate === true) {
              counts.duplicate += 1;
              if (runtime) {
                var stored = reply.data.target ? t(targetOptionKey(reply.data.target)) : "?";
                var state = reply.data.status ? t("status." + reply.data.status) : "?";
                runtime.resultNode.textContent = t("search.duplicate", {
                  id: id, target: stored, status: state
                });
                runtime.resultNode.className = "result search-hit-result ok";
              }
            } else {
              counts.queued += 1;
              if (runtime) {
                runtime.resultNode.textContent = t("search.queued", { id: id });
                runtime.resultNode.className = "result search-hit-result ok";
              }
            }
          } else {
            counts.failed += 1;
            var reason = errorText(reply, "search.download_failed");
            if (!counts.reason) counts.reason = reason;
            if (runtime) {
              runtime.resultNode.textContent = reason;
              runtime.resultNode.className = "result search-hit-result bad";
            }
          }
          next();
        }).catch(function () {
          var runtime = currentRuntime(step);
          counts.failed += 1;
          var reason = t("search.download_failed") + " " + t("result.network");
          if (!counts.reason) counts.reason = reason;
          if (runtime) {
            runtime.resultNode.textContent = reason;
            runtime.resultNode.className = "result search-hit-result bad";
          }
          next();
        });
      }

      function finish() {
        bulkRunning = false;
        setBulkControlsDisabled(false);
        updateBulk();
        setBulkSummary(counts);
        if ((counts.queued || counts.duplicate) && typeof ctx.refreshJobs === "function") {
          ctx.refreshJobs();
        }
        var node = $("search-bulk-result");
        if (typeof node.focus === "function") node.focus();
      }

      next();
    }

    function startBulk() {
      if (bulkRunning || bulkPrompting) return;
      captureBulkValues();
      var hits = selectedHits();
      if (!hits.length) return;
      var targets = L.searchCommonTargets(hits);
      if (targets.indexOf(bulkTarget) < 0) {
        updateBulk();
        return;
      }
      var found = incompleteHit(hits, bulkTarget);
      if (found) {
        promptForHit(found, bulkTarget);
        return;
      }
      runBatch(hits, bulkTarget);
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
      $("search-submit").disabled = false;
      $("search-results").setAttribute("aria-busy", "false");
      updateGroupControls();
      var count = totalHits();
      if (count) setStatus("search.hits", { n: count }, "ok");
      else setStatus("search.none", null, "bad");
      if (typeof statusNode().focus === "function") statusNode().focus();
    }

    function failSearch(text) {
      busy = false;
      $("search-submit").disabled = false;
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
      if (!names.length) {
        setStatus(
          sources && sources.length === 0 ? "search.no_sources" : "search.no_source", null, "bad"
        );
        return;
      }
      var list = $("search-results");
      busy = true;
      $("search-submit").disabled = true;
      list.setAttribute("aria-busy", "true");
      groups = makeLoadingGroups(names);
      groupRuntime = {};
      serial = 0;
      hitRuntime = {};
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
    $("search-select-all").addEventListener("click", function () { setAllSelected(true); });
    $("search-select-none").addEventListener("click", function () { setAllSelected(false); });
    $("search-bulk-target").addEventListener("change", function () {
      captureBulkValues();
      bulkTarget = $("search-bulk-target").value;
      bulkOverrides = {};
      forgetNumbers();
      if (!bulkRunning) clearBulkResult();
      updateBulk();
    });
    $("search-bulk-download").addEventListener("click", startBulk);
    $("search-bulk-number-apply").addEventListener("click", applyNumbering);
    ["search-bulk-number-start", "search-bulk-number-season"].forEach(function (id) {
      /* Enter here numbers the episodes; it must not run the search form again. */
      $(id).addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          applyNumbering();
        }
      });
    });

    return { start: start, render: render, refreshSources: loadSources, view: function () { return view; } };
  }

  root.Search = { create: create };
})(window);
