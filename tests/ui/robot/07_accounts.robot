*** Settings ***
Resource    resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     The Browser Console Is Clean
Test Setup        Open Settings Users Page

*** Test Cases ***
The Accounts Page Lists The Admin And The Seeded User
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:accounts-list    alice
    Element Should Contain    id:accounts-list    boss

A User Can Be Created
    Input Text    id:accounts-name    carol
    Input Password    id:accounts-password    a long carol password
    Select From List By Value    id:accounts-role    user
    Click Button    id:accounts-add
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:accounts-result    Account "carol" created.
    Wait Until Element Is Visible    xpath=//li[contains(@class,'job')][contains(.,'carol')]

The Admin Makes An Account On The Settings Page
    [Documentation]    #44: the Settings entry opens /settings on the account tab (its group is the current one
    ...    and open); the Users tab lists the accounts and the form makes one more, with the result
    ...    named in the page.
    [Tags]    c43
    Go To    ${BASE_URL}/
    Wait Until Element Is Visible    id:form
    Click Element    id:nav-settings
    Wait Until Element Is Visible    id:settings
    ${url}=    Get Location
    Should Match Regexp    ${url}    /settings$
    ${cls}=    Get Element Attribute    id:nav-settings    class
    Should Contain    ${cls}    nav-group-current
    Element Attribute Value Should Be    id:nav-settings-toggle    aria-expanded    true
    Element Attribute Value Should Be    id:settings-tab-account    aria-current    page
    Click Element    id:settings-tab-users
    Wait Until Element Is Visible    id:settings-users
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:accounts-list    boss
    ${before}=    Get Element Count    css:#accounts-list li
    Input Text    id:accounts-name    dana
    Input Password    id:accounts-password    a long dana password
    Select From List By Value    id:accounts-role    user
    Click Button    id:accounts-add
    Wait Until Keyword Succeeds    10s    0.5s    Element Text Should Be    id:accounts-result    Account "dana" created.
    Wait Until Keyword Succeeds    15s    0.5s    Account Rows Are    ${before + 1}
    Element Should Contain    id:accounts-list    dana

A Role Can Be Changed
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'carol')]
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Make administrator']
    Click Button    ${row}//button[normalize-space(.)='Make administrator']
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    ${row}    Administrator
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Make user']
    Click Button    ${row}//button[normalize-space(.)='Make user']
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    ${row}    User

An Account Can Be Disabled And Enabled
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'carol')]
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Disable']
    Click Button    ${row}//button[normalize-space(.)='Disable']
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    ${row}    disabled
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Enable']
    Click Button    ${row}//button[normalize-space(.)='Enable']
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Not Contain    ${row}    disabled

A Password Can Be Reset
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'carol')]
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Set password']
    Click Button    ${row}//button[normalize-space(.)='Set password']
    Wait Until Element Is Visible    ${row}//input[@type='password']
    Input Password    ${row}//input[@type='password']    a long carol password two
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Save password']
    Click Button    ${row}//button[normalize-space(.)='Save password']
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    ${row}    The password is set

An Account Can Be Deleted
    ${row}=    Set Variable    xpath=//li[contains(@class,'job')][contains(.,'carol')]
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Delete']
    Click Button    ${row}//button[normalize-space(.)='Delete']
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Really delete?']
    Wait Until Element Is Visible    ${row}//button[normalize-space(.)='Really delete?']
    Click Button    ${row}//button[normalize-space(.)='Really delete?']
    Wait Until Keyword Succeeds    10s    0.5s    Page Should Not Contain    carol

A User Sees Fewer Tabs And No Admin Parts
    Log Out
    Sign In As    alice    ${ADMIN_PASSWORD}
    Wait Until Element Is Visible    id:nav-settings
    Click Element    id:nav-settings
    Wait Until Element Is Visible    id:settings-account
    Element Should Not Be Visible    id:settings-tab-users
    Element Should Not Be Visible    id:settings-tab-experimental
    Open Dashboard Page
    Element Should Not Be Visible    id:dash-tab-alerts
    Click Element    id:dash-tab-vpn
    Wait Until Element Is Visible    id:dash-vpn
    Element Should Not Be Visible    id:dash-storage
    Element Should Not Be Visible    id:dash-vpn-list
    Log Out


The Smart Mode Toggle Persists
    Click Element    id:settings-tab-experimental
    Wait Until Element Is Visible    id:sd-mode
    Select From List By Value    id:sd-mode    fixed
    Click Button    id:sd-smart-save
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:sd-smart-result    Smart mode was saved.
    Reload Page
    Wait Until Element Is Visible    id:sd-mode
    Wait Until Keyword Succeeds    10s    0.5s    List Selection Should Be    id:sd-mode    Fixed: interval and check time
    ${value}=    Get Selected List Value    id:sd-mode
    Should Be Equal    ${value}    fixed
    Select From List By Value    id:sd-mode    smart
    Click Button    id:sd-smart-save
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:sd-smart-result    Smart mode was saved.


The Experimental Source Switch Persists
    Click Element    id:settings-tab-experimental
    Wait Until Element Is Visible    id:settings-source-off
    ${before}=    Run Keyword And Return Status    Checkbox Should Be Selected    id:settings-source-off
    Click Element    id:settings-source-off
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:settings-experimental-status    The source was switched.
    Reload Page
    Wait Until Element Is Visible    id:settings-source-off
    ${after}=    Run Keyword And Return Status    Checkbox Should Be Selected    id:settings-source-off
    Should Not Be Equal    ${before}    ${after}
    Click Element    id:settings-source-off
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:settings-experimental-status    The source was switched.

*** Keywords ***
Account Rows Are
    [Arguments]    ${expected}
    ${rows}=    Get Element Count    css:#accounts-list li
    Should Be Equal As Integers    ${rows}    ${expected}
