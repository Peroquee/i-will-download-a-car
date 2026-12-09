*** Settings ***
Documentation     Layout that only a real browser can judge (moved from the c43 checks, #106): the phone
...               navigation, the storage bar under the page's CSP, and where separator lines are drawn. The
...               dashboard answers are staged (tests/ui/lib/ytpbrowser.py, `Stage Answer`) so the numbers
...               are known. A phone is a second browser (`Open A Phone`).
Library           String
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     Finish The Case

*** Variables ***
${DASHBOARD_WITH_STORAGE}    {"active": [], "recent": [], "dismissed": 0, "vpn": {"current": {"state": "ok", "since": "2026-11-02T08:00:00Z"}, "history": []}, "disk": {"free_percent": 25, "free_gb": 500, "total_gb": 2000, "total_bytes": 2199023255552, "free_bytes": 549755813888, "categories": {"movies": 536870912000, "series": 0, "audiobooks": 0, "music": 0, "podcasts": 0, "youtube": 0}, "downloads": 107374182400, "other": 322122547200, "at": "2026-11-02T09:55:00Z"}, "deploy": null, "backlogs": []}
${DASHBOARD_RUNNING}         {"active": [{"id": 9001, "label": "A running download", "status": "downloading", "kind": "youtube", "progress": 42, "done_bytes": 1000, "total_bytes": 2000, "speed": 100, "eta": 10, "high_priority": false}], "recent": [], "dismissed": 0, "vpn": {"current": {"state": "ok", "since": "2026-11-02T08:00:00Z"}, "history": []}, "disk": null, "deploy": null, "backlogs": []}
${DASHBOARD_CANCELLABLE}     {"active": [{"id": 9001, "label": "A shared download with a rather long title that has to wrap inside the phone and not push the page sideways", "status": "downloading", "kind": "youtube", "progress": 42, "done_bytes": 1000, "total_bytes": 2000, "speed": 100, "eta": 10, "high_priority": false, "can_cancel": true, "shared": true}], "recent": [], "dismissed": 0, "vpn": {"current": {"state": "ok", "since": "2026-11-02T08:00:00Z"}, "history": []}, "disk": null, "deploy": null, "backlogs": []}
${DASHBOARD_ROW_ACTIONS}     {"active": [{"id": 9002, "label": "A waiting download", "status": "queued", "kind": "youtube", "queue_position": 1, "high_priority": false, "can_cancel": true, "shared": false}, {"id": 9001, "label": "A shared download with a rather long title that has to wrap inside the phone and not push the page sideways", "status": "downloading", "kind": "youtube", "progress": 42, "done_bytes": 1000, "total_bytes": 2000, "speed": 100, "eta": 10, "high_priority": false, "can_cancel": true, "shared": true}], "recent": [], "dismissed": 0, "vpn": {"current": {"state": "ok", "since": "2026-11-02T08:00:00Z"}, "history": []}, "disk": null, "deploy": null, "backlogs": []}
${DASHBOARD_IDLE}            {"active": [], "recent": [], "dismissed": 0, "vpn": {"current": {"state": "ok", "since": "2026-11-02T08:00:00Z"}, "history": []}, "disk": null, "deploy": null, "backlogs": []}
${FINISHED_JOBS}             {"jobs": [{"id": 9000, "label": "An old download", "status": "done", "kind": "youtube", "updated_at": "2026-11-02T08:00:00Z", "dismissed": false, "note": null, "can_retry": false, "high_priority": false}], "counts": {"queued": 0, "downloading": 0, "organizing": 0, "done": 1, "failed": 0, "dismissed": 0}}

*** Test Cases ***
On A Phone The Navigation Is Touchable And The Page Does Not Scroll Sideways
    [Documentation]    #107: the sign-in form fits a 360 px screen; signed in, the navigation hides behind a menu
    ...    button of at least 44 px, opens on it, every entry is at least 44 px high, choosing one closes
    ...    the menu, and none of the six pages scrolls sideways.
    [Tags]    c43
    [Teardown]    Close The Phone
    Open A Phone    360    740    signed_in=${FALSE}
    Page Should Not Scroll Sideways    The sign-in    360
    Close Browser
    Open A Phone    360    740
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:menu-open
    Element Should Not Be Visible    id:topnav
    ${menu}=    Bounding Box    id:menu-open
    Should Be True    ${menu}[height] >= 44    msg=The menu button is only ${menu}[height] px high.
    Click Element    id:menu-open
    Wait Until Element Is Visible    id:topnav
    Element Attribute Value Should Be    id:menu-open    aria-expanded    true
    # The phone's menu is the same lighter surface as the computer's sidebar (#134), and a
    # picture of it is kept for the reviewer (the desktop sidebar is in every desktop picture).
    ${surface}=    Menu Is Lighter Than The Page
    Should Be True    ${surface}[menu_luminance] > ${surface}[page_luminance]
    ...    msg=The phone menu is not lighter than the page: ${surface}
    Capture Page Screenshot    screenshots/phone-menu-open.png
    ${items}=    Boxes Of Visible Elements    css:#topnav a, #topnav button
    Should Not Be Empty    ${items}
    FOR    ${item}    IN    @{items}
        Should Be True    ${item}[height] >= 44    msg=Too small to touch: ${item}
    END
    Click Element    id:nav-dashboard
    Wait Until Location Contains    /dashboard
    Wait Until Element Is Not Visible    id:topnav
    Element Attribute Value Should Be    id:menu-open    aria-expanded    false
    FOR    ${path}    IN    /    /#subscriptions    /search    /dashboard    /settings    /accounts
        Go To    ${BASE_URL}${path}
        Wait Until Element Is Visible    id:menu-open
        Wait Until Element Is Not Visible    id:js-warning
        Page Should Not Scroll Sideways    ${path}    360
    END

On A Phone The Menu Button Is At The Top Left And The Language Corner At The Bottom Left Of Every Page
    [Documentation]    #157: the menu button sits at the top left (as on most websites), the language picker and the
    ...    VPN dot at the bottom left, on every page and not over its last row; the audit's `corners` rule says
    ...    it, and a picture of the search page's bottom is kept. The menu opens with Enter and closes with Esc.
    [Tags]    c43
    [Teardown]    Close The Phone
    Open A Phone    360    740
    FOR    ${path}    IN    /    /#subscriptions    /search    /dashboard    /settings
        Go To    ${BASE_URL}${path}
        Wait Until Element Is Visible    id:menu-open
        Wait Until Element Is Not Visible    id:js-warning
        Execute Javascript    window.scrollTo(0, document.body.scrollHeight)
        ${violations}=    Design Violations    phone    corners-${path}
        ${corners}=    Evaluate    [v for v in $violations if v.startswith("corners:")]
        Should Be Empty    ${corners}    msg=${path}: ${corners}
        ${foot}=    Bounding Box    css:.sidebar-foot
        Should Be True    ${foot}[x] <= 24    msg=The language corner is ${foot}[x] px from the left on ${path}.
    END
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search-options-toggle
    Execute Javascript    window.scrollTo(0, document.body.scrollHeight)
    Capture Page Screenshot    screenshots/phone-corner-bottom-left.png
    Execute Javascript    window.scrollTo(0, 0)
    Set Focus To Element    id:menu-open
    Press Keys    None    ENTER
    Wait Until Keyword Succeeds    5s    0.2s    Element Attribute Value Should Be    id:menu-open    aria-expanded    true
    Wait Until Element Is Visible    id:topnav
    Capture Page Screenshot    screenshots/phone-menu-top-left.png
    Press Keys    None    ESCAPE
    Wait Until Keyword Succeeds    5s    0.2s    Element Attribute Value Should Be    id:menu-open    aria-expanded    false
    Element Should Not Be Visible    id:topnav

The Storage Bar Draws Its Segments In A Real Browser
    [Documentation]    The CSP (`style-src 'self'`) blocks inline style attributes: a width written with
    ...    setAttribute("style") would be ignored and every segment would stay empty, which jsdom cannot
    ...    see. The widths must be set through the CSSOM. The dashboard answer is staged.
    [Tags]    c43
    Stage Answer    /api/dashboard    200    ${DASHBOARD_WITH_STORAGE}
    Go To    ${BASE_URL}/dashboard
    Wait Until Element Is Visible    id:dashboard
    Wait Until Element Is Visible    css:#dash-storage-bar .storage-seg    timeout=15s
    Browser Console Errors
    Wait Until Keyword Succeeds    10s    0.5s    A Storage Segment Has Width
    Go To    ${BASE_URL}/dashboard
    Wait Until Element Is Visible    css:#dash-storage-bar .storage-seg    timeout=15s
    ${errors}=    Browser Console Errors
    ${csp}=    Evaluate    [e for e in ${errors} if 'Content Security Policy' in e]
    Should Be Empty    ${csp}    msg=The page broke its own CSP: ${csp}

Separator Lines Only Sit Between Sections
    [Documentation]    #83: a line separates two sections. It never starts the input form or a dashboard tab, never
    ...    ends a list, and never doubles next to an element that has its own border (the status rail).
    ...    Measured as computed border widths, with a staged dashboard with and without a running job.
    [Tags]    c43
    Stage Answer    /api/dashboard    200    ${DASHBOARD_RUNNING}
    Stage Answer    /api/jobs    200    ${FINISHED_JOBS}
    Go To    ${BASE_URL}/dashboard#jobs
    Reload Page
    Wait Until Element Is Visible    id:dash-jobs-view
    Wait Until Keyword Succeeds    15s    0.5s    Rows Are    \#dash-active-list li    1
    Wait Until Keyword Succeeds    15s    0.5s    Rows Are    \#dash-recent-list li    1
    # Running and Finished: one line, drawn by the Finished section; no list ends with one.
    Border Should Be None    css:#dash-jobs-view > section:first-child    top
    Border Should Be None    css:#dash-active-list li:last-child    bottom
    Border Should Be Drawn    css:#dash-jobs-view > section:last-of-type    top
    Border Should Be None    css:#dash-recent-list li:last-child    bottom
    # The same without a running job: the empty note adds none.
    Forget Staged Answers
    Stage Answer    /api/dashboard    200    ${DASHBOARD_IDLE}
    Stage Answer    /api/jobs    200    ${FINISHED_JOBS}
    Reload Page
    Wait Until Element Is Visible    id:dash-active-empty    timeout=15s
    Wait Until Keyword Succeeds    15s    0.5s    Rows Are    \#dash-active-list li    0
    Border Should Be None    css:#dash-active-empty    bottom
    Border Should Be Drawn    css:#dash-jobs-view > section:last-of-type    top
    # Overview: no line before the Alerts section; the rail keeps its own card border and the
    # summaries after it keep their separating lines.
    Go To    ${BASE_URL}/dashboard#overview
    Wait Until Element Is Visible    id:dash-status    timeout=15s
    Border Should Be Drawn    id:dash-status    top
    Border Should Be None    id:dash-alert-summary    top
    Border Should Be Drawn    id:dash-jobs-summary    top
    Border Should Be Drawn    id:dash-storage    top
    # The first section of the VPN and Alerts tabs starts without a line too.
    FOR    ${anchor}    ${selector}    IN    \#vpn    \#dash-vpn    \#alerts    \#alerts
        Go To    ${BASE_URL}/dashboard${anchor}
        Wait Until Element Is Visible    css:${selector}    timeout=15s
        Border Should Be None    css:${selector}    top
    END
    # Input page: the visible field panel of the download dialog (#140) is its first section, so it starts without
    # a line; separators are borders only, never an <hr>.
    Forget Staged Answers
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:link    timeout=15s
    Open The Dialog    https://www.youtube.com/watch?v=aqz-KE-bpKQ    video
    Border Should Be None    id:dl-video    top
    Close The Dialog
    Page Should Not Contain Element    css:hr

The Cancel Question Fits A Phone
    [Documentation]    #128: on a phone (360 px) a download's Cancel button and the question after it stay on
    ...    the screen and make the page no wider, also for a long title and for a
    ...    download that is shared with other users. The dashboard answer is staged.
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Stage Answer    /api/dashboard    200    ${DASHBOARD_CANCELLABLE}
    Go To    ${BASE_URL}/dashboard#jobs
    Reload Page
    ${row}=    Set Variable    css:#dash-active-list li[data-job-id='9001']
    Wait Until Element Is Visible    ${row} button[data-action='cancel']    timeout=15s
    Button Is On The Screen    ${row} button[data-action='cancel']    360
    Page Should Not Scroll Sideways    The cancel button    360    strict=${TRUE}
    Click Button    ${row} button[data-action='cancel']
    Wait Until Element Is Visible    ${row} .job-confirm
    Element Should Contain    ${row} .job-confirm    other users
    Button Is On The Screen    ${row} button[data-action='cancel-yes']    360
    Button Is On The Screen    ${row} button[data-action='cancel-no']    360
    Page Should Not Scroll Sideways    The cancel question    360    strict=${TRUE}

The Actions Of A Download Row Sit In One Line And Look Alike
    [Documentation]    #129: queue handle, priority and Cancel are side by side (the cancel button is not under the
    ...    priority button), Cancel, Yes and No are the same buttons as every other row action (no sizes of
    ...    their own, "Yes" is the app's danger variant) and the question has no frame.
    Stage Answer    /api/dashboard    200    ${DASHBOARD_ROW_ACTIONS}
    Go To    ${BASE_URL}/dashboard#jobs
    Reload Page
    Check All Row Actions

The Actions Of A Download Row Sit In One Line On A Phone
    [Documentation]    #129: the same on a phone (360 px).
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Stage Answer    /api/dashboard    200    ${DASHBOARD_ROW_ACTIONS}
    Go To    ${BASE_URL}/dashboard#jobs
    Reload Page
    Check All Row Actions

*** Keywords ***
Check All Row Actions
    Check The Row Actions    css:#dash-active-list li[data-job-id='9002']    3
    Check The Row Actions    css:#dash-active-list li[data-job-id='9001']    2
    Check The Cancel Question    css:#dash-active-list li[data-job-id='9001']

Check The Row Actions
    [Documentation]    The row's action buttons (`count` of them) are in one line, in this order.
    [Arguments]    ${row}    ${count}
    Wait Until Element Is Visible    ${row} button[data-action='cancel']    timeout=15s
    ${tops}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll(arguments[0] + ' button')).map(b => Math.round(b.getBoundingClientRect().top)).join(',')
    ...    ARGUMENTS    ${row.removeprefix('css:')}
    ${list}=    Split String    ${tops}    ,
    Length Should Be    ${list}    ${count}    msg=The row has these buttons: ${tops}
    ${first}=    Set Variable    ${list}[0]
    FOR    ${top}    IN    @{list}
        Should Be True    abs(${top} - ${first}) <= 12    msg=The buttons of a row are not in one line: ${tops}
    END
    ${class}=    Get Element Attribute    ${row} button[data-action='cancel']    class
    Should Be Equal    ${class}    ghost small

