*** Settings ***
Documentation     Subscribing to a YouTube playlist (#156, part 4): "Subscribe" in the playlist's popup opens the
...               dialog's playlist variant, the popup says "Subscribed", the subscriptions page has a row with its own
...               actions (Check now, All videos, Load whole playlist, Remove; no Settings window), and the whole
...               playlist is asked about before anything is queued. The stand-in playlist (tests/ui/test_c60_ui_robot.py,
...               `StandInPlaylist`) has 60 videos and a Short; the poller's rules are in the unit tests. Every case
...               ends the subscription it made.
Library           Collections
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Setup        Open The Input Page
Test Teardown     Finish The Subscription Case

*** Variables ***
${LIST}           PLuitestplaylist00000000000000000000
${PLAYLIST_LINK}    https://www.youtube.com/playlist?list=${LIST}
${TILE}           css:#cp-grid li.tile
${ROW}            xpath=//ul[@id='subs-playlist-list']/li[contains(.,'UI test playlist')]
# the page asks for a run that may not exist (404) and cancels one that is over (409): both are answers
${CONSOLE_IGNORE}    /run/cancel - Failed to load resource: the server responded with a status of 409

*** Keywords ***
Open The Input Page
    Go To    ${BASE_URL}/
    Wait Until Element Is Visible    id:link    timeout=15s
    Use English

Finish The Subscription Case
    Run Keyword And Ignore Error    Close The Channel Popup
    Run Keyword And Ignore Error    End The Subscription
    The Browser Console Is Clean

End The Subscription
    [Documentation]    Whatever the case made: every subscription to the stand-in playlist is ended for everybody, which
    ...    also cancels a run it started.
    Execute Async Javascript
    ...    var done = arguments[arguments.length - 1];
    ...    fetch('/api/playlist-subscriptions', {credentials: 'same-origin'}).then(function (r) { return r.json(); }).then(function (d) {
    ...      return Promise.all(d.playlist_subscriptions.map(function (s) {
    ...        return fetch('/api/playlist-subscriptions/' + s.id + '?everyone=1', {method: 'DELETE', credentials: 'same-origin'});
    ...      }));
    ...    }).then(function () { done(true); });

Paste And Continue
    [Arguments]    ${link}
    Input Text    id:link    ${link}
    Submit The Form

Wait For The Popup With Tiles
    Wait Until Element Is Visible    css:dialog#channel-popup[open] #cp-grid li.tile    timeout=20s
    Wait For The Collapse

Subscribe From The Popup
    [Arguments]    ${target}=video
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    Click Button    id:cp-subscribe
    Wait Until Element Is Visible    id:dl-playlist    timeout=10s
    Select From List By Value    id:pl-target    ${target}
    Submit The Dialog
    The Dialog Is Gone
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Be Visible    id:cp-subscribed

Open The Subscriptions Page
    Press Keys    NONE    ESCAPE
    Wait Until Element Is Not Visible    id:channel-popup
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:subs-playlist-group    timeout=15s

*** Test Cases ***
The Popup Offers Subscribe And The Dialog Has The Playlists Choices
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    Element Should Be Visible    id:cp-subscribe
    Element Text Should Be    id:cp-subscribe    Subscribe
    Click Button    id:cp-subscribe
    Wait Until Element Is Visible    id:dl-playlist    timeout=10s
    Element Should Contain    id:dl-title    Subscribe to a playlist
    Element Should Be Visible    id:pl-target
    Element Should Be Visible    id:pl-whole
    Element Should Be Visible    id:pl-resolution
    Select From List By Value    id:pl-target    music
    Element Should Not Be Visible    id:pl-resolution
    Select From List By Value    id:pl-target    video
    Element Should Be Visible    id:pl-resolution
    Close The Search Dialog

Subscribing Closes The Dialog And The Popup Says Subscribed
    Subscribe From The Popup
    Element Text Should Be    id:cp-subscribed    Subscribed
    Element Should Not Be Visible    id:cp-subscribe

The Subscription Is A Row On The Subscriptions Page With Its Own Actions
    Subscribe From The Popup
    Open The Subscriptions Page
    Element Should Be Visible    ${ROW}
    Element Should Contain    ${ROW}    Videos by channel
    Element Should Contain    ${ROW}    60 videos known, 0 loaded since subscribing
    Element Should Contain    ${ROW}    Resolution
    Element Should Be Visible    ${ROW}//button[normalize-space(.)='Check now']
    Element Should Be Visible    ${ROW}//button[normalize-space(.)='All videos']
    Element Should Be Visible    ${ROW}//button[normalize-space(.)='Load whole playlist']
    Element Should Be Visible    ${ROW}//button[normalize-space(.)='Remove']
    Page Should Not Contain Button    ${ROW}//button[normalize-space(.)='Settings']

A Music Subscription Says Audio Only
    Subscribe From The Popup    music
    Open The Subscriptions Page
    Element Should Contain    ${ROW}    Music (audio only)
    Element Should Not Contain    ${ROW}    Resolution

Check Now Finds Nothing New In An Unchanged Playlist
    Subscribe From The Popup
    Open The Subscriptions Page
    Click Button    ${ROW}//button[normalize-space(.)='Check now']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${ROW}    nothing new

All Videos Opens The Popup Of The Subscription
    Subscribe From The Popup
    Open The Subscriptions Page
    Click Button    ${ROW}//button[normalize-space(.)='All videos']
    Wait For The Popup With Tiles
    Element Text Should Be    id:cp-title    UI test playlist
    Element Should Be Visible    id:cp-subscribed
    Element Should Not Be Visible    id:cp-subscribe
    Element Should Be Visible    id:cp-select-all

The Whole Playlist Is Asked About Before Anything Is Queued
    Subscribe From The Popup
    Open The Subscriptions Page
    Click Button    ${ROW}//button[normalize-space(.)='Load whole playlist']
    Wait Until Element Is Visible    ${ROW}//button[normalize-space(.)='Start']    timeout=30s
    Element Should Contain    ${ROW}    videos are not downloaded yet
    Element Should Contain    ${ROW}    (estimate)
    Element Should Contain    ${ROW}    at most 1.0 MB/s
    Page Should Not Contain Button    ${ROW}//button[normalize-space(.)='Pause']
    Click Button    ${ROW}//button[normalize-space(.)='Not now']
    Wait Until Element Is Visible    ${ROW}//button[normalize-space(.)='Load whole playlist']
    Element Should Not Contain    ${ROW}    Whole playlist:

A Started Run Shows Its Progress And Can Be Cancelled
    Subscribe From The Popup
    Open The Subscriptions Page
    Click Button    ${ROW}//button[normalize-space(.)='Load whole playlist']
    Wait Until Element Is Visible    ${ROW}//button[normalize-space(.)='Start']    timeout=30s
    Click Button    ${ROW}//button[normalize-space(.)='Start']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${ROW}    Whole playlist: 0 / 60
    Click Button    ${ROW}//button[normalize-space(.)='Cancel loading']
    Wait Until Element Is Visible    ${ROW}//button[normalize-space(.)='Really cancel?']
    Element Should Contain    ${ROW}    What is already downloaded stays; waiting videos are removed.
    Click Button    ${ROW}//button[normalize-space(.)='Really cancel?']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${ROW}    · cancelled

Remove Is Two Clicks And Ends The Subscription
    Subscribe From The Popup
    Open The Subscriptions Page
    Click Button    ${ROW}//button[normalize-space(.)='Remove']
    Wait Until Element Is Visible    ${ROW}//button[normalize-space(.)='Really remove?']
    Click Button    ${ROW}//button[normalize-space(.)='Really remove?']
    Wait Until Element Is Not Visible    ${ROW}    timeout=20s

The Subscription Dialog And The Row Fit A Phone
    [Documentation]    360 px: the dialog inside the screen, the row's actions wrap like those of every subscription row, no
    ...    sideways scroll.
    [Teardown]    Run Keywords    End The Subscription    AND    Close The Phone
    Open A Phone    360    740
    Go To    ${BASE_URL}/
    Wait Until Element Is Visible    id:link    timeout=15s
    Paste And Continue    ${PLAYLIST_LINK}
    Wait For The Popup With Tiles
    Click Button    id:cp-subscribe
    Wait Until Element Is Visible    id:dl-playlist    timeout=10s
    ${dialog}=    Bounding Box    id:download-dialog
    Should Be True    ${dialog}[x] >= 0 and ${dialog}[x] + ${dialog}[width] <= 360    msg=The dialog runs past the screen: ${dialog}
    Page Should Not Scroll Sideways    The playlist subscription dialog    360    strict=${TRUE}
    Submit The Dialog
    The Dialog Is Gone
    Press Keys    NONE    ESCAPE
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:subs-playlist-group    timeout=15s
    Page Should Not Scroll Sideways    The playlist row    360    strict=${TRUE}
