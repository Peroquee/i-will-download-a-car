*** Settings ***
Documentation     Subscription settings and server defaults (moved from the c43 checks, #106). Every case starts
...               from the environment's defaults and a Settings Channel that follows them (the Test Setup
...               resets both through the API), so the cases do not depend on each other's order. The two
...               "late answer" cases hold the resolution answer back until the typing is done.
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Setup        Start From The Defaults
Test Teardown     Finish The Case

*** Test Cases ***
The Subscription Settings Window Saves Resolution And Check Interval
    [Documentation]    #79: the row says "Server default (paused)" and has no inline select; the Settings window
    ...    opens with the focus on the resolution and the page locked, Esc and Close return the focus
    ...    to the button; saved values show in the row; a value the page refuses is shown inside the
    ...    window, which stays open.
    [Tags]    c43
    ${row}=    The Settings Channel Row
    ${button}=    Set Variable    ${row}//button[normalize-space(.)='Settings']
    Wait Until Element Is Visible    ${row}
    Element Should Contain    ${row}    Server default (paused)
    Page Should Not Contain Element    ${row}//select    message=The inline resolution select is back.
    Click Button    ${button}
    Wait Until Element Is Visible    id:sub-settings
    Window Is Open And Focused
    Body Should Be Locked
    Press Keys    NONE    ESCAPE
    Wait Until Element Is Not Visible    id:sub-settings
    Element Should Be Focused    ${button}
    Body Should Not Be Locked
    Click Button    ${button}
    Window Is Open And Focused
    Click Button    id:sub-settings-close
    Wait Until Element Is Not Visible    id:sub-settings
    Element Should Be Focused    ${button}
    Click Button    ${button}
    Window Is Open And Focused
    Select From List By Value    id:sub-settings-resolution    480
    Select From List By Value    id:sub-settings-interval    120
    Select From List By Value    id:sub-settings-at-mode    time
    Set Field Value    id:sub-settings-at    06:00
    Click Button    id:sub-settings-save
    Wait Until Element Is Not Visible    id:sub-settings
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Contain    ${row}    every 2 h
    Element Should Contain    ${row}    from 06:00
    Element Should Contain    ${row}    The settings were saved.
    # The list was rebuilt: the focus came back to the new button.
    Wait Until Keyword Succeeds    5s    0.2s    Element Should Be Focused    ${button}
    ${own}=    Settings Of The Settings Channel
    Should Be Equal As Integers    ${own}[max_height]    480
    Should Be Equal As Integers    ${own}[poll_minutes]    120
    Should Be Equal    ${own}[poll_at]    06:00
    Click Button    ${button}
    Window Is Open And Focused
    Select From List By Value    id:sub-settings-interval    custom
    Wait Until Element Is Visible    id:sub-settings-minutes
    Set Field Value    id:sub-settings-minutes    5
    Click Button    id:sub-settings-save
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Contain    id:sub-settings-error    15 to 1440
    Element Should Be Visible    id:sub-settings
    Click Button    id:sub-settings-cancel
    Wait Until Element Is Not Visible    id:sub-settings

The Admin Saves The Server Defaults On The Settings Page
    [Tags]    c43
    Go To    ${BASE_URL}/settings#subscriptions
    Wait Until Element Is Visible    id:server-defaults
    Select From List By Value    id:sd-channel-interval    60
    Select From List By Value    id:sd-podcast-interval    360
    Click Button    id:sd-save
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:sd-result    The server defaults were saved.
    Reload Page
    Wait Until Element Is Visible    id:sd-channel-interval
    Wait Until Keyword Succeeds    10s    0.2s    List Selection Should Be Value    id:sd-channel-interval    60
    List Selection Should Be Value    id:sd-podcast-interval    360

The Subscription Settings Window Saves The Check Mode
    [Documentation]    #80: the window offers smart and fixed, says what smart has learned and saves the mode; the
    ...    row's summary follows it (smart, or just the interval).
    [Tags]    c43
    Set The Settings Channel    ${{ {"poll_minutes": 120} }}
    Reload Page
    ${row}=    The Settings Channel Row
    ${button}=    Set Variable    ${row}//button[normalize-space(.)='Settings']
    Wait Until Element Is Visible    ${row}
    # The server default is smart; nothing is learned yet, so it falls back to the interval.
    Element Should Contain    ${row}    Checks: smart, still learning: every 2 h
    Click Button    ${button}
    Wait Until Element Is Visible    id:sub-settings-mode
    List Selection Should Be Value    id:sub-settings-mode    ${EMPTY}
    Element Should Contain    id:sub-settings-mode    Server default (smart)
    Element Should Contain    id:sub-settings-mode    Smart: learn the publishing times
    Element Should Contain    id:sub-settings-mode    Fixed: interval and check time
    Element Should Contain    id:sub-settings-learned    Not enough regular uploads yet
    Select From List By Value    id:sub-settings-mode    fixed
    Click Button    id:sub-settings-save
    Wait Until Element Is Not Visible    id:sub-settings
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Contain    ${row}    Checks: every 2 h
    Element Should Not Contain    ${row}    smart, still learning
    Click Button    ${button}
    Wait Until Element Is Visible    id:sub-settings-mode
    List Selection Should Be Value    id:sub-settings-mode    fixed
    Select From List By Value    id:sub-settings-mode    ${EMPTY}
    Click Button    id:sub-settings-save
    Wait Until Element Is Not Visible    id:sub-settings
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Contain    ${row}    Checks: smart, still learning: every 2 h

