*** Settings ***
Documentation     What the page does when its scripts or its server let it down (moved from the c43 checks,
...               #106): scripts that did not load end on the reload page instead of a silent native submit, and
...               an update while the page is open offers a reload. The browser is arranged with DevTools
...               commands (tests/ui/lib/ytpbrowser.py): a blocked script, a staged answer.
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     Finish The Case

*** Test Cases ***
Without Its Scripts The Form Warns And Ends On The Reload Page
    [Documentation]    #43: when app.js does not load the page warns, keeps the form hidden (it does not know who
    ...    is signed in), and a submit that gets through anyway ends on /reload-needed, which says
    ...    "reload", with the link not in the address and no job made.
    [Tags]    c43
    [Teardown]    Sign Back In After Blocking
    ${admin}=    Admin Device
    ${before}=    Device Asks    ${admin}    GET    /api/jobs
    Delete All Cookies
    Block Requests    *static/app.js*
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:js-warning
    Element Should Not Be Visible    id:form
    Execute Javascript    document.getElementById('form').requestSubmit()
    Wait Until Location Contains    /reload-needed    timeout=15s
    ${url}=    Get Location
    Should Not Contain    ${url}    link=    msg=The link is in the address: ${url}
    ${source}=    Get Source
    ${text}=    Evaluate    $source.lower()
    Should Contain    ${text}    reload    msg=The reload page does not say reload.
    # Its style and icon are static files (the CSP refuses an inline style, #115): 36em at 16px.
    ${width}=    Execute Javascript    return getComputedStyle(document.body).maxWidth
    Should Be Equal    ${width}    576px    msg=The reload page is not styled.
    Page Should Contain Element    css:link[rel=icon]
    ${after}=    Device Asks    ${admin}    GET    /api/jobs
    Should Be Equal    ${after}[1][jobs]    ${before}[1][jobs]    msg=The native submit made a job.

A New Server Version Makes The Open Page Offer A Reload
    [Documentation]    #43: the page knows its own version; when the server answers with another one (an update
    ...    while the page is open) the banner with the reload button appears. The answer is staged.
    [Tags]    c43
    Stage Answer    /api/version    200    {"version": "000000000000"}
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:update-banner    timeout=15s
    Element Should Be Visible    id:update-banner-reload

The Banner Stays Away While The Version Is The Same
    [Documentation]    The control of the case above: without the staged answer there is no banner.
    [Tags]    c43
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:form
    Sleep    5s    reason=The page asks for the version 3 seconds after it loaded.
    Element Should Not Be Visible    id:update-banner

*** Keywords ***
Sign Back In After Blocking
    [Documentation]    Expected here: the blocked script, and the reload page's own 400 (its status on purpose).
    ...    Nothing else: no refused style, no /favicon.ico.
    Stop Arranging
    Go To    ${BASE_URL}/input
    Ensure Signed In As Admin
    The Browser Console Is Clean    ERR_BLOCKED_BY_CLIENT,/reload-needed - Failed to load resource: the server responded with a status of 400
