"""Helpers the YouTube job tests share (#126)."""

from __future__ import annotations


def record_embed_calls(monkeypatch) -> list[tuple[str, object, str | None]]:
    """Replace `embed_tags` with a recorder: each call is `(file name, tags, cover name)`.

    The podcast and music tests both assert what a finished audio file is tagged with; this is the
    one fake, so a changed `embed_tags` signature is fixed here (#126).
    """
    calls: list[tuple[str, object, str | None]] = []

    def fake_embed(path, tags, cover=None, **kwargs):
        calls.append((path.name, tags, cover.name if cover else None))
        return True

    monkeypatch.setattr("ytp.youtube_jobs.embed_tags", fake_embed)
    return calls
