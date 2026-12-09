/* A short fixed choice (two to four options) as a segmented control (#160): a group of radio buttons
   styled as one `.segmented` strip. The group element behaves like the `<select>` it replaced for the
   page's scripts: `.value` (the ticked option, "" when none), `.disabled`, and a `change` event on the
   group (the radios' own `change` bubbles up to it). A line of text under the strip can say more about
   the chosen option: the group names it in `data-note` (the id of a `.note`), each radio carries the text
   key in `data-note` (the note then follows the choice and the language like any `data-i18n` text). */
(function (root) {
  "use strict";

  var translate = null;

  function radios(group) {
    return Array.prototype.slice.call(group.querySelectorAll("input"));
  }

  function chosen(group) {
    var list = radios(group).filter(function (radio) { return radio.checked; });
    return list.length ? list[0] : null;
  }

  /* The note under the strip follows the ticked option. */
  function showNote(group) {
    var id = group.dataset.note;
    var note = id ? document.getElementById(id) : null;
    var radio = chosen(group);
    if (!note || !radio || !radio.dataset.note) return;
    note.dataset.i18n = radio.dataset.note;
    if (translate) note.textContent = translate(radio.dataset.note);
  }

  function upgrade(group) {
    Object.defineProperty(group, "value", {
      configurable: true,
      get: function () { var radio = chosen(group); return radio ? radio.value : ""; },
      set: function (value) {
        radios(group).forEach(function (radio) { radio.checked = radio.value === String(value); });
        showNote(group);
      },
    });
    Object.defineProperty(group, "disabled", {
      configurable: true,
      get: function () {
        var all = radios(group);
        return all.length > 0 && all.every(function (radio) { return radio.disabled; });
      },
      set: function (off) {
        radios(group).forEach(function (radio) { radio.disabled = !!off; });
        group.classList.toggle("segmented-off", !!off);
      },
    });
    group.addEventListener("change", function () { showNote(group); });
  }

  function upgradeAll() {
    document.querySelectorAll("[data-choice]").forEach(upgrade);
  }

  root.Segmented = {
    upgradeAll: upgradeAll,
    upgrade: upgrade,
    /* app.js hands over its `t`, so a note can be written at once when the choice changes. */
    setTranslate: function (fn) { translate = fn; },
  };
})(window);
