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
 *   focusring the element that has the focus is no control (a status line the script focused) and
 *            shows an outline or a shadow ring;
 *   wrap     the buttons of a `.row-actions` line are not in one line.
 *
 * Nothing here is app specific except the selectors in `allowed`: the list lives in
 * tests/ui/lib/design_rules.json and is the machine-readable twin of docs/design.md.
 */
(function (allowed) {
  "use strict";
  var found = [];
  var seen = [];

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

  /* The name of the variant this button is, or "" when it is none. */
  function variantOf(node, text) {
    var hit = allowed.variants.filter(function (variant) {
      return variant.look === text && (!variant.only || node.matches(variant.only));
    })[0];
    return hit ? hit.name : "";
  }

  var all = document.querySelectorAll("body *");
  for (var i = 0; i < all.length; i++) {
    var node = all[i];
    if (!visible(node)) continue;
    var tag = node.tagName.toLowerCase();
    if (tag === "svg" || node.closest("svg") || tag === "option" || tag === "script") continue;

    if (tag === "button") {
      var text = look(node);
      var name = variantOf(node, text);
      if (!name) {
        found.push("variant: " + describe(node) + " looks like [" + text + "], which is no variant of docs/design.md for it");
      } else {
        seen.push({
          variant: name,
          height: Math.round(node.getBoundingClientRect().height),
          what: describe(node),
        });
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

  /* Things that are no button but must be drawn as high as one: they join the `sameheight` memory as that
     button variant. */
  (allowed.heightLike || []).forEach(function (rule) {
    Array.prototype.forEach.call(document.querySelectorAll(rule.selector), function (item) {
      if (!visible(item)) return;
      seen.push({
        variant: rule.like,
        height: Math.round(item.getBoundingClientRect().height),
        what: describe(item),
      });
    });
  });

  Array.prototype.forEach.call(
    document.querySelectorAll("input[type=checkbox]:checked"),
    function (box) {
      if (!visible(box)) return;
      var mark = getComputedStyle(box).accentColor;
      if (mark !== allowed.selection.checked) {
        found.push("selected: " + describe(box) + " is ticked with the mark " + mark + ", not " + allowed.selection.checked);
      }
    }
  );
  allowed.selection.chosen.forEach(function (rule) {
    Array.prototype.forEach.call(document.querySelectorAll(rule.selector), function (item) {
      if (!visible(item)) return;
      var style = getComputedStyle(item);
      if (style.backgroundColor !== rule.background || px(style.fontWeight) < 600) {
        found.push("selected: " + describe(item) + " (the chosen one) has the background " + style.backgroundColor +
          " and weight " + style.fontWeight + ", not " + rule.background + " and a semibold text");
      }
    });
  });

  /* The focus the script moved to a text (a status line) shows no ring: only real controls do. */
  var focused = document.activeElement;
  if (focused && focused !== document.body && visible(focused) &&
      !focused.matches("button, input, select, textarea, a, summary, [contenteditable]")) {
    var focus = getComputedStyle(focused);
    var outlined = focus.outlineStyle !== "none" && px(focus.outlineWidth) > 0;
    if (outlined || focus.boxShadow !== "none") {
      found.push("focusring: " + describe(focused) + " is no control but shows a focus ring (" +
        (outlined ? "outline " + focus.outline : "shadow " + focus.boxShadow) + ")");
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
  return { found: found, seen: seen };
})
