*** Settings ***
Resource    resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Setup        Open Search Page

*** Keywords ***
Open Search Page
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Wait Until Element Is Not Visible    id:js-warning
    Use English
    # The sources sit in a panel that is closed at first (#104); the summary says when they are loaded.
    Wait Until Element Is Visible    id:search-options-toggle
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:search-options-summary    sources

Open The Search Options
    ${state}=    Get Element Attribute    id:search-options-toggle    aria-expanded
    IF    '${state}' != 'true'    Click Button    id:search-options-toggle
    Wait Until Element Is Visible    xpath=//div[@id='search-sources']//input[@type='checkbox']

Search For Bunny
    Input Text    id:search-query    bunny
    Press Keys    id:search-query    ENTER
    Wait Until Keyword Succeeds    20s    0.5s    Search Shows Three Hits

Search Shows Three Hits
    ${count}=    Get Element Count    xpath=//li[contains(@class,'search-hit')]
    Should Be Equal As Integers    ${count}    3

Group Should Hold Hits
    [Arguments]    ${source}    ${count}
    ${found}=    Get Element Count    xpath=//*[@id='search-group-${source}-hits']/li
    Should Be Equal As Integers    ${found}    ${count}

Search Shows Three Mediathek Hits
    ${count}=    Get Element Count    xpath=//li[contains(@class,'search-hit')]
    Should Be Equal As Integers    ${count}    3
    Element Should Contain    id:search-results    Das Finale

Episode Field Of A Hit Should Be
    [Arguments]    ${title}    ${number}
    ${row}=    The Row Of A Hit    ${title}
    Textfield Value Should Be    ${row}//div[contains(@class,'search-hit-editor')]//input[@type='text'][3]    ${number}

The Row Of A Hit
    [Arguments]    ${title}
    ${row}=    Set Variable
    ...    xpath=//li[contains(@class,'search-hit')][contains(.,'${title}')]
    RETURN    ${row}

*** Test Cases ***
The Search Shows Three Hits And Warns About The Failing Source
    Search For Bunny
    Element Should Contain    id:search-status    hits
    Element Should Contain    id:search-results    <img src=x onerror=alert(1)>
    Element Should Not Contain    id:search-results    Licence
    Element Text Should Be    id:search-group-archive-count    3
    Element Should Contain    id:search-group-slow-warning    Slow
    ${images}=    Get Element Count    xpath=//*[@id='search-results']//img
    Should Be Equal As Integers    ${images}    0

A Hit On A Disallowed Host Has No Link
    Search For Bunny
    ${row}=    The Row Of A Hit    Blender Open Movie
    ${links}=    Get Element Count    ${row}//a[contains(@class,'search-hit-link')]
    Should Be Equal As Integers    ${links}    0
    ${allowed}=    The Row Of A Hit    Big Buck Bunny
    Element Should Be Visible    ${allowed}//a[contains(@class,'search-hit-link')]

# The selected hits go together through the existing download route. The search's magnet uses its
# own infohash, distinct from the magnet form's job and the seeded magnets, so the bulk test starts
# from a clean state; the single-hit magnet test below then correctly sees that job as a duplicate.
The Selected Hits Are Downloaded Together
    Search For Bunny
    Click Button    id:search-select-all
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Should Contain    id:search-selection-count    3 selected
    Select From List By Value    id:search-bulk-target    music
    Wait Until Element Is Visible    id:search-bulk-field-album
    Input Text    id:search-bulk-field-album    Shared Album
    Click Button    id:search-bulk-download
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    id:search-bulk-result    2 queued
    Element Should Contain    id:search-bulk-result    1 failed
    ${jobs}=    Get Element Count
    ...    xpath=//*[@id='search-results']//p[contains(@class,'search-hit-result')][contains(.,'job #')]
    Should Be Equal As Integers    ${jobs}    2

