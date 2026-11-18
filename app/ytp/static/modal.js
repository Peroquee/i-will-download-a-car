/* One look and one motion for every dialog of the app (#140): the download dialog, the subscription
   Settings window and the How-to guide are all `dialog.modal` (header with the title and a close
   button, a body that scrolls, a footer with the buttons; docs/design.md, "The dialog").

   This file is only the motion and the close paths they share:
   - `Modal.open(dialog)` shows it as a modal (Esc closes it, focus stays inside); the 120 ms rise
     is plain CSS on `dialog.modal[open]`.
   - `Modal.close(dialog)` plays the reverse for 120 ms (`data-closing`) and then closes it; under
     `prefers-reduced-motion` and without a real layout (the node test DOM) it closes at once.
   - `Modal.attach(dialog)` makes Esc take that same way out (the browser's own Esc would skip the
     exit animation).
   A closed dialog keeps `data-closing` off, so a dialog that is opened again is never half shut. */
(function (root) {
  "use strict";

  var DURATION = 120;
  var MOTION = "(prefers-reduced-motion: reduce)";

  function reducedMotion() {
    if (typeof root.matchMedia !== "function") return false;
    var query = root.matchMedia(MOTION);
    return !!(query && query.matches);
  }

  function canAnimate(dialog) {
    return !reducedMotion() && typeof dialog.getBoundingClientRect === "function"
      && typeof root.getComputedStyle === "function"
      && dialog.getBoundingClientRect().height > 0;
  }

  function open(dialog) {
    dialog.removeAttribute("data-closing");
    if (typeof dialog.showModal === "function") {
      if (!dialog.open) dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
  }

  function finish(dialog) {
    dialog.removeAttribute("data-closing");
    if (typeof dialog.close === "function") {
      if (dialog.open) dialog.close();
    } else {
      dialog.removeAttribute("open");
    }
  }

  function close(dialog) {
    if (!dialog.open && !dialog.hasAttribute("open")) return;
    if (dialog.hasAttribute("data-closing")) return;
    if (!canAnimate(dialog)) {
      finish(dialog);
      return;
    }
    dialog.setAttribute("data-closing", "");
    root.setTimeout(function () { finish(dialog); }, DURATION);
  }

  /* Esc: the same way out as a button, with the exit animation. */
  function attach(dialog) {
    dialog.addEventListener("cancel", function (event) {
      event.preventDefault();
      close(dialog);
    });
  }

  root.Modal = { open: open, close: close, attach: attach };
})(window);
