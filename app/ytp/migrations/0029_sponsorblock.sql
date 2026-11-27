-- SponsorBlock per subscription (issue #152).
--
-- `subscriptions.sponsorblock`: what happens to the sponsor segments of this channel's new videos:
-- 'off' (nothing is looked up), 'mark' (the segments become chapters) or 'remove' (they are cut
-- out). NULL = not set: the server default applies (an admin sets it in the settings; the factory
-- default is 'mark'). Like `max_height`, subscriptions are shared, not per user. Additive: the
-- previous release ignores the column and the existing rows keep NULL, so nothing changes for
-- them but the (new) server default.
ALTER TABLE subscriptions ADD COLUMN sponsorblock TEXT NULL
    CHECK (sponsorblock IS NULL OR sponsorblock IN ('off', 'mark', 'remove'));
