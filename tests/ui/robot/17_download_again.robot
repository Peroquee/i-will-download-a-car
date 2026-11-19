*** Settings ***
Documentation     Download again (#138): a link that belongs to a finished download asks "Already downloaded.
...               Download again?" in the one download dialog; Yes sends the request again with
...               `redownload: true`, No changes nothing. The same question for a hit of the search, ONE
...               question for a whole selection, and a row action on the job list. The answers of the server
...               are staged (tests/ui/lib/ytpbrowser.py, `Stage Answer` with `body_has`) so the first and
...               the second submit of the same request are answered differently and no job of the shared
...               app changes; what the page really sent is read back with `Staged Requests Seen`. The rules
...               of the server (what is queued, the files, the torrents) are in the unit tests.
Library           Collections
Library           String
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     Finish The Case

*** Variables ***
# The picture hit whose thumbnail never arrives is part of the pictures search (see 10_search.robot).
${CONSOLE_IGNORE}    /api/search/thumb?source=pics&item_id=broken - Failed to load resource: the server responded with a status of 404
${VIDEO}          https://www.youtube.com/watch?v=aqz-KE-bpKQ
${ASKED}          {"id": 9100, "type": "youtube", "kind": "youtube", "target": "youtube", "status": "done", "duplicate": true, "can_redownload": true}
${QUEUED_AGAIN}    {"id": 9100, "type": "youtube", "kind": "youtube", "target": "youtube", "status": "queued", "duplicate": false}
${ASKED_PIC1}     {"id": 9101, "type": "direct", "kind": "direct", "target": "movies", "status": "done", "duplicate": true, "can_redownload": true}
${ASKED_PIC2}     {"id": 9102, "type": "direct", "kind": "direct", "target": "movies", "status": "done", "duplicate": true, "can_redownload": true}
${NEW_PIC}        {"id": 9103, "type": "direct", "kind": "direct", "target": "movies", "status": "queued", "duplicate": false}
${AGAIN_PIC}      {"id": 9101, "type": "direct", "kind": "direct", "target": "movies", "status": "queued", "duplicate": false}
${JOBS_DONE}      {"jobs": [{"id": 9100, "label": "A finished download with a rather long title that has to wrap inside the phone", "status": "done", "kind": "youtube", "updated_at": "2026-11-02T08:05:00Z", "dismissed": false, "note": null, "can_retry": false, "can_redownload": true, "high_priority": false}, {"id": 9101, "label": "A finished download that cannot be offered", "status": "done", "kind": "youtube", "updated_at": "2026-11-02T08:04:00Z", "dismissed": false, "note": null, "can_retry": false, "can_redownload": false, "high_priority": false}], "counts": {"queued": 0, "downloading": 0, "organizing": 0, "done": 2, "failed": 0, "dismissed": 0}}
${RECENT_ROW}     css:#dash-recent-list li[data-job-id='9100']

*** Test Cases ***
A Video That Is Already Downloaded Asks Before It Is Queued Again
    [Documentation]    The question is the dialog's notice, Yes is the primary button, No is Cancel. Nothing is sent
    ...    with `redownload` before the Yes; after it the dialog closes and the page says the job.
    Open The Video Dialog And Submit It    ${ASKED}
    The Dialog Asks To Download Again
    Dialog Buttons Are Yes And No
    Staged Requests Should Not Include    redownload
    Click Button    id:dl-submit
    The Dialog Is Gone
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:result    9100
    Staged Requests Should Include    /api/youtube/download    "redownload":true

Saying No Changes Nothing
    [Documentation]    No closes the dialog; the page shows the "already in the system" line; no second request.
    Open The Video Dialog And Submit It    ${ASKED}
    The Dialog Asks To Download Again
    Click Button    id:dl-cancel
    The Dialog Is Gone
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:result    Already in the system
    ${seen}=    Staged Requests Seen    /api/youtube/download
    Length Should Be    ${seen}    1    msg=No does not send anything: ${seen}
    Staged Requests Should Not Include    redownload

The Dialog Is Back To Its Own Labels After The Question
    [Documentation]    Opening the dialog again after the question starts afresh: the question is gone and the
    ...    buttons are the dialog's own again.
    Open The Video Dialog And Submit It    ${ASKED}
    The Dialog Asks To Download Again
    Click Button    id:dl-cancel
    The Dialog Is Gone
    Open The Dialog    ${VIDEO}    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Element Should Not Be Visible    id:dl-notice
    Element Text Should Be    id:dl-cancel    Cancel
    Close The Dialog

A Search Hit That Is Already Downloaded Asks In The Search Dialog
    Stage The Search Answers    ${ASKED}    ${QUEUED_AGAIN}
    Search For Bunny
    ${row}=    The Row Of A Hit    Blender Open Movie
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Confirm The Search Dialog
    The Dialog Asks To Download Again
    Dialog Buttons Are Yes And No
    Click Button    id:dl-submit
    The Dialog Is Gone
    Wait Until Keyword Succeeds    10s    0.5s
    ...    Element Should Contain    ${row}//p[contains(@class,'search-hit-result')]    queued again (job #9100)
    Staged Requests Should Include    /api/search/download    "redownload":true

A Selection Asks One Question For All That Are Already Downloaded
    [Documentation]    Four pictures, two of them downloaded before: the batch queues the other two, then ONE
    ...    question with the count; Yes sends exactly those two again, nothing else.
    Select The Four Pictures And Download
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:dl-notice    2 of them already downloaded: download again?
    Dialog Buttons Are Yes And No
    Staged Requests Should Not Include    redownload
    Click Button    id:dl-submit
    The Dialog Is Gone
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:search-bulk-result    queued
    ${again}=    Staged Requests With    /api/search/download    "redownload":true
    Length Should Be    ${again}    2    msg=Only the two that were asked about go again: ${again}
    ${text}=    Get Text    id:search-bulk-result
    Should Not Contain    ${text}    failed

A Selection Can Say No To The Question
    Select The Four Pictures And Download
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:dl-notice    2 of them already downloaded
    Click Button    id:dl-cancel
    The Dialog Is Gone
    Staged Requests Should Not Include    redownload
    ${row}=    The Picture Row Of    Big Buck Bunny
    Element Should Contain    ${row}//p[contains(@class,'search-hit-result')]    Already downloaded (job #9101)

A Finished Download Of The Job List Can Be Downloaded Again
    [Documentation]    The recent list offers it for a job that can be (the server says so with `can_redownload`),
    ...    the question has the look of the cancel question, No changes nothing and Yes posts to the job's own address.
    Stage Answer    /api/jobs/9100/redownload    200    ${QUEUED_AGAIN}    method=POST
    Stage Answer    /api/jobs    200    ${JOBS_DONE}    method=GET
    Open The Job List
    Wait Until Element Is Visible    ${RECENT_ROW} button[data-action='redownload']    timeout=15s
    Page Should Not Contain Element    css:#dash-recent-list li[data-job-id='9101'] button[data-action='redownload']
    ${class}=    Get Element Attribute    ${RECENT_ROW} button[data-action='redownload']    class
    Should Be Equal    ${class}    ghost small
    Element Text Should Be    ${RECENT_ROW} button[data-action='redownload']    Download again
    Click Button    ${RECENT_ROW} button[data-action='redownload']
    Wait Until Element Is Visible    ${RECENT_ROW} .job-confirm
    Element Should Contain    ${RECENT_ROW} .job-confirm    Download this again?
    ${yes}=    Get Element Attribute    ${RECENT_ROW} button[data-action='redownload-yes']    class
    ${no}=    Get Element Attribute    ${RECENT_ROW} button[data-action='redownload-no']    class
    Should Be Equal    ${yes}    ghost small
    Should Be Equal    ${no}    ghost small
    Click Button    ${RECENT_ROW} button[data-action='redownload-no']
    Wait Until Element Is Visible    ${RECENT_ROW} button[data-action='redownload']
    Page Should Not Contain Element    ${RECENT_ROW} .job-confirm
    ${seen}=    Staged Requests Seen    /redownload
    Should Be Empty    ${seen}    msg=No sends nothing: ${seen}
    Click Button    ${RECENT_ROW} button[data-action='redownload']
    Wait Until Element Is Visible    ${RECENT_ROW} button[data-action='redownload-yes']
    Click Button    ${RECENT_ROW} button[data-action='redownload-yes']
    Wait Until Keyword Succeeds    10s    0.5s
    ...    Staged Requests Should Include    /api/jobs/9100/redownload    POST

The Server Offers It For Finished Jobs Only
    [Documentation]    No staged answer: the server's own `can_redownload` of the job list (what the page's button
    ...    reads) is true for every finished job and false for every other. (The row itself is not looked for
    ...    in the page: the list shows ten rows, and what the earlier suites left decides which ones.)
    Open The Job List
    ${done}=    Jobs Of The Server With Status    done
    Should Not Be Empty    ${done}    msg=The seeded finished jobs are missing.
    FOR    ${can}    IN    @{done}
        Should Be True    ${can}    msg=A finished job that cannot be downloaded again.
    END
    ${failed}=    Jobs Of The Server With Status    failed
    FOR    ${can}    IN    @{failed}
        Should Not Be True    ${can}    msg=A failed job offers "download again".
    END

