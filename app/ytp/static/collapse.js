/* One short open/close animation for every disclosure of the app (#139).

   The page has several sections that open and close with a button carrying `aria-expanded`:
   the search options, a source's header, the episodes of a podcast, a hit's editor, the
   subscribe editor and the navigation's sub-menus. They all use this one helper instead of
   their own animation code. It animates height and opacity for 180 ms ease-out; the chevron's
   own transition is in app.css.

   `prefers-reduced-motion: reduce` turns the animation off completely: the panel is shown or
   hidden at once (no height transition, no timer). Without a real layout (the node test DOM)
   the helper also changes the state at once, because there is no height to animate.

   After closing, the panel is `hidden` and `inert`: a screen reader and the keyboard cannot
   reach it any more. While a panel is closing, focus that sits inside it is put back on the
   trigger, so it never disappears with the content. The helper writes `aria-expanded` only on
   a trigger that already has that attribute (a checkbox that opens a numbered editor is no
   disclosure button and gets none).

   While the 180 ms animation runs the panel carries `data-animating="true"` (removed when it
   ends or is cancelled, never set without an animation). A browser test waits for the attribute
   to go instead of sleeping a fixed time.

   The helper is a factory so the node test can give it its own window. In the page it is
   `window.Collapse`. */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory;
  } else {
    root.Collapse = factory(root);
  }
})(this, function (root) {
  "use strict";

  var DURATION = 180;
  var MOTION = "(prefers-reduced-motion: reduce)";

  function reducedMotion() {
    if (typeof root.matchMedia !== "function") return false;
    var query = root.matchMedia(MOTION);
    return !!(query && query.matches);
  }

  function canAnimate(panel) {
    return !reducedMotion()
      && typeof root.setTimeout === "function"
      && panel != null
      && panel.style != null
      && typeof panel.scrollHeight === "number";
  }

  function clearInline(panel) {
    if (!panel || !panel.style) return;
    panel.style.transition = "";
    panel.style.height = "";
    panel.style.overflow = "";
    panel.style.opacity = "";
  }

  function cancel(panel) {
    if (panel._collapseTimer != null && typeof root.clearTimeout === "function") {
      root.clearTimeout(panel._collapseTimer);
    }
    panel._collapseTimer = null;
    clearInline(panel);
    clearAnimating(panel);
  }

  function clearAnimating(panel) {
    if (panel && typeof panel.removeAttribute === "function") panel.removeAttribute("data-animating");
  }

  function hide(panel) {
    clearInline(panel);
    panel.hidden = true;
    if (typeof panel.setAttribute === "function") panel.setAttribute("inert", "");
  }

  function show(panel) {
    panel.hidden = false;
    if (typeof panel.removeAttribute === "function") panel.removeAttribute("inert");
    if ("inert" in panel) panel.inert = false;
  }

  function animate(panel, from, to, done) {
    if (typeof panel.setAttribute === "function") panel.setAttribute("data-animating", "true");
    panel.style.transition = "none";
    panel.style.overflow = "hidden";
    panel.style.height = from + "px";
    panel.style.opacity = from === 0 ? "0" : "1";
    /* A read of the drawn height makes the browser take "none" as the starting point, so the
       transition below runs from `from`, not from whatever the panel had before. */
    if (typeof panel.offsetHeight === "number") void panel.offsetHeight;
    panel.style.transition = "height " + DURATION + "ms ease-out, opacity " + DURATION + "ms ease-out";
    panel.style.height = to + "px";
    panel.style.opacity = to === 0 ? "0" : "1";
    panel._collapseTimer = root.setTimeout(function () {
      panel._collapseTimer = null;
      clearAnimating(panel);
      if (typeof done === "function") done();
    }, DURATION);
  }

  /* Show or hide `panel` and set the trigger's `aria-expanded`. Calling it again with the same
     state does nothing (a re-render must not restart the animation). `options.animate: false`
     is for the page load, where the navigation's current group is open before the user did
     anything. */
  function set(trigger, panel, open, options) {
    if (!panel) return;
    options = options || {};
    if (trigger && typeof trigger.setAttribute === "function"
        && typeof trigger.hasAttribute === "function" && trigger.hasAttribute("aria-expanded")) {
      trigger.setAttribute("aria-expanded", open ? "true" : "false");
    }
    var known = panel._collapseOpen;
    if (known === undefined) known = !panel.hidden;
    if (known === open) return;
    panel._collapseOpen = open;
    cancel(panel);

    if (open) {
      show(panel);
      if (options.animate === false || !canAnimate(panel)) {
        clearInline(panel);
        return;
      }
      var height = panel.scrollHeight;
      animate(panel, 0, height, function () { clearInline(panel); });
      return;
    }

    /* The focus must not vanish with the content: put it on the trigger before the panel closes. */
    if (root.document && root.document.activeElement && typeof panel.contains === "function"
        && panel.contains(root.document.activeElement) && trigger
        && typeof trigger.focus === "function") {
      trigger.focus();
    }
    if (panel.hidden || options.animate === false || !canAnimate(panel)) {
      hide(panel);
      return;
    }
    var closedFrom = panel.scrollHeight;
    animate(panel, closedFrom, 0, function () { hide(panel); });
  }

  return { set: set, DURATION: DURATION };
});
