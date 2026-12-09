*** Settings ***
Resource    resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     The Browser Console Is Clean
Test Setup        Open Input Page

*** Test Cases ***
The Vpn Indicator Shows The Running State
    Wait Until Keyword Succeeds    15s    0.5s    The Vpn Indicator Is Ok
    ${label}=    Get Element Attribute    id:vpn-indicator    aria-label
    Should Contain    ${label}    VPN running
    Element Should Not Be Visible    id:vpn
    ${size}=    Get Element Size    id:vpn-indicator
    Should Be True    ${size}[0] >= 32
    Should Be True    ${size}[1] >= 32

The Vpn Tab Shows The Current State
    Click Element    id:vpn-indicator
    Wait Until Element Is Visible    id:dashboard
    Wait Until Element Is Visible    id:dash-vpn
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:dash-vpn-now    VPN running
    Element Attribute Value Should Be    id:dash-tab-vpn    aria-current    page

The Vpn Bar Opens The Vpn Part From The Dashboard
    [Documentation]    On the dashboard the VPN bar goes to #vpn and scrolls the part into view.
    [Tags]    c43
    Open Dashboard Page
    Click Element    id:vpn-indicator
    Wait Until Element Is Visible    id:dash-vpn
    ${url}=    Get Location
    Should Match Regexp    ${url}    /dashboard\#vpn$
    Wait Until Keyword Succeeds    5s    0.2s    Vpn Part Is In View
    ${now}=    Get Text    id:dash-vpn-now
    Should Not Be Empty    ${now}
    Element Attribute Value Should Be    id:dash-tab-vpn    aria-current    page

The Vpn Bar Works From The Input Page Too
    [Tags]    c43
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:form
    Click Element    id:vpn-indicator
    Wait Until Element Is Visible    id:dash-vpn
    ${url}=    Get Location
    Should Match Regexp    ${url}    /dashboard\#vpn$

*** Keywords ***
Vpn Part Is In View
    ${inside}=    Element Is In Viewport    id:dash-vpn
    Should Be True    ${inside}    msg=The VPN part is not in the visible part of the page.

The Vpn Indicator Is Ok
    ${cls}=    Get Element Attribute    id:vpn-indicator    class
    Should Contain    ${cls}    vpn-ok
