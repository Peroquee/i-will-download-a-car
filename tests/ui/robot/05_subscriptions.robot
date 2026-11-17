*** Settings ***
Resource    resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     The Browser Console Is Clean
Test Setup        Open Subscriptions Page

*** Test Cases ***
The Subscriptions Are Grouped And Show Their Followers
    Wait Until Element Is Visible    id:subs-youtube-group
    Element Should Contain    id:subs-youtube-list    Seeded Channel
    Element Should Contain    id:subs-youtube-list    Blender Foundation
    Element Should Contain    id:subs-youtube-list    Followed by:
    Element Should Contain    id:subs-youtube-list    alice
    Wait Until Element Is Visible    id:subs-podcast-group
    Element Should Contain    id:subs-podcast-list    Seeded Podcast

Checking A Podcast Now Is Reported In Its Row
    ${row}=    Set Variable    xpath=(//li[contains(@class,'job')][contains(.,'Seeded Podcast')])[1]
    Wait Until Element Is Visible    ${row}
    Click Button    ${row}//button[normalize-space(.)='Check now']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${row}    Checked:

Removing A Subscription Takes Two Clicks
    ${rows}=    Get Element Count    xpath=//li[contains(@class,'job')][contains(.,'Seeded Podcast')]
    Should Be True    ${rows} >= 1
    ${row}=    Set Variable    xpath=(//li[contains(@class,'job')][contains(.,'Seeded Podcast')])[1]
    Click Button    ${row}//button[normalize-space(.)='Remove']
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Really remove?']
    Click Button    ${row}//button[normalize-space(.)='Really remove?']
    Wait Until Keyword Succeeds    20s    0.5s    Subscription Rows Decrease    ${rows}

Removing For Everyone Takes Two Clicks
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'Removable Channel')]
    Wait Until Element Is Visible    ${row}
    Click Button    ${row}//button[normalize-space(.)='Remove for everyone']
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Really remove for everyone?']
    Click Button    ${row}//button[normalize-space(.)='Really remove for everyone?']
    Wait Until Keyword Succeeds    20s    0.5s    Page Should Not Contain    Removable Channel

A Subscription Shows Its Logo As A Circle Left Of The Name
    Wait Until Keyword Succeeds    15s    0.5s    The Subscription Logo Is Loaded
    ${look}=    Execute Javascript
    ...    const img = document.querySelector('#subs-youtube-list img.sub-logo');
    ...    const name = img.closest('li').querySelector('.job-name');
    ...    const style = getComputedStyle(img);
    ...    return { radius: style.borderRadius, fit: style.objectFit,
    ...             left: img.getBoundingClientRect().left,
    ...             nameLeft: name.getBoundingClientRect().left,
    ...             height: img.getBoundingClientRect().height };
    Should Be Equal    ${look}[radius]    50%
    Should Be Equal    ${look}[fit]    cover
    Should Be True    ${look}[left] < ${look}[nameLeft]    msg=The logo is not left of the name.
    Should Be True    ${look}[height] >= 60    msg=The logo is too small for the row.

Without A Logo The First Letter Sits In The Same Circle
    ${row}=    The Settings Channel Row
    ${circle}=    Set Variable    ${row}//span[contains(@class,'sub-logo-fallback')]
    Wait Until Element Is Visible    ${circle}
    ${letter}=    Get Text    ${circle}
    Should Be Equal    ${letter}    S    msg=The fallback circle does not show the first letter.

The Subscription Rows Do Not Scroll Sideways On A Phone
    [Setup]    Open A Phone    360    740
    [Teardown]    Close The Phone
    Go To    ${BASE_URL}/#subscriptions
    Wait Until Element Is Visible    id:subs-youtube-group
    Wait Until Keyword Succeeds    15s    0.5s    The Subscription Logo Is Loaded
    Page Should Not Scroll Sideways    the subscriptions    360

*** Keywords ***
The Subscription Logo Is Loaded
    ${loaded}=    Execute Javascript
    ...    const img = document.querySelector('#subs-youtube-list img.sub-logo');
    ...    return !!img && img.complete && img.naturalWidth > 0;
    Should Be True    ${loaded}
