// Exercises the one disclosure helper (#139) without a browser: the same factory the page uses,
// with a window stub that records timers. Reports JSON so a Python test can assert it.
const path = require("path");

const staticDir = process.argv[2];
const make = require(path.join(staticDir, "collapse.js"));

function panel(hidden) {
  return {
    hidden,
    scrollHeight: 120,
    offsetHeight: 120,
    style: {},
    attrs: hidden ? { hidden: "" } : {},
    setAttribute(key, value) { this.attrs[key] = String(value); },
    removeAttribute(key) { delete this.attrs[key]; },
    getAttribute(key) { return key in this.attrs ? this.attrs[key] : null; },
    hasAttribute(key) { return key in this.attrs; },
    contains() { return false; },
  };
}

function trigger() {
  return {
    attrs: { "aria-expanded": "false" },
    setAttribute(key, value) { this.attrs[key] = String(value); },
    hasAttribute(key) { return key in this.attrs; },
    getAttribute(key) { return key in this.attrs ? this.attrs[key] : null; },
    focus() { this.focused = true; },
  };
}

function windowStub(reduced) {
  const timers = [];
  return {
    timers,
    document: { activeElement: null },
    matchMedia(query) { return { matches: reduced && query.indexOf("prefers-reduced-motion") >= 0 }; },
    setTimeout(fn, ms) { timers.push({ fn, ms }); return timers.length; },
    clearTimeout(id) { if (timers[id - 1]) timers[id - 1].cancelled = true; },
  };
}

function run(reduced) {
  const root = windowStub(reduced);
  const collapse = make(root);
  const control = trigger();
  const body = panel(true);
  const result = {};

  collapse.set(control, body, true);
  result.openHidden = body.hidden;
  result.openExpanded = control.attrs["aria-expanded"];
  result.openHeight = body.style.height;
  result.openTimers = root.timers.filter((timer) => !timer.cancelled).length;
  result.openDuration = root.timers.length ? root.timers[root.timers.length - 1].ms : null;
  result.openAnimating = body.attrs["data-animating"] || null;

  // A second call with the same state must not start another animation.
  collapse.set(control, body, true);
  result.idleTimers = root.timers.filter((timer) => !timer.cancelled).length;

  root.timers.splice(0).forEach((timer) => { if (!timer.cancelled) timer.fn(); });
  result.afterOpenHeight = body.style.height;
  result.afterOpenAnimating = body.attrs["data-animating"] || null;

  collapse.set(control, body, false);
  result.closeHiddenBefore = body.hidden;
  result.closeExpanded = control.attrs["aria-expanded"];
  result.closeTimers = root.timers.filter((timer) => !timer.cancelled).length;
  result.closeAnimating = body.attrs["data-animating"] || null;
  root.timers.splice(0).forEach((timer) => { if (!timer.cancelled) timer.fn(); });
  result.closeHiddenAfter = body.hidden;
  result.closeInert = body.attrs.inert === "";
  result.afterCloseAnimating = body.attrs["data-animating"] || null;
  // a close that interrupts an opening one: the mark is the new animation's, never left behind
  const again = panel(true);
  collapse.set(control, again, true);
  collapse.set(control, again, false);
  result.interruptedAnimating = again.attrs["data-animating"] || null;
  root.timers.splice(0).forEach((timer) => { if (!timer.cancelled) timer.fn(); });
  result.interruptedAfter = again.attrs["data-animating"] || null;
  return result;
}

console.log(JSON.stringify({ animated: run(false), reduced: run(true) }));
