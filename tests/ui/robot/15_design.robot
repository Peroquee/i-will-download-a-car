*** Settings ***
Documentation     The guard of docs/design.md (#129): every screen of the app, on a computer and on a phone,
...               including the open questions and windows, is checked in the real browser against the
...               design rules (tests/ui/lib/design_audit.js with tests/ui/lib/design_rules.json): no
...               framed areas, no button that is none of the variants, no row of actions that wraps.
...               Every screen is also saved as a picture (reports/robot/screenshots/, a CI artifact) so a
...               reviewer sees the UI, not only the test results.
...
...               NEVER weaken this suite or the rules file to get a case green: fix the UI, or give the new
...               look a place in docs/design.md (with a reason in the merge request).
Library           String
Resource          resources/common.resource
Suite Setup       Start The Design Guard
Suite Teardown    Close All Browsers
Test Teardown     Finish The Case

*** Variables ***
# The one picture of the pictures source that never arrives, on purpose, so the placeholder is on a screenshot (#135).
${CONSOLE_IGNORE}    /api/search/thumb?source=pics&item_id=broken - Failed to load resource: the server responded with a status of 404
${DASHBOARD_PRIO_ON}    {"active": [{"id": 9003, "label": "A download with high priority", "status": "queued", "kind": "youtube", "queue_position": 1, "high_priority": true, "can_cancel": true, "shared": false}], "recent": [], "dismissed": 0, "vpn": {"current": {"state": "ok", "since": "2026-11-02T08:00:00Z"}, "history": []}, "disk": null, "deploy": null, "backlogs": []}

${JOBS_DONE}    {"jobs": [{"id": 9100, "label": "A finished download", "status": "done", "kind": "youtube", "updated_at": "2026-11-02T08:05:00Z", "dismissed": false, "note": null, "can_retry": false, "can_redownload": true, "high_priority": false}], "counts": {"queued": 0, "downloading": 0, "organizing": 0, "done": 1, "failed": 0, "dismissed": 0}}
${PLAYLIST_SUBS}    {"playlist_subscriptions": [{"kind": "playlist", "id": 9400, "title": "UI test playlist", "target": "video", "audio_only": false, "max_height": null, "enabled": true, "last_checked": "2026-12-04T08:00:00.000Z", "last_error": null, "counts": {"known": 60, "queued": 4, "skipped": 1, "absent": 2}, "follower_count": 1, "following": true, "followers": null, "backcatalog": null}]}
${PLAYLIST_SUBS_RUN}    {"playlist_subscriptions": [{"kind": "playlist", "id": 9400, "title": "UI test playlist", "target": "music", "audio_only": true, "max_height": null, "enabled": true, "last_checked": "2026-12-04T08:00:00.000Z", "last_error": null, "counts": {"known": 60, "queued": 4, "skipped": 1, "absent": 0}, "follower_count": 1, "following": true, "followers": null, "backcatalog": {"status": "running", "reason": null, "paused_until": null, "total": 56, "done": 12, "failed": 0, "waiting": 3}}]}
${PLAYLIST_PREVIEW}    {"count": 56, "listed": 60, "known": 4, "skipped": {"live": 0, "premiere": 0, "short": 0}, "missing": 0, "estimate_bytes": 10240000000, "estimate_partial": false, "free_bytes": 900000000000, "rate_limit": 1048576, "paced_from": 50, "run": null}
${FOLLOWING_RUN}    {"subscriptions": [{"id": 9200, "channel_id": "UCSMOQeBJ2RAnuFungnQOxLg", "channel_name": "Blender Foundation", "following": true, "backcatalog": {"status": "running", "done": 120, "total": 840, "failed": 0}}]}
${PROGRAMME_SUB}    {"mediathek": [{"id": 9300, "kind": "mediathek", "topic": "Die Sendung", "broadcaster": "ARD", "title": "Die Sendung", "enabled": true, "created_at": "2026-11-02T08:00:00Z", "last_checked": "2026-11-02T08:00:00Z", "last_error": null, "min_minutes": 10, "skip_audio_description": true, "skip_sign_language": true, "skip_extras": true, "skip_words": ["Interview"], "quality": "hd", "poll_minutes": null, "poll_at": null, "following": true, "follower_count": 1, "next_check": "2030-01-01T12:00:00Z", "episodes": {"todo": 1, "queued": 1, "skipped": 4, "gone": 1}, "skipped_by": {"audio_description": 3, "short": 1}, "backcatalog": null}]}
${PROGRAMME_EPISODES}    {"episodes": [{"title": "Fünfte Folge", "published": 1795500000, "duration_s": 5000, "state": "queued", "season": 2026, "episode": 1105, "job_id": 9301}, {"title": "Vierte Folge", "published": 1795400000, "duration_s": 5000, "state": "todo", "season": 2026, "episode": 1104, "job_id": null}, {"title": "Eine alte Folge", "published": 1795000000, "duration_s": 5000, "state": "gone", "season": null, "episode": null, "job_id": null}], "counts": {"queued": 1, "todo": 1, "skipped": 0, "gone": 1}, "skipped_by": {}}
${ASKED}    {"id": 9100, "type": "youtube", "kind": "youtube", "target": "youtube", "status": "done", "duplicate": true, "can_redownload": true}

*** Test Cases ***
Every Page Follows The Design On A Computer
    [Documentation]    Each page and tab as the admin sees it.
    [Template]    Screen Follows The Design
    desktop    start-search         /                    id:search-query
    desktop    input                /input               id:link
    desktop    search               /search              id:search-query
    desktop    dashboard-overview   /dashboard#overview  id:dash-overview
    desktop    dashboard-jobs       /dashboard#jobs      id:dash-jobs-view
    desktop    dashboard-vpn        /dashboard#vpn       id:dash-vpn-view
    desktop    dashboard-alerts     /dashboard#alerts    id:dash-alerts-view
    desktop    subscriptions        /#subscriptions      id:subs-youtube-group
    desktop    settings-account     /settings#account    id:settings-account
    desktop    settings-users       /settings#users      id:settings-users
    desktop    settings-subscriptions    /settings#subscriptions    id:server-defaults

Every Page Follows The Design On A Phone
    [Documentation]    The same on a phone (360 px).
    [Template]    Screen Follows The Design
    [Setup]       Open A Phone    360    740
    [Teardown]    Close The Phone
    phone    start-search         /                    id:search-query
    phone    input                /input               id:link
    phone    search               /search              id:search-query
    phone    dashboard-overview   /dashboard#overview  id:dash-overview
    phone    dashboard-jobs       /dashboard#jobs      id:dash-jobs-view
    phone    dashboard-vpn        /dashboard#vpn       id:dash-vpn-view
    phone    dashboard-alerts     /dashboard#alerts    id:dash-alerts-view
    phone    subscriptions        /#subscriptions      id:subs-youtube-group
    phone    settings-account     /settings#account    id:settings-account
    phone    settings-users       /settings#users      id:settings-users
    phone    settings-subscriptions    /settings#subscriptions    id:server-defaults

The Download Dialogs Follow The Design On A Computer
    [Documentation]    The dialog of #140 for each kind, on a computer; the phone's sheet is the next case.
    Every Download Dialog Follows The Design    desktop

The Download Dialogs Follow The Design On A Phone
    [Setup]       Open A Phone    360    740
    [Teardown]    Close The Phone
    Every Download Dialog Follows The Design    phone

The Sign-in Page Follows The Design
    [Teardown]    Sign In Again
    Log Out
    Audit The Screen    desktop    sign-in

The Mediathek Programmes Follow The Design On A Computer
    [Documentation]    The programme dialog, the programme on the subscriptions page and its settings (#154).
    Every Mediathek Screen Follows The Design    desktop

The Mediathek Programmes Follow The Design On A Phone
    [Setup]       Open A Phone    360    740
    [Teardown]    Close The Phone
    Every Mediathek Screen Follows The Design    phone

The Open Questions And Windows Follow The Design On A Computer
    Open Every Question And Window    desktop

The Open Questions And Windows Follow The Design On A Phone
    [Setup]       Open A Phone    360    740
    [Teardown]    Close The Phone
    Open Every Question And Window    phone

# #160: a select is as wide as its chosen text, has no native arrow and our own thin chevron about 14 px after the text
# (at most 24 px: the guard's `select` rule runs on every screen above too; this case names it and looks at three typical
# places: the settings tabs and the video dialog).
Every Select Is Compact And Has Only Our Own Chevron
    [Tags]    c160
    FOR    ${tab}    IN    account    users    subscriptions
        Go To    ${BASE_URL}/settings#${tab}
        Reload Page
        # (`css:select` alone would find the first select of the page, a hidden one of another view.)
        Wait Until Keyword Succeeds    15s    0.5s    A Select Is Visible
        Settle The Page
        The Selects Follow The Rule    settings ${tab}
    END
    Go To    ${BASE_URL}/input
    Reload Page
    Open The Dialog    https://www.youtube.com/watch?v=aqz-KE-bpKQ    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    The Selects Follow The Rule    the video dialog

*** Keywords ***
A Select Is Visible
    ${count}=    Execute JavaScript    return Array.from(document.querySelectorAll('select')).filter(function (s) { return s.getClientRects().length > 0; }).length
    Should Be True    ${count} > 0    msg=No select is visible.

Start The Design Guard
    Open The App And Sign In As Admin
    Forget Design Heights

Screen Follows The Design
    [Arguments]    ${kind}    ${name}    ${path}    ${ready}
    Go To    ${BASE_URL}${path}
    Reload Page
    Wait Until Element Is Visible    ${ready}    timeout=15s
    Settle The Page
    Audit The Screen    ${kind}    ${name}

Every Download Dialog Follows The Design
    [Arguments]    ${kind}
    # No channel is followed for this part (the shared app may follow the video's already): the dialog then offers
    # the checkbox. The followed state has its own screen further down, with a staged list.
    Stage Answer    /api/subscriptions    200    {"subscriptions": []}    method=GET
    Go To    ${BASE_URL}/input
    Reload Page
    Wait Until Element Is Visible    id:link    timeout=15s
    Open The Dialog    magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa    magnet
    Audit The Screen    ${kind}    dialog-magnet-type-only
    Choose The Media Type    series
    Audit The Screen    ${kind}    dialog-magnet-series
    Submit The Dialog
    Wait Until Element Is Visible    id:dl-error
    Audit The Screen    ${kind}    dialog-magnet-errors
    Close The Dialog
    Open The Dialog    https://www.youtube.com/watch?v=aqz-KE-bpKQ    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Audit The Screen    ${kind}    dialog-video
    Select Checkbox    id:subscribe
    Wait Until Element Is Visible    id:yt-backfill-row
    Audit The Screen    ${kind}    dialog-video-subscribe
    # The whole channel with it (#144), and the followed channel with its run.
    Select Checkbox    id:yt-whole
    Execute Javascript    document.getElementById('yt-subscribe-row').scrollIntoView({block: 'end'})
    Audit The Screen    ${kind}    dialog-video-subscribe-whole
    Close The Dialog
    Forget Staged Answers
    Stage Answer    /api/subscriptions    200    ${FOLLOWING_RUN}    method=GET
    Reload Page
    Wait Until Element Is Visible    id:link    timeout=15s
    Open The Dialog    https://www.youtube.com/watch?v=aqz-KE-bpKQ    video
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Be Visible    id:yt-run
    Element Should Contain    id:yt-run    Back catalogue: 120 / 840
    Execute Javascript    document.getElementById('yt-subscribe-row').scrollIntoView({block: 'end'})
    Audit The Screen    ${kind}    dialog-video-followed
    Close The Dialog
    Forget Staged Answers
    Reload Page
    Wait Until Element Is Visible    id:link    timeout=15s
    Open The Dialog    https://www.youtube.com/channel/UCDialogChannelAbCdEfG12    channel
    Select Checkbox    id:ch-whole
    Audit The Screen    ${kind}    dialog-channel
    Close The Dialog
    Close The Channel Popup
    Open The Dialog    https://example.org/feed.xml    feed
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-podcast    Seeded Podcast
    Audit The Screen    ${kind}    dialog-feed
    Close The Dialog
    # The popup behind it: a podcast's episodes as tiles with "Subscribe" at the top (#150).
    Wait Until Keyword Succeeds    10s    0.5s    The Visible Tile Pictures Have Arrived
    Audit The Screen    ${kind}    channel-popup-podcast
    Close The Channel Popup
    # YouTube playlists (#156): "Whole playlist" in the video dialog, the playlist's popup (the channel popup with
    # another source and "Select all" in its toolbar), the selection, and the question of a paced run.
    Open The Dialog    https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=PLuitestplaylist00000000000000000000    video
    Audit The Screen    ${kind}    dialog-video-playlist
    Click Button    id:yt-whole-playlist
    Wait Until Element Is Not Visible    id:download-dialog
    Wait Until Element Is Visible    css:dialog#channel-popup[open] #cp-grid li.tile    timeout=20s
    Wait For The Collapse
    Wait Until Keyword Succeeds    10s    0.5s    The Visible Tile Pictures Have Arrived
    Audit The Screen    ${kind}    playlist-popup
    Click Button    id:cp-select-all
    Wait Until Keyword Succeeds    20s    0.5s    Element Text Should Be    id:cp-download    Download (60)
    Audit The Screen    ${kind}    playlist-popup-selected
    Open The Download Dialog With    id:cp-download
    Audit The Screen    ${kind}    playlist-dialog-selection
    Confirm The Search Dialog
    Wait Until Element Is Visible    id:dl-notice    timeout=20s
    Audit The Screen    ${kind}    playlist-dialog-run-question
    Close The Search Dialog
    Close The Channel Popup
    # Subscribing to a playlist (#156): the dialog's playlist variant from the popup, and the playlist's row on the
    # subscriptions page (a staged list: nothing is really subscribed), with the question and the line of its run.
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:link    timeout=15s
    Input Text    id:link    https://www.youtube.com/playlist?list=PLuitestplaylist00000000000000000000
    Submit The Form
    Wait Until Element Is Visible    css:dialog#channel-popup[open] #cp-grid li.tile    timeout=20s
    Wait For The Collapse
    Click Button    id:cp-subscribe
    Wait Until Element Is Visible    id:dl-playlist    timeout=10s
    Audit The Screen    ${kind}    dialog-playlist-subscribe
    Close The Search Dialog
    Close The Channel Popup
    Stage Answer    /api/playlist-subscriptions    200    ${PLAYLIST_SUBS}    method=GET
    Stage Answer    /api/playlist-subscriptions/9400/backcatalog/preview    200    ${PLAYLIST_PREVIEW}    method=POST
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:subs-playlist-group    timeout=15s
    Audit The Screen    ${kind}    subscriptions-playlist
    Click Button    xpath=//ul[@id='subs-playlist-list']//button[normalize-space(.)='Load whole playlist']
    Wait Until Element Is Visible    xpath=//ul[@id='subs-playlist-list']//button[normalize-space(.)='Start']    timeout=30s
    Audit The Screen    ${kind}    subscriptions-playlist-run-question
    Forget Staged Answers
    Stage Answer    /api/playlist-subscriptions    200    ${PLAYLIST_SUBS_RUN}    method=GET
    Reload Page
    Wait Until Element Is Visible    id:subs-playlist-group    timeout=15s
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:subs-playlist-list    Whole playlist: 12 / 56
    Audit The Screen    ${kind}    subscriptions-playlist-run
    Forget Staged Answers
    # The question of a link that is already downloaded (#138): the dialog's notice, "Download again" and "No".
    Stage Answer    /api/youtube/download    200    ${ASKED}    method=POST
    Go To    ${BASE_URL}/#download
    Reload Page
    Wait Until Element Is Visible    id:link    timeout=15s
    Open The Dialog    https://www.youtube.com/watch?v=aqz-KE-bpKQ    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Submit The Dialog
    Wait Until Element Is Visible    id:dl-notice    timeout=15s
    Element Should Contain    id:dl-notice    Download again?
    Audit The Screen    ${kind}    dialog-download-again
    Close The Dialog
    Forget Staged Answers

Every Mediathek Screen Follows The Design
    [Arguments]    ${kind}
    Go To    ${BASE_URL}/search
    Reload Page
    Wait Until Element Is Visible    id:search-query    timeout=15s
    Tick Every Source
    Input Text    id:search-query    sendungsuche
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Be Visible    css:#search-group-mediathek-hits .search-subscribe-button
    Click Button    css:#search-group-mediathek-hits .search-subscribe-button
    Wait Until Element Is Visible    id:mt-dialog
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:mt-question    episodes are available
    Settle The Page
    Audit The Screen    ${kind}    mediathek-subscribe-dialog
    Click Element    css:#mt-filters summary
    Settle The Page
    Audit The Screen    ${kind}    mediathek-subscribe-dialog-filters
    Click Button    id:mt-cancel
    Wait Until Element Is Not Visible    id:mt-dialog
    # (The first matching rule answers: the longer address first, the list second.)
    Stage Answer    /api/mediathek/9300/episodes    200    ${PROGRAMME_EPISODES}    method=GET
    Stage Answer    /api/mediathek    200    ${PROGRAMME_SUB}    method=GET
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:subs-mediathek-group    timeout=15s
    Settle The Page
    Audit The Screen    ${kind}    subscriptions-mediathek
    Click Element    css:#subs-mediathek-list .mt-episodes summary
    Wait Until Element Is Visible    css:#subs-mediathek-list .mt-episodes li
    Execute Javascript    document.querySelector('#subs-mediathek-list .mt-episodes').scrollIntoView({block: 'center'})
    Settle The Page
    Audit The Screen    ${kind}    subscriptions-mediathek-episodes
    Click Button    id:subs-settings-mediathek-9300
    Wait Until Element Is Visible    id:mt-dialog
    Settle The Page
    Audit The Screen    ${kind}    mediathek-settings-dialog
    Click Button    id:mt-cancel
    Wait Until Element Is Not Visible    id:mt-dialog
    Forget Staged Answers

Open Every Question And Window
    [Arguments]    ${kind}
    # The cancel question of a waiting download that another account shares (#128).
    Go To    ${BASE_URL}/dashboard#jobs
    Reload Page
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'Shared Magnet')]
    Wait Until Element Is Visible    ${row}//button[@data-action='cancel']    timeout=15s
    Click Button    ${row}//button[@data-action='cancel']
    Wait Until Element Is Visible    ${row}//div[contains(@class,'job-confirm')]
    Audit The Screen    ${kind}    cancel-question
    # A download with the high priority switched on (the chosen look).
    Stage Answer    /api/dashboard    200    ${DASHBOARD_PRIO_ON}
    Go To    ${BASE_URL}/dashboard#jobs
    Reload Page
    Wait Until Element Is Visible    css:#dash-active-list li[data-job-id='9003'] button.priority-toggle[aria-pressed='true']    timeout=15s
    Audit The Screen    ${kind}    dashboard-priority-on
    Forget Staged Answers
    # A finished download's "Download again" and the row question after it (#138; the look of the cancel question).
    Stage Answer    /api/jobs    200    ${JOBS_DONE}    method=GET
    Go To    ${BASE_URL}/dashboard#jobs
    Reload Page
    ${again}=    Set Variable    css:#dash-recent-list li[data-job-id='9100']
    Wait Until Element Is Visible    ${again} button[data-action='redownload']    timeout=15s
    Audit The Screen    ${kind}    job-download-again
    Click Button    ${again} button[data-action='redownload']
    Wait Until Element Is Visible    ${again} .job-confirm
    Audit The Screen    ${kind}    job-download-again-question
    Forget Staged Answers
    # The two-step removal of a subscription.
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    ${sub}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'Settings Channel')]
    Wait Until Element Is Visible    ${sub}//button[normalize-space(.)='Remove']    timeout=15s
    Click Button    ${sub}//button[normalize-space(.)='Remove']
    Wait Until Element Is Visible    ${sub}//button[normalize-space(.)='Really remove?']
    Audit The Screen    ${kind}    subscription-remove-question
    # The subscription's Settings window.
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'Settings Channel')]
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Settings']    timeout=15s
    Click Button    ${row}//button[normalize-space(.)='Settings']
    Wait Until Element Is Visible    id:sub-settings
    Audit The Screen    ${kind}    subscription-settings-window
    Press Keys    NONE    ESCAPE
    Wait Until Element Is Not Visible    id:sub-settings
    # The SponsorBlock categories of the server defaults (#152), opened.
    Go To    ${BASE_URL}/settings#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:server-defaults    timeout=15s
    # Opened by the script, not by a click: a touch on a summary leaves the browser's solid highlight band
    # behind it in the picture (the click itself is exercised in 23_sponsorblock).
    Execute Javascript    document.getElementById('sd-sb-details').open = true
    Wait Until Element Is Visible    id:sd-sb-sponsor
    Scroll Element Into The Middle    id:sd-sb-details
    Settle The Page
    Audit The Screen    ${kind}    settings-sponsorblock-categories
    # Loading a channel's whole back catalogue (#137): the question with its count, the running run, and the paused
    # run with the two-step cancel question. (Its own channel: the run is left cancelled.)
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Ask To Load The Whole Channel    Guard Catalogue Channel
    Audit The Screen    ${kind}    subscription-catalogue-question
    ${catalogue}=    The Channel Row    Guard Catalogue Channel
    Click Button    ${catalogue}//button[normalize-space(.)='Start']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${catalogue}    · running
    Audit The Screen    ${kind}    subscription-catalogue-running
    Click Button    ${catalogue}//button[normalize-space(.)='Pause']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${catalogue}    · paused
    Click Button    ${catalogue}//button[normalize-space(.)='Cancel back catalogue']
    Wait Until Element Is Visible    ${catalogue}//button[normalize-space(.)='Really cancel?']
    Audit The Screen    ${kind}    subscription-catalogue-paused
    Click Button    ${catalogue}//button[normalize-space(.)='Really cancel?']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${catalogue}    · cancelled
    # The search with its options closed (the word "Sources" and an arrow, nothing else, #157) and open.
    Go To    ${BASE_URL}/search
    Reload Page
    Wait Until Element Is Visible    id:search-options-toggle    timeout=15s
    Settle The Page
    Audit The Screen    ${kind}    search-options-closed
    # The search with its options open.
    Go To    ${BASE_URL}/search
    Reload Page
    Wait Until Element Is Visible    id:search-options-toggle    timeout=15s
    Click Button    id:search-options-toggle
    Wait Until Element Is Visible    id:search-options-panel
    Settle The Page
    Audit The Screen    ${kind}    search-options-open
    # "Select all" ticked, then half ticked (#159): the box above the sources and the hint under the toggle.
    Tick Every Source
    Settle The Page
    Audit The Screen    ${kind}    search-options-all
    Execute Javascript
    ...    var box = document.querySelector('#search-sources input'); box.checked = false; box.dispatchEvent(new Event('change', {bubbles: true}));
    Settle The Page
    Audit The Screen    ${kind}    search-options-some
    Execute Javascript
    ...    document.querySelectorAll('#search-sources input').forEach(function (b) { b.checked = false; }); document.querySelector('#search-sources input').dispatchEvent(new Event('change', {bubbles: true}));
    Settle The Page
    Audit The Screen    ${kind}    search-options-none
    # A search tried with nothing ticked (#160): the hint, the sources open, the field with its button inside.
    Input Text    id:search-query    bunny
    Click Button    id:search-submit
    Wait Until Element Is Visible    id:search-sources-hint
    Wait For The Collapse
    Settle The Page
    Audit The Screen    ${kind}    search-options-hint
    # The results, and a hit's editor with its target list (the type of the download).
    Tick Every Source
    Input Text    id:search-query    bunny
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Be Visible    css:li.search-hit
    Audit The Screen    ${kind}    search-results
    # One source collapsed, with a selected hit in it (#130): the header says how many are selected.
    Click Element    xpath=(//li[contains(@class,'search-hit')])[1]//label[contains(@class,'search-hit-select')]
    Click Button    id:search-group-archive-toggle
    Wait Until Element Is Not Visible    css:#search-group-archive-body
    Execute Javascript    document.getElementById('search-group-archive').scrollIntoView({block: 'start'})
    Settle The Page
    Audit The Screen    ${kind}    search-results-collapsed
    Click Button    id:search-group-archive-toggle
    Wait Until Element Is Visible    css:#search-group-archive-body
    ${hit}=    Set Variable    xpath=(//li[contains(@class,'search-hit')])[1]
    Open The Download Dialog With    ${hit}//button[contains(@class,'search-download')]
    Settle The Page
    Audit The Screen    ${kind}    search-hit-dialog
    Close The Search Dialog
    # A single YouTube video: its channel can be followed in the same dialog (#144).
    ${video}=    Set Variable    xpath=//li[contains(@class,'search-hit')][contains(.,'Blender Open Movie')]
    Open The Download Dialog With    ${video}//button[contains(@class,'search-download')]
    Select Checkbox    id:subscribe
    Wait Until Element Is Visible    id:yt-whole-row
    Select Checkbox    id:yt-whole
    Settle The Page
    Execute Javascript    document.getElementById('yt-subscribe-row').scrollIntoView({block: 'end'})
    Audit The Screen    ${kind}    search-video-dialog-subscribe
    Close The Search Dialog
    # A selection: the floating button, and the dialog with a section per kind of download (#140).
    Click Button    id:search-select-all
    Wait Until Element Is Visible    id:search-float-download
    Settle The Page
    Audit The Screen    ${kind}    search-selection-float
    Open The Download Dialog With    id:search-float-download
    Settle The Page
    Audit The Screen    ${kind}    search-selection-dialog
    Close The Search Dialog
    Click Button    id:search-select-none
    # Results with pictures next to a source without (#135): the thumbnail row, the duration badge and the
    # download icon on the picture. On a computer the icon is there on hover and on focus, so the pointer
    # is put on a picture for the second picture.
    Go To    ${BASE_URL}/search
    Reload Page
    Wait Until Element Is Visible    id:search-query    timeout=15s
    Search For Pictures
    Settle The Page
    Audit The Screen    ${kind}    search-results-mixed
    Execute Javascript    document.getElementById('search-group-pics').scrollIntoView({block: 'start'})
    Settle The Page
    Audit The Screen    ${kind}    search-results-pictures
    # #139: scrolled inside a source, its header stays at the top edge (the picture shows it).
    Execute Javascript    window.scrollBy(0, 220)
    Settle The Page
    Audit The Screen    ${kind}    search-results-sticky
    Execute Javascript    document.getElementById('search-group-pics').scrollIntoView({block: 'start'})
    Settle The Page
    IF    '${kind}' == 'desktop'
        Mouse Over    css:#search-group-pics-hits li.search-hit .search-thumb
        Sleep    0.4s
        Audit The Screen    ${kind}    search-results-pictures-hover
    END
    # The 2:3 poster variant (#145): the same picture box, now portrait, next to the text.
    Go To    ${BASE_URL}/search
    Reload Page
    Wait Until Element Is Visible    id:search-query    timeout=15s
    Search For Posters
    Execute Javascript    document.getElementById('search-group-pics').scrollIntoView({block: 'start'})
    Settle The Page
    Audit The Screen    ${kind}    search-results-poster
    IF    '${kind}' == 'desktop'
        Mouse Over    css:#search-group-pics-hits li.search-hit .search-thumb
        Sleep    0.4s
        Audit The Screen    ${kind}    search-results-poster-hover
    END
    # The channel popup (#150): the tile grid in a dialog.modal (2 columns on a phone), the marks of a video that is
    # already downloaded / queued, the tick boxes, and the Videos | Livestreams switch in its switched-on look.
    Go To    ${BASE_URL}/search
    Reload Page
    Wait Until Element Is Visible    id:search-query    timeout=15s
    Search For Bunny
    Scroll Element Into The Middle    css:.search-channel-link
    Audit The Screen    ${kind}    search-results-channel-link
    Click Button    css:.search-channel-link
    Wait Until Element Is Visible    css:dialog#channel-popup[open] #cp-grid li.tile    timeout=15s
    Wait Until Element Is Visible    id:cp-tabs    timeout=15s
    Wait For The Collapse
    Wait Until Keyword Succeeds    10s    0.5s    The Visible Tile Pictures Have Arrived
    Audit The Screen    ${kind}    channel-popup
    # A picture that is missing (or has not loaded yet) is a surface with the channel's letter, not a hole (#150).
    Execute Javascript    document.querySelectorAll('#cp-grid li:nth-child(5) .search-thumb, #cp-grid li:nth-child(6) .search-thumb').forEach(function (box) { box.classList.remove('tile-loaded'); box.classList.add('search-thumb-missing'); });
    Audit The Screen    ${kind}    channel-popup-placeholder
    Click Element    xpath=(//ul[@id='cp-grid']/li)[5]//label[contains(@class,'tile-select')]
    Click Element    xpath=(//ul[@id='cp-grid']/li)[6]//label[contains(@class,'tile-select')]
    Click Button    id:cp-tab-streams
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    css:#cp-grid li.tile    Finished stream
    Audit The Screen    ${kind}    channel-popup-streams
    Click Button    id:cp-tab-videos
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    css:#cp-grid li.tile    Popup video 1
    Audit The Screen    ${kind}    channel-popup-selected
    Press Keys    NONE    ESCAPE
    Wait Until Element Is Not Visible    id:channel-popup
    # The episodes of one season, grouped (#149): the section header's own text button, the row checkbox, the
    # indented rows and the pack line; then the same group closed.
    Go To    ${BASE_URL}/search
    Reload Page
    Wait Until Element Is Visible    id:search-query    timeout=15s
    Search For A Season
    Execute Javascript    document.getElementById('search-group-mediathek').scrollIntoView({block: 'start'})
    Settle The Page
    Audit The Screen    ${kind}    search-season-group
    Click Element    css:.search-season-head .search-hit-select
    Settle The Page
    Audit The Screen    ${kind}    search-season-group-selected
    Click Button    css:.search-season-toggle
    Wait For The Collapse
    Audit The Screen    ${kind}    search-season-group-collapsed
    Click Button    id:search-select-none
    # The podcast results (#136): a show with Subscribe and Episodes, its open subscribe editor, its open list of
    # episodes (the icon shows on hover on a computer) and the YouTube-like video with its channel action.
    Go To    ${BASE_URL}/search
    Reload Page
    Wait Until Element Is Visible    id:search-query    timeout=15s
    Search For Podcasts
    Execute Javascript    document.getElementById('search-group-podcastindex').scrollIntoView({block: 'start'})
    Settle The Page
    Audit The Screen    ${kind}    search-results-podcasts
    ${show}=    Set Variable    xpath=//*[@id='search-group-podcastindex-hits']/li[1]
    Open The Download Dialog With    ${show}//button[contains(@class,'search-subscribe-button')]    dl-show
    Settle The Page
    Audit The Screen    ${kind}    search-podcast-subscribe-dialog
    Close The Search Dialog
    Scroll Element Into The Middle    ${show}//button[contains(@class,'search-episodes-toggle')]
    Click Button    ${show}//button[contains(@class,'search-episodes-toggle')]
    Wait Until Keyword Succeeds    10s    0.5s    Element Count Should Be    ${show}//li[contains(@class,'search-episode')]    5
    Wait Until Keyword Succeeds    10s    0.5s    The Pictures Of The Results Have Arrived
    Settle The Page
    Audit The Screen    ${kind}    search-podcast-episodes
    IF    '${kind}' == 'desktop'
        Mouse Over    ${show}//li[contains(@class,'search-episode')][1]//div[contains(@class,'search-thumb')]
        Sleep    0.4s
        Audit The Screen    ${kind}    search-podcast-episodes-hover
    END
    Execute Javascript    document.getElementById('search-group-archive').scrollIntoView({block: 'start'})
    ${video}=    Set Variable    xpath=//*[@id='search-group-archive-hits']/li[contains(.,'Blender Open Movie')]
    Open The Download Dialog With    ${video}//button[contains(@class,'search-subscribe-button')]    dl-channel
    Settle The Page
    Audit The Screen    ${kind}    search-channel-subscribe-dialog
    Close The Search Dialog
    # The how-to guide.
    Go To    ${BASE_URL}/input
    Reload Page
    IF    '${kind}' == 'phone'    Click Element    id:menu-open
    # The phone menu's lighter surface is checked and pictured in 14_layout (#134).
    Wait Until Element Is Visible    id:howto-open    timeout=15s
    Click Element    id:howto-open
    Wait Until Element Is Visible    id:howto
    Audit The Screen    ${kind}    how-to-guide
    Click Button    id:howto-close
    Wait Until Element Is Not Visible    id:howto

Sign In Again
    [Documentation]    Teardown of the sign-in page case: the signed-out page asked the API without a session
    ...    (401), which is what that page does, so only the sign-in itself is checked afterwards.
    Sign In As Admin
    Wait Until Element Is Visible    id:search-query    timeout=15s

Settle The Page
    [Documentation]    Let the page's own refresh and the fonts finish so the picture and the sizes are final.
    Sleep    0.5s

Audit The Screen
    [Documentation]    Save the picture, then fail with every rule the screen breaks.
    [Arguments]    ${kind}    ${name}
    Capture Page Screenshot    screenshots/${kind}-${name}.png
    ${violations}=    Design Violations    ${kind}    ${name}
    ${count}=    Get Length    ${violations}
    ${text}=    Evaluate    "\\n".join($violations)
    Log    ${kind} ${name}: ${count} violations${\n}${text}
    IF    ${count} > 0
        Run Keyword And Continue On Failure    Fail    ${kind} ${name} breaks docs/design.md:\n${text}
    END

The Selects Follow The Rule
    [Arguments]    ${where}
    ${bad}=    Execute Javascript
    ...    var out = []; document.querySelectorAll('select').forEach(function (s) { if (!s.getClientRects().length) return; var cs = getComputedStyle(s); var c = document.createElement('canvas').getContext('2d'); c.font = cs.fontWeight + ' ' + cs.fontSize + ' ' + cs.fontFamily; var o = s.options[s.selectedIndex]; var r = s.getBoundingClientRect(); var textEnd = r.left + parseFloat(cs.paddingLeft) + c.measureText(o ? o.textContent : '').width; var gap = Math.round(r.right - 12 - 14 - textEnd); var parent = s.parentElement.getBoundingClientRect(); if (cs.appearance !== 'none') out.push(s.id + ': native arrow'); else if (cs.backgroundImage.indexOf('chevron') < 0) out.push(s.id + ': no chevron'); else if (gap > 24) out.push(s.id + ': chevron ' + gap + 'px after the text'); else if (r.width >= parent.width - 1 && parent.width > 600) out.push(s.id + ': stretched over the row'); }); return out;
    Should Be Empty    ${bad}    msg=${where}: ${bad}

