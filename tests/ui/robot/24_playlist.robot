*** Settings ***
Documentation     YouTube playlists (#156): a playlist link opens the playlist's popup (the channel popup with another
...               source), a video link with a list keeps the dialog with "Whole playlist", "Select all" takes every
...               video, a small selection is the ordinary download of the one dialog and a big one (50 or more) is a
...               paced run with a question first. The stand-in playlist (tests/ui/test_c60_ui_robot.py,
...               `StandInPlaylist`) has 60 videos in a fixed order from two channels, a Short and nothing else. The
...               rules of the link, the listing and the run are in the unit tests; here the page.
Library           Collections
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Setup        Open The Input Page
Test Teardown     Finish The Playlist Case

*** Variables ***
${LIST}           PLuitestplaylist00000000000000000000
${PLAYLIST_LINK}    https://www.youtube.com/playlist?list=${LIST}
${VIDEO_LINK}     https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=${LIST}&index=2
${PLAIN_VIDEO}    https://www.youtube.com/watch?v=aqz-KE-bpKQ
${TILE}           css:#cp-grid li.tile
# the page asks for a run that may not exist (404) and cancels one that is over (409): both are answers, and the
# browser logs every failed request
${CONSOLE_IGNORE}    /run/cancel - Failed to load resource: the server responded with a status of 409,/run - Failed to load resource: the server responded with a status of 404,/run/cancel - Failed to load resource: the server responded with a status of 404

*** Keywords ***
Open The Input Page
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:link    timeout=15s
    Use English

Finish The Playlist Case
    Run Keyword And Ignore Error    Close The Channel Popup
    Run Keyword And Ignore Error    Cancel The Run
    The Browser Console Is Clean

Paste And Continue
    [Arguments]    ${link}
    Input Text    id:link    ${link}
    Submit The Form

Wait For The Popup With Tiles
    Wait Until Element Is Visible    css:dialog#channel-popup[open] #cp-grid li.tile    timeout=20s
    Wait For The Collapse

Tile Count Should Be
    [Arguments]    ${expected}
    ${n}=    Get Element Count    ${TILE}
    Should Be Equal As Integers    ${n}    ${expected}

Select All Videos
    Click Button    id:cp-select-all
    Wait Until Keyword Succeeds    20s    0.5s    Element Text Should Be    id:cp-download    Download (60)

The Run Of The Playlist
    [Documentation]    The run's state as the server has it (its status), or "none" when there is no run.
    ${status}=    Execute Async Javascript
    ...    var done = arguments[arguments.length - 1];
    ...    fetch('/api/playlists/${LIST}/run', {credentials: 'same-origin'}).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) { done(d ? d.run.status : 'none'); });
    RETURN    ${status}

Cancel The Run
    Execute Async Javascript
    ...    var done = arguments[arguments.length - 1];
    ...    fetch('/api/playlists/${LIST}/run/cancel', {method: 'POST', credentials: 'same-origin'}).then(function () { done(true); });

*** Test Cases ***
A Playlist Link Opens The Popup Directly With The Videos In The Playlists Order
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    Element Should Not Be Visible    id:download-dialog
    Element Text Should Be    id:cp-title    UI test playlist
    Tile Count Should Be    24
    ${titles}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('#cp-grid .tile-title')).map(function (n) { return n.textContent.split(' with ')[0]; });
    Should Be Equal    ${titles}[0]    Playlist video 1
    Should Be Equal    ${titles}[4]    Playlist video 5
    Should Be Equal    ${titles}[5]    Playlist video 6    msg=The Short is not in the list
    Should Be Equal    ${titles}[23]    Playlist video 24
    Element Should Not Be Visible    id:cp-tabs
    Element Should Be Visible    id:cp-select-all
    Element Text Should Be    id:cp-select-all    Select all
    Element Text Should Be    id:cp-download    Download (0)
    Element Should Be Disabled    id:cp-download

