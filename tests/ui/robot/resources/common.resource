*** Settings ***
Library    SeleniumLibrary    timeout=15s    run_on_failure=Capture Page Screenshot
Library    ${CURDIR}/../../lib/ytpbrowser.py

*** Variables ***
${BASE_URL}          http://127.0.0.1:8000
${BROWSER}           chrome
${CHROME_BINARY}     ${EMPTY}
${CHROMEDRIVER}      ${EMPTY}
# The CI job runs a pinned Chrome as a Selenium service and sets this; empty = Chrome on this machine.
${SELENIUM_URL}      ${EMPTY}
${ADMIN_USER}        boss
${ADMIN_PASSWORD}    a long test password
${HELPER_PASSWORD}   a long password for the helper accounts
${SESSION_COOKIE}    ytp_session

*** Keywords ***
Open The App
    [Documentation]    Start Chrome (local, or the Selenium service of the CI job) and open the app.
    # The Selenium service may still be starting when the first suite begins: try again for a while.
    Wait Until Keyword Succeeds    8x    5s    Open Chrome
    ...    chrome_binary=${CHROME_BINARY}    chromedriver=${CHROMEDRIVER}    selenium_url=${SELENIUM_URL}
    Set Selenium Timeout    15s
    Set Screenshot Directory    ${OUTPUT DIR}
    Register Keyword To Run On Failure    Capture Page Screenshot
    Go To    ${BASE_URL}

Open The App And Sign In As Admin
    Open The App
    Go To Login
    Sign In As Admin

Go To Login
    Go To    ${BASE_URL}/
    Wait Until Element Is Visible    id:login-form
    Wait Until Element Is Not Visible    id:js-warning

Use English
    Wait Until Element Is Visible    id:nav-input
    ${label}=    Get Text    id:nav-input
    IF    "${label}" == "Eingabe"
        Click Element    id:lang
        Wait Until Keyword Succeeds    5s    0.2s    Element Should Contain    id:nav-input    Input
    END

Sign In As
    [Arguments]    ${name}    ${password}
    Go To Login
    Input Text    id:login-user    ${name}
    Input Password    id:login-password    ${password}
    Click Button    id:login-submit
    Wait Until Reloaded Page Shows    id:form
    Wait Until Element Is Not Visible    id:js-warning
    Use English

Sign In As Admin
    Sign In As    ${ADMIN_USER}    ${ADMIN_PASSWORD}

Ensure Signed In As Admin
    Wait Until Element Is Not Visible    id:js-warning
    # The account chip is visible on every signed-in view; #form only on the input view, so it
    # cannot tell whether a page left on /settings or /dashboard is signed in.
    ${signed_in}=    Run Keyword And Return Status    Element Should Be Visible    id:account-open
    IF    not ${signed_in}
        Sign In As Admin
    ELSE
        Use English
    END

Open Input Page
    Go To    ${BASE_URL}/
    Ensure Signed In As Admin
    Wait Until Element Is Visible    id:form

Log Out
    Click Element    id:account-open
    Wait Until Element Is Visible    id:account-logout
    # The click starts a reload, so the driver may lose the node while the navigation runs.
    Run Keyword And Ignore Error    Click Button    id:account-logout
    Wait Until Reloaded Page Shows    id:login-form

Wait Until Reloaded Page Shows
    [Arguments]    ${locator}
    # Signing in and out reloads the page asynchronously. If the reload replaces the
    # document while Selenium checks a node it already found, ChromeDriver raises
    # "Node with given id does not belong to the document" instead of reporting the
    # element as not visible, which aborts SeleniumLibrary's own wait. Retry the
    # whole check so a reload race does not fail the test.
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Be Visible    ${locator}

Select Mode
    [Arguments]    ${mode}
    Click Element    css:label[for=mode-${mode}]
    Wait Until Element Is Visible    id:${mode}-fields

Submit The Form
    Scroll Element Into View    id:submit
    Click Button    id:submit

Wait For Job Result
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:result    Job #

Assert Field Error
    [Arguments]    ${error_id}    ${expected}
    Wait Until Element Is Visible    id:${error_id}
    Element Should Contain    id:${error_id}    ${expected}

Assert Field Invalid
    [Arguments]    ${field_id}
    Element Attribute Value Should Be    id:${field_id}    aria-invalid    true

Assert Field Valid
    [Arguments]    ${field_id}
    ${value}=    Get Element Attribute    id:${field_id}    aria-invalid
    Should Not Be Equal    ${value}    true

Assert Page Headline
    [Arguments]    ${element_id}    ${text}
    Wait Until Element Is Visible    id:${element_id}
    Element Should Contain    id:${element_id}    ${text}

Language Differs
    [Arguments]    ${before}
    ${now}=    Get Text    id:nav-input
    Should Not Be Equal    ${now}    ${before}

Open Dashboard Page
    Click Element    id:nav-dashboard
    Wait Until Element Is Visible    id:dashboard

Open Subscriptions Page
    Click Element    id:nav-subs
    Wait Until Element Is Visible    id:subscriptions

Open Settings Page
    Ensure Signed In As Admin
    Click Element    id:nav-settings
    Wait Until Element Is Visible    id:settings

Open Settings Users Page
    Open Settings Page
    Click Element    id:settings-tab-users
    Wait Until Element Is Visible    id:settings-users

Subscription Rows Decrease
    [Arguments]    ${before}
    ${now}=    Get Element Count    xpath=//li[contains(@class,'job')][contains(.,'Seeded Podcast')]
    Should Be True    ${now} < ${before}

Alert Buttons Decrease
    [Arguments]    ${before}
    ${now}=    Get Element Count    xpath=//li[contains(@class,'alert-item')]//button[normalize-space(.)='Mark as read']
    Should Be True    ${now} < ${before}

Admin Device
    [Documentation]    A device (plain HTTP client) that is signed in as the admin.
    ${device}=    New Device    ${BASE_URL}
    ${status}=    Device Signs In    ${device}    ${ADMIN_USER}    ${ADMIN_PASSWORD}
    Should Be Equal As Integers    ${status}    200    msg=The admin could not sign in over the API.
    RETURN    ${device}

Make A Helper Account
    [Documentation]    An account for a case that must not disturb the shared ones (a password change).
    [Arguments]    ${name}
    ${admin}=    Admin Device
    ${status}=    Device Status    ${admin}    POST    /api/accounts
    ...    ${{ {"username": "${name}", "password": "${HELPER_PASSWORD}", "role": "user"} }}
    Should Be Equal As Integers    ${status}    201    msg=The helper account ${name} was not created.

The Session Cookie Of The Browser
    ${cookie}=    Cookie Details    ${SESSION_COOKIE}
    RETURN    ${cookie}

The Browser As A Device
    [Documentation]    A device (plain HTTP client) that holds a copy of the browser's session cookie.
    ${cookie}=    The Session Cookie Of The Browser
    ${device}=    New Device    ${BASE_URL}
    Device Takes This Cookie    ${device}    ${SESSION_COOKIE}    ${cookie}[value]
    RETURN    ${device}

Jobs Of The Browser Session
    [Documentation]    The jobs the signed-in browser's account sees (`GET /api/jobs`).
    ${device}=    The Browser As A Device
    ${status}    ${body}=    Device Asks    ${device}    GET    /api/jobs
    Should Be Equal As Integers    ${status}    200
    RETURN    ${body}[jobs]

Log Out And Sign In As Admin
    Log Out
    Sign In As Admin