On A Phone The Question Fits The Dialog And The Row
    [Documentation]    360 px: the dialog's question and its two buttons stay on the screen, the job list's row
    ...    question too, nothing scrolls sideways, every button is a touch target.
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Open The Video Dialog And Submit It    ${ASKED}
    The Dialog Asks To Download Again
    Button Is On The Screen    id:dl-submit    360
    Button Is On The Screen    id:dl-cancel    360
    Page Should Not Scroll Sideways    The download-again question    360    strict=${TRUE}
    ${yes}=    Bounding Box    id:dl-submit
    Should Be True    ${yes}[height] >= 44    msg=Yes is only ${yes}[height] px high.
    Click Button    id:dl-cancel
    The Dialog Is Gone
    Stage Answer    /api/jobs    200    ${JOBS_DONE}    method=GET
    Open The Job List
    Wait Until Element Is Visible    ${RECENT_ROW} button[data-action='redownload']    timeout=15s
    Button Is On The Screen    ${RECENT_ROW} button[data-action='redownload']    360
    Click Button    ${RECENT_ROW} button[data-action='redownload']
    Wait Until Element Is Visible    ${RECENT_ROW} .job-confirm
    Button Is On The Screen    ${RECENT_ROW} button[data-action='redownload-yes']    360
    Button Is On The Screen    ${RECENT_ROW} button[data-action='redownload-no']    360
    Page Should Not Scroll Sideways    The job list question    360    strict=${TRUE}

