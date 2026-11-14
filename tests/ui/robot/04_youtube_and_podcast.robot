*** Settings ***
Resource    resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     The Browser Console Is Clean
Test Setup        Open Input Page

*** Test Cases ***
The YouTube Target Changes The Fields
    Select Mode    youtube
    Select From List By Value    id:yt-target    podcast
    Wait Until Element Is Visible    id:yt-audio-row
    Element Should Contain    id:yt-channel-label    Podcast
    Element Should Contain    id:yt-title-label    Episode
    Select From List By Value    id:yt-target    music
    Wait Until Element Is Visible    id:yt-album-row
    Element Should Contain    id:yt-channel-label    Artist
    Element Should Contain    id:yt-title-label    Track title

A YouTube Video Can Subscribe To Its Channel
    Select Mode    youtube
    Input Text    id:link    https://www.youtube.com/watch?v=aqz-KE-bpKQ
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Select Checkbox    id:subscribe
    Wait Until Element Is Visible    id:yt-backfill-row
    Submit The Form
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:result    Subscribed to the channel

A Podcast Feed Can Queue An Episode
    Select Mode    podcast
    Input Text    id:link    https://example.org/feed.xml
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:pc-status    Found
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-podcast    Seeded Podcast
    Select From List By Index    id:pc-episode    1
    Submit The Form
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:result    Episode queued as job

A Podcast Feed Can Be Subscribed
    Select Mode    podcast
    Input Text    id:link    https://example.org/subscribe.xml
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-podcast    Seeded Podcast
    Select Checkbox    id:pc-subscribe
    Submit The Form
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:result    Subscribed to the podcast

A YouTube Link Becomes A Job
    [Documentation]    The form turns a link into a job: the probe fills the title, the result names the job, the job
    ...    exists for this account, the input page has its one downloads line and the link did not
    ...    go into the address.
    [Tags]    c43
    ${before}=    Jobs Of The Browser Session
    Input Text    id:link    https://www.youtube.com/watch?v=jNQXAC9IVRw
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Submit The Form
    Wait For Job Result
    ${new}=    The New Job Of The Result    ${before}
    Should Be Equal    ${new}[type]    youtube
    Wait Until Keyword Succeeds    15s    0.5s    The Element Has Text    id:jobs-mini-text
    ${url}=    Get Location
    Should Not Contain    ${url}    link=    msg=The link went into the address: ${url}
    Should Be Equal    ${url.rstrip('/')}    ${BASE_URL}    msg=The address changed: ${url}

A Failed YouTube Lookup Says Why And Channel And Title Can Be Typed
    [Documentation]    When YouTube asks for proof of being human the page says so, keeps the form usable and
    ...    makes the job from what the person types. (The refusal is staged: a 502 for the probe.)
    [Tags]    c43
    [Teardown]    Finish The Case
    Stage Answer    /api/youtube/probe    502    {"detail": "YouTube wants proof", "kind": "bot_check"}    method=POST
    ${before}=    Jobs Of The Browser Session
    Go To    ${BASE_URL}/
    Wait Until Element Is Visible    id:form
    Input Text    id:link    https://www.youtube.com/watch?v=dQw4w9WgXcQ
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:probe-status    not a bot
    Element Should Contain    id:probe-status    You can enter channel and title yourself.
    Element Should Be Enabled    id:f-channel
    Input Text    id:f-channel    Rick
    Input Text    id:f-yt-title    Never
    Submit The Form
    Wait For Job Result
    ${new}=    The New Job Of The Result    ${before}
    Should Be Equal    ${new}[type]    youtube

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
