*** Settings ***
Documentation     Sign-in and session security in a real browser (moved from the c43 checks, #106).
...               The checks are the old Playwright ones one to one; docs/testing.md maps each to its case
...               and names the mutation that makes it fail. "Another device" is a plain HTTP client
...               (tests/ui/lib/ytpbrowser.py): no second browser, the answer is the server's own.
Resource          resources/common.resource
Suite Setup       Open The App
Suite Teardown    Close All Browsers
Test Setup        Fresh Visitor

*** Variables ***
${USER_PASSWORD}     a long password for the helper accounts
${SESSION_COOKIE}    ytp_session

*** Keywords ***
Fresh Visitor
    [Documentation]    No cookies, the sign-in page open: a person who just arrived.
    Delete All Cookies
    Go To    ${BASE_URL}/
    Wait Until Element Is Visible    id:login-form
    Wait Until Element Is Not Visible    id:js-warning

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
    ...    ${{ {"username": "${name}", "password": "${USER_PASSWORD}", "role": "user"} }}
    Should Be Equal As Integers    ${status}    201    msg=The helper account ${name} was not created.

The Session Cookie Of The Browser
    ${cookie}=    Cookie Details    ${SESSION_COOKIE}
    RETURN    ${cookie}

*** Test Cases ***
A Visitor Sees Only The Sign In Form And Nothing Is Asked Of The App
    [Documentation]    #44: before sign-in the page shows the form and asks the app for nothing but who is
    ...    signed in and its version; every other page is the same form.
    [Tags]    c43    security
    FOR    ${hidden}    IN    \#form    \#topnav    \#jobs-mini    \#subs-list    \#vpn    \#vpn-indicator    \#account-open
        Element Should Not Be Visible    css:${hidden}    message=${hidden} is visible to a visitor.
    END
    Sleep    1.5s    reason=Let a late request show up in the list.
    ${asked}=    Api Requests Of The Page
    ${others}=    Evaluate    [u for u in $asked if not u.endswith('/api/auth/me') and not u.endswith('/api/version')]
    Should Be Empty    ${others}    msg=A visitor's page asked the app for: ${others}
    FOR    ${path}    IN    /dashboard    /settings    /accounts    /search
        Go To    ${BASE_URL}${path}
        Wait Until Element Is Visible    id:login-form
        FOR    ${page}    IN    \#dashboard    \#settings    \#search
            Element Should Not Be Visible    css:${page}    message=${page} is visible to a visitor on ${path}.
        END
    END

A Wrong Password Is Refused With A Message And No Cookie
    [Tags]    c43    security
    Input Text    id:login-user    ${ADMIN_USER}
    Input Password    id:login-password    not the password!!
    Click Button    id:login-submit
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:login-error    Wrong name or password.
    Element Should Be Visible    id:login-form
    ${cookie}=    The Session Cookie Of The Browser
    Should Be Equal    ${cookie}    ${NONE}    msg=A wrong password got a session cookie.

Too Many Wrong Passwords Are Braked
    [Documentation]    After five wrong tries for a name the sixth is refused with a wait, not with "wrong password".
    [Tags]    c43    security
    FOR    ${try}    IN RANGE    5
        Input Text    id:login-user    mallory
        Input Password    id:login-password    guessing a password
        Click Button    id:login-submit
        Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:login-error    Wrong name or password.
        Input Password    id:login-password    ${EMPTY}
    END
    Input Text    id:login-user    mallory
    Input Password    id:login-password    guessing a password
    Click Button    id:login-submit
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Contain    id:login-error    Too many attempts. Please wait

The Admin Signs In And The Cookie Is HttpOnly And SameSite Strict
    [Tags]    c43    security
    Sign In As Admin
    Element Should Not Be Visible    id:login-form
    Element Text Should Be    id:account-open    B
    ${cookie}=    The Session Cookie Of The Browser
    Should Not Be Equal    ${cookie}    ${NONE}    msg=There is no session cookie after signing in.
    Should Be True    ${cookie}[httpOnly]    msg=The session cookie is not HttpOnly: ${cookie}
    Should Be Equal    ${cookie}[sameSite]    Strict    msg=The session cookie is not SameSite=Strict: ${cookie}
    ${length}=    Get Length    ${cookie}[value]
    Should Be True    ${length} >= 40    msg=The session value is only ${length} characters long.
    ${visible}=    Script Cookie String
    Should Not Contain    ${visible}    ${SESSION_COOKIE}    msg=A script can read the session cookie.

Logout Ends The Session On The Server So A Copied Cookie Is Dead
    [Tags]    c43    security
    Sign In As Admin
    ${cookie}=    The Session Cookie Of The Browser
    ${thief}=    New Device    ${BASE_URL}
    Device Takes This Cookie    ${thief}    ${SESSION_COOKIE}    ${cookie}[value]
    ${before}=    Device Status    ${thief}    GET    /api/auth/me
    Should Be Equal As Integers    ${before}    200    msg=The copied cookie did not work before the logout.
    Log Out
    ${after}=    Device Status    ${thief}    GET    /api/auth/me
    Should Be Equal As Integers    ${after}    401    msg=Logout must end the session on the server.
    ${left}=    The Session Cookie Of The Browser
    ${kept}=    Evaluate    bool($left and $left.get('value'))
    Should Not Be True    ${kept}    msg=The browser still holds a session value after the logout.

Scripts Start And Their Addresses Are Versioned
    [Documentation]    The page's scripts load (no warning, the form is there) and every <script src> carries
    ...    `?v=` and twelve hex characters, so an update is never served from a stale cache.
    [Tags]    c43
    Sign In As Admin
    Go To    ${BASE_URL}/
    Wait Until Element Is Visible    id:form
    Element Should Not Be Visible    id:js-warning
    ${sources}=    Script Sources Of The Page
    Should Not Be Empty    ${sources}    msg=There is no script on the page.
    FOR    ${source}    IN    @{sources}
        Should Match Regexp    ${source}    \\?v=[0-9a-f]{12}$    msg=Unversioned script address: ${source}
    END

A Page On Another Site Cannot Act With The Admins Cookie
    [Documentation]    A POST that names another site (or "null") as its origin is refused, even with the admin's
    ...    cookie; nothing is created.
    [Tags]    c43    security
    ${admin}=    Admin Device
    FOR    ${origin}    IN    null    http://evil.example
        ${status}=    Device Status    ${admin}    POST    /api/accounts
        ...    ${{ {"username": "mallory-csrf", "password": "a long test password"} }}    origin=${origin}
        Should Be Equal As Integers    ${status}    403    msg=A request from origin ${origin} was not refused.
    END
    ${status}    ${body}=    Device Asks    ${admin}    GET    /api/accounts
    Should Be Equal As Integers    ${status}    200
    ${names}=    Evaluate    [a['username'] for a in $body['accounts']]
    Should Not Contain    ${names}    mallory-csrf    msg=A cross-site request created an account.

A User Changes The Own Password And The Other Devices Are Signed Out
    [Documentation]    #44: the device that changes the password stays signed in, every other session ends, the
    ...    old password no longer works and the new one does.
    [Tags]    c43    security
    Make A Helper Account    pwuser
    Sign In As    pwuser    ${USER_PASSWORD}
    ${elsewhere}=    New Device    ${BASE_URL}
    ${status}=    Device Signs In    ${elsewhere}    pwuser    ${USER_PASSWORD}
    Should Be Equal As Integers    ${status}    200
    ${new}=    Set Variable    ${USER_PASSWORD} 2
    Click Element    id:account-open
    Wait Until Element Is Visible    id:account-form
    Input Password    id:account-current    ${USER_PASSWORD}
    Input Password    id:account-new    ${new}
    Input Password    id:account-repeat    ${new}
    Click Button    id:account-change
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Contain    id:account-result    The password was changed
    ${cookie}=    The Session Cookie Of The Browser
    ${here}=    New Device    ${BASE_URL}
    Device Takes This Cookie    ${here}    ${SESSION_COOKIE}    ${cookie}[value]
    ${me_here}=    Device Status    ${here}    GET    /api/auth/me
    Should Be Equal As Integers    ${me_here}    200    msg=The device that changed the password was signed out.
    ${me_elsewhere}=    Device Status    ${elsewhere}    GET    /api/auth/me
    Should Be Equal As Integers    ${me_elsewhere}    401    msg=Another device stayed signed in.
    Log Out
    Input Text    id:login-user    pwuser
    Input Password    id:login-password    ${USER_PASSWORD}
    Click Button    id:login-submit
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:login-error    Wrong name or password.
    Input Text    id:login-user    pwuser
    Input Password    id:login-password    ${new}
    Click Button    id:login-submit
    # The page stays on the account tab where the person logged out; being signed in shows the chip.
    Wait Until Reloaded Page Shows    id:account-open
    Element Should Not Be Visible    id:login-form

A User Sees Other Tabs Than The Admin And None Of The Admins Jobs
    [Documentation]    #44: a plain user has the same tabs but no admin parts, sees no job of the admin, and the
    ...    admin-only API answers are refused.
    [Tags]    c43    security
    Make A Helper Account    viewer
    Sign In As    viewer    ${USER_PASSWORD}
    Element Text Should Be    id:account-open    V
    Element Should Not Be Visible    id:alert-strip
    Wait Until Keyword Succeeds    15s    0.5s    Element Text Should Be    id:jobs-mini-text    nothing running right now
    Element Should Be Visible    id:nav-settings
    Click Element    id:nav-settings
    Wait Until Element Is Visible    id:settings-account
    Element Should Not Be Visible    id:settings-tab-users
    ${cookie}=    The Session Cookie Of The Browser
    ${device}=    New Device    ${BASE_URL}
    Device Takes This Cookie    ${device}    ${SESSION_COOKIE}    ${cookie}[value]
    ${status}    ${body}=    Device Asks    ${device}    GET    /api/jobs
    Should Be Equal As Integers    ${status}    200
    Should Be Empty    ${body}[jobs]    msg=A user sees jobs of other accounts.
    Go To    ${BASE_URL}/dashboard
    Wait Until Element Is Visible    id:dashboard
    Element Should Not Be Visible    id:dash-tab-alerts
    Click Element    id:dash-tab-vpn
    Wait Until Element Is Visible    id:dash-vpn
    Element Should Not Be Visible    id:dash-storage
    Element Should Not Be Visible    id:dash-vpn-list
    Element Text Should Be    id:dash-error    ${EMPTY}
    Go To    ${BASE_URL}/accounts
    Wait Until Element Is Visible    id:settings-account
    Element Should Not Be Visible    id:settings-users
    ${accounts}=    Device Status    ${device}    GET    /api/accounts
    Should Be Equal As Integers    ${accounts}    403    msg=A user may list the accounts.
    ${alerts}=    Device Status    ${device}    GET    /api/alerts
    Should Be Equal As Integers    ${alerts}    403    msg=A user may read the alerts.
