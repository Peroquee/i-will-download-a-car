*** Settings ***
Documentation     The status of a downloaded hit in the search result list (#158): after the download dialog queued a job,
...               the hit shows a starting animation, then the progress, then the "already downloaded" marker; a failed job
...               names its reason and offers "Try again"; several hits and a season group each show their state; on a
...               phone (360 px) and with reduced motion the line still fits and stands still. The job answers of the
...               single-hit cases are staged (`Stage Answer`, `Change Staged Answer`) so the states are known; the
...               several-hits and the season cases use the real queue.
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Setup        Forget The Last Case
Test Teardown     Finish The Case

*** Variables ***
${JOB_ID}         ${9501}
${BUNNY}          xpath=//li[contains(@class,'search-hit')][contains(.,'Big Buck Bunny')]
${HIT_TEXT}       ${BUNNY}//*[contains(@class,'search-hit-progress-text')]
${HIT_BAR}        ${BUNNY}//*[contains(@class,'search-hit-bar')]
${HIT_RETRY}      ${BUNNY}//button[contains(@class,'search-hit-retry')]
# The several-hits case sends the three real hits of the stand-in sources; the YouTube one is answered 502 there
# (as in 10_search): its line shows no status, the other two do.
${CONSOLE_IGNORE}    /api/search/download - Failed to load resource: the server responded with a status of 502

*** Keywords ***
Forget The Last Case
    Forget Staged Answers

Open Search Page
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Wait Until Element Is Not Visible    id:js-warning
    Use English
    Wait Until Element Is Visible    id:search-options-toggle
    Wait For The Search Sources

Stage One Job
    [Documentation]    The download of the first hit is job 9501 and the job list says `status` (and `progress`).
    [Arguments]    ${status}    ${progress}=${None}    ${error}=${None}
    ${body}=    Job Answer    ${status}    ${progress}    ${error}
    Stage Answer    /api/search/download    201
    ...    {"id": ${JOB_ID}, "type": "youtube", "kind": "youtube", "target": "video", "status": "queued", "duplicate": false}
    ...    method=POST
    Stage Answer    /api/jobs?limit    200    ${body}

Job Answer
    [Arguments]    ${status}    ${progress}=${None}    ${error}=${None}
    # the job list sends the percent as a number
    ${progress}=    Evaluate    None if $progress is None else int($progress)
    ${job}=    Create Dictionary    id=${JOB_ID}    type=youtube    kind=youtube    label=Big Buck Bunny    status=${status}
    ...    progress=${progress}    error=${error}    note=${None}    can_retry=${{ $status == 'failed' }}
    ...    can_redownload=${{ $status == 'done' }}    can_cancel=${{ $status == 'queued' }}    shared=${FALSE}    dismissed=${FALSE}
    ...    high_priority=${FALSE}    backcatalog=${FALSE}    queue_position=${None}
    ...    created_at=2026-12-05T10:00:00Z    updated_at=2026-12-05T10:00:00Z
    ${jobs}=    Create List    ${job}
    ${counts}=    Create Dictionary    queued=0    downloading=0    organizing=0    done=0    failed=0    cancelled=0
    ${answer}=    Create Dictionary    jobs=${jobs}    counts=${counts}
    RETURN    ${answer}

Download The Bunny Hit
    [Documentation]    Search, and send the "Big Buck Bunny" hit through the one dialog.
    Open Search Page
    Search For Bunny
    ${row}=    The Row Of A Hit    Big Buck Bunny
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Confirm The Search Dialog
    The Dialog Is Gone

The Status Says
    [Arguments]    ${text}
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${HIT_TEXT}    ${text}

The Line Is Red With Try Again
    [Documentation]    A failed capture must show the red line and its button, not the screen of an earlier step.
    ${class}=    Get Element Attribute    ${BUNNY}//*[contains(@class,'search-hit-progress')]    class
    Should Contain    ${class}    is-failed
    Element Should Be Visible    ${HIT_RETRY}
    Element Should Not Contain    ${HIT_TEXT}    Already downloaded

The Bar Is Sliding
    ${class}=    Get Element Attribute    ${HIT_BAR}    class
    Should Contain    ${class}    indeterminate

The Bar Is At
    [Arguments]    ${percent}
    ${now}=    Get Element Attribute    ${HIT_BAR}    aria-valuenow
    Should Be Equal    ${now}    ${percent}

The Line Obeys The Design Guard
    [Arguments]    ${kind}    ${name}
    Settle The Page
    Capture Page Screenshot    screenshots/${kind}-${name}.png
    ${violations}=    Design Violations    ${kind}    ${name}
    Should Be Empty    ${violations}    msg=${kind} ${name} breaks docs/design.md: ${violations}

Settle The Page
    Sleep    0.5s

*** Test Cases ***
A Queued Hit Slides A Bar Then Shows The Percent And Ends As Already Downloaded
    [Tags]    c158
    Stage One Job    queued
    Download The Bunny Hit
    The Status Says    queued
    The Bar Is Sliding
    The Line Obeys The Design Guard    desktop    search-download-queued
    ${going}=    Job Answer    downloading
    Change Staged Answer    /api/jobs?limit    ${going}
    The Status Says    downloading
    The Bar Is Sliding
    ${running}=    Job Answer    downloading    42
    Change Staged Answer    /api/jobs?limit    ${running}
    The Status Says    42 %
    The Bar Is At    42
    The Line Obeys The Design Guard    desktop    search-download-running
    ${done}=    Job Answer    done    100
    Change Staged Answer    /api/jobs?limit    ${done}
    The Status Says    Already downloaded
    Element Should Not Be Visible    ${HIT_BAR}
    The Line Obeys The Design Guard    desktop    search-download-done

A Failed Hit Names The Reason And Try Again Asks For The Job Again
    [Tags]    c158
    Stage One Job    failed    error=The source said no
    Stage Answer    /api/jobs/${JOB_ID}/retry    200    {"id": ${JOB_ID}, "status": "queued"}    method=POST
    Download The Bunny Hit
    The Status Says    failed: The source said no
    The Line Is Red With Try Again
    The Line Obeys The Design Guard    desktop    search-download-failed
    ${again}=    Job Answer    queued
    Change Staged Answer    /api/jobs?limit    ${again}
    Click Button    ${HIT_RETRY}
    The Status Says    queued
    Element Should Not Be Visible    ${HIT_RETRY}

Several Selected Hits Each Show Their Own Status
    [Tags]    c158
    Open Search Page
    Search For Bunny
    Click Button    id:search-select-all
    Open The Download Dialog With    id:search-float-download
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    30s    0.5s    Several Lines Are Shown    2
    The Line Obeys The Design Guard    desktop    search-download-several

A Season Group Summarises Its Episodes And Each Episode Shows Its Own
    [Tags]    c158
    Open Search Page
    Search For A Season
    Click Element    css:#search-group-mediathek-hits .search-season-select
    Open The Download Dialog With    id:search-float-download
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    30s    0.5s    Element Should Be Visible    css:.search-season .search-season-progress
    Element Should Contain    css:.search-season .search-season-progress    of
    Wait Until Keyword Succeeds    30s    0.5s    Several Lines Are Shown    2
    The Line Obeys The Design Guard    desktop    search-download-season

On A Phone The Status Line Fits And Reduced Motion Stops The Slide
    [Tags]    c158
    Open A Phone    360    740
    Stage One Job    queued
    Download The Bunny Hit
    The Status Says    queued
    Page Should Not Scroll Sideways    The status line    360    strict=${TRUE}
    The Line Obeys The Design Guard    phone    search-download-queued
    ${name}=    Execute Javascript
    ...    return getComputedStyle(Array.from(document.querySelectorAll('.search-hit-bar-fill')).filter(function (n) { return n.offsetParent !== null; })[0]).animationName
    Should Not Be Equal    ${name}    none    msg=The bar does not slide although motion is allowed.
    Prefer Reduced Motion
    ${still}=    Execute Javascript
    ...    return getComputedStyle(Array.from(document.querySelectorAll('.search-hit-bar-fill')).filter(function (n) { return n.offsetParent !== null; })[0]).animationName
    Should Be Equal    ${still}    none    msg=The bar slides although the user asked for reduced motion.
    Capture Page Screenshot    screenshots/phone-search-download-reduced-motion.png
    ${failed}=    Job Answer    failed    error=The source said no
    Change Staged Answer    /api/jobs?limit    ${failed}
    The Status Says    failed: The source said no
    The Line Is Red With Try Again
    The Line Obeys The Design Guard    phone    search-download-failed
    [Teardown]    Run Keywords    Prefer Reduced Motion    ${FALSE}    AND    Close The Phone

*** Keywords ***
Several Lines Are Shown
    [Arguments]    ${at_least}
    ${shown}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('li.search-hit .search-hit-progress')).filter(function (n) { return !n.hidden; }).length
    Should Be True    ${shown} >= ${at_least}    msg=Only ${shown} hits show a status.
