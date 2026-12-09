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
# Console lines the browser may log in every case: a page that is opened before anybody signed in
# asks who is signed in and is answered 401 (the sign-in form is the answer; the c43 check did not
# watch visitors for the same reason).
${CONSOLE_ALWAYS_EXPECTED}    /api/auth/me - Failed to load resource: the server responded with a status of 401
# Console lines (comma-separated parts) a suite expects on top of that, because it provokes them
# on purpose (a wrong password, an invalid form). A suite that expects some sets it in its own
# *** Variables ***; the case that provokes them should be the only one that sees them.
${CONSOLE_IGNORE}    ${EMPTY}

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
    # A phone hides the navigation behind its menu button, and its browser is English already.
    ${phone}=    Run Keyword And Return Status    Element Should Be Visible    id:menu-open
    IF    ${phone}    RETURN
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
    # After the sign-in `/` is the search (#160); a test that needs the input page calls `Open Input Page`.
    Wait Until Reloaded Page Shows    id:search-form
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
    Go To    ${BASE_URL}/input
    Ensure Signed In As Admin
    # (a sign-in on the way lands on the search: go to the input page again)
    ${here}=    Run Keyword And Return Status    Element Should Be Visible    id:form
    IF    not ${here}    Go To    ${BASE_URL}/input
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

Submit The Form
    [Documentation]    The page's own button, "Continue": it opens the download dialog (#140).
    Scroll Element Into View    id:submit
    Click Button    id:submit

Open The Dialog
    [Documentation]    Paste an address, press Continue and wait for the dialog of its kind: video, channel, feed
    ...    or magnet (the panel it shows).
    [Arguments]    ${link}    ${kind}
    Input Text    id:link    ${link}
    Submit The Form
    # A channel link and a feed link open the popup with all videos / episodes (#150); its "Subscribe" opens this
    # dialog. The popup stays open behind it (Close The Channel Popup).
    IF    '${kind}' in ('channel', 'feed')
        Wait Until Element Is Visible    id:cp-subscribe    timeout=15s
        Click Button    id:cp-subscribe
    END
    Wait Until Element Is Visible    id:download-dialog    timeout=15s
    Wait Until Element Is Visible    id:dl-${kind}    timeout=15s

Close The Channel Popup
    [Documentation]    Esc closes the popup when it is open (the page behind it is not usable while it is).
    ${open}=    Run Keyword And Return Status    Element Should Be Visible    id:channel-popup
    IF    ${open}
        Press Keys    NONE    ESCAPE
        Wait Until Element Is Not Visible    id:channel-popup
        Wait For The Collapse
    END

Tick The Subscription If It Is Offered
    [Documentation]    The video dialog's "Subscribe to the channel" (#144): a channel the account follows already says so
    ...    instead of offering the checkbox, and the suites share one app, so a case that only needs the dialog
    ...    long (the geometry cases) ticks it when it is there.
    # Two requests decide which of the two it is: the video's lookup fills the title, THEN the list of subscriptions
    # says whether its channel is followed (and replaces the checkbox). So a tick that fails, or a backfill row that
    # goes away again, is tried once more until the dialog has settled.
    Wait Until Keyword Succeeds    20s    0.5s    The Video Lookup Has Filled The Title
    Wait Until Keyword Succeeds    15s    0.5s    Tick Or See That It Is Followed

Tick Or See That It Is Followed
    ${followed}=    Run Keyword And Return Status    Element Should Be Visible    id:yt-followed
    IF    ${followed}    RETURN
    Select Checkbox    id:subscribe
    Wait Until Element Is Visible    id:yt-backfill-row    timeout=2s

The Video Lookup Has Filled The Title
    ${title}=    Get Value    id:f-yt-title
    Should Not Be Empty    ${title}

The Video Channel Is Not Followed
    [Documentation]    Arrangement of the cases that need the video dialog's checkbox: the channel of the test app's video
    ...    ("Blender Foundation") may be followed already by an earlier suite (04 subscribes to it and 05 lists it).
    Unsubscribe By Name    channel    Blender Foundation

