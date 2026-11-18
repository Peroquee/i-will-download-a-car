"""The one dialog style of #140: the three dialogs share the markup the design guard checks.

A header with the title and a close button, a body, a footer with the buttons; and the CSS has the
numbers of docs/design.md. The geometry itself (centred, 10 vh, radius, width) is checked in a real
browser by tests/ui/robot/15_design.robot."""

from __future__ import annotations

import re

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import MAGNET_LINK, open_dialog, page
from ytp.web import STATIC_DIR

pytestmark = pytest.mark.unit

HTML = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
CSS = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
DIALOGS = {
    "download-dialog": "dl-close",
    "sub-settings": "sub-settings-close",
    "howto": "howto-close",
}


def dialog(identifier: str) -> str:
    start = HTML.index(f'<dialog id="{identifier}"')
    return HTML[start : HTML.index("</dialog>", start)]


@pytest.mark.parametrize(("identifier", "close"), sorted(DIALOGS.items()))
def test_every_dialog_has_a_header_with_a_named_close_button_and_a_body(identifier, close):
    text = dialog(identifier)
    assert re.search(rf'<dialog id="{identifier}" class="modal[ "]', HTML)
    assert 'aria-labelledby="' in text.split(">", 1)[0]
    head = text[text.index('<div class="modal-head">') :]
    head = head[: head.index("</div>")]
    assert "<h2 id=" in head
    assert f'<button type="button" id="{close}" class="ghost small modal-close"' in head
    assert 'data-i18n-label="modal.close"' in head
    assert '<div class="modal-body">' in text


@pytest.mark.parametrize("identifier", ["download-dialog", "sub-settings"])
def test_a_dialog_with_actions_has_a_footer_with_cancel_before_the_primary_button(identifier):
    foot = dialog(identifier)
    foot = foot[foot.index('<div class="modal-foot actions">') :]
    assert foot.index('class="ghost"') < foot.index('class="primary"')


def test_the_css_is_the_look_of_the_design_page():
    block = CSS[CSS.index("dialog.modal {") : CSS.index("}", CSS.index("dialog.modal {"))]
    assert "margin: 10vh auto auto" in block, "10 vh from the top, centred"
    assert "border-radius: 10px" in block
    assert "max-height: 80vh" in block
    assert "calc(100% - 32px)" in block, "16 px at each side on a phone"
    assert "bottom sheet" not in CSS.lower() or "no bottom sheet" in CSS.lower()
    assert "margin: auto 0 0" not in CSS, "the sheet of step A is gone"
    assert "@media (prefers-reduced-motion: reduce)" in CSS
    assert "dialog.modal[open], dialog.modal[data-closing] { animation: none; }" in CSS


@needs_node
def test_the_close_button_closes_the_download_dialog_like_cancel():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"read": "#download-dialog"},
            {"click": "#dl-close"},
            {"read": "#download-dialog"},
            {"read": "#submit"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#submit"]["active"] == "submit"


@needs_node
def test_esc_takes_the_same_way_out_through_the_modal_helper():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"cancel": "#download-dialog"},
            {"read": "#download-dialog"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#download-dialog"]["open"] is False
