*** Settings ***
Resource    resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     The Browser Console Is Clean
Test Setup        Open Dashboard Page

*** Test Cases ***
The Overview Shows The Three States And The Alert Summary
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:status-internet-state    Online
    Element Should Contain    id:status-vpn-state    VPN running
    Element Should Contain    id:status-watchdog-state    Watching
    Element Should Contain    id:dash-alert-counts    Errors
    Element Should Contain    id:dash-alert-counts    unread
    Element Should Not Be Visible    id:dash-vpn

The Jobs Tab Shows Active And Finished Downloads
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:dash-recent-list    Seeder - Seeded Video
    Element Should Contain    id:dash-recent-list    Seeded Magnet (2000)

Finished Downloads Start At Ten And Expand To Fifty
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    Wait Until Keyword Succeeds    15s    0.5s    Finished Rows Equal    10
    Click Button    id:dash-limit
    Wait Until Keyword Succeeds    15s    0.5s    Finished Rows At Least    12
    Click Button    id:dash-limit
    Wait Until Keyword Succeeds    15s    0.5s    Finished Rows Equal    10

A Failed Magnet Job Can Be Retried
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'Seeded Magnet (2000)')]
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Try again']
    Click Button    ${row}//button[normalize-space(.)='Try again']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:dash-active-list    Seeded Magnet (2000)
    ${recent}=    Get Text    id:dash-recent-list
    Should Not Contain    ${recent}    Seeded Magnet (2000)

A Failed Job Can Be Dismissed And Restored
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'Seeder - Seeded Video')]
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Dismiss']
    Click Button    ${row}//button[normalize-space(.)='Dismiss']
    Wait Until Keyword Succeeds    20s    0.5s    Page Should Not Contain    Seeder - Seeded Video
    Click Button    id:dash-show-dismissed
    Wait Until Element Is Visible    ${row}
    Element Should Contain    ${row}    Show again
    Click Button    ${row}//button[normalize-space(.)='Show again']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    ${row}    Dismiss

An Alert Can Be Marked As Read On The Alert Tab
    Click Element    id:dash-tab-alerts
    Wait Until Element Is Visible    id:dash-alerts-view
    ${button}=    Set Variable
    ...    xpath=(//li[contains(@class,'alert-item')]//button[normalize-space(.)='Mark as read'])[1]
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Be Visible    ${button}
    # The row's own id, not the number of buttons: another alert may arrive while this one is
    # acknowledged, and the count would then stay the same or grow (#143 pipeline run).
    ${alert}=    Get Element Attribute    ${button}/ancestor::li[1]    id
    Click Button    ${button}
    Wait Until Keyword Succeeds    10s    0.5s
    ...    Page Should Not Contain Element
    ...    xpath=//li[@id='${alert}']//button[normalize-space(.)='Mark as read']
    Element Should Be Visible    xpath=//li[@id='${alert}']

The High Priority Of A Download Can Be Switched On And Off
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'Switchable Magnet')]
    ${button}=    Set Variable    ${row}//button[contains(@class,'priority-toggle')]
    ${badge}=    Set Variable    ${row}//span[contains(@class,'priority-badge')]
    Wait Until Element Is Visible    ${button}
    Element Attribute Value Should Be    ${button}    aria-pressed    false
    Element Should Not Be Visible    ${badge}
    Click Button    ${button}
    Wait Until Keyword Succeeds    15s    0.5s    Element Attribute Value Should Be    ${button}    aria-pressed    true
    Wait Until Element Is Visible    ${badge}
    Click Button    ${button}
    Wait Until Keyword Succeeds    15s    0.5s    Element Attribute Value Should Be    ${button}    aria-pressed    false
    Wait Until Element Is Not Visible    ${badge}

A Waiting Download Can Be Moved With The Keyboard
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'Queue Magnet')]
    ${handle}=    Set Variable    ${row}//button[contains(@class,'queue-handle')]
    Wait Until Element Is Visible    ${handle}
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    ${row}    Position 2
    Set Focus To Element    ${handle}
    Press Keys    ${handle}    ARROW_UP
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:queue-announcer    Now at position 1
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    ${row}    Position 1
    Set Focus To Element    ${handle}
    Press Keys    ${handle}    ARROW_DOWN
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:queue-announcer    Now at position 2
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    ${row}    Position 2

Only A Waiting Or Running Download Has A Cancel Button
    [Documentation]    #128: finished and failed downloads (the Finished list) have none; every row of the
    ...    Running and waiting list has one.
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:dash-recent-list    Seeder - Seeded Video
    Page Should Not Contain Element    css:#dash-recent-list button[data-action='cancel']
    ${rows}=    Get Element Count    css:#dash-active-list li
    ${buttons}=    Get Element Count    css:#dash-active-list li button[data-action='cancel']
    Should Be True    ${rows} >= 1
    Should Be Equal As Integers    ${rows}    ${buttons}    msg=Every waiting or running download needs a Cancel button.

