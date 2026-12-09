*** Settings ***
Resource    resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     The Browser Console Is Clean
Test Setup        Open Input Page

*** Test Cases ***
The Navigation Opens Every Page
    Click Element    id:nav-dashboard
    Wait Until Element Is Visible    id:dashboard
    Location Should Contain    /dashboard
    Element Attribute Value Should Be    id:dash-tab-overview    aria-current    page
    Element Attribute Value Should Be    id:nav-dashboard-toggle    aria-expanded    true
    Click Element    id:nav-subs
    Wait Until Element Is Visible    id:subscriptions
    Element Attribute Value Should Be    id:nav-subs    aria-current    page
    Click Element    id:nav-settings
    Wait Until Element Is Visible    id:settings
    Location Should Contain    /settings
    Element Attribute Value Should Be    id:settings-tab-account    aria-current    page
    Element Attribute Value Should Be    id:nav-settings-toggle    aria-expanded    true
    Click Element    id:nav-input
    Wait Until Element Is Visible    id:form

The Navigation Reads In Order
    [Documentation]    The sidebar lists Search, Input, Dashboard, Subscriptions, Settings and How to, in this
    ...    order, and the current page is marked for assistive technology.
    [Tags]    c43
    ${texts}=    Texts Of Visible Elements
    ...    css:#topnav > a, #topnav > .nav-group > .nav-group-head > a, #topnav > button
    Should Be Equal    ${texts}    ${{ ["Search", "Input", "Dashboard", "Subscriptions", "Settings", "How to"] }}
    Element Attribute Value Should Be    id:nav-input    aria-current    page
    Go To    ${BASE_URL}/
    Wait Until Element Is Visible    id:search-form
    Element Attribute Value Should Be    id:nav-search    aria-current    page
    ${current}=    Get Element Attribute    id:nav-input    aria-current
    Should Be Equal As Strings    ${current}    None

