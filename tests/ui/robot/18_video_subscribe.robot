*** Settings ***
Documentation     Subscribe and "Load whole channel" in the download dialog of ONE YouTube video (#144), in the
...               search (a hit's Download) and on the input page (a pasted video address): the checkbox, the
...               options that come with the tick, the whole channel, the download first and the subscription after
...               it, the question of #137 in the same dialog, and a followed channel ("Channel already followed",
...               the run's state, the whole channel offered again). Real subscriptions of the test app: every case
...               takes its own away again (for everybody), and ends the run with it. This suite runs last: the
...               videos of a run fail in the test app (nothing is downloaded).
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     Finish The Video Case

*** Variables ***
${VIDEO}          https://www.youtube.com/watch?v=aqz-KE-bpKQ
# The channels the test app makes of the two sources: the search hit's folder name (the hit's channel) and the
# lookup of the input page's video.
${SEARCH_FOLLOW}    Blender
${INPUT_FOLLOW}    Blender Foundation
${FOLLOWED_NAME}    ${EMPTY}

*** Test Cases ***
A Hit Is Downloaded Its Channel Followed And The Whole Channel Asked About In One Dialog
    [Documentation]    Search: a YouTube hit, Download, tick the subscription and the whole channel. The video is
    ...    queued, the subscription exists, the count question appears in the same dialog and Start puts the run
    ...    on the subscriptions page.
    Set Suite Variable    ${FOLLOWED_NAME}    ${SEARCH_FOLLOW}
    Open The Search Page
    Search For Bunny
    ${row}=    The Row Of A Hit    Blender Open Movie
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Wait Until Element Is Visible    id:subscribe
    Element Should Not Be Visible    id:yt-whole-row
    Element Should Not Be Visible    id:yt-backfill-row
    Select Checkbox    id:subscribe
    Wait Until Element Is Visible    id:yt-whole-row
    Element Should Be Visible    id:yt-backfill-row
    Select Checkbox    id:yt-whole
    Confirm The Search Dialog
    Wait Until Element Is Visible    id:dl-catalogue    timeout=30s
    Wait Until Keyword Succeeds    30s    0.5s    Element Should Contain    id:dl-catalogue-lines    12 videos are not downloaded yet
    Click Button    id:dl-submit
    The Dialog Is Gone
    ${line}=    Set Variable    ${row}//p[contains(@class,'search-hit-result')]
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${line}    Loading the older videos has started
    Element Should Contain    ${line}    job #
    Element Should Contain    ${line}    Subscribed to the channel
    Open The Subscriptions Page
    ${channel}=    The Channel Row    ${SEARCH_FOLLOW}
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${channel}    · running

A Followed Hit Shows The Run And Offers The Whole Channel Again After It Ends
    [Documentation]    The row of the hit knows the subscription now: its dialog says "Channel already followed", shows the
    ...    run and has no checkbox; when the run is cancelled the whole channel is offered again, and it goes straight
    ...    to the question without a second subscription.
    Set Suite Variable    ${FOLLOWED_NAME}    ${SEARCH_FOLLOW}
    Follow The Search Hit Of The Video With The Whole Channel
    ${row}=    The Row Of A Hit    Blender Open Movie
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Wait Until Element Is Visible    id:yt-followed
    Element Should Contain    id:yt-followed    Channel already followed.
    Element Should Not Be Visible    id:yt-follow-box
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Be Visible    id:yt-run
    Element Should Contain    id:yt-run    Back catalogue:
    Element Should Not Be Visible    id:yt-whole-row
    Close The Search Dialog
    Open The Subscriptions Page
    Cancel The Back Catalogue Of    ${SEARCH_FOLLOW}
    Open The Search Page
    Search For Bunny
    ${row}=    The Row Of A Hit    Blender Open Movie
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Wait Until Element Is Visible    id:yt-followed
    Wait Until Element Is Visible    id:yt-whole-row
    Element Should Not Be Visible    id:yt-run
    Select Checkbox    id:yt-whole
    Confirm The Search Dialog
    Wait Until Element Is Visible    id:dl-catalogue    timeout=30s
    Wait Until Keyword Succeeds    30s    0.5s    Element Should Contain    id:dl-catalogue-lines    videos are not downloaded yet
    Click Button    id:dl-cancel
    The Dialog Is Gone

The Input Page Follows And Loads The Whole Channel In The Video Dialog
    [Documentation]    The same on the input page for a pasted video address, and the followed state afterwards.
    Set Suite Variable    ${FOLLOWED_NAME}    ${INPUT_FOLLOW}
    The Video Channel Is Not Followed
    Open Input Page
    Open The Dialog    ${VIDEO}    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Element Should Not Be Visible    id:yt-whole-row
    Select Checkbox    id:subscribe
    Wait Until Element Is Visible    id:yt-whole-row
    Select Checkbox    id:yt-whole
    Submit The Dialog
    Wait Until Element Is Visible    id:dl-catalogue    timeout=30s
    Wait Until Keyword Succeeds    30s    0.5s    Element Should Contain    id:dl-catalogue-lines    12 videos are not downloaded yet
    Click Button    id:dl-submit
    The Dialog Is Gone
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:result    Loading the older videos has started
    Element Should Contain    id:result    Subscribed to the channel
    Open The Subscriptions Page
    ${channel}=    The Channel Row    ${INPUT_FOLLOW}
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${channel}    · running
    Open Input Page
    Open The Dialog    ${VIDEO}    video
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Be Visible    id:yt-followed
    Element Should Contain    id:yt-followed    Channel already followed.
    Element Should Not Be Visible    id:yt-follow-box
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Be Visible    id:yt-run
    Element Should Not Be Visible    id:yt-whole-row
    Close The Dialog

The Subscription Block Works With The Keyboard
    [Documentation]    Tab reaches the checkbox, Space ticks it, the options and the whole channel follow in the tab
    ...    order and Space ticks the last one too. Nothing is sent.
    The Video Channel Is Not Followed
    Open Input Page
    Open The Dialog    ${VIDEO}    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Execute Javascript    document.getElementById('subscribe').focus()
    Press Keys    NONE    SPACE
    Checkbox Should Be Selected    id:subscribe
    Wait Until Element Is Visible    id:yt-whole-row
    FOR    ${expected}    IN    yt-sub-resolution    yt-backfill    yt-whole
        Press Keys    NONE    TAB
        ${active}=    Execute Javascript    return document.activeElement.id
        Should Be Equal    ${active}    ${expected}
    END
    Press Keys    NONE    SPACE
    Checkbox Should Be Selected    id:yt-whole
    Close The Dialog

On A Phone The Subscription Block Fits The Search Dialog
    [Documentation]    360 px: the ticked block with its options and the whole channel stays inside the dialog and the
    ...    screen, every touch target is at least 44 px, the page does not scroll sideways.
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Open The Search Page
    Search For Bunny
    ${row}=    The Row Of A Hit    Blender Open Movie
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Wait Until Element Is Visible    id:subscribe
    Select Checkbox    id:subscribe
    Wait Until Element Is Visible    id:yt-whole-row
    Select Checkbox    id:yt-whole
    Page Should Not Scroll Sideways    The video dialog with the subscription    360    strict=${TRUE}
    Button Is On The Screen    id:dl-submit    360
    Button Is On The Screen    id:dl-cancel    360
    FOR    ${label}    IN    subscribe    yt-whole
        ${box}=    Bounding Box    css:label[for='${label}']
        Should Be True    ${box}[height] >= 44    msg=The label of ${label} is only ${box}[height] px high.
        Should Be True    ${box}[x] >= 0 and ${box}[x] + ${box}[width] <= 360    msg=${label} runs past the screen: ${box}
    END
    Close The Search Dialog

*** Keywords ***
Open The Search Page
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Wait Until Element Is Not Visible    id:js-warning
    Use English
    Wait Until Element Is Visible    id:search-options-toggle
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:search-options-summary    sources

Open The Subscriptions Page
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:subs-youtube-group    timeout=15s

Follow The Search Hit Of The Video With The Whole Channel
    [Documentation]    The arrangement of the cases that need a followed channel with a run: the first case's flow.
    Open The Search Page
    Search For Bunny
    ${row}=    The Row Of A Hit    Blender Open Movie
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Select Checkbox    id:subscribe
    Wait Until Element Is Visible    id:yt-whole-row
    Select Checkbox    id:yt-whole
    Confirm The Search Dialog
    Wait Until Element Is Visible    id:dl-catalogue    timeout=30s
    Wait Until Keyword Succeeds    30s    0.5s    Element Should Contain    id:dl-catalogue-lines    videos are not downloaded yet
    Click Button    id:dl-submit
    The Dialog Is Gone
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${row}//p[contains(@class,'search-hit-result')]    Loading the older videos has started

Finish The Video Case
    [Documentation]    Test teardown: the case's subscription (and with it its run) goes away for everybody, then the
    ...    console must be clean.
    IF    '${FOLLOWED_NAME}' != ''
        Run Keyword And Continue On Failure    Unsubscribe By Name    channel    ${FOLLOWED_NAME}
        Set Suite Variable    ${FOLLOWED_NAME}    ${EMPTY}
    END
    Finish The Case
