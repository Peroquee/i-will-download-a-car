"""What the SponsorBlock guards (ytp/sponsorblock.py) rely on in yt-dlp (issue #152).

The guards subclass three yt-dlp postprocessors and the privacy argument rests on how yt-dlp makes the
lookup. An update of yt-dlp (Renovate, a 0-day release) that renames or reshapes any of it must fail
HERE, loudly, instead of silently dropping a guard or a privacy property. If this test fails after an
update: read the new yt-dlp code, adapt `ytp/sponsorblock.py` and the tests of it, and only then adapt
this pin."""

# ruff: noqa: E501

from __future__ import annotations

import inspect

import pytest

from ytp import sponsorblock

pytestmark = pytest.mark.unit


def params(function) -> list[str]:
    return list(inspect.signature(function).parameters)


def test_the_postprocessor_classes_the_guards_subclass_exist_with_these_signatures():
    from yt_dlp.postprocessor.ffmpeg import FFmpegMetadataPP
    from yt_dlp.postprocessor.modify_chapters import ModifyChaptersPP
    from yt_dlp.postprocessor.sponsorblock import SponsorBlockPP

    assert params(SponsorBlockPP.__init__) == ["self", "downloader", "categories", "api"]
    assert params(SponsorBlockPP.run) == ["self", "info"]
    assert params(ModifyChaptersPP.__init__) == [
        "self", "downloader", "remove_chapters_patterns", "remove_sponsor_segments", "remove_ranges",
        "sponsorblock_chapter_title", "force_keyframes",
    ]  # fmt: skip
    assert params(ModifyChaptersPP.run) == ["self", "info"]
    assert params(ModifyChaptersPP.remove_chapters) == [
        "self", "filename", "ranges_to_cut", "concat_opts", "force_keyframes",
    ]  # fmt: skip
    assert params(ModifyChaptersPP._get_real_video_duration) == ["self", "filepath", "fatal"]
    assert params(FFmpegMetadataPP.__init__) == [
        "self", "downloader", "add_metadata", "add_chapters", "add_infojson",
    ]  # fmt: skip
    assert params(FFmpegMetadataPP.run) == ["self", "info"]


def test_the_guard_attributes_exist_in_the_classes_we_configure():
    from yt_dlp.postprocessor.modify_chapters import ModifyChaptersPP
    from yt_dlp.postprocessor.sponsorblock import SponsorBlockPP

    guarded = sponsorblock._classes()
    assert [cls.__name__ for cls in guarded] == [
        "GuardedSponsorBlockPP", "GuardedModifyChaptersPP", "GuardedMetadataPP",
    ]  # fmt: skip
    assert issubclass(guarded[0], SponsorBlockPP)
    assert issubclass(guarded[1], ModifyChaptersPP)
    # the privacy tests read these private attributes of the objects yt-dlp builds
    source = inspect.getsource(SponsorBlockPP.__init__)
    assert "self._categories" in source
    assert "self._API_URL" in source
    source = inspect.getsource(ModifyChaptersPP.__init__)
    assert "self._remove_sponsor_segments" in source
    assert "self._force_keyframes" in source


def test_the_lookup_still_goes_through_the_downloader_that_carries_the_proxy():
    """The whole privacy argument: the lookup is made with the `urlopen` of the YoutubeDL object, the
    one that is given the proxy, not with an HTTP client of its own."""
    from yt_dlp.postprocessor.common import PostProcessor
    from yt_dlp.postprocessor.sponsorblock import SponsorBlockPP

    assert "self._downloader.urlopen(" in inspect.getsource(PostProcessor._download_json)
    assert "self._download_json(" in inspect.getsource(SponsorBlockPP._get_sponsor_segments)
    for forbidden in ("urllib.request", "requests.", "http.client", "socket."):
        assert forbidden not in inspect.getsource(SponsorBlockPP), forbidden
        assert forbidden not in inspect.getsource(PostProcessor._download_json), forbidden


def test_the_lookup_still_sends_a_four_character_hash_prefix_and_not_the_id():
    from yt_dlp.postprocessor.sponsorblock import SponsorBlockPP

    source = inspect.getsource(SponsorBlockPP._get_sponsor_segments)
    assert "hashlib.sha256(video_id.encode('ascii')).hexdigest()" in source
    assert "video_hash[:4]" in source
    assert "/api/skipSegments/{video_hash[:4]}" in source
    assert "videoID" in source  # the answer is filtered here, the service is not told which video


def test_the_default_address_and_the_categories_are_still_yt_dlps():
    from yt_dlp.postprocessor.modify_chapters import ModifyChaptersPP
    from yt_dlp.postprocessor.sponsorblock import SponsorBlockPP

    assert inspect.signature(SponsorBlockPP.__init__).parameters["api"].default == sponsorblock.API
    assert set(sponsorblock.CATEGORIES) <= set(SponsorBlockPP.CATEGORIES)
    # a category we offer for removal must not be one yt-dlp refuses to cut (marker-only categories)
    assert not set(sponsorblock.CATEGORIES) & set(SponsorBlockPP.NON_SKIPPABLE_CATEGORIES)
    assert ModifyChaptersPP.__name__ == "ModifyChaptersPP"


def test_the_youtubedl_hooks_the_registration_uses_exist():
    import yt_dlp
    from yt_dlp.YoutubeDL import POSTPROCESS_WHEN

    assert params(yt_dlp.YoutubeDL.add_post_processor) == ["self", "pp", "when"]
    assert {"after_filter", "post_process"} <= set(POSTPROCESS_WHEN)
    assert params(yt_dlp.YoutubeDL.run_all_pps)[:3] == ["self", "key", "info"]
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        assert {"after_filter", "post_process"} <= set(ydl._pps)  # the private list the tests read


def test_the_helper_that_puts_the_original_back_finds_yt_dlps_name_for_it():
    """`ModifyChaptersPP.run` moves the original to `prepend_extension(path, "uncut")` and the cut file in
    its place; `_put_the_original_back` must look for exactly that name."""
    from yt_dlp.postprocessor.modify_chapters import ModifyChaptersPP
    from yt_dlp.utils import prepend_extension

    assert prepend_extension("/w/abc.mp4", "uncut") == "/w/abc.uncut.mp4"
    source = inspect.getsource(ModifyChaptersPP.run)
    assert "prepend_extension(in_file, 'uncut')" in source
    assert "os.replace(in_file, uncut_file)" in source
    assert "os.replace(out_file, in_file)" in source
