*** Settings ***
Documentation     Loading a channel's whole back catalogue (#137): the question with the count, the progress
...               line, Pause / Continue / Cancel, and the phone. The run belongs to the Catalogue Channel, whose
...               list the test app serves without a network. This suite runs last: the videos of a run fail in
...               the test app (nothing is downloaded), and that must not touch the dashboard's cases.
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     The Browser Console Is Clean
Test Setup        Open Subscriptions Page

*** Test Cases ***
The Whole Channel Is Counted And Asked About Before Anything Is Queued
    ${row}=    The Channel Row    Catalogue Channel
    Ask To Load The Whole Channel    Catalogue Channel
    Element Should Contain    ${row}    12 videos are not downloaded yet
    Element Should Contain    ${row}    New videos wait at most until the video that is downloading has finished.
    Element Should Contain    ${row}    Not included: 2 live streams, premieres and Shorts, and 0 videos that are already known.
    Element Should Contain    ${row}    at most 1.0 MB/s
    Element Should Contain    ${row}    about
    Page Should Not Contain Button    ${row}//button[normalize-space(.)='Pause']
    Click Button    ${row}//button[normalize-space(.)='Not now']
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Load whole channel']
    Element Should Not Contain    ${row}    12 videos are not downloaded yet
    Element Should Not Contain    ${row}    Back catalogue:

A Started Run Shows Its Progress And Can Be Paused Continued And Cancelled
    ${row}=    The Channel Row    Catalogue Channel
    Start The Back Catalogue Of    Catalogue Channel
    Element Should Contain    ${row}    Back catalogue: 0 / 12
    Click Button    ${row}//button[normalize-space(.)='Pause']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${row}    · paused
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Continue']
    Page Should Not Contain Button    ${row}//button[normalize-space(.)='Pause']
    Click Button    ${row}//button[normalize-space(.)='Continue']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${row}    · running
    Click Button    ${row}//button[normalize-space(.)='Cancel back catalogue']
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Really cancel?']
    Element Should Contain    ${row}    What is already downloaded stays; waiting videos are removed.
    Click Button    ${row}//button[normalize-space(.)='Really cancel?']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${row}    · cancelled
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Load whole channel']

A Run Cannot Be Started Twice And The Jobs Say Back Catalogue
    ${row}=    The Channel Row    Catalogue Channel
    Start The Back Catalogue Of    Catalogue Channel
    ${admin}=    Admin Device
    ${status}    ${answer}=    Device Asks    ${admin}    GET    /api/subscriptions
    ${ids}=    Evaluate    [s['id'] for s in $answer['subscriptions'] if s['channel_name'] == 'Catalogue Channel']
    ${status}    ${answer}=    Device Asks    ${admin}    POST    /api/subscriptions/${ids}[0]/backcatalog
    Should Be Equal As Integers    ${status}    409    msg=A second run was accepted: ${answer}
    Go To    ${BASE_URL}/dashboard#jobs
    Reload Page
    Wait Until Keyword Succeeds    20s    0.5s    Page Should Contain    Back catalogue
    Go To    ${BASE_URL}/#subscriptions
    Wait Until Element Is Visible    ${row}
    Cancel The Back Catalogue Of    Catalogue Channel

On A Phone The Question And The Run Fit And Their Buttons Are Touch Targets
    [Setup]    Open A Phone    360    740
    [Teardown]    Close The Phone
    Go To    ${BASE_URL}/#subscriptions
    Wait Until Element Is Visible    id:subs-youtube-group
    Ask To Load The Whole Channel    Catalogue Channel
    Page Should Not Scroll Sideways    the back catalogue question    360
    ${row}=    The Channel Row    Catalogue Channel
    ${tall}=    Execute Javascript
    ...    const buttons = [...document.querySelectorAll('#subs-youtube-list li button[data-backcatalog-action]')];
    ...    return buttons.length > 0 && buttons.every((b) => b.getBoundingClientRect().height >= 43.5);
    Should Be True    ${tall}    msg=A back catalogue button is smaller than a touch target.
    Click Button    ${row}//button[normalize-space(.)='Start']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${row}    · running
    Page Should Not Scroll Sideways    the back catalogue run    360
    ${tall}=    Execute Javascript
    ...    const buttons = [...document.querySelectorAll('#subs-youtube-list li button[data-backcatalog-action]')];
    ...    return buttons.length > 0 && buttons.every((b) => b.getBoundingClientRect().height >= 43.5);
    Should Be True    ${tall}    msg=A back catalogue button is smaller than a touch target.
    Cancel The Back Catalogue Of    Catalogue Channel
