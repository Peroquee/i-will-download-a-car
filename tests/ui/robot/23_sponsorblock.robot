*** Settings ***
Documentation     SponsorBlock (#152): the admin's server default (mode and categories) on the Settings page, a
...               subscription's own mode in its Settings window, and the choice in the download dialog, on a computer
...               and on a 360 px phone. Every case starts from the factory setting (the Test Setup resets the server
...               defaults and the Settings Channel through the API). The lookup itself, its proxy and its failures
...               are tested in the unit tests; here the page. Pictures: reports/robot/screenshots/.
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Setup        Reset The Server Defaults And The Settings Channel
Test Teardown     Finish The Case

*** Variables ***
${VIDEO}          https://www.youtube.com/watch?v=aqz-KE-bpKQ
${QUEUED}         {"id": 9500, "video_id": "aqz-KE-bpKQ", "type": "youtube", "target": "video", "status": "queued", "duplicate": false}

*** Keywords ***
Open The Defaults Panel
    Go To    ${BASE_URL}/settings#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:sd-sponsorblock    timeout=15s

Staged Requests Should Include
    [Documentation]    The page really sent a request to the address with this text in it.
    [Arguments]    ${url_part}    ${text}
    ${seen}=    Staged Requests Seen    ${url_part}
    ${joined}=    Evaluate    "\\n".join($seen)
    Should Contain    ${joined}    ${text}

The Server Defaults Are
    [Documentation]    What the server stores now (the API, not the page).
    ${admin}=    Admin Device
    ${status}    ${answer}=    Device Asks    ${admin}    GET    /api/settings/defaults
    Should Be Equal As Integers    ${status}    200
    RETURN    ${answer}

List Selection Should Be Value
    [Documentation]    The value (not the label) of the chosen option.
    [Arguments]    ${locator}    ${value}
    ${now}=    Get Selected List Value    ${locator}
    Should Be Equal    ${now}    ${value}

Open The Subscriptions Page
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:subs-youtube-group    timeout=15s

*** Test Cases ***
The Admin Chooses The Server Default Mode And The Categories
    [Documentation]    The factory setting is Mark with the three default categories; Remove with one more is saved,
    ...    survives a reload and is what the server stores.
    Open The Defaults Panel
    List Selection Should Be    id:sd-sponsorblock    Factory setting (Mark)
    Element Should Not Be Visible    id:sd-sb-sponsor
    Click Element    css:#sd-sb-details summary
    Wait Until Element Is Visible    id:sd-sb-sponsor
    Checkbox Should Be Selected    id:sd-sb-sponsor
    Checkbox Should Be Selected    id:sd-sb-selfpromo
    Checkbox Should Be Selected    id:sd-sb-interaction
    Checkbox Should Not Be Selected    id:sd-sb-intro
    Select From List By Value    id:sd-sponsorblock    remove
    Select Checkbox    id:sd-sb-intro
    Capture Page Screenshot    screenshots/desktop-settings-sponsorblock.png
    Click Button    id:sd-save
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:sd-result    The server defaults were saved.
    Reload Page
    Wait Until Element Is Visible    id:sd-sponsorblock
    Wait Until Keyword Succeeds    10s    0.2s    List Selection Should Be Value    id:sd-sponsorblock    remove
    Click Element    css:#sd-sb-details summary
    Wait Until Element Is Visible    id:sd-sb-intro
    Checkbox Should Be Selected    id:sd-sb-intro
    Checkbox Should Be Selected    id:sd-sb-sponsor
    ${now}=    The Server Defaults Are
    Should Be Equal    ${now}[sponsorblock]    remove
    Should Be Equal    ${now}[sponsorblock_categories]    ${{ ["sponsor", "selfpromo", "interaction", "intro"] }}
    # Back to the factory choice and the default boxes: both are reset (null), not stored as they are.
    Select From List By Value    id:sd-sponsorblock    ${EMPTY}
    Unselect Checkbox    id:sd-sb-intro
    Click Button    id:sd-save
    Wait Until Keyword Succeeds    10s    0.2s    Element Text Should Be    id:sd-result    The server defaults were saved.
    ${reset}=    The Server Defaults Are
    Should Be Equal    ${reset}[sponsorblock]    mark
    Should Not Be True    ${reset}[custom][sponsorblock]
    Should Not Be True    ${reset}[custom][sponsorblock_categories]

A Subscription Follows The Server Default Until It Gets Its Own Mode
    [Documentation]    The window says what "server default" is now, saves a mode of its own (the row names it) and goes
    ...    back to following the default.
    Open The Subscriptions Page
    ${row}=    The Settings Channel Row
    ${button}=    Set Variable    ${row}//button[normalize-space(.)='Settings']
    Wait Until Element Is Visible    ${row}
    Element Should Not Contain    ${row}    SponsorBlock:
    Click Button    ${button}
    Wait Until Element Is Visible    id:sub-settings
    List Selection Should Be    id:sub-settings-sponsorblock    Server default (Mark (chapters))
    Select From List By Value    id:sub-settings-sponsorblock    remove
    Capture Page Screenshot    screenshots/desktop-subscription-window-sponsorblock.png
    Click Button    id:sub-settings-save
    Wait Until Element Is Not Visible    id:sub-settings
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Contain    ${row}    SponsorBlock: Remove (cut out)
    ${admin}=    Admin Device
    ${status}    ${answer}=    Device Asks    ${admin}    GET    /api/subscriptions
    ${own}=    Evaluate    [s for s in $answer['subscriptions'] if s['channel_name'] == 'Settings Channel'][0]
    Should Be Equal    ${own}[sponsorblock]    remove
    Click Button    ${button}
    Wait Until Element Is Visible    id:sub-settings
    List Selection Should Be Value    id:sub-settings-sponsorblock    remove
    Select From List By Value    id:sub-settings-sponsorblock    ${EMPTY}
    Click Button    id:sub-settings-save
    Wait Until Element Is Not Visible    id:sub-settings
    Wait Until Keyword Succeeds    10s    0.2s    Element Should Not Contain    ${row}    SponsorBlock:

The Download Dialog Offers The Choice And Sends It
    [Documentation]    The video dialog has the choice with the server default first; "nothing chosen" sends no mode, a
    ...    choice sends it. (The download itself is answered by the page's stand-in: nothing is queued.)
    Stage Answer    /api/youtube/download    201    ${QUEUED}    method=POST
    Go To    ${BASE_URL}/input
    Reload Page
    Wait Until Element Is Visible    id:link    timeout=15s
    Open The Dialog    ${VIDEO}    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Element Should Be Visible    id:yt-sponsorblock
    List Selection Should Be    id:yt-sponsorblock    Server default (Mark (chapters))
    Capture Page Screenshot    screenshots/desktop-dialog-sponsorblock.png
    Submit The Dialog
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:result    9500
    ${seen}=    Staged Requests Seen    /api/youtube/download
    Length Should Be    ${seen}    1
    Should Not Contain    ${seen}[0]    sponsorblock
    Reload Page
    Wait Until Element Is Visible    id:link    timeout=15s
    Open The Dialog    ${VIDEO}    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Select From List By Value    id:yt-sponsorblock    off
    Submit The Dialog
    Wait Until Keyword Succeeds    10s    0.5s    Staged Requests Should Include    /api/youtube/download    "sponsorblock":"off"
    [Teardown]    Run Keywords    Forget Staged Answers    AND    Finish The Case

The Settings Page And The Dialog Fit A Phone
    [Documentation]    On a 360 px screen the mode, the categories and the dialog's choice are all there, the controls are
    ...    touch targets and nothing scrolls sideways.
    [Teardown]    Run Keywords    Close The Phone    AND    Finish The Case
    Open A Phone    360    740
    Go To    ${BASE_URL}/settings#subscriptions
    Wait Until Element Is Visible    id:sd-sponsorblock    timeout=15s
    # Opened by the script: a touch on the summary leaves the browser's solid highlight band behind it in the
    # picture (the click on the disclosure is exercised in the case on a computer).
    Execute Javascript    document.getElementById('sd-sb-details').open = true
    Wait Until Element Is Visible    id:sd-sb-sponsor
    Page Should Not Scroll Sideways    sponsorblock settings    360    strict=${TRUE}
    ${box}=    Bounding Box    id:sd-sponsorblock
    Should Be True    ${box}[height] >= 44    msg=The mode select is only ${box}[height] px high.
    FOR    ${name}    IN    sponsor    intro    filler
        ${label}=    Bounding Box    css:label[for='sd-sb-${name}']
        Should Be True    ${label}[height] >= 44    msg=The box ${name} is only ${label}[height] px high.
        Should Be True    ${label}[x] >= 0 and ${label}[x] + ${label}[width] <= 360    msg=The box ${name} runs past the screen.
    END
    Scroll Element Into The Middle    id:sd-sb-details
    Capture Page Screenshot    screenshots/phone-settings-sponsorblock.png
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:link    timeout=15s
    Open The Dialog    ${VIDEO}    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Scroll Element Into The Middle    id:yt-sponsorblock
    ${choice}=    Bounding Box    id:yt-sponsorblock
    Should Be True    ${choice}[height] >= 44    msg=The choice is only ${choice}[height] px high.
    Should Be True    ${choice}[x] >= 0 and ${choice}[x] + ${choice}[width] <= 360    msg=The choice runs past the screen.
    Page Should Not Scroll Sideways    sponsorblock dialog    360    strict=${TRUE}
    Capture Page Screenshot    screenshots/phone-dialog-sponsorblock.png