Wait For The Collapse
    [Documentation]    A panel that opens or closes carries data-animating while its 180 ms run (collapse.js, #139):
    ...    wait for it to go instead of sleeping a fixed time.
    Wait Until Page Does Not Contain Element    css:[data-animating]    timeout=3s

Submit The Dialog
    Scroll Element Into View    id:dl-submit
    Click Button    id:dl-submit

Close The Dialog
    Click Button    id:dl-cancel
    Wait Until Element Is Not Visible    id:download-dialog

Open The Download Dialog With
    [Documentation]    Click what opens the one download dialog (#140): a row's Download, a picture's icon, the floating
    ...    "Download (n)", a Subscribe button. Waits for the panel of the kind (the search's own by default).
    [Arguments]    ${opener}    ${panel}=dl-search
    Scroll Element Into The Middle    ${opener}
    Click Button    ${opener}
    Wait Until Element Is Visible    css:dialog#download-dialog[open] #${panel}    timeout=10s

Confirm The Search Dialog
    Scroll Element Into View    id:dl-submit
    Click Button    id:dl-submit

The Dialog Is Gone
    [Documentation]    The dialog leaves with a short exit animation (#140).
    Wait Until Element Is Not Visible    id:download-dialog    timeout=5s

Close The Search Dialog
    Click Button    id:dl-cancel
    The Dialog Is Gone

Choose The Media Type
    [Arguments]    ${type}
    Select From List By Value    id:media-type    ${type}
    Wait Until Element Is Visible    css:.type-fields[data-type=${type}]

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

Reset The Server Defaults And The Settings Channel
    [Documentation]    The starting point of the settings cases: every server default back to the
    ...    environment's value and the Settings Channel following them. (A case may change them.)
    ${admin}=    Admin Device
    ${status}    ${answer}=    Device Asks    ${admin}    PATCH    /api/settings/defaults
    ...    ${{ {"max_height": None, "subscription_poll_minutes": None, "podcast_poll_minutes": None, "subscription_poll_at": None, "podcast_poll_at": None, "poll_mode": None, "sponsorblock": None, "sponsorblock_categories": None, "smart_before_minutes": None, "smart_after_minutes": None, "smart_step_minutes": None, "smart_base_minutes": None} }}
    Should Be Equal As Integers    ${status}    200    msg=The server defaults could not be reset: ${answer}
    ${status}    ${answer}=    Device Asks    ${admin}    GET    /api/subscriptions
    ${ids}=    Evaluate    [s['id'] for s in $answer['subscriptions'] if s['channel_name'] == 'Settings Channel']
    Length Should Be    ${ids}    1    msg=There must be exactly one Settings Channel.
    ${status}    ${answer}=    Device Asks    ${admin}    PATCH    /api/subscriptions/${ids}[0]
    ...    ${{ {"max_height": None, "poll_minutes": None, "poll_at": None, "poll_mode": None, "sponsorblock": None} }}
    Should Be Equal As Integers    ${status}    200    msg=The Settings Channel could not be reset: ${answer}

The Settings Channel Row
    [Documentation]    The row of the Settings Channel on the subscriptions page.
    RETURN    xpath=//*[@id='subs-youtube-list']/li[contains(.,'Settings Channel')]

The Channel Row
    [Documentation]    The row of a channel on the subscriptions page, found by its exact name (the back
    ...    catalogue cases, #137).
    [Arguments]    ${name}
    RETURN    xpath=//*[@id='subs-youtube-list']/li[.//*[contains(@class,'job-name')][normalize-space(.)='${name}']]

Ask To Load The Whole Channel
    [Documentation]    Press "Load whole channel" on a channel's row and wait for the question with its count.
    [Arguments]    ${name}
    ${row}=    The Channel Row    ${name}
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Load whole channel']    timeout=15s
    Click Button    ${row}//button[normalize-space(.)='Load whole channel']
    Wait Until Keyword Succeeds    30s    0.5s    Element Should Contain    ${row}    videos are not downloaded yet

Start The Back Catalogue Of
    [Documentation]    Ask, then press Start; the row then shows the run's line.
    [Arguments]    ${name}
    Ask To Load The Whole Channel    ${name}
    ${row}=    The Channel Row    ${name}
    Click Button    ${row}//button[normalize-space(.)='Start']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${row}    \u00b7 running

Cancel The Back Catalogue Of
    [Documentation]    The two clicks of "Cancel back catalogue"; the run ends and its waiting videos go.
    [Arguments]    ${name}
    ${row}=    The Channel Row    ${name}
    Click Button    ${row}//button[normalize-space(.)='Cancel back catalogue']
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Really cancel?']
    Click Button    ${row}//button[normalize-space(.)='Really cancel?']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${row}    \u00b7 cancelled

Set The Settings Channel
    [Documentation]    Give the Settings Channel its own values through the API (the case's arrangement).
    [Arguments]    ${values}
    ${admin}=    Admin Device
    ${status}    ${answer}=    Device Asks    ${admin}    GET    /api/subscriptions
    ${ids}=    Evaluate    [s['id'] for s in $answer['subscriptions'] if s['channel_name'] == 'Settings Channel']
    ${status}    ${answer}=    Device Asks    ${admin}    PATCH    /api/subscriptions/${ids}[0]    ${values}
    Should Be Equal As Integers    ${status}    200    msg=${answer}

Stop Arranging
    [Documentation]    Test teardown of the cases that block a script or stage an answer.
    Run Keyword And Ignore Error    Unblock Requests
    Run Keyword And Ignore Error    Forget Staged Answers

The Browser Console Is Clean
    [Documentation]    The page raised no script error, no request failed and no static file was refused
    ...    while the case ran (the old c43 check "no script errors, failed requests or bad static
    ...    answers", now for every case). Console lines of the suite's `${CONSOLE_IGNORE}`, and any
    ...    given as `${ignore}`, are expected.
    [Arguments]    ${ignore}=${EMPTY}
    ${allowed}=    Set Variable    ${CONSOLE_ALWAYS_EXPECTED},${CONSOLE_IGNORE},${ignore}
    ${errors}=    Browser Console Errors    ignore=${allowed}
    Should Be Empty    ${errors}    msg=The browser reported errors: ${errors}

Finish The Case
    [Documentation]    Test teardown: put back what the case arranged, then check the console.
    [Arguments]    ${ignore}=${EMPTY}
    Stop Arranging
    The Browser Console Is Clean    ${ignore}

Back To The Admin And Check The Console
    [Documentation]    Teardown of a case that signed in as somebody else.
    Log Out And Sign In As Admin
    The Browser Console Is Clean

Open A Phone
    [Documentation]    A second browser that is a phone (touch, a narrow screen), signed in as the admin. The
    ...    desktop browser of the suite stays open; `Close The Phone` returns to it.
    [Arguments]    ${width}=390    ${height}=844    ${signed_in}=${TRUE}
    # The desktop browser's session is lent to the phone (#143): signing in through the form on a
    # phone cost about six seconds in each of the phone cases. The form still works as the fallback,
    # for a desktop that has no (valid) session.
    ${status}    ${session}=    Run Keyword And Ignore Error    Session Cookie Value
    IF    '${status}' != 'PASS'    Set Local Variable    ${session}    ${EMPTY}
    Wait Until Keyword Succeeds    8x    5s    Open Chrome
    ...    chrome_binary=${CHROME_BINARY}    chromedriver=${CHROMEDRIVER}    selenium_url=${SELENIUM_URL}
    ...    width=${width}    height=${height}    mobile=${TRUE}    alias=phone
    Set Selenium Timeout    15s
    IF    ${signed_in} and '${session}' != ''
        Give This Browser The Session    ${BASE_URL}/    ${session}
    END
    Go To    ${BASE_URL}/input
    ${lent}=    Set Variable    ${FALSE}
    IF    ${signed_in}
        ${lent}=    Run Keyword And Return Status    Wait Until Element Is Visible    id:form    timeout=8s
    ELSE
        Wait Until Element Is Visible    id:login-form
    END
    IF    ${signed_in} and not ${lent}
        Wait Until Element Is Visible    id:login-form
        # (`Sign In As` would look for the navigation, which a phone hides behind its menu button.)
        Input Text    id:login-user    ${ADMIN_USER}
        Input Password    id:login-password    ${ADMIN_PASSWORD}
        Click Button    id:login-submit
        Wait Until Reloaded Page Shows    id:form
    END
    IF    ${signed_in}
        Wait Until Element Is Not Visible    id:js-warning
    END

Close The Phone
    [Documentation]    Check the phone's console, close it and go back to the suite's desktop browser. Answers
    ...    staged on the phone are forgotten first (their script belongs to the phone's browser).
    ${status}    ${message}=    Run Keyword And Ignore Error    The Browser Console Is Clean
    Stop Arranging
    Close Browser
    Switch Browser    1
    IF    '${status}' == 'FAIL'    Fail    ${message}

Page Should Not Scroll Sideways
    [Documentation]    The page is not wider than the phone's screen (and, with `${strict}`, no element runs past it).
    [Arguments]    ${where}    ${width}    ${strict}=${FALSE}
    ${report}=    Overflow Report    ${width}
    Log    ${where}: ${report}
    Should Be True    ${report}[scrollWidth] <= ${width} + 1 and ${report}[inner] <= ${width} + 1
    ...    msg=${where} scrolls sideways on a phone of ${width} px: ${report}
    IF    ${strict}
        Should Be Empty    ${report}[wide]    msg=${where}: elements run past the screen: ${report}[wide]
    END

The Pictures Of The Results Have Arrived
    [Documentation]    Every picture of the results with thumbnails (#135) has finished loading, or has failed: the
    ...    boxes are final and a screenshot shows the picture, not the grey box.
    ${done}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('#search-results img')).every(function (i) { return i.complete; });
    Should Be True    ${done}

Search For Pictures
    [Documentation]    The query that the pictures source (tests/helpers/fake_search.py) answers; the Archive answers it too, so the
    ...    results mix a source with thumbnails and one without (#135).
    Tick Every Source
    Input Text    id:search-query    bilder
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Be Visible    css:#search-group-pics-hits li.search-hit
    Wait Until Keyword Succeeds    10s    0.5s    The Pictures Of The Results Have Arrived
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Attribute Value Should Be    id:search-results    aria-busy    false

Element Count Should Be
    [Arguments]    ${locator}    ${expected}
    ${count}=    Get Element Count    ${locator}
    Should Be Equal As Integers    ${count}    ${expected}

Search For Posters
    [Documentation]    The query the pictures source answers with one 2:3 poster hit (#145). The Archive answers every
    ...    query too, but without pictures; the source count stays unchanged.
    Tick Every Source
    Input Text    id:search-query    poster
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Be Visible    css:#search-group-pics-hits li.search-hit
    Wait Until Keyword Succeeds    10s    0.5s    The Pictures Of The Results Have Arrived
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Attribute Value Should Be    id:search-results    aria-busy    false

The Visible Tile Pictures Have Arrived
    [Documentation]    The first pictures of the channel popup have loaded (the rest load lazily when they scroll into view).
    ${done}=    Execute Javascript
    ...    var n = Array.from(document.querySelectorAll('#cp-grid img')).slice(0, 4); return n.length > 0 && n.every(function (i) { return i.complete; });
    Should Be True    ${done}
Wait For The Search Sources
    [Documentation]    The sources have loaded and every usable one is ticked. Nothing is ticked for an account without a stored
    ...    choice, and the server keeps the last choice of an account (#159), so a case that is not about that starts from "all".
    Wait For The Sources To Load
    Tick Every Source

Wait For The Sources To Load
    [Documentation]    The source boxes are drawn; what is ticked is whatever the account's last choice says.
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Be Loaded With Sources

Element Should Be Loaded With Sources
    ${count}=    Get Element Count    css:#search-sources input[type=checkbox]
    Should Be True    ${count} > 0    msg=The source boxes are not drawn yet.

Tick Every Source
    [Documentation]    The "Select all" box of the sources (#159), set the way a click does it, without opening the panel.
    Wait For The Sources To Load
    Execute Javascript
    ...    var all = document.getElementById('search-sources-all'); if (!all.checked) { all.checked = true; all.dispatchEvent(new Event('change', {bubbles: true})); }

Open The Search Options
    ${state}=    Get Element Attribute    id:search-options-toggle    aria-expanded
    IF    '${state}' != 'true'
        Scroll Element Into The Middle    id:search-options-toggle
        Click Button    id:search-options-toggle
    END
    Wait Until Element Is Visible    xpath=//div[@id='search-sources']//input[@type='checkbox']
    # The panel opens with a short height/opacity animation (#139): interacting with a checkbox
    # while it is still 0 px high makes a click land nowhere. Let it finish.
    Wait For The Collapse

Search For A Season
    [Documentation]    The query the Mediathek stand-in answers with one season (#149): four episodes of "Die Serie" (one of
    ...    them in two releases), a pack and a film. The other sources are switched off so only that section is there.
    Tick Every Source
    Open The Search Options
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='slow']
    Input Text    id:search-query    staffelsuche
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Be Visible    css:#search-group-mediathek-hits .search-season
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Attribute Value Should Be    id:search-results    aria-busy    false

Search For Podcasts
    [Documentation]    The query the podcast source answers ("podcasts"); the Archive answers it too, so its YouTube-like hit is
    ...    on the page as well (#136).
    Tick Every Source
    Input Text    id:search-query    podcasts
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Be Visible    css:#search-group-podcastindex-hits li.search-hit
    Wait Until Keyword Succeeds    10s    0.5s    The Pictures Of The Results Have Arrived
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Attribute Value Should Be    id:search-results    aria-busy    false

Unsubscribe By Name
    [Documentation]    Take the subscription named ${name} (a "podcast" or a "channel") away again, for everybody, so a case that
    ...    subscribed from the results leaves the suite's state as it found it (#136): the next case finds the same
    ...    "Subscribe" buttons.
    [Arguments]    ${kind}    ${name}
    ${done}=    Execute Async Javascript
    ...    var done = arguments[arguments.length - 1];
    ...    var base = '${kind}' === 'podcast' ? '/api/podcasts' : '/api/subscriptions';
    ...    fetch(base, {credentials: 'same-origin'}).then(function (r) { return r.json(); }).then(function (data) {
    ...      var list = data.podcasts || data.subscriptions || [];
    ...      var hits = list.filter(function (s) { return (s.title || s.channel_name || s.name) === '${name}'; });
    ...      return Promise.all(hits.map(function (s) { return fetch(base + '/' + s.id + '?everyone=1', {method: 'DELETE', credentials: 'same-origin'}); }));
    ...    }).then(function () { done('ok'); }).catch(function (e) { done('error ' + e); });
    Should Be Equal    ${done}    ok

Unsubscribe And Check The Console
    [Documentation]    Teardown of a case that subscribed from the results (#136).
    [Arguments]    ${kind}    ${name}
    Run Keyword And Continue On Failure    Unsubscribe By Name    ${kind}    ${name}
    The Browser Console Is Clean

Search For Bunny
    Tick Every Source
    Input Text    id:search-query    bunny
    # Sent to the field itself: `Press Keys` clicks it first and sends the key to the page, so a
    # layout shift between the click and the key (an alert strip appearing, #127) loses the Enter.
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Search Shows Three Hits
    Wait For The Search To Finish

Wait For The Search To Finish
    [Documentation]    The stream is done when the results list is no longer aria-busy (#142). A
    ...    test that searches again or moves the focus must wait: finishSearch focuses the status.
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Attribute Value Should Be    id:search-results    aria-busy    false

Search Shows Three Hits
    ${count}=    Get Element Count    xpath=//li[contains(@class,'search-hit')]
    Should Be Equal As Integers    ${count}    3

The Row Of A Hit
    [Arguments]    ${title}
    ${row}=    Set Variable
    ...    xpath=//li[contains(@class,'search-hit')][contains(.,'${title}')]
    RETURN    ${row}

The Picture Row Of
    [Documentation]    A row of the pictures source (#135), by a part of its title.
    [Arguments]    ${title}
    RETURN    xpath=//*[@id='search-group-pics-hits']/li[contains(.,'${title}')]

Button Is On The Screen
    [Arguments]    ${locator}    ${screen}
    ${box}=    Bounding Box    ${locator}
    Should Be True    ${box}[x] >= 0 and ${box}[x] + ${box}[width] <= ${screen}
    ...    msg=${locator} runs past the screen: ${box}

The Button Is Inside The Field
    [Documentation]    #160: the button's box lies inside the field's box (the icon at its right end).
    [Arguments]    ${field_locator}    ${button_locator}
    ${field}=    Bounding Box    ${field_locator}
    ${button}=    Bounding Box    ${button_locator}
    Should Be True    ${button}[x] >= ${field}[x] and ${button}[x] + ${button}[width] <= ${field}[x] + ${field}[width]
    ...    msg=The button is not inside the field horizontally: ${button} ${field}
    Should Be True    ${button}[y] >= ${field}[y] and ${button}[y] + ${button}[height] <= ${field}[y] + ${field}[height]
    ...    msg=The button is not inside the field vertically: ${button} ${field}
    Should Be True    ${field}[x] + ${field}[width] - (${button}[x] + ${button}[width]) <= 12
    ...    msg=The button is not at the right end of the field: ${button} ${field}

Choose Segment
    [Documentation]    #160: a short fixed choice is a segmented strip of radio buttons; click the label of the option.
    [Arguments]    ${group}    ${value}
    ${label}=    Set Variable    xpath=//div[@id='${group}']/input[@value='${value}']/following-sibling::label[1]
    Scroll Element Into View    ${label}
    Click Element    ${label}

Segment Should Be
    [Documentation]    The ticked option of a segmented choice (its `value`, like the select it replaced).
    [Arguments]    ${group}    ${value}
    ${now}=    Execute Javascript    return document.getElementById('${group}').value
    Should Be Equal    ${now}    ${value}