The Admin Sets The Smart Check Numbers
    [Documentation]    #80: the four numbers are adjustable by the admin; a value outside its range is refused in
    ...    the page, a valid set is saved and survives a reload.
    [Tags]    c43
    Go To    ${BASE_URL}/settings#experimental
    Wait Until Element Is Visible    id:smart-settings
    List Selection Should Be Value    id:sd-mode    smart
    The Smart Numbers Are    10    60    5    360
    Input Text    id:sd-smart_before_minutes    61
    Click Button    id:sd-smart-save
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Contain    id:sd-smart-result    0 to 60
    Input Text    id:sd-smart_before_minutes    10
    Input Text    id:sd-smart_after_minutes    90
    Input Text    id:sd-smart_step_minutes    10
    Input Text    id:sd-smart_base_minutes    240
    Click Button    id:sd-smart-save
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:sd-smart-result    Smart mode was saved.
    Reload Page
    Wait Until Element Is Visible    id:smart-settings
    Wait Until Keyword Succeeds    10s    0.2s    The Smart Numbers Are    10    90    10    240
    List Selection Should Be Value    id:sd-mode    smart

Late Resolution Choices Keep The Admin Panels Typed Values
    [Documentation]    #109 review: the slow /api/youtube/options answer refills only the resolution select. It used
    ...    to re-render the panel and wipe the smart numbers an admin had just typed. Deterministic: the
    ...    answer is held back until after the typing, then released.
    [Tags]    c43
    Stage Answer    /api/youtube/options    200    ${LATE_OPTIONS}    method=GET    hold=${TRUE}
    Go To    ${BASE_URL}/settings#subscriptions
    Wait Until Element Is Visible    id:sd-channel-interval
    Select From List By Value    id:sd-channel-interval    120
    Click Element    id:settings-tab-experimental
    Wait Until Element Is Visible    id:sd-smart_before_minutes
    Input Text    id:sd-smart_before_minutes    61
    Release The Held Resolution Answer
    Wait Until Keyword Succeeds    10s    0.2s    Page Should Contain Element    css:#sd-resolution option[value='480']
    List Selection Should Be Value    id:sd-channel-interval    120
    Textfield Value Should Be    id:sd-smart_before_minutes    61    message=The late answer wiped the typed value.
    Click Element    id:settings-tab-subscriptions
    Select From List By Value    id:sd-resolution    480
    Click Button    id:sd-save
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:sd-result    The server defaults were saved.
    Click Element    id:settings-tab-experimental
    Wait Until Element Is Visible    id:sd-smart_before_minutes
    Input Text    id:sd-smart_before_minutes    15
    Input Text    id:sd-smart_after_minutes    90
    Input Text    id:sd-smart_step_minutes    10
    Input Text    id:sd-smart_base_minutes    240
    Click Button    id:sd-smart-save
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:sd-smart-result    Smart mode was saved.
    Forget Staged Answers
    Reload Page
    Wait Until Element Is Visible    id:settings
    Click Element    id:settings-tab-experimental
    Wait Until Keyword Succeeds    10s    0.2s    The Smart Numbers Are    15    90    10    240
    Click Element    id:settings-tab-subscriptions
    Wait Until Keyword Succeeds    10s    0.2s    List Selection Should Be Value    id:sd-channel-interval    120
    List Selection Should Be Value    id:sd-resolution    480

Late Resolution Choices Keep The Settings Windows Typed Values
    [Documentation]    #109 review: an open Settings window keeps its interval, start time and mode when the slow
    ...    resolution answer arrives.
    [Tags]    c43
    Stage Answer    /api/youtube/options    200    ${LATE_OPTIONS}    method=GET    hold=${TRUE}
    # The page is on /#subscriptions already: a reload makes it a new document, which the staging reaches.
    Reload Page
    ${row}=    The Settings Channel Row
    Wait Until Element Is Visible    ${row}
    Click Button    ${row}//button[normalize-space(.)='Settings']
    Wait Until Element Is Visible    id:sub-settings-mode
    Select From List By Value    id:sub-settings-interval    custom
    Wait Until Element Is Visible    id:sub-settings-minutes
    Set Field Value    id:sub-settings-minutes    90
    Select From List By Value    id:sub-settings-at-mode    time
    Wait Until Element Is Visible    id:sub-settings-at
    Set Field Value    id:sub-settings-at    07:30
    Select From List By Value    id:sub-settings-mode    fixed
    Release The Held Resolution Answer
    Wait Until Keyword Succeeds    10s    0.2s    Page Should Contain Element    css:#sub-settings-resolution option[value='480']
    List Selection Should Be Value    id:sub-settings-interval    custom
    Textfield Value Should Be    id:sub-settings-minutes    90
    List Selection Should Be Value    id:sub-settings-at-mode    time
    Textfield Value Should Be    id:sub-settings-at    07:30
    List Selection Should Be Value    id:sub-settings-mode    fixed
    Click Button    id:sub-settings-save
    Wait Until Element Is Not Visible    id:sub-settings
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Contain    ${row}    every 90 min
    Element Should Contain    ${row}    from 07:30