A Download Is Only Cancelled After The Question Is Answered Yes
    [Documentation]    #128: Cancel asks first (in the row, focus on "No"); "No" changes nothing; "Yes" ends the
    ...    download as cancelled: it leaves the running list and is in the finished list as cancelled (not as
    ...    failed: no reason, no Dismiss), with a way to start it again.
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'Cancel Me Magnet')]
    ${ask}=    Set Variable    ${row}//div[contains(@class,'job-confirm')]
    Wait Until Element Is Visible    ${row}//button[@data-action='cancel']
    Page Should Not Contain Element    ${ask}
    Click Button    ${row}//button[@data-action='cancel']
    Wait Until Element Is Visible    ${ask}
    Element Should Contain    ${ask}    Cancel this download?
    Element Should Not Contain    ${ask}    other users
    Element Should Be Focused    ${ask}//button[@data-action='cancel-no']
    # "No" changes nothing, and the question survives the page's refresh until it is answered.
    Sleep    6s
    Element Should Be Visible    ${ask}
    Element Should Be Focused    ${ask}//button[@data-action='cancel-no']
    Click Button    ${ask}//button[@data-action='cancel-no']
    Wait Until Element Is Not Visible    ${ask}
    Element Should Be Visible    ${row}//button[@data-action='cancel']
    Element Should Not Contain    id:dash-recent-list    Cancel Me Magnet
    # "Yes" cancels.
    Click Button    ${row}//button[@data-action='cancel']
    Wait Until Element Is Visible    ${ask}
    Click Button    ${ask}//button[@data-action='cancel-yes']
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Not Contain    id:dash-active-list    Cancel Me Magnet
    ${done}=    Set Variable    xpath=//ul[@id='dash-recent-list']/li[contains(.,'Cancel Me Magnet')]
    Wait Until Element Is Visible    ${done}
    Element Should Contain    ${done}    cancelled
    Element Should Contain    ${done}    Try again
    Element Should Not Contain    ${done}    Dismiss
    Element Should Not Contain    ${done}    No reason reported
    ${class}=    Get Element Attribute    ${done}    class
    Should Contain    ${class}    job-cancelled
    Should Not Contain    ${class}    job-failed
    Page Should Not Contain Element    ${done}//button[@data-action='cancel']

The Question For A Shared Download Says That Others Lose It Too
    [Documentation]    #128 (owner decision): a download several accounts own is cancelled for all of them, and the
    ...    question says so. Answering "No" leaves it running.
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'Shared Magnet')]
    ${ask}=    Set Variable    ${row}//div[contains(@class,'job-confirm')]
    Wait Until Element Is Visible    ${row}//button[@data-action='cancel']
    Click Button    ${row}//button[@data-action='cancel']
    Wait Until Element Is Visible    ${ask}
    Element Should Contain    ${ask}    other users
    Click Button    ${ask}//button[@data-action='cancel-no']
    Wait Until Element Is Not Visible    ${ask}
    Element Should Not Contain    id:dash-recent-list    Shared Magnet

The Alert Strip Marks Everything As Read
    Wait Until Element Is Visible    id:alert-strip-ack
    Click Button    id:alert-strip-ack
    Wait Until Element Is Not Visible    id:alert-strip

The Overview Shows The Storage Bar And Its Legend
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:dash-storage-legend    Free:
    Element Should Contain    id:dash-storage-legend    Movie
    Element Should Be Visible    id:dash-storage-bar

The Vpn Tab Shows The State And History
    Click Element    id:dash-tab-vpn
    Wait Until Element Is Visible    id:dash-vpn
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:dash-vpn-now    VPN running
    Element Should Contain    id:dash-vpn-list    VPN running
    Element Should Not Be Visible    id:dash-storage
    Element Should Not Be Visible    id:dash-deploy


The Dashboard Entry Opens The Overview And The Jobs Tab Lists Downloads
    [Documentation]    From the input page the Dashboard entry opens /dashboard on the overview: its group is
    ...    the current one and open, the internet state is filled in; the Jobs tab sets #jobs and lists
    ...    downloads.
    [Tags]    c43
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:form
    Click Element    id:nav-dashboard
    Wait Until Element Is Visible    id:dashboard
    ${url}=    Get Location
    Should Match Regexp    ${url}    /dashboard$
    ${cls}=    Get Element Attribute    id:nav-dashboard    class
    Should Contain    ${cls}    nav-group-current
    Element Attribute Value Should Be    id:nav-dashboard-toggle    aria-expanded    true
    Element Attribute Value Should Be    id:dash-tab-overview    aria-current    page
    Wait Until Keyword Succeeds    15s    0.5s    The Element Has Text    id:status-internet-state
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    ${url}=    Get Location
    Should Match Regexp    ${url}    /dashboard\#jobs$
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Be Visible
    ...    css:#dash-recent-list li, #dash-active-list li

*** Keywords ***
The Element Has Text
    [Arguments]    ${locator}
    ${text}=    Get Text    ${locator}
    Should Not Be Empty    ${text}    msg=${locator} is empty.

Finished Rows Equal
    [Arguments]    ${expected}
    ${rows}=    Get Element Count    xpath=//*[@id='dash-recent-list']/li
    Should Be Equal As Integers    ${rows}    ${expected}

Finished Rows At Least
    [Arguments]    ${expected}
    ${rows}=    Get Element Count    xpath=//*[@id='dash-recent-list']/li
    Should Be True    ${rows} >= ${expected}