The Start Page Is The Search And The Input Lives At /input
    [Documentation]    `/` opens the search, `/input` the form for a pasted link, `/#subscriptions` the list; the
    ...    old input links on `/` (#download) still open the form (#160).
    [Tags]    c43
    Go To    ${BASE_URL}/
    Wait Until Element Is Visible    id:search-form
    Element Should Not Be Visible    id:form
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:form
    Element Should Not Be Visible    id:search-form
    Location Should Contain    /input
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Element Is Visible    id:subscriptions
    Element Attribute Value Should Be    id:nav-subs    aria-current    page
    Go To    ${BASE_URL}/#download
    Reload Page
    Wait Until Element Is Visible    id:form
    Click Element    id:nav-search
    Wait Until Element Is Visible    id:search-form
    ${where}=    Get Location
    Should Not Contain    ${where}    /input

The Navigation Groups Expand And Collapse
    [Documentation]    A group starts collapsed on the input page, the toggle opens and closes it and says so in
    ...    aria-expanded; the link opens the page and leaves its group open.
    [Tags]    c43
    Element Should Not Be Visible    id:nav-dashboard-sub
    Element Attribute Value Should Be    id:nav-dashboard-toggle    aria-expanded    false
    Click Element    id:nav-dashboard-toggle
    Wait Until Element Is Visible    id:nav-dashboard-sub
    Element Attribute Value Should Be    id:nav-dashboard-toggle    aria-expanded    true
    Click Element    id:nav-dashboard-toggle
    Wait Until Element Is Not Visible    id:nav-dashboard-sub
    Element Attribute Value Should Be    id:nav-dashboard-toggle    aria-expanded    false
    Click Element    id:nav-dashboard
    Wait Until Element Is Visible    id:dashboard
    Location Should Contain    /dashboard
    Wait Until Element Is Visible    id:nav-dashboard-sub
    Element Attribute Value Should Be    id:nav-dashboard-toggle    aria-expanded    true
    Element Attribute Value Should Be    id:dash-tab-overview    aria-current    page
    # Closing the group while on its page works as well, and the link opens it again.
    Click Element    id:nav-dashboard-toggle
    Wait Until Element Is Not Visible    id:nav-dashboard-sub
    Click Element    id:nav-dashboard
    Wait Until Element Is Visible    id:nav-dashboard-sub

A Deep Link Expands Its Group
    [Tags]    c43
    Go To    ${BASE_URL}/dashboard#jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    Wait Until Element Is Visible    id:nav-dashboard-sub
    Element Attribute Value Should Be    id:nav-dashboard-toggle    aria-expanded    true
    Element Attribute Value Should Be    id:dash-tab-jobs    aria-current    page
    Go To    ${BASE_URL}/settings#experimental
    Wait Until Element Is Visible    id:settings-experimental
    Wait Until Element Is Visible    id:nav-settings-sub
    Element Attribute Value Should Be    id:nav-settings-toggle    aria-expanded    true
    Element Attribute Value Should Be    id:settings-tab-experimental    aria-current    page
    Page Should Not Contain Element    id:dash-tabs
    Page Should Not Contain Element    id:settings-tabs

The In-page Tab Rows Are Gone
    Page Should Not Contain Element    id:dash-tabs
    Page Should Not Contain Element    id:settings-tabs

The VPN Indicator Opens The VPN Section
    Click Element    id:vpn-indicator
    Wait Until Element Is Visible    id:dashboard
    Location Should Contain    /dashboard
    ${url}=    Get Location
    Should Contain    ${url}    /dashboard#vpn
    Wait Until Element Is Visible    id:dash-vpn
    ${text}=    Get Text    id:dash-vpn-now
    Should Not Be Empty    ${text}
    Element Attribute Value Should Be    id:dash-tab-vpn    aria-current    page

The How To Guide Opens And Closes
    Click Element    id:howto-open
    Wait Until Element Is Visible    id:howto
    Element Should Be Visible    id:howto-title
    Click Button    id:howto-close
    Wait Until Element Is Not Visible    id:howto

The Language Switch Changes The Interface And Survives A Reload
    ${before}=    Get Text    id:nav-input
    Click Element    id:lang
    Wait Until Keyword Succeeds    5s    0.2s    Language Differs    ${before}
    ${after}=    Get Text    id:nav-input
    Reload Page
    Wait Until Element Is Visible    id:nav-input
    Element Should Contain    id:nav-input    ${after}
    Click Element    id:lang
    Wait Until Keyword Succeeds    5s    0.2s    Element Should Contain    id:nav-input    ${before}

Every Page Shows Its Headline
    Assert Page Headline    input-title    Input
    Click Element    id:nav-dashboard
    Assert Page Headline    dashboard-title    Dashboard
    Click Element    id:nav-subs
    Assert Page Headline    subs-title    Subscriptions
    Click Element    id:nav-settings
    Assert Page Headline    settings-title    Settings


The Settings Sub-pages Are Deep Links
    Click Element    id:nav-settings
    Wait Until Element Is Visible    id:settings-account
    Element Attribute Value Should Be    id:settings-tab-account    aria-current    page
    Click Element    id:settings-tab-users
    Wait Until Element Is Visible    id:settings-users
    Location Should Contain    /settings#users
    Element Attribute Value Should Be    id:settings-tab-users    aria-current    page
    Click Element    id:settings-tab-subscriptions
    Wait Until Element Is Visible    id:settings-subscriptions
    Location Should Contain    /settings#subscriptions
    Element Attribute Value Should Be    id:settings-tab-subscriptions    aria-current    page
    Click Element    id:settings-tab-sources
    Wait Until Element Is Visible    id:settings-sources
    Element Attribute Value Should Be    id:settings-tab-sources    aria-current    page
    Click Element    id:settings-tab-experimental
    Wait Until Element Is Visible    id:settings-experimental
    Element Attribute Value Should Be    id:settings-tab-experimental    aria-current    page


The Old Accounts Link Opens The Users Tab
    Go To    ${BASE_URL}/accounts
    Wait Until Element Is Visible    id:settings-users
    ${cls}=    Get Element Attribute    id:nav-settings    class
    Should Contain    ${cls}    nav-group-current
    Element Attribute Value Should Be    id:settings-tab-users    aria-current    page


The Interval Inputs Match The Text Inputs
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:link
    ${text}=    Execute JavaScript    return getComputedStyle(document.getElementById('link')).height + '|' + getComputedStyle(document.getElementById('link')).backgroundColor
    Click Element    id:nav-settings
    Click Element    id:settings-tab-subscriptions
    Select From List By Value    id:sd-channel-interval    custom
    ${number}=    Execute JavaScript    return getComputedStyle(document.getElementById('sd-channel-minutes')).height + '|' + getComputedStyle(document.getElementById('sd-channel-minutes')).backgroundColor
    Should Be Equal    ${number}    ${text}

The Desktop Sidebar Stays At The Left Edge
    ${logo_x}=    Execute JavaScript    return document.querySelector('.logo').getBoundingClientRect().left
    Should Be True    ${logo_x} < 60
    ${nav_x}=    Execute JavaScript    return document.querySelector('#topnav').getBoundingClientRect().left
    Should Be True    ${nav_x} < 60

A Phone Layout Does Not Scroll Sideways
    Set Window Size    390    900
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:form
    Element Should Be Visible    id:menu-open
    ${menu}=    Get Element Size    id:menu-open
    Should Be True    ${menu}[1] >= 44
    Click Element    id:menu-open
    Wait Until Element Is Visible    id:nav-input
    ${fits}=    Execute JavaScript    return document.documentElement.scrollWidth <= window.innerWidth + 1
    Should Be True    ${fits}
    ${size}=    Get Element Size    id:nav-input
    Should Be True    ${size}[1] >= 44
    Click Element    id:nav-dashboard
    Wait Until Element Is Visible    id:dashboard
    Element Should Not Be Visible    id:topnav
    Element Attribute Value Should Be    id:menu-open    aria-expanded    false
    Set Window Size    1280    900

The Navigation Shows Search And The Page Sets Aria Current
    [Documentation]    #96: the entry reads "Search", opens the search (`/`, #160) and is the current page there; the result
    ...    list is not busy while nothing is searched.
    [Tags]    c43
    Element Text Should Be    id:nav-search    Search
    Click Element    id:nav-search
    Wait Until Element Is Visible    id:search
    ${where}=    Get Location
    Should Be Equal    ${where.rstrip('/')}    ${BASE_URL}
    Element Attribute Value Should Be    id:nav-search    aria-current    page
    Element Attribute Value Should Be    id:search-results    aria-busy    false

The Subscriptions Page Is For Managing And The How To Guide Closes With Escape
    [Documentation]    The Subscriptions entry scrolls to the list, which has no form, no downloads line and no
    ...    input; it is the current page; the Input entry brings the form back; Esc closes the guide.
    [Tags]    c43
    Click Element    id:nav-subs
    Wait Until Element Is Visible    id:subscriptions
    ${url}=    Get Location
    Should Match Regexp    ${url}    /\#subscriptions$
    Wait Until Keyword Succeeds    5s    0.2s    Element Should Be In Viewport    id:subscriptions
    Element Should Not Be Visible    id:form
    Element Should Not Be Visible    id:jobs-mini
    Page Should Not Contain Element    css:#subscriptions input
    Element Attribute Value Should Be    id:nav-subs    aria-current    page
    Click Element    id:nav-input
    Wait Until Element Is Visible    id:form
    Element Should Not Be Visible    id:subscriptions
    Click Element    id:nav-subs
    Wait Until Element Is Visible    id:subscriptions
    Click Element    id:howto-open
    Wait Until Element Is Visible    id:howto
    Press Keys    NONE    ESCAPE
    Wait Until Element Is Not Visible    id:howto

*** Keywords ***
Element Should Be In Viewport
    [Arguments]    ${locator}
    ${inside}=    Element Is In Viewport    ${locator}
    Should Be True    ${inside}    msg=${locator} is not in the visible part of the page.