Each Tile Names Its Own Channel
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    ${first}=    Get Text    xpath=(//ul[@id='cp-grid']/li)[1]//p[contains(@class,'tile-meta')]
    ${second}=    Get Text    xpath=(//ul[@id='cp-grid']/li)[2]//p[contains(@class,'tile-meta')]
    Should Contain    ${first}    Blender Foundation
    Should Contain    ${second}    Orchester Beispiel - Topic

Scrolling Loads The Next Page In The Same Order
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    Execute Javascript    var b = document.getElementById('cp-body'); b.scrollTop = b.scrollHeight;
    Wait Until Keyword Succeeds    10s    0.5s    Tile Count Should Be    48
    ${titles}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('#cp-grid .tile-title')).map(function (n) { return n.textContent.split(' with ')[0]; });
    Should Be Equal    ${titles}[24]    Playlist video 25
    Should Be Equal    ${titles}[47]    Playlist video 48

Select All Takes Every Video And A Second Click Clears It
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    Select All Videos
    Tile Count Should Be    60
    Element Text Should Be    id:cp-select-all    Clear selection
    ${ticked}=    Get Element Count    css:#cp-grid .tile-check:checked
    Should Be Equal As Integers    ${ticked}    60
    Click Button    id:cp-select-all
    Wait Until Keyword Succeeds    5s    0.5s    Element Text Should Be    id:cp-download    Download (0)
    Element Text Should Be    id:cp-select-all    Select all

A Few Tiles Are The Ordinary Download Of The One Dialog
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    Click Element    xpath=(//ul[@id='cp-grid']/li)[3]//label[contains(@class,'tile-select')]
    Click Element    xpath=(//ul[@id='cp-grid']/li)[4]//label[contains(@class,'tile-select')]
    Element Text Should Be    id:cp-download    Download (2)
    Open The Download Dialog With    id:cp-download
    Element Should Contain    id:dl-title    2
    Confirm The Search Dialog
    The Dialog Is Gone
    # the popup is still open behind it and the two tiles say what happened
    Element Should Be Visible    css:dialog#channel-popup[open]
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    xpath=(//ul[@id='cp-grid']/li)[3]//p[contains(@class,'tile-state')]    job #
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    xpath=(//ul[@id='cp-grid']/li)[4]//p[contains(@class,'tile-state')]    job #
    ${status}=    The Run Of The Playlist
    Should Be Equal    ${status}    none    msg=Two videos are no paced run

A Big Selection Asks Before Anything Is Queued And Not Now Queues Nothing
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    Select All Videos
    Open The Download Dialog With    id:cp-download
    Confirm The Search Dialog
    Wait Until Element Is Visible    id:dl-notice    timeout=20s
    Element Should Contain    id:dl-notice    videos are not downloaded yet
    Element Should Contain    id:dl-notice    (estimate)
    Element Should Contain    id:dl-notice    at most 1.0 MB/s
    Element Text Should Be    id:dl-submit    Start
    Element Text Should Be    id:dl-cancel    Not now
    ${status}=    The Run Of The Playlist
    Should Be Equal    ${status}    none    msg=Nothing is queued before Start
    Click Button    id:dl-cancel
    The Dialog Is Gone
    ${status}=    The Run Of The Playlist
    Should Be Equal    ${status}    none

Start Makes A Paced Run And The Tiles Say So
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    Select All Videos
    Open The Download Dialog With    id:cp-download
    Confirm The Search Dialog
    Wait Until Element Is Visible    id:dl-notice    timeout=20s
    Confirm The Search Dialog
    The Dialog Is Gone
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    xpath=(//ul[@id='cp-grid']/li)[1]//p[contains(@class,'tile-state')]    Loading bit by bit
    ${status}=    The Run Of The Playlist
    Should Be Equal    ${status}    running

A Video Link With A List Offers The Whole Playlist
    Paste And Continue    ${VIDEO_LINK}
    Wait Until Element Is Visible    id:dl-video    timeout=15s
    Element Should Be Visible    id:yt-whole-playlist
    Element Text Should Be    id:yt-whole-playlist    Whole playlist
    Click Button    id:yt-whole-playlist
    Wait Until Element Is Not Visible    id:download-dialog
    Wait For The Popup With Tiles
    Element Text Should Be    id:cp-title    UI test playlist
    Tile Count Should Be    24

A Video Link Without A List Has No Such Button
    Paste And Continue    ${PLAIN_VIDEO}
    Wait Until Element Is Visible    id:dl-video    timeout=15s
    Element Should Not Be Visible    id:yt-whole-playlist
    Element Should Be Visible    id:yt-all-videos
    Close The Dialog

A Mix And A Personal List Are A Message Under The Field
    Paste And Continue    https://www.youtube.com/playlist?list=RDdQw4w9WgXcQ
    Assert Field Error    link-error    YouTube mix
    Assert Field Invalid    link
    Element Should Not Be Visible    id:channel-popup
    Input Text    id:link    https://www.youtube.com/playlist?list=WL
    Submit The Form
    Assert Field Error    link-error    needs a login
    Element Should Not Be Visible    id:download-dialog

The Popup Works With The Keyboard And Gives The Focus Back
    [Documentation]    Tab reaches "Select all", Space takes every video, Esc closes and the focus is on Continue again.
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    Set Focus To Element    id:cp-select-all
    Press Keys    None    SPACE
    Wait Until Keyword Succeeds    20s    0.5s    Element Text Should Be    id:cp-download    Download (60)
    Press Keys    None    ESCAPE
    Wait Until Element Is Not Visible    id:channel-popup
    Element Should Be Focused    id:submit

On A Phone The Tiles Are Two Columns And The Toolbar And Footer Fit
    [Documentation]    360 px: two tiles per row, "Select all" and "Download (n)" inside the screen, no sideways scroll.
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:link    timeout=15s
    Use English
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    ${first}=    Bounding Box    xpath=(//ul[@id='cp-grid']/li)[1]
    ${second}=    Bounding Box    xpath=(//ul[@id='cp-grid']/li)[2]
    ${third}=    Bounding Box    xpath=(//ul[@id='cp-grid']/li)[3]
    Should Be True    abs(${first}[y] - ${second}[y]) < 4    msg=The first two tiles are not side by side: ${first} ${second}
    Should Be True    ${third}[y] > ${first}[y] + 40    msg=The third tile is not on the second row: ${third}
    Should Be True    ${second}[x] + ${second}[width] <= 360    msg=The second column runs past the screen: ${second}
    ${all}=    Bounding Box    id:cp-select-all
    Should Be True    ${all}[x] + ${all}[width] <= 360    msg=Select all runs past the screen: ${all}
    Should Be True    ${all}[height] >= 44    msg=Select all is not a touch target: ${all}
    ${button}=    Bounding Box    id:cp-download
    Should Be True    ${button}[x] + ${button}[width] <= 360    msg=The footer button runs past the screen: ${button}
    Page Should Not Scroll Sideways    The playlist popup    360    strict=${TRUE}
