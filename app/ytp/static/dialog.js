/* The download dialog (#140): one native <dialog> for everything that is added to the app.
   This file is only the window: opening and closing (Esc, the Cancel button, focus back to the
   opener, the page behind does not scroll), the title, the line with what was pasted, a notice
   line (#138 will put "Already downloaded. Download again?" there), the lookup line, the error
   line, the busy state, and showing the panel and the parts that a kind needs. What each kind
   needs is decided by Logic.dialogFields, what it sends by Logic.dialogRequests; app.js wires
   them. No requests are made here. */
(function (root) {
  "use strict";

  function create(options) {
    var $ = options.$;
    var dialog = $("download-dialog");
    var form = $("dl-form");
    var opener = null;
    var handlers = { close: null, submit: null };

    function isOpen() { return !!dialog.open; }

    function focusFirst() {
      var fields = dialog.querySelectorAll("input, select, textarea");
      for (var i = 0; i < fields.length; i++) {
        var node = fields[i];
        if (node.disabled || node.type === "hidden") continue;
        var hidden = false;
        for (var up = node; up && up !== dialog; up = up.parentNode) {
          if (up.hidden) { hidden = true; break; }
        }
        if (!hidden) { node.focus(); return; }
      }
      $("dl-cancel").focus();
    }

    /* `from` is the element that gets the focus back when the dialog closes. */
    function open(from) {
      if (isOpen()) return;
      opener = from || null;
      document.body.classList.add("modal-open");
      if (typeof dialog.showModal === "function") dialog.showModal();   // Esc closes it, focus stays inside
      else dialog.setAttribute("open", "");
      focusFirst();
    }

    function close() {
      if (typeof dialog.close === "function") {
        if (dialog.open) dialog.close();   // its "close" event finishes the job (afterClose)
      } else {
        dialog.removeAttribute("open");
        afterClose();
      }
    }

    function afterClose() {
      document.body.classList.remove("modal-open");
      var back = opener;
      opener = null;
      if (back && typeof back.focus === "function" && document.body.contains(back)) back.focus();
      if (handlers.close) handlers.close();
    }

    /* Esc (and the browser's own close) arrive here too. */
    dialog.addEventListener("close", function () {
      if (document.body.classList.contains("modal-open")) afterClose();
    });
    $("dl-cancel").addEventListener("click", function () { if (handlers.cancel) handlers.cancel(); else close(); });
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      if (handlers.submit) handlers.submit();
    });

    function show(id, text, hiddenWhenEmpty) {
      var node = $(id);
      node.textContent = text || "";
      if (hiddenWhenEmpty) node.hidden = !text;
    }

    return {
      el: dialog,
      isOpen: isOpen,
      open: open,
      close: close,
      focusFirst: focusFirst,
      onClose: function (fn) { handlers.close = fn; },
      onSubmit: function (fn) { handlers.submit = fn; },
      onCancel: function (fn) { handlers.cancel = fn; },
      setTitle: function (text) { show("dl-title", text); },
      setSource: function (text) { show("dl-source", text, true); },
      setNotice: function (text) { show("dl-notice", text, true); },
      setLookup: function (text, failed) {
        var node = $("probe-status");
        node.textContent = text || "";
        node.className = "note probe-status" + (failed ? " probe-failed" : "");
      },
      setError: function (text) { show("dl-error", text); },
      setSubmit: function (label, disabled) {
        $("dl-submit").textContent = label;
        $("dl-submit").disabled = !!disabled;
      },
      setCancelLabel: function (label) { $("dl-cancel").textContent = label; },
      setBusy: function (busy) {
        $("dl-submit").disabled = !!busy;
        $("dl-cancel").disabled = !!busy;
        form.setAttribute("aria-busy", busy ? "true" : "false");
      },
      /* Show the panel of one kind, hide the others (data-kind on the sections). */
      showKind: function (kind) {
        dialog.querySelectorAll("[data-kind]").forEach(function (panel) {
          panel.hidden = panel.dataset.kind !== kind;
        });
        dialog.dataset.kind = kind;
      },
      /* Show the named parts and hide the rest (data-dlg on the blocks; see Logic.dialogFields). */
      showFields: function (names) {
        dialog.querySelectorAll("[data-dlg]").forEach(function (block) {
          block.hidden = names.indexOf(block.dataset.dlg) < 0;
        });
      },
    };
  }

  root.DownloadDialog = { create: create };
})(window);