# Series needs a season and an episode per hit. Those are not recognised in the fake hit, so the
# page asks for them in that hit's own editor before it sends anything.
The UI Asks For Missing Details Per Hit
    Search For Bunny
    ${hostile}=    The Row Of A Hit    <img src=x onerror=alert(1)>
    Click Element    ${hostile}//input[contains(@class,'search-select')]
    ${magnet}=    The Row Of A Hit    Big Buck Bunny
    Click Element    ${magnet}//input[contains(@class,'search-select')]
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Should Contain    id:search-selection-count    2 selected
    Select From List By Value    id:search-bulk-target    series
    Wait Until Element Is Visible    id:search-bulk-field-title
    Input Text    id:search-bulk-field-title    Shared Show
    Click Button    id:search-bulk-download
    Wait Until Element Is Visible    ${hostile}//div[contains(@class,'search-hit-editor')]
    Element Should Contain    ${hostile}//button[contains(@class,'search-confirm')]    Apply
    Click Button    ${hostile}//button[contains(@class,'search-cancel')]
    Wait Until Keyword Succeeds    5s    0.5s    Element Should Be Enabled    id:search-bulk-download
    ${jobs}=    Get Element Count
    ...    xpath=//*[@id='search-results']//p[contains(@class,'search-hit-result')][contains(.,'job #')]
    Should Be Equal As Integers    ${jobs}    0

# A season from the Mediathek: three episodes without numbers, listed newest first. Sending them
# as they are is refused with a message that names the hit; the numbering fills each hit's own
# fields (oldest episode first) and the jobs carry S01E01-S01E03 (#101).
Mediathek Episodes Without Numbers Are Numbered Before They Are Sent
    Input Text    id:search-query    mediathek
    Open The Search Options
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='slow']
    Press Keys    id:search-query    ENTER
    Wait Until Keyword Succeeds    20s    0.5s    Search Shows Three Mediathek Hits
    Click Button    id:search-select-all
    Select From List By Value    id:search-bulk-target    series
    Wait Until Element Is Visible    id:search-bulk-number
    Click Button    id:search-bulk-download
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Should Contain    id:search-bulk-result    Every Mediathek episode needs a number
    Element Should Contain    id:search-bulk-result    Der Anfang
    Click Button    xpath=//button[contains(@class,'search-cancel')]
    Wait Until Keyword Succeeds    5s    0.5s    Element Should Be Enabled    id:search-bulk-download
    Click Button    id:search-bulk-number-apply
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Should Contain    id:search-bulk-result    Numbered 3 episodes
    Episode Field Of A Hit Should Be    Der Anfang    1
    Episode Field Of A Hit Should Be    Die Mitte    2
    Episode Field Of A Hit Should Be    Das Finale    3
    Click Button    id:search-bulk-download
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    id:search-bulk-result    3 queued
    ${jobs}=    Get Element Count
    ...    xpath=//*[@id='search-results']//p[contains(@class,'search-hit-result')][contains(.,'job #')]
    Should Be Equal As Integers    ${jobs}    3
    Open Dashboard Page
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    Wait Until Keyword Succeeds    15s    0.5s
    ...    Element Should Contain    id:dash-active-list    Die Serie S01E01
    Element Should Contain    id:dash-active-list    Die Serie S01E02
    Element Should Contain    id:dash-active-list    Die Serie S01E03

# A source with 120 hits: the first page has 50, "Load all" fetches the rest (the server paces the
# pages by the source's rate limit), and "Select all" takes every loaded hit (#102).
Load All Gets Every Hit Of A Source And Select All Takes Them
    Input Text    id:search-query    viele
    Open The Search Options
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='slow']
    Press Keys    id:search-query    ENTER
    Wait Until Keyword Succeeds    20s    0.5s    Group Should Hold Hits    many    50
    Element Text Should Be    id:search-group-many-count    50 of 120
    Click Button    id:search-group-many-more
    Wait Until Keyword Succeeds    20s    0.5s    Group Should Hold Hits    many    100
    Element Text Should Be    id:search-group-many-count    100 of 120
    Click Button    id:search-group-many-all
    Wait Until Keyword Succeeds    30s    0.5s    Group Should Hold Hits    many    120
    Element Text Should Be    id:search-group-many-count    120 of 120
    Wait Until Keyword Succeeds    10s    0.5s
    ...    Element Should Contain    id:search-group-many-status    All 120 hits loaded
    Element Should Not Be Visible    id:search-group-many-all
    Click Button    id:search-select-all
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Should Contain    id:search-selection-count    120 selected

