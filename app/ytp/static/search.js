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
   existing route. The summary counts what happened. */
(function (root) {
  "use strict";

  var L = root.Logic;

  function create(ctx) {
    var t = ctx.t;
    var $ = ctx.$;
    var view = L.pageView(root.location.pathname, root.location.hash);
    var sources = null;        // the last /api/search/sources answer
    var sourcesFailed = false;
    var renderedSources = false;
    var lastData = null;       // the last {results, warnings} of a search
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

    /* The checkboxes from GET /api/search/sources. A source an admin switched off stays
       visible, disabled, with the reason next to it. */
    function renderSources() {
      var box = $("search-sources");
      var error = $("search-sources-error");
      var previous = renderedSources ? checkedNames() : null;
      box.textContent = "";
      if (sourcesFailed) {
        error.textContent = t("search.load_sources_failed");
        renderedSources = false;
        return;
      }
      error.textContent = "";
      if (!sources || sources.length === 0) {
        error.textContent = t("search.no_sources");
        renderedSources = true;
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
        if (!source.enabled) input.title = t("search.source_off");
        label.appendChild(input);
        label.appendChild(el("span", "search-source-label", source.label || source.name));
        if (!source.enabled) {
          label.appendChild(el("span", "search-source-off", t("search.source_off")));
        }
        box.appendChild(label);
      });
      renderedSources = true;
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

    function resultHits() {
      return lastData && Array.isArray(lastData.results) ? lastData.results : [];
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
      var perHit = $("search-results").querySelectorAll(".search-download, .search-target");
      for (var k = 0; k < perHit.length; k += 1) perHit[k].disabled = disabled;
      var inputs = $("search-bulk-fields").querySelectorAll("input");
      for (var j = 0; j < inputs.length; j += 1) inputs[j].disabled = disabled;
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

    function sizeText(hit) {
      if (typeof hit.size_bytes === "number" && isFinite(hit.size_bytes) && hit.size_bytes >= 0) {
        return L.formatBytes(hit.size_bytes, ctx.lang());
      }
      return L.searchDuration(hit.duration_s);
    }

    function licenceNode(hit) {
      var licence = String(hit.licence || "").trim();
      if (!licence) {
        return el("span", "search-licence search-licence-unknown", t("search.licence_unknown"));
      }
      return el("span", "search-licence", t("search.licence", { licence: licence }));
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
       live copy of what is typed, and `focus: false` to leave the focus where it is. */
    function buildEditor(editor, hit, target, hitId, trigger, onConfirm, options) {
      options = options || {};
      editor.textContent = "";
      var values = options.values || metadataValues(hit, target);
      var inputs = [];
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
        editor.hidden = true;
        if (typeof options.onCancel === "function") options.onCancel();
        if (trigger && typeof trigger.focus === "function") trigger.focus();
      }

      actions.appendChild(cancel);
      actions.appendChild(confirm);
      editor.appendChild(actions);
      editor.hidden = false;
      if (options.focus !== false && inputs.length && typeof inputs[0].input.focus === "function") {
        inputs[0].input.focus();
      }
    }

    function downloadHit(hit, target, editor, resultNode, inputs, button) {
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

    function buildHit(hit) {
      serial += 1;
      var hitId = serial;
      var key = hitKey(hit);
      var item = el("li", "search-hit");

      var head = el("div", "search-hit-head");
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
      head.appendChild(selectLabel);
      head.appendChild(el("h2", "search-hit-title", hit.title));
      item.appendChild(head);

      var meta = el("p", "search-hit-meta");
      var source = sourceByName(hit.source);
      meta.appendChild(el("span", "search-hit-source", source ? source.label : hit.source));
      var extra = sizeText(hit);
      if (extra) {
        meta.appendChild(el("span", "search-hit-sep", " · "));
        meta.appendChild(el("span", "search-hit-size", extra));
      }
      meta.appendChild(el("span", "search-hit-sep", " · "));
      meta.appendChild(licenceNode(hit));
      item.appendChild(meta);

      /* Only a page address on the source's own, allowed hosts becomes a link. */
      var href = L.searchLink(hit.page_url, allowedHosts(hit.source));
      if (href) {
        var link = el("a", "search-hit-link", t("search.source_link"));
        link.href = href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        item.appendChild(link);
      }

      var controls = el("div", "search-hit-controls");
      var targetId = "search-target-" + hitId;
      var targetLabel = el("label", "field", t("search.target"));
      targetLabel.setAttribute("for", targetId);
      var select = el("select");
      select.id = targetId;
      select.className = "search-target";
      var targets = L.searchTargets(hit.kind);
      targets.forEach(function (target) {
        var option = el("option", null, t(targetOptionKey(target)));
        option.value = target;
        select.appendChild(option);
      });
      var suggested = targets.indexOf(hit.suggested_target) >= 0
        ? hit.suggested_target : targets[0];
      select.value = suggested;
      var button = el("button", "primary search-download", t("search.download"));
      button.type = "button";
      var editor = el("div", "search-hit-editor");
      editor.hidden = true;
      var resultNode = el("p", "result search-hit-result");
      resultNode.setAttribute("role", "status");
      resultNode.setAttribute("aria-live", "polite");
      button.addEventListener("click", function () {
        buildEditor(editor, hit, select.value, hitId, button, function (fields, confirm) {
          downloadHit(hit, select.value, editor, resultNode, fields, confirm);
        });
      });
      select.addEventListener("change", function () {
        editor.hidden = true;
        resultNode.textContent = "";
        resultNode.className = "result search-hit-result";
      });
      controls.appendChild(targetLabel);
      controls.appendChild(select);
      controls.appendChild(button);
      item.appendChild(controls);
      item.appendChild(editor);
      item.appendChild(resultNode);
      hitRuntime[key] = {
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

    function renderWarnings(warnings) {
      var box = $("search-warnings");
      box.textContent = "";
      box.hidden = !warnings || warnings.length === 0;
      (warnings || []).forEach(function (warning) {
        var source = sourceByName(warning.source);
        var label = source ? source.label : warning.source;
        var item = el("li", "search-warning");
        item.textContent = t("search.source_error", { label: label, message: warning.message });
        box.appendChild(item);
      });
    }

    function renderResults(data) {
      if (!data) {
        resetSelection();
      } else if (bulkPrompting) {
        /* A language switch rebuilds the rows; the open per-hit prompt is gone. */
        bulkPrompting = false;
        clearBulkResult();
      }
      var list = $("search-results");
      list.textContent = "";
      serial = 0;
      hitRuntime = {};
      var results = data && Array.isArray(data.results) ? data.results : [];
      results.forEach(function (hit) { list.appendChild(buildHit(hit)); });
      refreshNumberEditors();
      renderWarnings(data && Array.isArray(data.warnings) ? data.warnings : []);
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
          runtime.editor.hidden = true;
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
            runtime.editor.hidden = true;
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
          runtime.editor.hidden = true;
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
      list.textContent = "";
      renderWarnings([]);
      lastData = null;
      resetSelection();
      updateBulk();
      setStatus("search.searching", null, "");
      if (typeof statusNode().focus === "function") statusNode().focus();
      ctx.post("/api/search", { query: query, sources: names }).then(function (reply) {
        busy = false;
        $("search-submit").disabled = false;
        list.setAttribute("aria-busy", "false");
        if (reply.status === 200) {
          lastData = reply.data && typeof reply.data === "object" ? reply.data : {};
          renderResults(lastData);
          var count = Array.isArray(lastData.results) ? lastData.results.length : 0;
          if (count) setStatus("search.hits", { n: count }, "ok");
          else setStatus("search.none", null, "bad");
        } else {
          lastData = null;
          renderResults(null);
          setStatusText(errorText(reply, "search.failed"), "bad");
        }
        if (typeof statusNode().focus === "function") statusNode().focus();
      }).catch(function () {
        busy = false;
        $("search-submit").disabled = false;
        list.setAttribute("aria-busy", "false");
        lastData = null;
        renderResults(null);
        setStatusText(t("search.failed") + " " + t("result.network"), "bad");
        if (typeof statusNode().focus === "function") statusNode().focus();
      });
    }

    /* ------------------------------------------------------------ wiring */

    function render() {
      if (sources !== null || sourcesFailed) renderSources();
      if (lastData) renderResults(lastData);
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
      loadSources();
    }

    $("search-form").addEventListener("submit", onSubmit);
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

    return { start: start, render: render, view: function () { return view; } };
  }

  root.Search = { create: create };
})(window);
