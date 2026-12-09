*** Settings ***
Documentation     YouTube videos and channels and podcast feeds through the download dialog (#140).
Resource    resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     The Browser Console Is Clean
Test Setup        Open Input Page

*** Variables ***
${VIDEO}      https://www.youtube.com/watch?v=aqz-KE-bpKQ
# A channel address whose lookup the test app answers itself (the stand-in channel list): "UC" and 22 characters.
${CHANNEL}    https://www.youtube.com/channel/UCDialogChannelAbCdEfG12

*** Test Cases ***
The YouTube Target Changes The Fields
    Open The Dialog    ${VIDEO}    video
    Choose Segment    yt-target    podcast
    Wait Until Element Is Visible    id:yt-audio-row
    Element Should Contain    id:yt-channel-label    Podcast
    Element Should Contain    id:yt-title-label    Episode
    Choose Segment    yt-target    music
    Wait Until Element Is Visible    id:yt-album-row
    Element Should Contain    id:yt-channel-label    Artist
    Element Should Contain    id:yt-title-label    Track title

A YouTube Video Can Subscribe To Its Channel
    Open The Dialog    ${VIDEO}    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Select Checkbox    id:subscribe
    Wait Until Element Is Visible    id:yt-backfill-row
    Submit The Dialog
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:result    Subscribed to the channel

A Podcast Feed Can Queue An Episode
    Open The Dialog    https://example.org/feed.xml    feed
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:pc-status    Found
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-podcast    Seeded Podcast
    Select From List By Index    id:pc-episode    1
    Submit The Dialog
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:result    Episode queued as job

A Podcast Feed Can Be Subscribed
    Open The Dialog    https://example.org/subscribe.xml    feed
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-podcast    Seeded Podcast
    Select Checkbox    id:pc-subscribe
    Submit The Dialog
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:result    Subscribed to the podcast

A YouTube Link Becomes A Job
    [Documentation]    The dialog turns a link into a job: the lookup fills the title, the result names the job, the job
    ...    exists for this account, the input page has its one downloads line and the link did not
    ...    go into the address.
    [Tags]    c43
    ${before}=    Jobs Of The Browser Session
    Open The Dialog    https://www.youtube.com/watch?v=jNQXAC9IVRw    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Submit The Dialog
    Wait For Job Result
    ${new}=    The New Job Of The Result    ${before}
    Should Be Equal    ${new}[type]    youtube
    Wait Until Keyword Succeeds    15s    0.5s    The Element Has Text    id:jobs-mini-text
    ${url}=    Get Location
    Should Not Contain    ${url}    link=    msg=The link went into the address: ${url}
    Should Be Equal    ${url.rstrip('/')}    ${BASE_URL}/input    msg=The address changed: ${url}

A Failed YouTube Lookup Says Why And Channel And Title Can Be Typed
    [Documentation]    When YouTube asks for proof of being human the dialog says so, keeps its fields usable and
    ...    makes the job from what the person types. (The refusal is staged: a 502 for the probe.)
    [Tags]    c43
    [Teardown]    Finish The Case
    Stage Answer    /api/youtube/probe    502    {"detail": "YouTube wants proof", "kind": "bot_check"}    method=POST
    ${before}=    Jobs Of The Browser Session
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:form
    Open The Dialog    https://www.youtube.com/watch?v=dQw4w9WgXcQ    video
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:probe-status    not a bot
    Element Should Contain    id:probe-status    You can enter channel and title yourself.
    Element Should Be Enabled    id:f-channel
    Input Text    id:f-channel    Rick
    Input Text    id:f-yt-title    Never
    Submit The Dialog
    Wait For Job Result
    ${new}=    The New Job Of The Result    ${before}
    Should Be Equal    ${new}[type]    youtube

A Channel Address Opens The Popup Whose Subscribe Opens The Dialog That Alone Offers The Whole Channel
    [Documentation]    The back catalogue (#137) belongs to subscribing to a channel, never to a single video.
    Open The Dialog    ${CHANNEL}    channel
    Element Should Contain    id:dl-title    Subscribe to a channel
    Element Should Be Visible    id:ch-whole
    Element Should Be Visible    id:ch-backfill
    Element Should Not Be Visible    id:f-yt-title
    Close The Dialog
    Close The Channel Popup
    Open The Dialog    ${VIDEO}    video
    Element Should Not Be Visible    id:ch-whole
    Tick The Subscription If It Is Offered
    Element Should Not Be Visible    id:ch-whole

Subscribing To A Channel Can Ask About The Whole Back Catalogue In The Dialog
    [Documentation]    After the subscription the dialog shows how many videos that is and waits for Start or Not now.
    ...    (Starting is the case of 16_backcatalog; here the answer is "Not now".)
    [Teardown]    Unsubscribe And Check The Console    channel    Search Hit Channel
    Open The Dialog    ${CHANNEL}    channel
    Select Checkbox    id:ch-whole
    Submit The Dialog
    Wait Until Keyword Succeeds    30s    0.5s    Element Should Contain    id:dl-catalogue    videos are not downloaded yet
    Element Should Contain    id:dl-title    Load the whole channel
    Element Should Contain    id:dl-catalogue    New videos wait at most until the video that is downloading has finished.
    Element Should Contain    id:dl-submit    Start
    Element Should Not Be Visible    id:ch-whole
    Click Button    id:dl-cancel
    Wait Until Element Is Not Visible    id:download-dialog
    Element Should Contain    id:result    Subscribed to the channel
    Close The Channel Popup
    Open Subscriptions Page
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:subs-youtube-list    Search Hit Channel

Escape Closes The Dialog And The Focus Goes Back To The Button
    Open The Dialog    ${VIDEO}    video
    Press Keys    NONE    ESCAPE
    Wait Until Element Is Not Visible    id:download-dialog
    ${active}=    Execute Javascript    return document.activeElement.id;
    Should Be Equal    ${active}    submit
    Textfield Value Should Be    id:link    ${VIDEO}

The Dialog Keeps The Page Behind From Scrolling And Starts At Its First Field
    Open The Dialog    ${VIDEO}    video
    ${overflow}=    Execute Javascript    return getComputedStyle(document.body).overflow;
    Should Be Equal    ${overflow}    hidden
    ${active}=    Execute Javascript    return document.activeElement.id;
    # The first field is the target: the ticked option of its segmented choice (#160).
    Should Be Equal    ${active}    yt-target-video

On A Phone The Dialog Is A Centred Card With Touch Targets And No Sideways Scroll
    [Documentation]    #140: no bottom sheet any more. The dialog is centred, 16 px from each side and 10 vh from the
    ...    top, like on a computer; its buttons are touch targets and nothing scrolls sideways.
    [Setup]    Open A Phone    360    740
    [Teardown]    Close The Phone
    Open The Dialog    ${VIDEO}    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Tick The Subscription If It Is Offered
    ${look}=    Execute Javascript
    ...    const rect = document.getElementById('download-dialog').getBoundingClientRect();
    ...    const submit = document.getElementById('dl-submit').getBoundingClientRect();
    ...    const cancel = document.getElementById('dl-cancel').getBoundingClientRect();
    ...    const close = document.getElementById('dl-close').getBoundingClientRect();
    ...    return { left: rect.left, right: window.innerWidth - rect.right, top: rect.top / window.innerHeight * 100,
    ...             bottom: window.innerHeight - rect.bottom, submit: submit.height, cancel: cancel.height, close: close.height,
    ...             sideways: document.documentElement.scrollWidth > window.innerWidth,
    ...             dialogSideways: document.getElementById('download-dialog').scrollWidth > document.getElementById('download-dialog').clientWidth };
    Should Be True    abs(${look}[left] - 16) <= 1.5 and abs(${look}[right] - 16) <= 1.5    msg=The card is not 16 px from each side.
    Should Be True    abs(${look}[top] - 10) <= 2    msg=The card does not start 10 vh from the top.
    Should Be True    ${look}[bottom] >= 8    msg=The card sits on the bottom edge (a sheet).
    Should Be True    ${look}[submit] >= 43.5 and ${look}[cancel] >= 43.5 and ${look}[close] >= 43.5    msg=A button of the dialog is smaller than a touch target.
    Should Not Be True    ${look}[sideways]
    Should Not Be True    ${look}[dialogSideways]
    Close The Dialog

# #160: the target is a segmented choice (short labels, the long text under it); it works like the select it replaced:
# click, arrow keys, the note follows, and the fields change with it.
The Target Is A Segmented Choice With Its Note
    [Tags]    c160
    Open The Dialog    ${VIDEO}    video
    Element Should Be Visible    css:#yt-target.segmented
    Page Should Not Contain Element    css:select#yt-target
    Segment Should Be    yt-target    video
    Element Should Contain    id:yt-target-note    Video (Youtube folder)
    Choose Segment    yt-target    music
    Segment Should Be    yt-target    music
    Element Should Contain    id:yt-target-note    Music (Music folder)
    Wait Until Element Is Visible    id:yt-album-row
    # The arrow keys move the choice like the radio group it is.
    Set Focus To Element    id:yt-target-music
    Press Keys    None    ARROW_LEFT
    Wait Until Keyword Succeeds    5s    0.2s    Segment Should Be    yt-target    podcast
    Element Attribute Value Should Be    id:yt-target    role    radiogroup

*** Keywords ***
The Element Has Text
    [Arguments]    ${locator}
    ${text}=    Get Text    ${locator}
    Should Not Be Empty    ${text}    msg=${locator} is empty.

The New Job Of The Result
    [Documentation]    The one job that appeared since `${before}` and that the result line names.
    [Arguments]    ${before}
    ${text}=    Get Text    id:result
    ${id}=    Evaluate    int(re.search(r'Job #(\\d+)', $text).group(1))    modules=re
    ${after}=    Jobs Of The Browser Session
    ${old_ids}=    Evaluate    [j['id'] for j in $before]
    ${new}=    Evaluate    [j for j in ${after} if j['id'] not in ${old_ids}]
    Length Should Be    ${new}    1    msg=Expected one new job, got: ${new}
    Should Be Equal As Integers    ${new}[0][id]    ${id}    msg=The result names job #${id}, not the new one.
    RETURN    ${new}[0]
