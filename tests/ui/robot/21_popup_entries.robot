*** Settings ***
Documentation     Where the channel and podcast popup opens (#150, MR B): a channel link and a feed link of the input
...               page open it directly with "Subscribe" at the top (which opens the existing options dialog), a video
...               link keeps the download dialog with a switch to the popup, every subscription row has "All videos" /
...               "All episodes", and the episodes of a podcast go through the input page's own route. The stand-ins
...               are those of 20_channel_popup.robot (tests/ui/test_c60_ui_robot.py).
Library           Collections
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Setup        Open The Input Page
Test Teardown     Finish The Entry Case

*** Variables ***
${CHANNEL_LINK}    https://www.youtube.com/channel/UCPopupEntryChannelAbCd1
${VIDEO_LINK}     https://www.youtube.com/watch?v=aqz-KE-bpKQ
${FEED_LINK}      https://example.org/popup-feed.xml
${TILE}           css:#cp-grid li.tile

*** Keywords ***
Open The Input Page
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:link    timeout=15s
    Use English

Finish The Entry Case
    Run Keyword And Ignore Error    Close The Channel Popup
    The Browser Console Is Clean

Paste And Continue
    [Arguments]    ${link}
    Input Text    id:link    ${link}
    Submit The Form

Wait For The Popup With Tiles
    Wait Until Element Is Visible    css:dialog#channel-popup[open] #cp-grid li.tile    timeout=20s

Tile Count Should Be
    [Arguments]    ${expected}
    ${n}=    Get Element Count    ${TILE}
    Should Be Equal As Integers    ${n}    ${expected}

*** Test Cases ***
A Channel Link Opens The Popup Directly And Subscribe Opens The Options
    [Teardown]    Unsubscribe And Finish    channel    Search Hit Channel
    Paste And Continue    ${CHANNEL_LINK}
    Wait For The Popup With Tiles
    Element Should Not Be Visible    id:download-dialog
    Element Text Should Be    id:cp-title    Search Hit Channel
    Tile Count Should Be    24
    Element Should Be Visible    id:cp-subscribe
    Element Text Should Be    id:cp-subscribe    Subscribe
    Click Button    id:cp-subscribe
    Wait Until Element Is Visible    id:dl-channel    timeout=10s
    Element Should Contain    id:dl-title    Subscribe to a channel
    Element Should Be Visible    id:ch-whole
    Submit The Dialog
    Wait Until Element Is Not Visible    id:download-dialog    timeout=20s
    # the popup is still open and now says so
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Be Visible    id:cp-subscribed
    Element Text Should Be    id:cp-subscribed    Subscribed
    Element Should Not Be Visible    id:cp-subscribe

A Video Link Keeps The Dialog And Switches To The Channels Popup
    Paste And Continue    ${VIDEO_LINK}
    Wait Until Element Is Visible    id:dl-video    timeout=15s
    Element Should Be Visible    id:yt-all-videos
    Element Text Should Be    id:yt-all-videos    All videos of the channel
    Click Button    id:yt-all-videos
    Wait Until Element Is Not Visible    id:download-dialog
    Wait For The Popup With Tiles
    Element Text Should Be    id:cp-title    Blender Foundation
    Tile Count Should Be    24

A Feed Link Opens The Podcast Popup With Its Episodes
    Paste And Continue    ${FEED_LINK}
    Wait For The Popup With Tiles
    Element Text Should Be    id:cp-title    Seeded Podcast
    Tile Count Should Be    2
    Element Should Not Be Visible    id:cp-tabs
    Element Should Contain    ${TILE}    Episode One
    Element Should Contain    css:#cp-grid li.tile .search-thumb-duration    1:02:05
    Element Should Be Visible    id:cp-subscribe

The Selected Episodes Are Queued Through The Input Pages Route
    ${before}=    Jobs Of The Browser Session
    ${known}=    Evaluate    [j['id'] for j in $before]
    Paste And Continue    ${FEED_LINK}
    Wait For The Popup With Tiles
    Click Element    xpath=(//ul[@id='cp-grid']/li)[1]//label[contains(@class,'tile-select')]
    Click Element    xpath=(//ul[@id='cp-grid']/li)[2]//label[contains(@class,'tile-select')]
    Element Text Should Be    id:cp-download    Download (2)
    Open The Download Dialog With    id:cp-download
    Element Should Contain    id:dl-title    Download 2 episodes
    Textfield Value Should Be    id:sd-folder    Seeded Podcast
    Confirm The Search Dialog
    Wait Until Element Is Not Visible    id:download-dialog    timeout=20s
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    xpath=(//ul[@id='cp-grid']/li)[1]//p[contains(@class,'tile-state')]    job #
    ${jobs}=    Jobs Of The Browser Session
    ${new}=    Evaluate    [j for j in $jobs if j['id'] not in ${known} and j['type'] == 'podcast']
    Length Should Be    ${new}    2

An Episode That Is Already In The System Says So On Its Tile
    [Documentation]    Sending an episode that a job exists for already: the app answers with that job and the tile says so. (The
    ...    question for a FINISHED one, asked once for the whole selection, is in the node tests.)
    Paste And Continue    ${FEED_LINK}
    Wait For The Popup With Tiles
    Click Element    xpath=(//ul[@id='cp-grid']/li)[1]//label[contains(@class,'tile-select')]
    Open The Download Dialog With    id:cp-download
    Confirm The Search Dialog
    Wait Until Element Is Not Visible    id:download-dialog    timeout=20s
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    xpath=(//ul[@id='cp-grid']/li)[1]//p[contains(@class,'tile-state')]    job #

Every Subscription Row Opens Its Own Popup
    Open Subscriptions Page
    Wait Until Element Is Visible    css:#subs-youtube-list .sub-row    timeout=15s
    ${row}=    Set Variable    xpath=//li[contains(@class,'sub-row')][contains(.,'Seeded Channel')]
    Element Text Should Be    ${row}//button[starts-with(@id,'subs-all-channel')]    All videos
    Click Button    ${row}//button[starts-with(@id,'subs-all-channel')]
    Wait For The Popup With Tiles
    Element Text Should Be    id:cp-title    Seeded Channel
    Element Should Be Visible    id:cp-subscribed
    Element Should Not Be Visible    id:cp-subscribe
    Press Keys    NONE    ESCAPE
    Wait Until Element Is Not Visible    id:channel-popup
    ${podcast}=    Set Variable    xpath=//li[contains(@class,'sub-row')][contains(.,'Seeded Podcast')]
    Element Text Should Be    ${podcast}//button[starts-with(@id,'subs-all-podcast')]    All episodes
    Click Button    ${podcast}//button[starts-with(@id,'subs-all-podcast')]
    Wait For The Popup With Tiles
    Element Text Should Be    id:cp-title    Seeded Podcast
    Tile Count Should Be    2

The Entry Points Work With The Keyboard
    [Documentation]    Enter on Continue opens the popup, Tab reaches Subscribe, Enter opens the options, Esc closes the
    ...    options and then the popup, and the focus is back on the Continue button.
    Input Text    id:link    ${CHANNEL_LINK}
    Press Keys    id:link    ENTER
    Wait For The Popup With Tiles
    Set Focus To Element    id:cp-subscribe
    Press Keys    None    ENTER
    Wait Until Element Is Visible    id:dl-channel    timeout=10s
    Press Keys    None    ESCAPE
    Wait Until Element Is Not Visible    id:download-dialog
    Element Should Be Focused    id:cp-subscribe
    Press Keys    None    ESCAPE
    Wait Until Element Is Not Visible    id:channel-popup
    Element Should Be Focused    id:submit

On A Phone The Subscribe Button And The Tiles Fit
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:link    timeout=15s
    Use English
    Paste And Continue    ${CHANNEL_LINK}
    Wait For The Popup With Tiles
    ${button}=    Bounding Box    id:cp-subscribe
    Should Be True    ${button}[x] + ${button}[width] <= 360    msg=Subscribe runs past the screen: ${button}
    ${first}=    Bounding Box    xpath=(//ul[@id='cp-grid']/li)[1]
    ${second}=    Bounding Box    xpath=(//ul[@id='cp-grid']/li)[2]
    Should Be True    abs(${first}[y] - ${second}[y]) < 4    msg=Not two columns: ${first} ${second}
    Page Should Not Scroll Sideways    The popup of a channel link    360    strict=${TRUE}

*** Keywords ***
Unsubscribe And Finish
    [Arguments]    ${kind}    ${name}
    Run Keyword And Ignore Error    Close The Channel Popup
    Unsubscribe By Name    ${kind}    ${name}
    The Browser Console Is Clean