The Admin Chooses Which Notifications Come And Sends A Test Message
    [Documentation]    #153: the Notifications tab names the server (never its address or token), saves the choice
    ...    at once so that it survives a reload, and the test button reports that the message was sent.
    ...    The app of this suite talks to a stand-in ntfy server that takes every message.
    Go To    ${BASE_URL}/settings#notifications
    Wait Until Element Is Visible    id:notify-events
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:notify-server    Notification server: ntfy
    Element Attribute Value Should Be    id:settings-tab-notifications    aria-current    page
    Wait Until Keyword Succeeds    10s    0.2s    List Selection Should Be Value    id:notify-events    both
    Select From List By Value    id:notify-events    failed
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:notify-result    Saved.
    Reload Page
    Wait Until Element Is Visible    id:notify-events
    Wait Until Keyword Succeeds    10s    0.2s    List Selection Should Be Value    id:notify-events    failed
    Click Button    id:notify-test
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Contain    id:notify-result    The test message was sent.
    Page Should Not Contain    tk_
    Page Should Not Contain    ntfy:8080
    # The picture for the reviewer: the tab open, the choice and the success message in view.
    Scroll Element Into View    id:notify-result
    Element Should Be Visible    id:notify-events
    Element Should Be Visible    id:notify-result
    Capture Page Screenshot    screenshots/desktop-settings-notifications.png
    [Teardown]    Run Keywords    Select From List By Value    id:notify-events    both
    ...    AND    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:notify-result    Saved.
    ...    AND    Finish The Case

The Notifications Tab Fits A Phone
    [Documentation]    #153: on a 360 px screen the tab, its choice and the test button are all there and the page does
    ...    not scroll sideways.
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Go To    ${BASE_URL}/settings#notifications
    Wait Until Element Is Visible    id:notify-events
    Wait Until Element Is Visible    id:notify-test
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:notify-server    Notification server: ntfy
    ${inner}=    Execute Javascript    return window.innerWidth
    Should Be Equal As Integers    ${inner}    360    msg=The phone case does not run at 360 px: ${inner}.
    Page Should Not Scroll Sideways    notifications tab    360    strict=${TRUE}
    # The picture for the reviewer: the tab open at 360 px with the choice in view.
    Scroll Element Into View    id:notify-events
    Element Should Be Visible    id:notify-events
    Element Should Be Visible    id:settings-notifications
    Capture Page Screenshot    screenshots/phone-settings-notifications.png

*** Variables ***
${LATE_OPTIONS}    {"max_height": 1080, "choices": [0, 2160, 1440, 1080, 720, 480, 360], "can_choose": true}

*** Keywords ***
Start From The Defaults
    Reset The Server Defaults And The Settings Channel
    Go To    ${BASE_URL}/
    Ensure Signed In As Admin
    Wait Until Element Is Visible    id:form
    Open Subscriptions Page

Window Is Open And Focused
    [Documentation]    The Settings window is built and open: the focus is on its resolution select.
    Wait Until Keyword Succeeds    5s    0.2s    Element Should Be Focused    id:sub-settings-resolution

Body Should Be Locked
    ${cls}=    Get Element Attribute    css:body    class
    Should Match Regexp    ${cls}    \\bmodal-open\\b    msg=The page behind the window is not locked.

Body Should Not Be Locked
    ${cls}=    Get Element Attribute    css:body    class
    Should Not Match Regexp    ${cls}    \\bmodal-open\\b    msg=The page is still locked.

List Selection Should Be Value
    [Arguments]    ${locator}    ${expected}
    ${value}=    Get Selected List Value    ${locator}
    Should Be Equal    ${value}    ${expected}    msg=${locator} shows "${value}", not "${expected}".

Settings Of The Settings Channel
    ${admin}=    Admin Device
    ${status}    ${answer}=    Device Asks    ${admin}    GET    /api/subscriptions
    ${own}=    Evaluate    [s for s in $answer['subscriptions'] if s['channel_name'] == 'Settings Channel'][0]
    RETURN    ${own}

The Smart Numbers Are
    [Arguments]    ${before}    ${after}    ${step}    ${base}
    Textfield Value Should Be    id:sd-smart_before_minutes    ${before}
    Textfield Value Should Be    id:sd-smart_after_minutes    ${after}
    Textfield Value Should Be    id:sd-smart_step_minutes    ${step}
    Textfield Value Should Be    id:sd-smart_base_minutes    ${base}

Release The Held Resolution Answer
    Wait Until Keyword Succeeds    10s    0.2s    Held Answer Arrived
    ${released}=    Release Held Answers
    Should Be True    ${released} >= 1

Held Answer Arrived
    ${held}=    Held Answers Count
    Should Be True    ${held} >= 1    msg=The page did not ask for the resolution options.