# The sources and the other options sit in a collapsible panel, closed at first (#104).
The Options Panel Opens And Closes
    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    false
    Element Should Not Be Visible    id:search-options-panel
    Element Should Be Visible    id:search-options-summary
    Click Button    id:search-options-toggle
    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    true
    Wait Until Element Is Visible    id:search-options-panel
    Element Should Not Be Visible    id:search-options-summary
    Click Button    id:search-options-toggle
    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    false
    Wait Until Element Is Not Visible    id:search-options-panel

# A hit is one compact line: the target list and the fields appear only after "Download" (#104).
The Target List Appears Only After Download Is Clicked
    Search For Bunny
    ${row}=    The Row Of A Hit    Big Buck Bunny
    Page Should Not Contain Element    ${row}//select[contains(@class,'search-target')]
    Element Should Not Be Visible    ${row}//div[contains(@class,'search-hit-editor')]
    Element Attribute Value Should Be    ${row}//button[contains(@class,'search-download')]    aria-expanded    false
    Click Button    ${row}//button[contains(@class,'search-download')]
    Wait Until Element Is Visible    ${row}//select[contains(@class,'search-target')]
    Element Should Be Visible    ${row}//div[contains(@class,'search-hit-editor')]//input[@type='text'][1]
    Element Attribute Value Should Be    ${row}//button[contains(@class,'search-download')]    aria-expanded    true
    Click Button    ${row}//button[contains(@class,'search-cancel')]
    Wait Until Element Is Not Visible    ${row}//select[contains(@class,'search-target')]
    Element Attribute Value Should Be    ${row}//button[contains(@class,'search-download')]    aria-expanded    false

# "Load more" is the last row of each source's own card, not one button for the whole page (#104).
Load More Sits Inside Its Own Source Group And The Counter Follows
    Input Text    id:search-query    viele
    Open The Search Options
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='slow']
    Press Keys    id:search-query    ENTER
    Wait Until Keyword Succeeds    20s    0.5s    Group Should Hold Hits    many    50
    Element Should Be Visible
    ...    xpath=//section[@id='search-group-many']//div[contains(@class,'search-group-foot')]//button[@id='search-group-many-more']
    Element Should Be Visible
    ...    xpath=//section[@id='search-group-many']//div[contains(@class,'search-group-foot')]//button[@id='search-group-many-all']
    ${in_header}=    Get Element Count
    ...    xpath=//div[contains(@class,'search-group-head')]//button[contains(@class,'search-group-more')]
    Should Be Equal As Integers    ${in_header}    0
    Element Text Should Be    id:search-group-many-count    50 of 120
    Click Button    id:search-group-many-more
    Wait Until Keyword Succeeds    20s    0.5s    Element Text Should Be    id:search-group-many-count    100 of 120

A Torrent Hit Can Be Downloaded
    Search For Bunny
    ${row}=    The Row Of A Hit    Big Buck Bunny
    Click Button    ${row}//button[contains(@class,'search-download')]
    Wait Until Element Is Visible    ${row}//div[contains(@class,'search-hit-editor')]
    Textfield Value Should Be    ${row}//input[@type='text'][1]    Big Buck Bunny
    Click Button    ${row}//button[contains(@class,'search-confirm')]
    Wait Until Keyword Succeeds    20s    0.5s
    # A new job says "queued (job #N)"; a hit that already is a job says "Already present:
    # job #N, ...". Both prove the download reached the queue.
    ...    Element Should Contain    ${row}//p[contains(@class,'search-hit-result')]    job #

A YouTube Hit Can Be Downloaded
    Search For Bunny
    ${row}=    The Row Of A Hit    Blender Open Movie
    Click Button    ${row}//button[contains(@class,'search-download')]
    Wait Until Element Is Visible    ${row}//div[contains(@class,'search-hit-editor')]
    Textfield Value Should Be    ${row}//input[@type='text'][1]    Blender
    Click Button    ${row}//button[contains(@class,'search-confirm')]
    Wait Until Keyword Succeeds    20s    0.5s
    # A new job says "queued (job #N)"; a hit that already is a job says "Already present:
    # job #N, ...". Both prove the download reached the queue.
    ...    Element Should Contain    ${row}//p[contains(@class,'search-hit-result')]    job #

The Disabled Source Is Greyed Out With A Reason
    Open The Search Options
    ${disabled}=    Get Element Count    xpath=//div[@id='search-sources']//input[@type='checkbox' and @disabled]
    Should Be Equal As Integers    ${disabled}    1
    Element Should Contain    id:search-sources    Switched off by an admin
