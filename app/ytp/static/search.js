/* The search page (issue #95, overview #86): vanilla JS, no libraries, no external requests.

   Everything a source sent is untrusted: titles, licences and messages are set with textContent
   only, never as markup. The page never sends a download address; it sends the source and the
   item id, and the server resolves the address itself (`POST /api/search/download`).

   A hit's Download button opens the existing metadata fields (title/year, author/title, ...) with
   the source's suggestion filled in; the confirm button sends them. The job list is refreshed
   afterwards. */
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
    var busy = false;
    var serial = 0;            // unique ids for the fields of the results of one search

    function el(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text != null) node.textContent = text;
      return node;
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

    function errorText(reply, fallbackKey) {
      var detail = reply && reply.data ? reply.data.detail : null;
      if (typeof detail === "string" && detail) return detail;
      return t(fallbackKey);
    }

    /* The prefilled fields of one target, opened by the Download button. */
    function buildEditor(editor, hit, target, hitId, trigger, onConfirm) {
      editor.textContent = "";
      var values = metadataValues(hit, target);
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
        /* Enter in the editor means "download this", not "run the search form again". */
        input.addEventListener("keydown", function (event) {
          if (event.key === "Enter") {
            event.preventDefault();
            onConfirm(inputs, confirm);
          } else if (event.key === "Escape") {
            event.preventDefault();
            editor.hidden = true;
            if (trigger && typeof trigger.focus === "function") trigger.focus();
          }
        });
        editor.appendChild(label);
        editor.appendChild(input);
        inputs.push({ key: key, input: input });
      });
      var actions = el("div", "actions search-editor-actions");
      var cancel = el("button", "ghost search-cancel", t("search.cancel"));
      cancel.type = "button";
      cancel.addEventListener("click", function () {
        editor.hidden = true;
        if (trigger && typeof trigger.focus === "function") trigger.focus();
      });
      var confirm = el("button", "primary search-confirm", t("search.download"));
      confirm.type = "button";
      confirm.addEventListener("click", function () { onConfirm(inputs, confirm); });
      actions.appendChild(cancel);
      actions.appendChild(confirm);
      editor.appendChild(actions);
      editor.hidden = false;
      if (inputs.length && typeof inputs[0].input.focus === "function") inputs[0].input.focus();
    }

    function downloadHit(hit, target, editor, resultNode, inputs, button) {
      var values = {};
      inputs.forEach(function (field) { values[field.key] = field.input.value; });
      var missing = L.searchRequired(hit, target).filter(function (key) {
        return String(values[key] == null ? "" : values[key]).trim() === "";
      });
      if (missing.length) {
        resultNode.textContent = t("search.required");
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
      var item = el("li", "search-hit");
      item.appendChild(el("h2", "search-hit-title", hit.title));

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
      var list = $("search-results");
      list.textContent = "";
      serial = 0;
      var results = data && Array.isArray(data.results) ? data.results : [];
      results.forEach(function (hit) { list.appendChild(buildHit(hit)); });
      renderWarnings(data && Array.isArray(data.warnings) ? data.warnings : []);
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
      if (lastStatus && lastStatus.key) setStatus(lastStatus.key, lastStatus.vars, lastStatus.kind);
      else if (lastStatus) setStatusText(lastStatus.text, lastStatus.kind);
      /* The text of an open metadata editor follows the language on its next open. */
    }

    function start() {
      if (view !== "search") return;
      loadSources();
    }

    $("search-form").addEventListener("submit", onSubmit);

    return { start: start, render: render, view: function () { return view; } };
  }

  root.Search = { create: create };
})(window);