Check The Cancel Question
    [Arguments]    ${row}
    Click Button    ${row} button[data-action='cancel']
    Wait Until Element Is Visible    ${row} .job-confirm
    ${yes}=    Get Element Attribute    ${row} button[data-action='cancel-yes']    class
    ${no}=    Get Element Attribute    ${row} button[data-action='cancel-no']    class
    Should Be Equal    ${yes}    ghost small danger
    Should Be Equal    ${no}    ghost small
    ${box}=    Execute Javascript
    ...    var s = getComputedStyle(document.querySelector(arguments[0] + ' .job-confirm')); return [s.borderTopWidth, s.borderLeftWidth, s.borderTopLeftRadius].join(' ')
    ...    ARGUMENTS    ${row.removeprefix('css:')}
    Should Be Equal    ${box}    0px 0px 0px    msg=The question must have no frame and no rounded corners.
    ${heights}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll(arguments[0] + ' .job-confirm button')).map(b => Math.round(b.getBoundingClientRect().height)).join(',')
    ...    ARGUMENTS    ${row.removeprefix('css:')}
    ${two}=    Split String    ${heights}    ,
    Should Be Equal    ${two}[0]    ${two}[1]    msg=Yes and No differ in height: ${heights}
    Click Button    ${row} button[data-action='cancel-no']
    Wait Until Element Is Not Visible    ${row} .job-confirm

A Storage Segment Has Width
    ${boxes}=    Boxes Of Visible Elements    css:#dash-storage-bar .storage-seg
    ${wide}=    Evaluate    [b for b in ${boxes} if b['width'] > 0]
    Should Not Be Empty    ${wide}    msg=Every storage segment is empty: ${boxes}

Rows Are
    [Arguments]    ${selector}    ${expected}
    ${found}=    Get Element Count    css:${selector}
    Should Be Equal As Integers    ${found}    ${expected}

Border Should Be None
    [Arguments]    ${locator}    ${side}
    ${width}=    Border Width    ${locator}    ${side}
    Should Be Equal As Numbers    ${width}    0    msg=${locator} has a ${width} px ${side} border.

Border Should Be Drawn
    [Arguments]    ${locator}    ${side}
    ${width}=    Border Width    ${locator}    ${side}
    Should Be True    ${width} > 0    msg=${locator} has no ${side} border.