*** Keywords ***
Open The Video Dialog And Submit It
    [Documentation]    The video dialog of the input page, filled by the (fake) probe, submitted with the first answer
    ...    of the server staged as `${first}` and the second (the request with `redownload`) as "queued".
    [Arguments]    ${first}
    Go To    ${BASE_URL}/
    Wait Until Element Is Visible    id:link    timeout=15s
    Stage Answer    /api/youtube/download    201    ${QUEUED_AGAIN}    method=POST    body_has="redownload":true
    Stage Answer    /api/youtube/download    200    ${first}    method=POST
    Reload Page
    Wait Until Element Is Visible    id:link    timeout=15s
    Open The Dialog    ${VIDEO}    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Submit The Dialog

Stage The Search Answers
    [Documentation]    The search's single request: the first answer is "done", the one with `redownload` is "queued".
    [Arguments]    ${first}    ${second}
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search    timeout=15s
    Stage Answer    /api/search/download    201    ${second}    method=POST    body_has="redownload":true
    Stage Answer    /api/search/download    200    ${first}    method=POST
    Reload Page
    Wait Until Element Is Visible    id:search    timeout=15s
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:search-options-summary    sources
    Use English

Select The Four Pictures And Download
    [Documentation]    Of the four pictures two were downloaded before ("bunny", "long"), two are new; the second
    ...    request of an asked one (with `redownload`) is queued. The whole selection goes through the dialog.
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search    timeout=15s
    Stage Answer    /api/search/download    201    ${AGAIN_PIC}    method=POST    body_has="redownload":true
    Stage Answer    /api/search/download    200    ${ASKED_PIC1}    method=POST    body_has="item_id":"bunny"
    Stage Answer    /api/search/download    200    ${ASKED_PIC2}    method=POST    body_has="item_id":"long"
    Stage Answer    /api/search/download    201    ${NEW_PIC}    method=POST
    Reload Page
    Wait Until Element Is Visible    id:search    timeout=15s
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:search-options-summary    sources
    Use English
    Search For Pictures
    Click Button    id:search-group-pics-select
    Wait Until Keyword Succeeds    5s    0.5s    Element Text Should Be    id:search-selection-count    4 selected
    Open The Download Dialog With    id:search-float-download
    Confirm The Search Dialog

The Dialog Asks To Download Again
    Wait Until Element Is Visible    id:dl-notice    timeout=15s
    Element Should Contain    id:dl-notice    Already downloaded. Download again?
    Element Should Be Visible    id:download-dialog

Dialog Buttons Are Yes And No
    Element Text Should Be    id:dl-submit    Download again
    Element Text Should Be    id:dl-cancel    No
    Element Should Be Enabled    id:dl-submit

Open The Job List
    Go To    ${BASE_URL}/dashboard#jobs
    Reload Page
    Wait Until Element Is Visible    id:dash-recent-list    timeout=15s

Jobs Of The Server With Status
    [Documentation]    The `can_redownload` of every job of this status, as the job list answers it.
    [Arguments]    ${status}
    ${flags}=    Execute Async Javascript
    ...    var done = arguments[arguments.length - 1];
    ...    fetch('/api/jobs?limit=200&status=' + arguments[0], {credentials: 'same-origin'}).then(function (r) { return r.json(); }).then(function (d) { done(d.jobs.map(function (j) { return j.can_redownload === true; })); });
    ...    ARGUMENTS    ${status}
    RETURN    ${flags}

Staged Requests Should Include
    [Arguments]    ${url_part}    ${text}
    ${seen}=    Staged Requests Seen    ${url_part}
    ${all}=    Catenate    SEPARATOR=\n    @{seen}
    Should Contain    ${all}    ${text}    msg=The page sent: ${seen}

Staged Requests Should Not Include
    [Arguments]    ${text}
    ${seen}=    Staged Requests Seen
    ${all}=    Catenate    SEPARATOR=\n    @{seen}
    Should Not Contain    ${all}    ${text}    msg=The page sent: ${seen}

Staged Requests With
    [Arguments]    ${url_part}    ${text}
    ${seen}=    Staged Requests Seen    ${url_part}
    ${found}=    Create List
    FOR    ${line}    IN    @{seen}
        IF    '''${text}''' in '''${line}'''
            Append To List    ${found}    ${line}
        END
    END
    RETURN    ${found}
