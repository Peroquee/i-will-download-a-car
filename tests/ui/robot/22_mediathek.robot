*** Settings ***
Documentation     The Mediathek page (#154): "Subscribe to programme" on a hit of the Mediathek source, the dialog that
...               counts the episodes before it creates anything, "load all" and its list of episodes on the
...               subscriptions page, the programme's settings, and the same on a 360 px phone. The Mediathek stand-in
...               answers the query "sendungsuche" with two episodes of "Die Sendung" and lists the whole programme (four
...               on ARD, one on SWR) for the dialog (tests/helpers/fake_search.py). The matching, the numbering and the
...               filters are tested in the unit tests; here the page. Real subscriptions of the test app: every case
...               takes its own away again (for everybody). Episodes of a run are queued, never downloaded (the test
...               app has no worker for them). Pictures: reports/robot/screenshots/.
Library           Collections
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Setup        Open The Search Page
Test Teardown     Finish The Mediathek Case

*** Variables ***
${PROGRAMME}      Die Sendung

*** Keywords ***
Open The Search Page
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Wait Until Element Is Not Visible    id:js-warning
    Use English
    Wait Until Element Is Visible    id:search-options-toggle
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:search-options-summary    sources

Search For A Programme
    Input Text    id:search-query    sendungsuche
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Be Visible    css:#search-group-mediathek-hits .search-subscribe-button
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Attribute Value Should Be    id:search-results    aria-busy    false

Open The Programme Dialog
    [Documentation]    Search, press "Subscribe to programme" of the first hit and wait for the count.
    Search For A Programme
    Click Button    css:#search-group-mediathek-hits li.search-hit .search-subscribe-button
    Wait Until Element Is Visible    id:mt-dialog
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:mt-question    episodes are available

Open The Subscriptions Page
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:subs-mediathek-group    timeout=15s

The Programme Row
    RETURN    xpath=//*[@id='subs-mediathek-list']/li[contains(.,'${PROGRAMME}')]

How Many Programmes Exist
    ${count}=    Execute Async Javascript
    ...    var done = arguments[arguments.length - 1];
    ...    fetch('/api/mediathek', {credentials: 'same-origin'}).then(function (r) { return r.json(); }).then(function (d) { done(d.mediathek.length); });
    RETURN    ${count}

Remove The Programme
    [Documentation]    Take the programme away again, for everybody, so the next case starts without it.
    ${done}=    Execute Async Javascript
    ...    var done = arguments[arguments.length - 1];
    ...    fetch('/api/mediathek', {credentials: 'same-origin'}).then(function (r) { return r.json(); }).then(function (data) {
    ...      var hits = (data.mediathek || []).filter(function (s) { return s.topic === '${PROGRAMME}'; });
    ...      return Promise.all(hits.map(function (s) { return fetch('/api/mediathek/' + s.id + '?everyone=1', {method: 'DELETE', credentials: 'same-origin'}); }));
    ...    }).then(function () { done('ok'); }).catch(function (e) { done('error ' + e); });
    Should Be Equal    ${done}    ok

Finish The Mediathek Case
    Run Keyword And Continue On Failure    Remove The Programme
    Finish The Case

*** Test Cases ***
A Programme Is Counted First Then Subscribed And Listed
    [Documentation]    The dialog says how many episodes there are before anything exists, "Only new" is the default,
    ...    and after Subscribe the row of the hit says so and the programme is on the subscriptions page.
    Open The Programme Dialog
    Element Should Contain    id:mt-title    Subscribe to the programme
    Element Should Contain    id:mt-programme    ${PROGRAMME}
    Element Should Contain    id:mt-question    4 episodes are available right now.
    Element Should Contain    id:mt-mode-all-text    Load all (4)
    Radio Button Should Be Set To    mt-mode    new
    Element Should Contain    id:mt-broadcaster    Only ARD
    Element Should Contain    id:mt-broadcaster    All broadcasters
    # Nothing exists yet: looking is not subscribing.
    ${before}=    How Many Programmes Exist
    Should Be Equal As Integers    ${before}    0
    # The filters are behind a disclosure, with the defaults.
    Click Element    css:#mt-filters summary
    Wait Until Element Is Visible    id:mt-minutes
    Textfield Value Should Be    id:mt-minutes    10
    Checkbox Should Be Selected    id:mt-skip-ad
    Checkbox Should Be Selected    id:mt-skip-sign
    Checkbox Should Be Selected    id:mt-skip-extras
    Capture Page Screenshot    screenshots/desktop-mediathek-subscribe.png
    Click Button    id:mt-submit
    Wait Until Element Is Not Visible    id:mt-dialog
    ${line}=    Set Variable    css:#search-group-mediathek-hits li.search-hit .search-sub-result
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${line}    Subscribing to "${PROGRAMME}".
    Open The Subscriptions Page
    ${row}=    The Programme Row
    Element Should Contain    ${row}    ${PROGRAMME} · ARD
    Element Should Contain    ${row}    quality HD
    Page Should Not Contain Element    css:#subs-mediathek-list .mt-episodes

A Wrong Number Is Refused In The Dialog And Nothing Is Created
    Open The Programme Dialog
    Click Element    css:#mt-filters summary
    Input Text    id:mt-minutes    700
    Click Button    id:mt-submit
    Wait Until Keyword Succeeds    5s    0.2s    Element Text Should Be    id:mt-minutes-error    A number from 0 to 600.
    Element Should Be Visible    id:mt-dialog
    ${count}=    How Many Programmes Exist
    Should Be Equal As Integers    ${count}    0
    Click Button    id:mt-cancel
    Wait Until Element Is Not Visible    id:mt-dialog

Load All Lists The Episodes And The Settings Are Saved
    [Documentation]    "Load all" puts the programme's episodes in; the list on the subscriptions page opens on demand;
    ...    Settings saves the filters and the interval and shows them again.
    Open The Programme Dialog
    Click Element    id:mt-mode-all
    Click Button    id:mt-submit
    Wait Until Element Is Not Visible    id:mt-dialog
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    css:#search-group-mediathek-hits li.search-hit .search-sub-result    little by little
    Open The Subscriptions Page
    ${row}=    The Programme Row
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${row}//details[contains(@class,'mt-episodes')]/summary    Episodes (4)
    Click Element    ${row}//details[contains(@class,'mt-episodes')]/summary
    Wait Until Keyword Succeeds    10s    0.5s    Element Count Should Be    ${row}//details[contains(@class,'mt-episodes')]//li    4
    Element Should Contain    ${row}//details[contains(@class,'mt-episodes')]    Fünfte Folge
    Execute Javascript    document.querySelector('#subs-mediathek-list .mt-episodes').scrollIntoView({block: 'center'})
    Capture Page Screenshot    screenshots/desktop-subscriptions-mediathek.png
    Click Button    ${row}//button[starts-with(@id,'subs-settings-mediathek-')]
    Wait Until Element Is Visible    id:mt-dialog
    Element Should Contain    id:mt-title    Programme settings
    Element Should Not Be Visible    id:mt-mode-all
    Input Text    id:mt-minutes    20
    Input Text    id:mt-words    Interview, Rückblick
    Select From List By Value    id:mt-interval    720
    Capture Page Screenshot    screenshots/desktop-mediathek-settings.png
    Click Button    id:mt-submit
    Wait Until Element Is Not Visible    id:mt-dialog
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    ${row}    The programme settings were saved.
    Reload Page
    Wait Until Element Is Visible    id:subs-mediathek-group    timeout=15s
    Click Button    ${row}//button[starts-with(@id,'subs-settings-mediathek-')]
    Wait Until Element Is Visible    id:mt-dialog
    Textfield Value Should Be    id:mt-minutes    20
    Textfield Value Should Be    id:mt-words    Interview, Rückblick
    List Selection Should Be    id:mt-interval    Every 12 hours
    Click Button    id:mt-cancel
    Wait Until Element Is Not Visible    id:mt-dialog

The Dialog And The Programme Fit A Phone
    [Documentation]    On a 360 px screen the dialog, its choices and the programme on the subscriptions page are all
    ...    there, the buttons are 44 px high and the page does not scroll sideways.
    [Teardown]    Run Keywords    Close The Phone    AND    Finish The Mediathek Case
    Open A Phone    360    740
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Wait Until Element Is Not Visible    id:js-warning
    Open The Programme Dialog
    ${inner}=    Execute Javascript    return window.innerWidth
    Should Be Equal As Integers    ${inner}    360    msg=The phone case does not run at 360 px: ${inner}.
    Page Should Not Scroll Sideways    mediathek dialog    360    strict=${TRUE}
    ${box}=    Bounding Box    id:mt-submit
    Should Be True    ${box}[height] >= 44    msg=Subscribe is only ${box}[height] px high.
    Should Be True    ${box}[x] >= 0 and ${box}[x] + ${box}[width] <= 360    msg=Subscribe runs past the screen: ${box}
    Capture Page Screenshot    screenshots/phone-mediathek-subscribe.png
    Click Button    id:mt-submit
    Wait Until Element Is Not Visible    id:mt-dialog
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:subs-mediathek-group    timeout=15s
    Page Should Not Scroll Sideways    mediathek subscriptions    360    strict=${TRUE}
    Capture Page Screenshot    screenshots/phone-subscriptions-mediathek.png
