/* The design audit (#129): what docs/design.md says, as a check on the page the browser shows.
 *
 * Run it with `Execute Javascript` as `return (<this file>)(<allowed>)`. It looks at every visible
 * element and returns a list of violations (strings, empty = clean):
 *
 *   frame    an element that is not on the list of things that may have a frame (`allowed.framed`,
 *            CSS selectors) has a border on three or more sides, or a rounded corner together with a
 *            border or a background of its own;
 *   variant  a visible button whose computed style (height, padding, font, radius, colours) is
 *            none of `allowed.buttons` (the variants of docs/design.md for this screen kind);
 *   wrap     the buttons of a `.row-actions` line are not in one line.
 *
 * Nothing here is app specific except the selectors in `allowed`: the list lives in
 * tests/ui/lib/design_rules.json and is the machine-readable twin of docs/design.md.
 */
(function (allowed) {
  "use strict";
  var found = [];

  function visible(node) {
    if (!node.getClientRects().length) return false;
    var style = getComputedStyle(node);
    return style.visibility !== "hidden" && style.display !== "none";
  }

  function describe(node) {
    var text = (node.textContent || "").replace(/\s+/g, " ").trim().slice(0, 30);
    var id = node.id ? "#" + node.id : "";
    var cls = typeof node.className === "string" && node.className.trim()
      ? "." + node.className.trim().split(/\s+/).join(".") : "";
    return node.tagName.toLowerCase() + id + cls + (text ? ' "' + text + '"' : "");
  }

  function matchesAny(node, selectors) {
    return selectors.some(function (selector) { return node.matches(selector); });
  }

  function px(value) { return Math.round(parseFloat(value) || 0); }

  /* The look of a button as a comparable text. The minimum height, not the drawn one: a button in a
     line is stretched to its tallest neighbour, which is no look of its own. */
  function look(node) {
    var s = getComputedStyle(node);
    return [
      "minh" + px(s.minHeight),
      "minw" + px(s.minWidth),
      "pad" + px(s.paddingTop) + "/" + px(s.paddingRight),
      "font" + px(s.fontSize) + "/" + s.fontWeight,
      "radius" + px(s.borderTopLeftRadius),
      "bg " + s.backgroundColor,
      "ink " + s.color,
      "border" + px(s.borderTopWidth),
    ].join(" ");
  }

  function isVariant(node, text) {
    return allowed.variants.some(function (variant) {
      return variant.look === text && (!variant.only || node.matches(variant.only));
    });
  }

  var all = document.querySelectorAll("body *");
  for (var i = 0; i < all.length; i++) {
    var node = all[i];
    if (!visible(node)) continue;
    var tag = node.tagName.toLowerCase();
    if (tag === "svg" || node.closest("svg") || tag === "option" || tag === "script") continue;

    if (tag === "button") {
      var text = look(node);
      if (!isVariant(node, text)) {
        found.push("variant: " + describe(node) + " looks like [" + text + "], which is no variant of docs/design.md for it");
      }
    }

    if (matchesAny(node, allowed.framed)) continue;
    var s = getComputedStyle(node);
    var sides = ["Top", "Right", "Bottom", "Left"].filter(function (side) {
      return px(s["border" + side + "Width"]) > 0 && s["border" + side + "Style"] !== "none";
    }).length;
    var rounded = px(s.borderTopLeftRadius) > 0 || px(s.borderTopRightRadius) > 0 ||
      px(s.borderBottomLeftRadius) > 0 || px(s.borderBottomRightRadius) > 0;
    var filled = s.backgroundColor !== "rgba(0, 0, 0, 0)" && s.backgroundColor !== "transparent";
    if (sides >= 3) {
      found.push("frame: " + describe(node) + " has a border on " + sides + " sides");
    } else if (rounded && (sides > 0 || filled)) {
      found.push("frame: " + describe(node) + " has rounded corners (" + s.borderTopLeftRadius + ") and a border or a background");
    }
  }

  allowed.oneLine.forEach(function (selector) {
    Array.prototype.forEach.call(document.querySelectorAll(selector), function (row) {
      if (!visible(row)) return;
      var tops = Array.prototype.filter.call(row.querySelectorAll("button"), function (b) {
        return visible(b) && !b.closest(".job-confirm");
      }).map(function (b) { return Math.round(b.getBoundingClientRect().top); });
      if (tops.length && Math.max.apply(null, tops) - Math.min.apply(null, tops) > 12) {
        found.push("oneline: the buttons of " + describe(row) + " are not in one line (tops " + tops.join(",") + ")");
      }
    });
  });
  return found;
})
