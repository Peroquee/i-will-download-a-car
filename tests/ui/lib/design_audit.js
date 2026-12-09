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
 *   surface  a visible navigation surface (`allowed.surfaces`) is not lighter than the page, or
 *            has no background of its own;
 *   sticky   a source header (`allowed.stickyHeaders`) is not sticky at the top edge or has no
 *            opaque background of its own (#139);
 *   separator a hit (`allowed.noSeparators`) still draws a separator line of its own (#139);
 *   wrap     the buttons of a `.row-actions` line are not in one line;
 *   thumb    a picture's duration badge is not in its bottom right corner or covers its download icon;
 *   plain    a disclosure toggle or panel of the search page (`allowed.plain`) has a border or a fill (#157);
 *   corners  on a phone the menu button is not at the top left, or the language picker and VPN dot (the
 *            sidebar's foot) are not in the bottom left corner, or they lie over the page (#157);
 *   select   a visible `<select>` (`allowed.selects`) still shows the browser's own arrow (`appearance` is not
 *            none), has no chevron of ours, or the chevron sits more than `maxArrowGap` px after the chosen
 *            text (a select is as wide as its text, not the whole row, #160);
 *   dialog   an open dialog (`allowed.dialogs`) is not centred, not 10 vh from the top, not rounded,
 *            has no close button in its header, a footer whose buttons are not on the right, or
 *            sits on the bottom edge (#140).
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

  /* A computed CSS colour as its channels (rgb(...) or rgba(...)). */
  function channels(text) {
    var match = /rgba?\(([^)]+)\)/.exec(text || "");
    if (!match) return null;
    var parts = match[1].split(",").map(function (value) { return parseFloat(value); });
    if (parts.length < 3 || parts.some(function (value) { return isNaN(value); })) return null;
    return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
  }

  /* WCAG relative luminance: how light a surface is (a translucent colour is composited over
     `over`, the surface underneath). */
  function luminance(text, over) {
    var colour = channels(text);
    if (!colour) return null;
    if (colour.a < 1) {
      var base = channels(over || "") || { r: 0, g: 0, b: 0 };
      colour = {
        r: colour.r * colour.a + base.r * (1 - colour.a),
        g: colour.g * colour.a + base.g * (1 - colour.a),
        b: colour.b * colour.a + base.b * (1 - colour.a),
        a: 1,
      };
    }
    function linear(value) {
      value = value / 255;
      return value <= 0.04045 ? value / 12.92 : Math.pow((value + 0.055) / 1.055, 2.4);
    }
    return 0.2126 * linear(colour.r) + 0.7152 * linear(colour.g) + 0.0722 * linear(colour.b);
  }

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

    if (tag === "select" && allowed.selects) {
      var sel = getComputedStyle(node);
      var chosen = node.options[node.selectedIndex];
      var ctx = document.createElement("canvas").getContext("2d");
      ctx.font = sel.fontWeight + " " + sel.fontSize + " " + sel.fontFamily;
      var box = node.getBoundingClientRect();
      var textEnd = box.left + px(sel.paddingLeft) + ctx.measureText(chosen ? chosen.textContent : "").width;
      var arrowStart = box.right - allowed.selects.arrowRight - allowed.selects.arrowWidth;
      if (sel.appearance !== "none" && sel.webkitAppearance !== "none") {
        found.push("select: " + describe(node) + " shows the browser's own arrow (appearance " + sel.appearance + ")");
      } else if (sel.backgroundImage.indexOf(allowed.selects.chevron) < 0) {
        found.push("select: " + describe(node) + " has no chevron (" + allowed.selects.chevron + ")");
      } else if (arrowStart - textEnd > allowed.selects.maxArrowGap) {
        found.push("select: " + describe(node) + " has its chevron " + Math.round(arrowStart - textEnd) +
          " px after the text, more than " + allowed.selects.maxArrowGap + " px");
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

  /* The navigation has its own surface (#134): it must be lighter than the page. Measured, not
     read from a token, so a page background that drifts away from the rule is caught. */
  if (allowed.surfaces) {
    var page = document.querySelector(allowed.surfaces.page || "body");
    var pageColour = page ? getComputedStyle(page).backgroundColor : "";
    var pageLuminance = luminance(pageColour);
    Array.prototype.forEach.call(document.querySelectorAll(allowed.surfaces.nav), function (nav) {
      if (!visible(nav)) return;
      var navColour = getComputedStyle(nav).backgroundColor;
      var colour = channels(navColour);
      if (!colour) return;
      if (colour.a === 0) {
        found.push("surface: " + describe(nav) + " has no background of its own (" + navColour +
          " on " + pageColour + ")");
        return;
      }
      var navLuminance = luminance(navColour, pageColour);
      if (pageLuminance === null || navLuminance === null) return;
      if (navLuminance <= pageLuminance) {
        found.push("surface: " + describe(nav) + " is not lighter than the page (" + navColour +
          " on " + pageColour + ")");
      }
    });
  }

  /* A source header sticks to the top while its section scrolls (#139), and it is opaque so the
     hits do not show through it. */
  (allowed.stickyHeaders || []).forEach(function (selector) {
    Array.prototype.forEach.call(document.querySelectorAll(selector), function (header) {
      if (!visible(header)) return;
      var style = getComputedStyle(header);
      if (style.position !== "sticky") {
        found.push("sticky: " + describe(header) + " is " + style.position + ", not sticky");
      }
      if (px(style.top) !== 0) {
        found.push("sticky: " + describe(header) + " has top " + style.top + ", not 0");
      }
      var colour = channels(style.backgroundColor);
      if (!colour || colour.a < 1) {
        found.push("sticky: " + describe(header) + " has no opaque background (" + style.backgroundColor + ")");
      }
    });
  });

  /* Inside a source the hits are separated by spacing, not by a line (#139). */
  (allowed.noSeparators || []).forEach(function (selector) {
    Array.prototype.forEach.call(document.querySelectorAll(selector), function (hit) {
      if (!visible(hit)) return;
      var style = getComputedStyle(hit);
      var sides = ["Top", "Right", "Bottom", "Left"].filter(function (side) {
        return px(style["border" + side + "Width"]) > 0 && style["border" + side + "Style"] !== "none";
      });
      if (sides.length) {
        found.push("separator: " + describe(hit) + " draws a border on " + sides.join("/"));
      }
    });
  });

  /* The search page's disclosure toggles and panels are plain text with an arrow, never a box (#157). */
  if (allowed.plain) {
    allowed.plain.selectors.forEach(function (selector) {
      Array.prototype.forEach.call(document.querySelectorAll(selector), function (item) {
        if (!visible(item)) return;
        var style = getComputedStyle(item);
        var drawn = ["Top", "Right", "Bottom", "Left"].filter(function (side) {
          return px(style["border" + side + "Width"]) > 0 && style["border" + side + "Style"] !== "none";
        });
        var filled = style.backgroundColor !== "rgba(0, 0, 0, 0)" && style.backgroundColor !== "transparent";
        if (drawn.length || filled) {
          found.push("plain: " + describe(item) + " is drawn as a box or line (" +
            (drawn.length ? "border " + drawn.join("/") : "") + (filled ? " fill " + style.backgroundColor : "") +
            "), it must be plain text with an arrow");
        }
      });
    });
  }

  /* The corners (#157): the menu button top left on a phone; the language picker and VPN dot bottom left
     on every page, and never over the page's content. */
  var corners = allowed.corners;
  if (corners) {
    var vwidth = document.documentElement.clientWidth;
    var vheight = window.innerHeight;
    var phoneView = vwidth < corners.phoneBelow;
    var menu = document.querySelector(corners.menu);
    if (phoneView && menu && visible(menu)) {
      var m = menu.getBoundingClientRect();
      var layout = document.querySelector(corners.layout);
      var layoutTop = layout ? layout.getBoundingClientRect().top : 0; /* the alert and update strips sit above it */
      if (m.left > corners.edge || m.top - layoutTop > corners.edge * 2) {
        found.push("corners: the menu button is " + Math.round(m.left) + " px from the left and " + Math.round(m.top - layoutTop) +
          " px from the top of the page, not at the top left");
      }
    }
    var foot = document.querySelector(corners.foot);
    if (foot && visible(foot)) {
      var f = foot.getBoundingClientRect();
      var pageBox = document.querySelector(corners.page);
      var pageBottom = pageBox ? pageBox.getBoundingClientRect().bottom : 0;
      if (f.left > corners.edge * 2) {
        found.push("corners: the language picker and VPN dot start " + Math.round(f.left) + " px from the left, not in the left corner");
      }
      if (phoneView) {
        var docBottom = document.documentElement.scrollHeight;
        if (docBottom - (f.bottom + window.scrollY) > corners.edge) {
          found.push("corners: the language picker and VPN dot are not the last row at the bottom of the page");
        }
        if (f.top < pageBottom - 1) {
          found.push("corners: the language picker and VPN dot lie over the page's content");
        }
      } else if (vheight - f.bottom > corners.edge * 2 || f.bottom > vheight) {
        found.push("corners: the language picker and VPN dot are not in the bottom left corner of the screen");
      }
    }
  }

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
  /* dialog (#140): every open dialog has the one look of docs/design.md "The dialog": centred, 10 vh
     from the top, rounded, a close button in its header, a footer with the buttons on the right, a
     body that scrolls by itself, and never a sheet on the bottom edge (not even on a phone). */
  var rules = allowed.dialogs;
  if (rules) {
    Array.prototype.forEach.call(document.querySelectorAll(rules.selector), function (dialog) {
      if (!visible(dialog)) return;
      var rect = dialog.getBoundingClientRect();
      var vw = document.documentElement.clientWidth;
      var vh = window.innerHeight;
      var name = describe(dialog);
      var phone = vw < rules.phoneBelow;
      if (Math.abs(rect.left - (vw - rect.right)) > rules.centreTolerance) {
        found.push("dialog: " + name + " is not centred (" + Math.round(rect.left) + " px left, " + Math.round(vw - rect.right) + " px right)");
      }
      var top = rect.top / vh * 100;
      if (Math.abs(top - rules.topVh) > rules.topTolerance) {
        found.push("dialog: " + name + " starts " + top.toFixed(1) + " vh from the top, not " + rules.topVh + " vh");
      }
      var radius = parseFloat(getComputedStyle(dialog).borderTopLeftRadius) || 0;
      if (radius < rules.radius[0] || radius > rules.radius[1]) {
        found.push("dialog: " + name + " has a corner radius of " + radius + " px, not " + rules.radius.join("-"));
      }
      if (phone) {
        if (Math.abs(rect.left - rules.phoneMargin) > 2) {
          found.push("dialog: " + name + " has a side margin of " + Math.round(rect.left) + " px on a phone, not " + rules.phoneMargin);
        }
      } else {
        /* the channel popup is a grid of tiles and may be wider (#150): its own range */
        var range = rules.wide && dialog.matches(rules.wide.selector) ? rules.wide.width : rules.width;
        if (rect.width < range[0] || rect.width > range[1]) {
          found.push("dialog: " + name + " is " + Math.round(rect.width) + " px wide, not " + range.join("-"));
        }
      }
      if (rect.bottom > vh - rules.bottomGap) {
        found.push("dialog: " + name + " reaches the bottom edge of the screen (a sheet is not allowed)");
      }
      var close = dialog.querySelector(".modal-head button.modal-close");
      if (!close || !visible(close) || !(close.getAttribute("aria-label") || "").trim()) {
        found.push("dialog: " + name + " has no visible close button with a name in its header");
      }
      var body = dialog.querySelector(".modal-body");
      if (!body || ["auto", "scroll"].indexOf(getComputedStyle(body).overflowY) < 0) {
        found.push("dialog: " + name + " has no body that scrolls by itself");
      }
      var foot = dialog.querySelector(".modal-foot");
      if (foot) {
        var buttons = Array.prototype.filter.call(foot.querySelectorAll("button"), visible);
        var footRight = foot.getBoundingClientRect().right;
        var last = buttons.length ? buttons[buttons.length - 1].getBoundingClientRect().right : 0;
        if (!buttons.length || footRight - last > rules.footPadding) {
          found.push("dialog: the buttons of " + name + " are not on the right of its footer");
        }
      }
    });
  }
  /* thumbnails (#140 follow-up): the duration badge sits in the bottom right corner of the picture and
     never covers the round download icon in its middle (the nearest point of the badge is outside the
     circle), on a phone where the icon is bigger as well as on a computer. */
  var thumbs = allowed.thumbs;
  if (thumbs) {
    Array.prototype.forEach.call(document.querySelectorAll(thumbs.selector), function (thumb) {
      var badge = thumb.querySelector(thumbs.badge);
      var icon = thumb.querySelector(thumbs.icon);
      if (!badge || !icon || !visible(thumb) || !visible(badge) || !visible(icon)) return;
      var box = thumb.getBoundingClientRect();
      var b = badge.getBoundingClientRect();
      var i = icon.getBoundingClientRect();
      var name = describe(thumb);
      if (Math.abs(box.right - b.right) > thumbs.cornerTolerance || Math.abs(box.bottom - b.bottom) > thumbs.cornerTolerance) {
        found.push("thumb: the duration badge of " + name + " is not in the bottom right corner of the picture");
      }
      var cx = i.left + i.width / 2;
      var cy = i.top + i.height / 2;
      var radius = Math.min(i.width, i.height) / 2;
      var nearX = Math.max(b.left, Math.min(cx, b.right));
      var nearY = Math.max(b.top, Math.min(cy, b.bottom));
      var gap = Math.sqrt((nearX - cx) * (nearX - cx) + (nearY - cy) * (nearY - cy)) - radius;
      if (gap < 0) {
        found.push("thumb: the duration badge of " + name + " covers the download icon (" + Math.round(-gap * 10) / 10 + " px)");
      }
    });
  }
  return { found: found, seen: seen };
})
