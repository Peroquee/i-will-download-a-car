*** Settings ***
Documentation     The episodes of a season, grouped in the search (#149). The Mediathek stand-in answers the query
...               "staffelsuche" with four episodes of one series (one of them in two releases), a season pack and a
...               film (tests/helpers/fake_search.py). The recognition itself is tested in the unit tests; here the page:
...               the group, its header, collapse, "select the season", the dialog and the queued jobs, the keyboard and
...               a phone.
Library           Collections
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Setup        Open The Search Page
Test Teardown     The Browser Console Is Clean

*** Keywords ***
Open The Search Page
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Wait Until Element Is Not Visible    id:js-warning
    Use English
    Wait Until Element Is Visible    id:search-options-toggle
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:search-options-summary    sources

The Group's Rows
    [Documentation]    The titles of the hits inside the season group, in the order shown.
    ${titles}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('.search-season .search-hit-title')).map(function (n) { return n.textContent; });
    RETURN    ${titles}

*** Test Cases ***
The Episodes Of A Season Form One Group With A Header And Sorted Rows
    [Documentation]    One group for "Die Serie, Season 1" with 4 episodes and a pack; the film stays a plain row at its
    ...    place (first); the pack is on top, the episodes follow by number, the two releases of episode 2 side by side.
    Search For A Season
    Element Count Should Be    css:.search-season    1
    Element Text Should Be    css:.search-season-name    Series Die Serie · Season 1 · 4 episodes · pack
    Element Should Be Visible    css:.search-season-pack-head
    Element Text Should Be    css:.search-season-pack-head    Complete season
    ${titles}=    The Group's Rows
    ${expected}=    Create List
    ...    Die Serie S01 Komplett
    ...    Die Serie S01E01 HD
    ...    Die Serie S01E02 HD
    ...    Die Serie S01E02 Untertitel
    ...    Die Serie S01E03 HD
    ...    Die Serie S01E04 HD
    Should Be Equal    ${titles}    ${expected}
    # the film is the first row of the source, outside the group
    ${first}=    Get Text    xpath=(//*[@id='search-group-mediathek-hits']/li)[1]
    Should Contain    ${first}    Ein Film ohne Folge
    ${rows}=    Get Element Count    xpath=//*[@id='search-group-mediathek-hits']/li
    Should Be Equal As Integers    ${rows}    2

The Group Closes And Opens Like A Section And Keeps Its Selection
    Search For A Season
    Click Element    css:.search-season-head .search-hit-select
    Wait Until Keyword Succeeds    5s    0.5s    Element Text Should Be    id:search-selection-count    4 selected
    Element Attribute Value Should Be    css:.search-season-toggle    aria-expanded    true
    Click Button    css:.search-season-toggle
    Wait For The Collapse
    Element Attribute Value Should Be    css:.search-season-toggle    aria-expanded    false
    Element Should Not Be Visible    css:.search-season-body
    Element Text Should Be    id:search-selection-count    4 selected
    Click Button    css:.search-season-toggle
    Wait For The Collapse
    Element Should Be Visible    css:.search-season-body
    Element Attribute Value Should Be    css:.search-season-toggle    aria-expanded    true

The Group Works With The Keyboard
    [Documentation]    The toggle is a real button (Enter and Space), the group's box a real checkbox (Space).
    Search For A Season
    Set Focus To Element    css:.search-season-toggle
    Press Keys    None    ENTER
    Wait For The Collapse
    Element Attribute Value Should Be    css:.search-season-toggle    aria-expanded    false
    Press Keys    None    SPACE
    Wait For The Collapse
    Element Attribute Value Should Be    css:.search-season-toggle    aria-expanded    true
    Set Focus To Element    css:.search-season-select
    Press Keys    None    SPACE
    Wait Until Keyword Succeeds    5s    0.5s    Element Text Should Be    id:search-selection-count    4 selected
    Checkbox Should Be Selected    css:.search-season-select
    Press Keys    None    SPACE
    Wait Until Keyword Succeeds    5s    0.5s    Element Text Should Be    id:search-selection-count    0 selected
    ${label}=    Get Element Attribute    css:.search-season-select    aria-label
    Should Be Equal    ${label}    Select all episodes of Die Serie, season 1

Selecting The Season Takes One Release Per Episode And Queues Them With Their Numbers
    [Documentation]    The box picks episodes 1 to 4 (the first release of episode 2, never the pack); the dialog opens with the
    ...    series and the season filled in from the recognition, so the episodes need no numbering, and four jobs follow.
    # The shared app keeps the jobs of earlier suites (10_search queues "Die Serie S01E04..E06" too): look only at new ones.
    ${known}=    Jobs Of The Browser Session
    ${known_ids}=    Evaluate    [j['id'] for j in $known]
    Search For A Season
    Click Element    css:.search-season-head .search-hit-select
    Wait Until Keyword Succeeds    5s    0.5s    Element Text Should Be    id:search-selection-count    4 selected
    Checkbox Should Not Be Selected    css:.search-season-packs .search-select
    ${pack_box}=    Get Element Count    css:.search-season-packs .search-select:checked
    Should Be Equal As Integers    ${pack_box}    0
    Open The Download Dialog With    id:search-float-download
    Select From List By Value    id:sd0-target    series
    Wait Until Element Is Visible    id:sd0-apply
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:search-bulk-result    4 queued
    The Dialog Is Gone
    ${jobs}=    Jobs Of The Browser Session
    ${labels}=    Evaluate    sorted(j['label'] for j in $jobs if j['id'] not in ${known_ids} and j['type'] == 'direct')
    ${expected}=    Create List
    ...    Direct - Die Serie S01E01
    ...    Direct - Die Serie S01E02
    ...    Direct - Die Serie S01E03
    ...    Direct - Die Serie S01E04
    Should Be Equal    ${labels}    ${expected}    msg=The four episodes carry the wrong labels.

A Single Release Can Still Be Picked And The Box Shows A Mixed State
    Search For A Season
    Click Element    xpath=//li[contains(@class,'search-hit')][contains(.,'S01E02 Untertitel')]//label[contains(@class,'search-hit-select')]
    Wait Until Keyword Succeeds    5s    0.5s    Element Text Should Be    id:search-selection-count    1 selected
    ${state}=    Execute Javascript    return document.querySelector('.search-season-select').indeterminate;
    Should Be True    ${state}
    Checkbox Should Not Be Selected    css:.search-season-select

On A Phone The Group Fits And Does Not Scroll Sideways
    [Documentation]    360 px: the box, the header text (it wraps) and the rows stay inside the screen.
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Open The Search Page
    Search For A Season
    ${box}=    Bounding Box    css:.search-season-head .search-hit-select
    ${toggle}=    Bounding Box    css:.search-season-toggle
    Should Be True    ${box}[x] + ${box}[width] <= ${toggle}[x] + 1    msg=The box overlaps the header text: ${box} ${toggle}
    Should Be True    ${toggle}[x] + ${toggle}[width] <= 360    msg=The header runs past the screen: ${toggle}
    Should Be True    ${toggle}[height] >= 44    msg=The header is not a touch target: ${toggle}
    Page Should Not Scroll Sideways    The season group    360    strict=${TRUE}
    Click Button    css:.search-season-toggle
    Wait For The Collapse
    Page Should Not Scroll Sideways    The closed season group    360    strict=${TRUE}
