*** Settings ***
Resource    resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     The Browser Console Is Clean
Test Setup        Open Search Page

*** Keywords ***
Open Search Page
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Wait Until Element Is Not Visible    id:js-warning
    Use English
    # The sources sit in a panel that is closed at first (#104); `data-count` of the toggle says when they are loaded.
    Wait Until Element Is Visible    id:search-options-toggle
    Wait For The Search Sources

The All Box Says
    [Documentation]    The "Select all" box of the sources (#159): all, some (indeterminate) or none.
    ${state}=    Execute Javascript
    ...    var a = document.getElementById('search-sources-all'); return a.indeterminate ? 'some' : (a.checked ? 'all' : 'none');
    RETURN    ${state}

Sources Ticked Are
    [Documentation]    The names of the ticked sources, in the order of the list.
    [Arguments]    @{expected}
    ${names}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('#search-sources input:checked')).map(function (i) { return i.value; })
    Should Be Equal    ${names}    ${expected}

Open The Search Page Of The Signed In User
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Wait Until Element Is Not Visible    id:js-warning
    Use English
    Wait Until Element Is Visible    id:search-options-toggle
    Wait For The Sources To Load

Search With Only These Sources
    [Arguments]    @{values}
    Open The Search Options
    FOR    ${value}    IN    @{values}
        Select Checkbox    xpath=//div[@id='search-sources']//input[@value='${value}']
    END
    Input Text    id:search-query    bunny
    Press Key    id:search-query    \\13
    Wait For The Search To Finish
    Page Should Contain Element    xpath=//li[contains(@class,'search-hit')]

Group Should Hold Hits
    [Arguments]    ${source}    ${count}
    ${found}=    Get Element Count    xpath=//*[@id='search-group-${source}-hits']/li
    Should Be Equal As Integers    ${found}    ${count}

Search Shows Three Mediathek Hits
    ${count}=    Get Element Count    xpath=//li[contains(@class,'search-hit')]
    Should Be Equal As Integers    ${count}    3
    Element Should Contain    id:search-results    Das Finale

Dialog Episode Field Should Be
    [Documentation]    The episode number of a hit in the dialog's list of numbered or incomplete hits (#101, #140).
    [Arguments]    ${title}    ${number}
    Textfield Value Should Be
    ...    xpath=//div[contains(@class,'search-dialog-hit')][contains(.,'${title}')]//input[contains(@id,'-episode')]
    ...    ${number}

The Show Row
    [Documentation]    A hit of the podcast source (#136), by a part of its title.
    [Arguments]    ${title}
    RETURN    xpath=//*[@id='search-group-podcastindex-hits']/li[contains(.,'${title}')]

The Icon Of A Row
    [Arguments]    ${row}
    RETURN    ${row}//button[contains(@class,'search-thumb-download')]

The Icon Opacity
    [Documentation]    The computed opacity of the download icon of a picture row: 0 = only on hover or focus.
    [Arguments]    ${row}
    ${id}=    Get Element Attribute    ${row}//button[contains(@class,'search-thumb-download')]    id
    ${value}=    Execute Javascript    return getComputedStyle(document.getElementById('${id}')).opacity;
    RETURN    ${value}

The Icon Is Hidden Until Hover
    [Arguments]    ${row}
    ${value}=    The Icon Opacity    ${row}
    Should Be Equal    ${value}    0

The Icon Is Shown
    [Arguments]    ${row}
    ${value}=    The Icon Opacity    ${row}
    Should Be Equal    ${value}    1

The Result Names A Job Of Type
    [Documentation]    The hit's result line says "job #N" (new, or already present): that job exists and has the type.
    [Arguments]    ${row}    ${type}
    ${text}=    Get Text    ${row}//p[contains(@class,'search-hit-result')]
    ${id}=    Evaluate    int(__import__('re').search(r'job #(\\d+)', $text).group(1))
    ${jobs}=    Jobs Of The Browser Session
    ${found}=    Evaluate    [j for j in $jobs if j['id'] == ${id}]
    Should Not Be Empty    ${found}    msg=Job #${id} named in "${text}" is not in the job list.
    Should Be Equal    ${found}[0][type]    ${type}    msg=Job #${id} is not a ${type} job.

Jobs Mini Says Something
    ${text}=    Get Text    id:jobs-mini-text
    Should Not Be Empty    ${text}    msg=The downloads line of the input page is empty.

Checked Sources
    [Documentation]    How many source checkboxes are ticked (the page's own selector, panel open or not).
    ${n}=    Execute Javascript    return document.querySelectorAll('#search-sources input:checked').length
    RETURN    ${n}

Source Boxes
    ${n}=    Get Element Count    css:#search-sources input[type=checkbox]
    RETURN    ${n}

Arrow Transform
    ${value}=    Execute Javascript
    ...    return getComputedStyle(document.querySelector('.search-options-arrow'), '::before').transform
    RETURN    ${value}

Arrow Should Differ From
    [Arguments]    ${old}
    ${now}=    Arrow Transform
    Should Not Be Equal    ${now}    ${old}

The Select All Box Is Next To Sources
    [Documentation]    #160: the same line as the toggle, to its right, close to it, inside the screen.
    [Arguments]    ${width}
    ${toggle}=    Bounding Box    id:search-options-toggle
    ${all}=    Bounding Box    css:label[for=search-sources-all]
    ${toggle_mid}=    Evaluate    ${toggle}[y] + ${toggle}[height] / 2
    ${all_mid}=    Evaluate    ${all}[y] + ${all}[height] / 2
    Should Be True    abs(${toggle_mid} - ${all_mid}) < 6    msg=Select all is not on the line of "Sources": ${toggle} ${all}
    Should Be True    ${all}[x] >= ${toggle}[x] + ${toggle}[width]    msg=Select all is not right of "Sources": ${toggle} ${all}
    Should Be True    ${all}[x] - (${toggle}[x] + ${toggle}[width]) <= 40    msg=Select all is not next to "Sources": ${toggle} ${all}
    Should Be True    ${all}[x] + ${all}[width] <= ${width}    msg=Select all runs past the screen: ${all}

*** Variables ***
# Provoked on purpose: the download case with one failing hit, the one picture of the pictures source that never
# arrives (#135, the placeholder case) and the episode that only the directory knows (#136, "not in the feed any
# more"); see common.resource, `The Browser Console Is Clean`. Only those: any other failure still fails the case.
${CONSOLE_IGNORE}    /api/search/download - Failed to load resource: the server responded with a status of 502,/api/search/thumb?source=pics&item_id=broken - Failed to load resource: the server responded with a status of 404,/api/search/episode-download - Failed to load resource: the server responded with a status of 404

*** Test Cases ***
# #96, #104: the five sources are offered in a closed panel that says how many are on; a hostile title
# stays text, a disallowed host gets no link, a source that times out is a warning next to the hits.
The Search Shows Three Hits And Warns About The Failing Source
    [Tags]    c43
    ${boxes}=    Source Boxes
    # Nine fake sources since the pictures (#135), podcasts (#136) and YouTube (#150) sources: seven are on,
    # one is switched off and one has no API key.
    Should Be Equal As Integers    ${boxes}    9
    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    false
    Element Should Not Be Visible    id:search-options-panel
    Element Attribute Value Should Be    id:search-options-toggle    data-count    7
    Page Should Not Contain Element    css:.search-options-summary
    Element Text Should Be    css:#search-options-toggle .search-options-label    Sources
    Open The Search Options
    ${disabled}=    Get Element Count    css:#search-sources input:disabled
    Should Be Equal As Integers    ${disabled}    2
    ${checked}=    Checked Sources
    Should Be Equal As Integers    ${checked}    7
    Search For Bunny
    Element Should Be Focused    id:search-status
    Element Should Contain    id:search-status    hits
    Element Should Contain    id:search-results    <img src=x onerror=alert(1)>
    Element Should Not Contain    id:search-results    Licence
    Element Text Should Be    id:search-group-archive-count    3
    Element Should Be Visible    id:search-group-slow-warning
    Element Should Contain    id:search-group-slow-warning    Slow
    ${images}=    Get Element Count    xpath=//*[@id='search-results']//img
    Should Be Equal As Integers    ${images}    0

# #139, #160: the hit count is one line under the search field and the options (the button is inside the field now).
The Hit Count Sits Under The Search Field
    [Tags]    c43
    Search For Bunny
    Element Should Contain    id:search-status    hits
    ${field}=    Bounding Box    id:search-query
    ${status}=    Bounding Box    id:search-status
    Should Be True    ${status}[y] >= ${field}[y] + ${field}[height]
    ...    msg=The hit count is not under the search field: ${status} ${field}
    Should Be True    ${status}[x] + ${status}[width] <= ${field}[x] + ${field}[width] + 1
    ...    msg=The hit count runs past the field: ${status} ${field}

# #142: the fast source's section is already there while the slow source still says "loading …".
The Fast Section Appears While The Slow Source Is Still Loading
    [Tags]    c43
    Input Text    id:search-query    bunny
    Press Key    id:search-query    \\13
    Wait Until Element Is Visible    id:search-group-archive-hits
    Element Should Be Visible    id:search-group-slow-loading
    Element Text Should Be    id:search-group-slow-loading    loading …
    Wait Until Keyword Succeeds    10s    0.5s
    ...    Element Should Contain    id:search-group-slow-warning    Slow
    Element Should Not Be Visible    id:search-group-slow-loading

A Hit On A Disallowed Host Has No Link
    [Tags]    c43
    Search For Bunny
    ${row}=    The Row Of A Hit    Blender Open Movie
    ${links}=    Get Element Count    ${row}//a[contains(@class,'search-hit-link')]
    Should Be Equal As Integers    ${links}    0
    ${allowed}=    The Row Of A Hit    Big Buck Bunny
    ${link}=    Set Variable    ${allowed}//a[contains(@class,'search-hit-link')]
    Element Should Be Visible    ${link}
    ${count}=    Get Element Count    ${link}
    Should Be Equal As Integers    ${count}    1
    Element Attribute Value Should Be    ${link}    rel    noopener noreferrer
    Element Attribute Value Should Be    ${link}    href    https://archive.example/item/magnet1

The Torrent Hit Shows Its Seeders And Zero Is A Warning
    [Tags]    c43
    Search For Bunny
    ${magnet}=    The Row Of A Hit    Big Buck Bunny
    ${badge}=    Set Variable    ${magnet}//span[contains(@class,'search-seeders')]
    Element Should Be Visible    ${badge}
    ${text}=    Get Text    ${badge}
    Should Contain    ${text}    42
    ${cls}=    Get Element Attribute    ${badge}    class
    Should Not Contain    ${cls}    search-seeders-zero
    ${hostile}=    The Row Of A Hit    <img src=x onerror=alert(1)>
    ${zero}=    Set Variable    ${hostile}//span[contains(@class,'search-seeders')]
    Element Should Be Visible    ${zero}
    ${text}=    Get Text    ${zero}
    Should Contain    ${text}    0
    ${cls}=    Get Element Attribute    ${zero}    class
    Should Contain    ${cls}    search-seeders-zero
    ${video}=    The Row Of A Hit    Blender Open Movie
    ${none}=    Get Element Count    ${video}//span[contains(@class,'search-seeders')]
    Should Be Equal As Integers    ${none}    0

The Search Frames Are Plain Separator Lines
    [Tags]    c43
    Search For Bunny
    ${group}=    Execute JavaScript
    ...    return (() => { const s = getComputedStyle(document.querySelector('.search-group')); return [s.borderTopWidth, s.borderLeftWidth, s.borderRightWidth, s.borderRadius, s.boxShadow].join('|'); })()
    Should Be Equal    ${group}    1px|0px|0px|0px|none
    Click Button    id:search-select-all
    ${bulk}=    Execute JavaScript
    ...    return (() => { const s = getComputedStyle(document.querySelector('.search-bulk')); return [s.borderTopWidth, s.borderLeftWidth, s.borderRightWidth, s.borderRadius, s.boxShadow].join('|'); })()
    Should Be Equal    ${bulk}    1px|0px|0px|0px|none

# The selected hits go together through the existing download route. The search's magnet uses its
# own infohash, distinct from the magnet form's job and the seeded magnets, so the bulk test starts
# from a clean state; the single-hit magnet test below then correctly sees that job as a duplicate.
The Selected Hits Are Downloaded Together
    [Tags]    c43
    Search For Bunny
    Click Button    id:search-select-all
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Text Should Be    id:search-selection-count    3 selected
    # #140: the floating button names the count and opens the one dialog: a section per kind of download
    # (two torrents, one YouTube video), each with its own target and its shared fields.
    Element Text Should Be    id:search-float-download    Download (3)
    Open The Download Dialog With    id:search-float-download
    Element Should Contain    id:dl-title    Download 3 results
    Element Count Should Be    css:#dl-search .search-dialog-section    2
    Element Should Contain    id:dl-search    2 torrents
    Element Should Contain    id:dl-search    1 YouTube video
    Select From List By Value    id:sd0-target    music
    Wait Until Element Is Visible    id:sd0-s-album
    Input Text    id:sd0-s-album    Shared Album
    # The YouTube video is alone in its section: its own fields (an album for the music target), no shared ones.
    Select From List By Value    id:sd1-target    music
    Wait Until Element Is Visible    id:sd1-f-album
    Input Text    id:sd1-f-album    Shared Album
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    id:search-bulk-result    2 queued
    Element Should Contain    id:search-bulk-result    1 failed
    # A failed hit keeps the dialog open with the summary and the failed hit, so nothing is lost.
    Element Should Be Visible    id:dl-search-failed
    Element Should Contain    id:dl-search-note    1 failed
    Close The Search Dialog
    ${jobs}=    Get Element Count
    ...    xpath=//*[@id='search-results']//p[contains(@class,'search-hit-result')][contains(.,'job #')]
    Should Be Equal As Integers    ${jobs}    2

# Series needs a season per torrent hit. Those are not recognised in the fake hits, so the dialog lists
# each hit with only the input it misses before anything is sent (#140; it replaces the row-by-row prompt).
The UI Asks For Missing Details Per Hit
    Search For Bunny
    ${hostile}=    The Row Of A Hit    <img src=x onerror=alert(1)>
    Click Element    ${hostile}//input[contains(@class,'search-select')]
    ${magnet}=    The Row Of A Hit    Big Buck Bunny
    Click Element    ${magnet}//input[contains(@class,'search-select')]
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Should Contain    id:search-selection-count    2 selected
    Open The Download Dialog With    id:search-float-download
    Select From List By Value    id:sd0-target    series
    Wait Until Element Is Visible    id:sd0-s-title
    Input Text    id:sd0-s-title    Shared Show
    # Both hits miss their season: listed one by one, with that input and nothing else, as plain text.
    Element Count Should Be    css:#dl-search .search-dialog-hit    2
    Element Count Should Be    css:#dl-search .search-dialog-hit input    2
    Element Should Contain    css:#dl-search .search-dialog-hit    <img src=x onerror=alert(1)>
    Page Should Not Contain Element    css:#dl-search img
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    5s    0.5s    Element Should Contain    id:dl-error    Please complete:
    Element Should Be Visible    id:download-dialog
    ${jobs}=    Get Element Count
    ...    xpath=//*[@id='search-results']//p[contains(@class,'search-hit-result')][contains(.,'job #')]
    Should Be Equal As Integers    ${jobs}    0
    Close The Search Dialog

# A season from the Mediathek: three episodes without numbers, listed newest first. Sending them
# as they are is refused with a message that names the hit; the numbering fills each hit's own
# fields in the dialog (oldest episode first) and the jobs carry S01E01-S01E03 (#101, #140).
Mediathek Episodes Without Numbers Are Numbered Before They Are Sent
    [Tags]    c43
    Input Text    id:search-query    mediathek
    Open The Search Options
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='slow']
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Search Shows Three Mediathek Hits
    Scroll Element Into The Middle    id:search-select-all
    Click Button    id:search-select-all
    Open The Download Dialog With    id:search-float-download
    Select From List By Value    id:sd0-target    series
    Wait Until Element Is Visible    id:sd0-apply
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Should Contain    id:dl-error    Every Mediathek episode needs a number
    Element Should Contain    id:dl-error    Der Anfang
    Element Should Be Visible    id:download-dialog
    # Start at 4 (not the default 1), so the typed start number is part of what this case proves.
    Input Text    id:sd0-start    4
    Scroll Element Into View    id:sd0-apply
    Click Button    id:sd0-apply
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Should Contain    id:dl-search-note    Numbered 3 episodes (4 to 6)
    FOR    ${title}    IN    Der Anfang    Die Mitte    Das Finale
        Wait Until Keyword Succeeds    2s    0.1s
        ...    Element Should Be Visible    xpath=//div[contains(@class,'search-dialog-hit')][contains(.,'${title}')]
        Wait Until Keyword Succeeds    2s    0.1s
        ...    Element Should Contain    xpath=//div[contains(@class,'search-dialog-hit')][contains(.,'${title}')]    Episode (number)
    END
    Dialog Episode Field Should Be    Der Anfang    4
    Dialog Episode Field Should Be    Die Mitte    5
    Dialog Episode Field Should Be    Das Finale    6
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    id:search-bulk-result    3 queued
    The Dialog Is Gone
    ${jobs}=    Get Element Count
    ...    xpath=//*[@id='search-results']//p[contains(@class,'search-hit-result')][contains(.,'job #')]
    Should Be Equal As Integers    ${jobs}    3
    Open Dashboard Page
    Click Element    id:dash-tab-jobs
    Wait Until Element Is Visible    id:dash-jobs-view
    Wait Until Keyword Succeeds    15s    0.5s
    ...    Element Should Contain    id:dash-active-list    Die Serie S01E04
    Element Should Contain    id:dash-active-list    Die Serie S01E05
    Element Should Contain    id:dash-active-list    Die Serie S01E06
    ${jobs}=    Jobs Of The Browser Session
    ${labels}=    Evaluate    sorted(j['label'] for j in $jobs if j['type'] == 'direct')
    ${expected}=    Create List    Direct - Die Serie S01E04    Direct - Die Serie S01E05    Direct - Die Serie S01E06
    Should Be Equal    ${labels}    ${expected}    msg=The direct jobs of the three episodes carry the wrong labels.

# A source with 120 hits: the first answer has 10, +25 per "load more", "Load all" fetches the
# rest (the server paces the source's pages by its rate limit), and "Select all" takes them (#142).
Load All Gets Every Hit Of A Source And Select All Takes Them
    [Tags]    c43
    Input Text    id:search-query    viele
    Open The Search Options
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='slow']
    Click Button    id:search-options-toggle
    Element Attribute Value Should Be    id:search-options-toggle    data-count    5
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Group Should Hold Hits    many    10
    Wait For The Search To Finish
    Element Text Should Be    id:search-group-many-count    10 of 120
    ${more}=    Bounding Box    id:search-group-many-more
    ${last}=    Bounding Box    xpath=//*[@id='search-group-many-hits']/li[last()]
    Should Be True    ${more}[y] > ${last}[y]    msg=Load more does not sit below the hits.
    Click Button    id:search-group-many-more
    Wait Until Keyword Succeeds    20s    0.5s    Group Should Hold Hits    many    35
    Element Text Should Be    id:search-group-many-count    35 of 120
    Element Attribute Value Should Be    css:#search-group-many .search-group-progress    value    35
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
    [Tags]    c43
    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    false
    Element Should Not Be Visible    id:search-options-panel
    Element Should Be Visible    id:search-options-toggle
    Click Button    id:search-options-toggle
    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    true
    Wait Until Element Is Visible    id:search-options-panel
    Click Button    id:search-options-toggle
    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    false
    Wait Until Element Is Not Visible    id:search-options-panel

# The panel works with Enter and Space, and on a computer the sources sit side by side (#104).
The Options Panel Works With The Keyboard And Lays The Sources Out In A Row
    [Tags]    c43
    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    false
    Set Focus To Element    id:search-options-toggle
    Press Keys    None    ENTER
    Wait Until Keyword Succeeds    5s    0.2s    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    true
    Wait Until Element Is Visible    id:search-options-panel
    ${first}=    Bounding Box    xpath=(//div[@id='search-sources']//label)[1]
    ${second}=    Bounding Box    xpath=(//div[@id='search-sources']//label)[2]
    ${third}=    Bounding Box    xpath=(//div[@id='search-sources']//label)[3]
    Should Be True    abs(${first}[y] - ${second}[y]) < 2    msg=The sources are one per line.
    Should Be True    abs(${second}[y] - ${third}[y]) < 2    msg=The sources are one per line.
    Should Be True    ${first}[x] < ${second}[x] < ${third}[x]
    Press Keys    None    SPACE
    Wait Until Keyword Succeeds    5s    0.2s    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    false
    Wait Until Element Is Not Visible    id:search-options-panel
    ${closed}=    Arrow Transform
    Click Button    id:search-options-toggle
    # The arrow turns with a short transition: wait for the end value, not the first frame.
    Wait Until Keyword Succeeds    5s    0.1s    Arrow Should Differ From    ${closed}

# #157: the toggle is only the word "Sources" with an arrow, no box and no divider line; Tab reaches it.
The Options Toggle Is Plain Text Reached With Tab
    [Tags]    c43
    Element Text Should Be    css:#search-options-toggle .search-options-label    Sources
    ${style}=    Execute Javascript
    ...    var s = getComputedStyle(document.getElementById('search-options-toggle')); return [s.borderTopWidth, s.backgroundColor].join('|')
    Should Be Equal    ${style}    0px|rgba(0, 0, 0, 0)
    # Tab order (#160): the field, its Search button (inside the field), the word "Sources", then "Select all".
    Set Focus To Element    id:search-query
    Press Keys    None    TAB
    ${active}=    Execute Javascript    return document.activeElement.id
    Should Be Equal    ${active}    search-submit
    Press Keys    None    TAB
    ${active}=    Execute Javascript    return document.activeElement.id
    Should Be Equal    ${active}    search-options-toggle
    Press Keys    None    TAB
    ${active}=    Execute Javascript    return document.activeElement.id
    Should Be Equal    ${active}    search-sources-all
    Press Keys    None    SHIFT+TAB
    Press Keys    None    ENTER
    Wait Until Keyword Succeeds    5s    0.2s    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    true
    ${line}=    Execute Javascript    return getComputedStyle(document.getElementById('search-options-panel')).borderTopWidth
    Should Be Equal    ${line}    0px    msg=A divider line is drawn over the options.
    Press Keys    None    ENTER
    Wait Until Keyword Succeeds    5s    0.2s    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    false

# A hit is one compact line: the target list and the fields appear only after "Download" (#104).
The Target List Appears Only After Download Is Clicked
    [Documentation]    #104, #140: no row carries a target list or a field; Download opens the dialog that has them.
    Search For Bunny
    ${row}=    The Row Of A Hit    Big Buck Bunny
    Page Should Not Contain Element    ${row}//select
    Page Should Not Contain Element    css:#dl-search .search-dialog-section
    Element Should Not Be Visible    id:download-dialog
    Element Attribute Value Should Be    ${row}//button[contains(@class,'search-download')]    aria-haspopup    dialog
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Element Should Be Visible    id:sd0-target
    Element Should Be Visible    css:#dl-search input[type=text]
    Close The Search Dialog
    Page Should Not Contain Element    css:#dl-search .search-dialog-section
    Page Should Not Contain Element    ${row}//select

# "Load more" is the last row of each source's own card, not one button for the whole page (#104).
Load More Sits Inside Its Own Source Group And The Counter Follows
    Input Text    id:search-query    viele
    Open The Search Options
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='slow']
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Group Should Hold Hits    many    10
    Wait For The Search To Finish
    Element Should Be Visible
    ...    xpath=//section[@id='search-group-many']//div[contains(@class,'search-group-foot')]//button[@id='search-group-many-more']
    Element Should Be Visible
    ...    xpath=//section[@id='search-group-many']//div[contains(@class,'search-group-foot')]//button[@id='search-group-many-all']
    ${in_header}=    Get Element Count
    ...    xpath=//div[contains(@class,'search-group-head')]//button[contains(@class,'search-group-more')]
    Should Be Equal As Integers    ${in_header}    0
    Element Text Should Be    id:search-group-many-count    10 of 120
    Click Button    id:search-group-many-more
    Wait Until Keyword Succeeds    20s    0.5s    Element Text Should Be    id:search-group-many-count    35 of 120

A Torrent Hit Can Be Downloaded
    [Tags]    c43
    Search For Bunny
    ${row}=    The Row Of A Hit    Big Buck Bunny
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Element Should Contain    id:dl-source    Big Buck Bunny
    Textfield Value Should Be    id:sd0-f-title    Big Buck Bunny
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    20s    0.5s
    # A new job says "queued (job #N)"; a hit that already is a job says "Already present:
    # job #N, ...". Both prove the download reached the queue.
    ...    Element Should Contain    ${row}//p[contains(@class,'search-hit-result')]    job #
    The Dialog Is Gone
    The Result Names A Job Of Type    ${row}    magnet

A YouTube Hit Can Be Downloaded
    [Tags]    c43
    Search For Bunny
    ${row}=    The Row Of A Hit    Blender Open Movie
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Textfield Value Should Be    id:sd0-f-channel    Blender
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    20s    0.5s
    # A new job says "queued (job #N)"; a hit that already is a job says "Already present:
    # job #N, ...". Both prove the download reached the queue.
    ...    Element Should Contain    ${row}//p[contains(@class,'search-hit-result')]    job #
    The Result Names A Job Of Type    ${row}    youtube
    Go To    ${BASE_URL}/input
    Wait Until Element Is Visible    id:form
    Wait Until Keyword Succeeds    15s    0.5s    Jobs Mini Says Something

The Disabled Source Is Greyed Out With A Reason
    Open The Search Options
    ${disabled}=    Get Element Count    xpath=//div[@id='search-sources']//input[@type='checkbox' and @disabled]
    Should Be Equal As Integers    ${disabled}    2
    Element Should Contain    id:search-sources    Switched off by an admin

# Searching and downloading need no admin (only the source switches do) (#96).
A User Without Admin Rights Can Search And Download
    [Tags]    c43
    [Teardown]    Back To The Admin And Check The Console
    Make A Helper Account    searcher
    Log Out
    Sign In As    searcher    ${HELPER_PASSWORD}
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Element Should Be Visible    id:nav-settings
    Wait For The Search Sources
    Search For Bunny
    ${row}=    The Row Of A Hit    Big Buck Bunny
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    ${row}//p[contains(@class,'search-hit-result')]    job #
    The Result Names A Job Of Type    ${row}    magnet

A Hit Row Is One Line At Most As Tall As Its Download Button
    [Documentation]    #104, #129: on a computer a row is one line: at most as tall as its Download button (the
    ...    ordinary 32 px primary button since #129, no longer a smaller one of its own) plus the separator
    ...    line; the title is one line, Download stays visible, and the target list and the fields appear
    ...    only after a click and go away again; a source is a plain section with one separator line (#109).
    [Tags]    c43
    Search For Bunny
    FOR    ${index}    IN RANGE    1    4
        ${row}=    Set Variable    xpath=(//li[contains(@class,'search-hit')])[${index}]
        ${row_box}=    Bounding Box    ${row}
        ${button_box}=    Bounding Box    ${row}//button[contains(@class,'search-download')]
        ${title_box}=    Bounding Box    ${row}//*[contains(@class,'search-hit-title')]
        Should Be True    ${row_box}[height] <= ${button_box}[height] + 2
        ...    msg=Row ${index} is ${row_box}[height] px high, its Download button ${button_box}[height] px.
        Should Be True    ${title_box}[height] < 24    msg=The title of row ${index} wraps (${title_box}[height] px).
        Element Should Be Visible    ${row}//button[contains(@class,'search-download')]
        Page Should Not Contain Element    ${row}//select
        Page Should Not Contain Element    ${row}//input[@type='text']
    END
    # A click on Download opens the dialog with the target list and the fields (#140); the row itself stays one line.
    ${row}=    The Row Of A Hit    Big Buck Bunny
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    Element Should Be Visible    id:sd0-target
    Element Should Be Visible    css:#dl-search input
    Element Attribute Value Should Be    ${row}//button[contains(@class,'search-download')]    aria-haspopup    dialog
    Close The Search Dialog
    Wait Until Keyword Succeeds    2s    0.1s    Element Should Be Focused    ${row}//button[contains(@class,'search-download')]
    ${closed}=    Bounding Box    ${row}
    ${button}=    Bounding Box    ${row}//button[contains(@class,'search-download')]
    Should Be True    ${closed}[height] <= ${button}[height] + 2    msg=The closed row is ${closed}[height] px high.
    # A source is a plain section: one separator line, no frame (#104, #109).
    ${edges}=    Execute Javascript
    ...    var s = getComputedStyle(document.getElementById('search-group-archive'));
    ...    return [s.borderTopWidth, s.borderLeftWidth, s.borderRightWidth, s.borderRadius, s.boxShadow];
    Should Be Equal    ${edges}    ${{ ["1px", "0px", "0px", "0px", "none"] }}
    ...    msg=A source is not a plain section with one separator line: ${edges}

On A Phone A Hit Row Keeps 44px Targets And Does Not Scroll Sideways
    [Documentation]    #104: the compact row is for a computer; on a phone the checkbox and Download are real 44 px
    ...    targets, the meta goes under the title and nothing runs past the screen.
    [Tags]    c43
    [Teardown]    Close The Phone
    Open A Phone    390    844
    Open Search Page
    Search For Bunny
    # #139: the hit count may wrap on a phone, but neither it nor Search runs past the screen.
    ${status}=    Bounding Box    id:search-status
    ${search}=    Bounding Box    id:search-submit
    Should Be True    ${status}[x] + ${status}[width] <= 390    msg=The hit count runs past the screen: ${status}
    Should Be True    ${search}[x] + ${search}[width] <= 390    msg=Search runs past the screen: ${search}
    FOR    ${index}    IN RANGE    1    4
        ${row}=    Set Variable    xpath=(//li[contains(@class,'search-hit')])[${index}]
        ${select}=    Bounding Box    ${row}//*[contains(@class,'search-hit-select')]
        ${button}=    Bounding Box    ${row}//button[contains(@class,'search-download')]
        ${whole}=    Bounding Box    ${row}
        Should Be True    ${select}[width] >= 44    msg=Checkbox target ${select}
        Should Be True    ${select}[height] >= 44    msg=Checkbox target ${select}
        Should Be True    ${button}[height] >= 44    msg=Download is ${button}[height] px high.
        Should Be True    ${button}[x] + ${button}[width] <= 390    msg=Download runs past the screen: ${button}
        # A video that can also be followed as a channel (#136) has a second line: its own 44 px action.
        ${actions}=    Get Element Count    ${row}//button[contains(@class,'search-subscribe-button')]
        Should Be True    ${whole}[height] <= 44 * 1.3 + 4 + 44 * ${actions} + 4 * ${actions}
        ...    msg=Row ${index} is ${whole}[height] px high.
    END
    Page Should Not Scroll Sideways    The search results    390    strict=${TRUE}
    ${row}=    The Row Of A Hit    Big Buck Bunny
    Open The Download Dialog With    ${row}//button[contains(@class,'search-download')]
    ${target}=    Bounding Box    id:sd0-target
    Should Be True    ${target}[height] >= 44    msg=The target list is ${target}[height] px high.
    ${dialog}=    Bounding Box    id:download-dialog
    Should Be True    ${dialog}[x] >= 0 and ${dialog}[x] + ${dialog}[width] <= 390    msg=The dialog runs past the screen: ${dialog}
    Page Should Not Scroll Sideways    The open dialog    390
    Close The Search Dialog


# #130: a source's section collapses to its header (the name is the toggle) and opens again; the
# header keeps the count and "Select all of this source" and stays one line, also for a source that
# only has a message.
A Source Section Collapses To Its Header And Opens Again
    [Tags]    c43
    Search For Bunny
    Element Attribute Value Should Be    id:search-group-archive-toggle    aria-expanded    true
    Element Attribute Value Should Be    id:search-group-slow-toggle    aria-expanded    true
    # The new stream has delivered every source when it is done; the slow section is open
    # (its warning is checked before the new search, where the section was collapsed).
    Wait For The Search To Finish
    Element Should Be Visible    id:search-group-slow-body
    Click Button    id:search-group-archive-toggle
    Element Attribute Value Should Be    id:search-group-archive-toggle    aria-expanded    false
    Wait Until Element Is Not Visible    id:search-group-archive-hits
    Element Should Not Be Visible    id:search-group-archive-foot
    Element Should Be Visible    id:search-group-archive-count
    Element Text Should Be    id:search-group-archive-count    3
    Element Should Be Visible    id:search-group-archive-select
    Element Should Be Visible    id:search-group-slow-warning
    ${toggle}=    Bounding Box    id:search-group-archive-toggle
    ${count}=    Bounding Box    id:search-group-archive-count
    ${select}=    Bounding Box    id:search-group-archive-select
    Should Be True    abs(${toggle}[y] - ${select}[y]) < 12    msg=The header is not one line: ${toggle} ${select}
    Should Be True    ${toggle}[x] < ${count}[x] < ${select}[x]    msg=The header is out of order.
    # A section with only a message collapses too, and the message goes with the hits.
    Click Button    id:search-group-slow-toggle
    Wait Until Element Is Not Visible    id:search-group-slow-warning
    Element Attribute Value Should Be    id:search-group-slow-toggle    aria-expanded    false
    # The other sections stay as they are, and the toggle opens the section again.
    Click Button    id:search-group-archive-toggle
    Wait Until Element Is Visible    id:search-group-archive-hits
    Group Should Hold Hits    archive    3
    Element Should Not Be Visible    id:search-group-slow-warning

# The toggle is a real button: Enter and Space work, and the focus stays on it (#130).
A Source Section Works With The Keyboard
    [Tags]    c43
    Search For Bunny
    Set Focus To Element    id:search-group-archive-toggle
    Press Keys    None    ENTER
    Wait Until Keyword Succeeds    5s    0.2s    Element Attribute Value Should Be    id:search-group-archive-toggle    aria-expanded    false
    Wait Until Element Is Not Visible    id:search-group-archive-hits
    Element Should Be Focused    id:search-group-archive-toggle
    Press Keys    None    SPACE
    Wait Until Keyword Succeeds    5s    0.2s    Element Attribute Value Should Be    id:search-group-archive-toggle    aria-expanded    true
    Wait Until Element Is Visible    id:search-group-archive-hits
    ${controls}=    Get Element Attribute    id:search-group-archive-toggle    aria-controls
    Element Should Be Visible    id:${controls}

# A hit that is selected stays selected while its section is closed and goes with the others (#130).
A Selection In A Collapsed Section Is Kept And Downloaded
    [Tags]    c43
    Search For Bunny
    Click Element    xpath=(//li[contains(@class,'search-hit')])[1]//label[contains(@class,'search-hit-select')]
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Text Should Be    id:search-selection-count    1 selected
    Element Text Should Be    id:search-group-archive-picked    ${EMPTY}
    Click Button    id:search-group-archive-toggle
    Wait Until Element Is Not Visible    id:search-group-archive-hits
    Element Text Should Be    id:search-group-archive-picked    1 selected
    # "Select all of this source" works in the closed header and the count follows.
    Click Button    id:search-group-archive-select
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Text Should Be    id:search-group-archive-picked    3 selected
    Element Text Should Be    id:search-selection-count    3 selected
    Element Text Should Be    id:search-float-download    Download (3)
    Open The Download Dialog With    id:search-float-download
    Select From List By Value    id:sd0-target    music
    Wait Until Element Is Visible    id:sd0-s-album
    Input Text    id:sd0-s-album    Shared Album
    # The YouTube video is alone in its section: its own fields (an album for the music target), no shared ones.
    Select From List By Value    id:sd1-target    music
    Wait Until Element Is Visible    id:sd1-f-album
    Input Text    id:sd1-f-album    Shared Album
    Confirm The Search Dialog
    # All three went out (one fails on purpose; an earlier case may have queued one of them already).
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    id:search-bulk-result    1 failed
    Close The Search Dialog
    ${result}=    Get Text    id:search-bulk-result
    Should Match Regexp    ${result}    ^[12] queued, (1 duplicate, )?1 failed
    # Opened again, the rows show what happened and are still ticked.
    Click Button    id:search-group-archive-toggle
    Wait Until Element Is Visible    id:search-group-archive-hits
    ${ticked}=    Get Element Count    css:#search-group-archive-hits input.search-select:checked
    Should Be Equal As Integers    ${ticked}    3
    Element Text Should Be    id:search-group-archive-picked    ${EMPTY}

# A new search opens every section again, and nothing is remembered (#130).
A New Search Opens Every Section Again
    [Tags]    c43
    Search For Bunny
    Click Button    id:search-group-archive-toggle
    Click Button    id:search-group-slow-toggle
    Wait Until Element Is Not Visible    id:search-group-archive-hits
    # The page may be scrolled: the query field must not sit under the sticky source header.
    Scroll Element Into The Middle    id:search-query
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    5s    0.2s
    ...    Element Attribute Value Should Be    id:search-results    aria-busy    true
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Be Visible    id:search-group-archive-hits
    Element Attribute Value Should Be    id:search-group-archive-toggle    aria-expanded    true
    Element Attribute Value Should Be    id:search-group-slow-toggle    aria-expanded    true
    Element Should Be Visible    id:search-group-slow-body

On A Phone The Collapsed Header Is One Line Inside The Screen
    [Documentation]    #130: 360 px is the narrowest phone: the name (the toggle), the count, "n selected" and "Select all"
    ...    share one line also for the longest source name, and nothing runs past the screen.
    [Tags]    c43
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Open Search Page
    Input Text    id:search-query    mediathek
    Open The Search Options
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='slow']
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Search Shows Three Mediathek Hits
    Click Button    id:search-group-mediathek-select
    Click Button    id:search-group-mediathek-toggle
    Wait Until Element Is Not Visible    id:search-group-mediathek-hits
    Wait Until Keyword Succeeds    5s    0.5s    Element Text Should Be    id:search-group-mediathek-picked    3 selected
    ${toggle}=    Bounding Box    id:search-group-mediathek-toggle
    ${picked}=    Bounding Box    id:search-group-mediathek-picked
    ${select}=    Bounding Box    id:search-group-mediathek-select
    Should Be True    abs(${toggle}[y] - ${select}[y]) < 12    msg=The header is not one line: ${toggle} ${select}
    Should Be True    abs(${picked}[y] - ${select}[y]) < 40    msg=The count is not in the header line: ${picked}
    Should Be True    ${select}[x] + ${select}[width] <= 360    msg=Select all runs past the screen: ${select}
    Should Be True    ${toggle}[x] + ${toggle}[width] <= ${select}[x]    msg=The toggle runs into Select all: ${toggle} ${select}
    Element Text Should Be    id:search-group-mediathek-select    Select all
    Element Attribute Value Should Be    id:search-group-mediathek-select    aria-label    Select all of this source
    Page Should Not Scroll Sideways    The collapsed header    360    strict=${TRUE}


# #139: a source's header sticks to the top edge while its section scrolls, on an opaque background; the
# page reserves room for it so a focused row is not hidden under it.
A Source Header Sticks To The Top While Its Section Scrolls
    [Tags]    c43
    Input Text    id:search-query    viele
    Open The Search Options
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='slow']
    Select Checkbox    xpath=//div[@id='search-sources']//input[@value='many']
    Scroll Element Into The Middle    id:search-submit
    Click Button    id:search-submit
    Wait Until Keyword Succeeds    20s    0.5s    Group Should Hold Hits    many    10
    Wait For The Search To Finish
    Click Button    id:search-group-many-more
    Wait Until Keyword Succeeds    20s    0.5s    Group Should Hold Hits    many    35
    Execute Javascript
    ...    var section = document.getElementById('search-group-many'); window.scrollTo(0, section.getBoundingClientRect().top + window.scrollY + 200);
    Sleep    0.3s
    ${header}=    Bounding Box    id:search-group-many-head
    Should Be True    abs(${header}[y]) <= 1    msg=The header is not stuck to the top: ${header}
    ${background}=    Execute Javascript
    ...    return getComputedStyle(document.getElementById('search-group-many-head')).backgroundColor;
    Should Not Contain    ${background}    rgba    msg=The sticky header is not opaque: ${background}
    ${padding}=    Execute Javascript    return getComputedStyle(document.documentElement).scrollPaddingTop;
    Should Be Equal    ${padding}    64px    msg=No room for the sticky header when focusing a row.
    Element Should Be Visible    id:search-group-many-count
    Element Should Be Visible    id:search-group-many-select

# #139: inside a source the hits are separated by spacing, not by a line. Only the source sections have
# their line. The same holds for the episodes under a podcast show.
There Are No Separator Lines Between Hits
    [Tags]    c43
    Search For Bunny
    ${borders}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('#search-results .search-hit')).map(function (hit) { return getComputedStyle(hit).borderTopWidth + '/' + getComputedStyle(hit).borderBottomWidth; });
    ${any}=    Evaluate    any(border != '0px/0px' for border in $borders)
    Should Not Be True    ${any}    msg=A hit still draws a separator: ${borders}
    Search For Podcasts
    ${show}=    The Show Row    The Fake Hour
    Scroll Element Into The Middle    ${show}//button[contains(@class,'search-episodes-toggle')]
    Click Button    ${show}//button[contains(@class,'search-episodes-toggle')]
    Wait Until Keyword Succeeds    10s    0.5s    Element Count Should Be    ${show}//li[contains(@class,'search-episode')]    5
    ${borders}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('#search-results .search-episode')).map(function (episode) { return getComputedStyle(episode).borderTopWidth + '/' + getComputedStyle(episode).borderBottomWidth; });
    ${any}=    Evaluate    any(border != '0px/0px' for border in $borders)
    Should Not Be True    ${any}    msg=An episode still draws a separator: ${borders}

# #135: a source with thumbnails (the fake "Pictures" answers the query "bilder"; the Archive answers it too, so the
# results mix both). A hit with a picture is a taller row: the 16:9 picture on the left with the duration badge and the
# download icon on it, the text on the right. Hits of a source without pictures stay as they are.
A Source With Thumbnails Shows Picture Rows Beside Their Text
    [Tags]    c43
    Search For Pictures
    Group Should Hold Hits    pics    4
    Group Should Hold Hits    archive    3
    ${row}=    The Picture Row Of    Big Buck Bunny
    # The picture comes from the app's own route and is loaded; the browser never names a host of the source.
    ${sources}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('#search-results img')).map(function (i) { return i.getAttribute('src'); });
    Length Should Be    ${sources}    4
    FOR    ${src}    IN    @{sources}
        Should Start With    ${src}    /api/search/thumb?source=pics&item_id=
    END
    ${page}=    Execute Javascript    return document.documentElement.outerHTML;
    Should Not Contain    ${page}    img.pics.example
    Should Not Contain    ${page}    token=secret
    ${loaded}=    Execute Javascript    return document.querySelector('#search-group-pics-hits li img').naturalWidth;
    Should Be Equal As Integers    ${loaded}    160
    # 16:9, about 200 to 240 px wide, the duration a badge in its bottom right corner.
    ${thumb}=    Bounding Box    ${row}//div[contains(@class,'search-thumb')]
    Should Be True    200 <= ${thumb}[width] <= 240    msg=The picture is ${thumb}[width] px wide.
    ${ratio}=    Evaluate    ${thumb}[width] / ${thumb}[height]
    Should Be True    1.74 <= ${ratio} <= 1.81    msg=The picture is not 16:9: ${thumb}
    Element Text Should Be    ${row}//span[contains(@class,'search-thumb-duration')]    10:35
    ${badge}=    Bounding Box    ${row}//span[contains(@class,'search-thumb-duration')]
    Should Be True    abs(${thumb}[x] + ${thumb}[width] - ${badge}[x] - ${badge}[width]) <= 1
    Should Be True    abs(${thumb}[y] + ${thumb}[height] - ${badge}[y] - ${badge}[height]) <= 1
    # #139: the download icon is clearly bigger and sits in the middle of the picture.
    ${icon}=    Bounding Box    ${row}//button[contains(@class,'search-thumb-download')]
    Should Be True    46 <= ${icon}[width] <= 50    msg=The icon is ${icon}[width] px wide.
    ${icon_mid_x}=    Evaluate    ${icon}[x] + ${icon}[width] / 2
    ${thumb_mid_x}=    Evaluate    ${thumb}[x] + ${thumb}[width] / 2
    ${icon_mid_y}=    Evaluate    ${icon}[y] + ${icon}[height] / 2
    ${thumb_mid_y}=    Evaluate    ${thumb}[y] + ${thumb}[height] / 2
    Should Be True    abs(${icon_mid_x} - ${thumb_mid_x}) <= 1    msg=The icon is not centred: ${icon} ${thumb}
    Should Be True    abs(${icon_mid_y} - ${thumb_mid_y}) <= 1    msg=The icon is not centred: ${icon} ${thumb}
    # The text sits to the right of the picture: title, the small line, the description.
    ${title}=    Bounding Box    ${row}//*[contains(@class,'search-hit-title')]
    Should Be True    ${title}[x] >= ${thumb}[x] + ${thumb}[width]
    Element Should Contain    ${row}//p[contains(@class,'search-hit-meta')]    Blender Foundation
    Element Should Contain    ${row}//p[contains(@class,'search-hit-description')]    A large and lovable rabbit
    Element Should Not Contain    ${row}//p[contains(@class,'search-hit-meta')]    10:35
    # No Download button any more: an icon with a name instead.
    Page Should Not Contain Element    //*[@id='search-group-pics-hits']//button[contains(@class,'primary')]
    Element Attribute Value Should Be    ${row}//button[contains(@class,'search-thumb-download')]
    ...    aria-label    Download: Big Buck Bunny
    # The title and the description keep to two lines, however long they are.
    ${long}=    The Picture Row Of    A very long title
    ${long_title}=    Bounding Box    ${long}//*[contains(@class,'search-hit-title')]
    ${long_text}=    Bounding Box    ${long}//p[contains(@class,'search-hit-description')]
    Should Be True    ${long_title}[height] <= 2 * 15 * 1.3 + 2    msg=The title is ${long_title}[height] px high.
    Should Be True    ${long_text}[height] <= 2 * 13 * 1.4 + 2    msg=The description is ${long_text}[height] px high.
    # The Archive's rows are what they were: no picture, the ordinary Download button.
    Page Should Not Contain Element    //*[@id='search-group-archive-hits']//*[contains(@class,'search-thumb')]
    Element Should Be Visible    //*[@id='search-group-archive-hits']//button[contains(@class,'primary')]
    Element Text Should Be    xpath=(//*[@id='search-group-archive-hits']//button[contains(@class,'search-download')])[1]    Download

A Poster Hit Uses The Portrait Row
    [Documentation]    #145: a 2:3 TMDb-style poster is the second picture form. It keeps the
    ...    shared box, fade and centred download icon, but has no duration badge.
    [Tags]    c43
    Search For Posters
    Group Should Hold Hits    pics    1
    Group Should Hold Hits    archive    3
    ${row}=    The Picture Row Of    Poster Test
    ${src}=    Execute Javascript
    ...    return document.querySelector('#search-group-pics-hits img').getAttribute('src');
    Should Start With    ${src}    /api/search/thumb?source=pics&item_id=poster
    Page Should Not Contain Element    ${row}//span[contains(@class,'search-thumb-duration')]
    Page Should Not Contain Element    ${row}//button[contains(@class,'primary')]
    ${thumb}=    Bounding Box    ${row}//div[contains(@class,'search-thumb')]
    Should Be True    130 <= ${thumb}[width] <= 150    msg=The poster is ${thumb}[width] px wide.
    ${ratio}=    Evaluate    ${thumb}[width] / ${thumb}[height]
    Should Be True    0.64 <= ${ratio} <= 0.69    msg=The picture is not 2:3: ${thumb}
    ${icon}=    Bounding Box    ${row}//button[contains(@class,'search-thumb-download')]
    Should Be True    46 <= ${icon}[width] <= 50    msg=The icon is ${icon}[width] px wide.
    ${icon_mid_x}=    Evaluate    ${icon}[x] + ${icon}[width] / 2
    ${thumb_mid_x}=    Evaluate    ${thumb}[x] + ${thumb}[width] / 2
    ${icon_mid_y}=    Evaluate    ${icon}[y] + ${icon}[height] / 2
    ${thumb_mid_y}=    Evaluate    ${thumb}[y] + ${thumb}[height] / 2
    Should Be True    abs(${icon_mid_x} - ${thumb_mid_x}) <= 1    msg=The icon is not centred: ${icon} ${thumb}
    Should Be True    abs(${icon_mid_y} - ${thumb_mid_y}) <= 1    msg=The icon is not centred: ${icon} ${thumb}
    ${title}=    Bounding Box    ${row}//*[contains(@class,'search-hit-title')]
    Should Be True    ${title}[x] >= ${thumb}[x] + ${thumb}[width]
    Element Attribute Value Should Be    ${row}//button[contains(@class,'search-thumb-download')]
    ...    aria-label    Download: Poster Test

On A Phone The Poster Is Smaller Too
    [Tags]    c43
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Open Search Page
    Search For Posters
    ${row}=    The Picture Row Of    Poster Test
    ${thumb}=    Bounding Box    ${row}//div[contains(@class,'search-thumb')]
    Should Be True    90 <= ${thumb}[width] <= 105    msg=The poster is ${thumb}[width] px wide.
    ${ratio}=    Evaluate    ${thumb}[width] / ${thumb}[height]
    Should Be True    0.64 <= ${ratio} <= 0.69    msg=The picture is not 2:3: ${thumb}
    ${title}=    Bounding Box    ${row}//*[contains(@class,'search-hit-title')]
    Should Be True    ${title}[x] >= ${thumb}[x] + ${thumb}[width]
    Should Be True    ${title}[x] + ${title}[width] <= 360
    Page Should Not Scroll Sideways    the poster row    360

A Source Without Thumbnails Is Not Changed By Them
    [Documentation]    The three Archive hits have the compact one-line row of #104 and the ordinary Download button.
    [Tags]    c43
    Search For Pictures
    FOR    ${index}    IN RANGE    1    4
        ${row}=    Set Variable    xpath=(//*[@id='search-group-archive-hits']/li)[${index}]
        ${box}=    Bounding Box    ${row}
        ${button}=    Bounding Box    ${row}//button[contains(@class,'search-download')]
        Should Be True    ${box}[height] <= ${button}[height] + 2    msg=Archive row ${index} is ${box}[height] px high.
        Page Should Not Contain Element    ${row}//img
        Page Should Not Contain Element    ${row}//*[contains(@class,'search-hit-description')]
    END

The Download Icon Shows On Hover And Starts The Download
    [Tags]    c43
    Search For Pictures
    ${row}=    The Picture Row Of    Big Buck Bunny
    Mouse Over    id:search-query
    Wait Until Keyword Succeeds    3s    0.2s    The Icon Is Hidden Until Hover    ${row}
    Mouse Over    ${row}//div[contains(@class,'search-thumb')]
    Wait Until Keyword Succeeds    3s    0.2s    The Icon Is Shown    ${row}
    ${icon}=    The Icon Of A Row    ${row}
    Open The Download Dialog With    ${icon}
    Element Attribute Value Should Be    ${icon}    aria-haspopup    dialog
    Element Should Contain    id:dl-source    Big Buck Bunny
    Textfield Value Should Be    id:sd0-f-title    Big Buck Bunny
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    ${row}//p[contains(@class,'search-hit-result')]    job #

The Download Icon Can Be Reached And Used With The Keyboard
    [Tags]    c43
    Search For Pictures
    # The group's own buttons come first; the next stop is the icon of the first picture row.
    ${first}=    The Picture Row Of    Big Buck Bunny
    Set Focus To Element    id:search-group-pics-select
    Press Keys    NONE    TAB
    Element Should Be Focused    ${first}//button[contains(@class,'search-thumb-download')]
    # Focused by the keyboard, the icon shows (it fades in, so wait for it), with the normal focus ring.
    Wait Until Keyword Succeeds    3s    0.2s    The Icon Is Shown    ${first}
    ${ring}=    Execute Javascript
    ...    var s = getComputedStyle(document.activeElement); return [s.outlineStyle, s.boxShadow].join('|');
    Should Not Be Equal    ${ring}    none|none    msg=The focused icon shows no focus ring.
    Press Keys    NONE    ENTER
    Wait Until Element Is Visible    css:dialog#download-dialog[open] #dl-search    timeout=10s
    Element Attribute Value Should Be    ${first}//button[contains(@class,'search-thumb-download')]    aria-haspopup    dialog
    # Escape closes the dialog and the focus goes back to the icon that opened it (#140).
    Press Keys    NONE    ESCAPE
    The Dialog Is Gone
    Wait Until Keyword Succeeds    2s    0.1s    Element Should Be Focused    ${first}//button[contains(@class,'search-thumb-download')]
    # Every other row's icon is a real button in the tab order, with a name.
    ${names}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('#search-group-pics-hits .search-thumb-download')).map(function (b) { return b.tagName + ':' + b.getAttribute('aria-label') + ':' + b.tabIndex; });
    Length Should Be    ${names}    4
    Should Contain    ${names}[0]    BUTTON:Download:
    Should Be True    all(name.endswith(':0') for name in $names)

A Picture That Does Not Load Leaves A Placeholder Of The Same Size With The Icon
    [Tags]    c43
    Search For Pictures
    ${good}=    The Picture Row Of    Big Buck Bunny
    ${bad}=    The Picture Row Of    never arrives
    Wait Until Keyword Succeeds    10s    0.5s
    ...    Page Should Contain Element    ${bad}//div[contains(@class,'search-thumb-missing')]
    ${good_box}=    Bounding Box    ${good}//div[contains(@class,'search-thumb')]
    ${bad_box}=    Bounding Box    ${bad}//div[contains(@class,'search-thumb')]
    Should Be Equal As Numbers    ${bad_box}[width]    ${good_box}[width]
    Should Be Equal As Numbers    ${bad_box}[height]    ${good_box}[height]
    Mouse Over    ${bad}//div[contains(@class,'search-thumb')]
    Wait Until Keyword Succeeds    3s    0.2s    The Icon Is Shown    ${bad}
    Element Should Be Visible    ${bad}//button[contains(@class,'search-thumb-download')]
    Element Text Should Be    ${bad}//span[contains(@class,'search-thumb-duration')]    1:01
    # The row still downloads.
    Open The Download Dialog With    ${bad}//button[contains(@class,'search-thumb-download')]
    Close The Search Dialog

The Selected Pictures Are Downloaded Together
    [Tags]    c43
    Search For Pictures
    Click Button    id:search-group-pics-select
    Wait Until Keyword Succeeds    5s    0.5s    Element Text Should Be    id:search-selection-count    4 selected
    Element Text Should Be    id:search-float-download    Download (4)
    Open The Download Dialog With    id:search-float-download
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    id:search-bulk-result    queued
    ${text}=    Get Text    id:search-bulk-result
    Should Match Regexp    ${text}    ^[1-4] queued    msg=The bulk result was: ${text}
    Should Not Contain    ${text}    failed

On A Phone The Picture Row Is Smaller And The Icon Is Always There
    [Documentation]    #135: 120 to 140 px wide on a 360 px phone, the text beside it, the icon visible without hover
    ...    and a 44 px target, nothing past the screen.
    [Tags]    c43
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Open Search Page
    Search For Pictures
    ${row}=    The Picture Row Of    Big Buck Bunny
    ${thumb}=    Bounding Box    ${row}//div[contains(@class,'search-thumb')]
    Should Be True    120 <= ${thumb}[width] <= 140    msg=The picture is ${thumb}[width] px wide.
    ${title}=    Bounding Box    ${row}//*[contains(@class,'search-hit-title')]
    Should Be True    ${title}[x] >= ${thumb}[x] + ${thumb}[width]
    Should Be True    ${title}[x] + ${title}[width] <= 360
    Wait Until Keyword Succeeds    3s    0.2s    The Icon Is Shown    ${row}
    Element Should Be Visible    ${row}//button[contains(@class,'search-thumb-download')]
    ${icon}=    Bounding Box    ${row}//button[contains(@class,'search-thumb-download')]
    Should Be True    52 <= ${icon}[width] <= 56    msg=The icon is ${icon}[width] px wide.
    Should Be True    52 <= ${icon}[height] <= 56    msg=The icon is ${icon}[height] px high.
    Should Be True    ${icon}[x] >= ${thumb}[x] and ${icon}[x] + ${icon}[width] <= ${thumb}[x] + ${thumb}[width]
    ${icon_mid_x}=    Evaluate    ${icon}[x] + ${icon}[width] / 2
    ${thumb_mid_x}=    Evaluate    ${thumb}[x] + ${thumb}[width] / 2
    ${icon_mid_y}=    Evaluate    ${icon}[y] + ${icon}[height] / 2
    ${thumb_mid_y}=    Evaluate    ${thumb}[y] + ${thumb}[height] / 2
    Should Be True    abs(${icon_mid_x} - ${thumb_mid_x}) <= 1    msg=The icon is not centred: ${icon} ${thumb}
    Should Be True    abs(${icon_mid_y} - ${thumb_mid_y}) <= 1    msg=The icon is not centred: ${icon} ${thumb}
    FOR    ${long}    IN    A very long title    never arrives    No duration
        ${long_row}=    The Picture Row Of    ${long}
        ${box}=    Bounding Box    ${long_row}
        Should Be True    ${box}[x] + ${box}[width] <= 360    msg=${long} runs past the screen: ${box}
    END
    ${long}=    The Picture Row Of    A very long title
    ${long_title}=    Bounding Box    ${long}//*[contains(@class,'search-hit-title')]
    Should Be True    ${long_title}[height] <= 2 * 15 * 1.3 + 2    msg=The title is ${long_title}[height] px high.
    Page Should Not Scroll Sideways    The results with pictures    360    strict=${TRUE}
    Open The Download Dialog With    ${row}//button[contains(@class,'search-thumb-download')]
    Page Should Not Scroll Sideways    The open dialog    360    strict=${TRUE}
    Close The Search Dialog


# #136: podcasts in the search. The fake "Podcast Index" answers the query "podcasts" with two shows; its first two
# episodes are the ones the stand-in feed really has (so they can be downloaded), the others only the directory knows.
A Podcast Hit Is A Picture Row With Subscribe And Episodes And No Download
    [Tags]    c43
    Search For Podcasts
    Group Should Hold Hits    podcastindex    2
    ${row}=    The Show Row    The Fake Hour
    ${thumb}=    Bounding Box    ${row}//div[contains(@class,'search-thumb')]
    Should Be True    200 <= ${thumb}[width] <= 240    msg=The artwork is ${thumb}[width] px wide.
    ${loaded}=    Execute Javascript    return document.querySelector('#search-group-podcastindex-hits li img').naturalWidth;
    Should Be Equal As Integers    ${loaded}    160
    Page Should Not Contain Element    ${row}//button[contains(@class,'search-download')]
    Page Should Not Contain Element    ${row}//button[contains(@class,'search-thumb-download')]
    Page Should Not Contain Element    ${row}//input[@type='checkbox']
    Element Should Be Visible    ${row}//button[contains(@class,'search-subscribe-button')]
    Element Should Be Visible    ${row}//button[contains(@class,'search-episodes-toggle')]
    Element Should Contain    ${row}//p[contains(@class,'search-hit-meta')]    Fake Audio
    Element Should Contain    ${row}//p[contains(@class,'search-hit-meta')]    30 episodes
    Element Should Contain    ${row}//p[contains(@class,'search-hit-description')]    All about The Fake Hour
    # A show is no file: no "Select all" for a source of shows, and nothing of it in the bulk selection (the
    # Archive's three hits are selected, the two shows are not).
    Element Should Not Be Visible    id:search-group-podcastindex-select
    Click Button    id:search-select-all
    Wait Until Keyword Succeeds    5s    0.5s    Element Text Should Be    id:search-selection-count    3 selected
    # The Archive's rows are as before; its YouTube-like video also offers its channel.
    Element Should Be Visible    //*[@id='search-group-archive-hits']//button[contains(@class,'primary')]
    ${video}=    The Row Of A Hit    Blender Open Movie
    # #139: the YouTube hit names its channel; since #150 the name is the button that opens the channel's popup.
    Element Text Should Be    ${video}//button[contains(@class,'search-channel-link')]    Blender
    Element Should Be Visible    ${video}//button[contains(@class,'search-subscribe-button')]
    Element Text Should Be    ${video}//button[contains(@class,'search-subscribe-button')]    Subscribe to channel
    # The source without its API key is listed, greyed out, with the hint, and never asked.
    Open The Search Options
    Element Should Contain    id:search-sources    API key missing
    ${keyless}=    Get Element Count    xpath=//div[@id='search-sources']//input[@value='keyless' and @disabled]
    Should Be Equal As Integers    ${keyless}    1
    Page Should Not Contain Element    id:search-group-keyless

A Podcast Can Be Subscribed From The Results And Shows Up On The Podcast Page
    [Tags]    c43
    [Teardown]    Unsubscribe And Check The Console    podcast    Search Podcast Folder
    Search For Podcasts
    ${row}=    The Show Row    The Fake Hour
    # #140: Subscribe opens the dialog of the input page's feed variant (name, older episodes), not an inline editor.
    Open The Download Dialog With    ${row}//button[contains(@class,'search-subscribe-button')]    dl-show
    Element Should Contain    id:dl-title    Subscribe to a podcast
    Textfield Value Should Be    id:sh-name    The Fake Hour
    Input Text    id:sh-name    Search Podcast Folder
    Submit The Dialog
    The Dialog Is Gone
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    ${row}//p[contains(@class,'search-sub-result')]    Search Podcast Folder
    Element Text Should Be    ${row}//span[contains(@class,'search-subscribed')]    Subscribed
    Page Should Not Contain Element    ${row}//button[contains(@class,'search-subscribe-button')]
    # It is on the podcast page ...
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:subs-podcast-list    Search Podcast Folder
    # ... and a new search knows it: the row says "Subscribed" at once.
    Open Search Page
    Search For Podcasts
    ${again}=    The Show Row    The Fake Hour
    Element Text Should Be    ${again}//span[contains(@class,'search-subscribed')]    Subscribed
    Page Should Not Contain Element    ${again}//button[contains(@class,'search-subscribe-button')]
    ${other}=    The Show Row    Second Show
    Element Should Be Visible    ${other}//button[contains(@class,'search-subscribe-button')]

A YouTube Hit Can Be Followed As A Channel
    [Tags]    c43
    [Teardown]    Unsubscribe And Check The Console    channel    Search Hit Channel
    Search For Podcasts
    ${video}=    The Row Of A Hit    Blender Open Movie
    # The channel's dialog is the input page's channel variant: name, target, resolution, older videos, whole channel.
    Open The Download Dialog With    ${video}//button[contains(@class,'search-subscribe-button')]    dl-channel
    Element Should Contain    id:dl-title    Subscribe to a channel
    Element Should Be Visible    id:ch-target
    Element Should Be Visible    id:ch-backfill
    Element Should Be Visible    id:ch-whole
    Input Text    id:ch-name    Search Hit Channel
    Submit The Dialog
    The Dialog Is Gone
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    ${video}//p[contains(@class,'search-sub-result')]    Search Hit Channel
    Element Text Should Be    ${video}//span[contains(@class,'search-subscribed')]    Subscribed
    Go To    ${BASE_URL}/#subscriptions
    Reload Page
    Wait Until Keyword Succeeds    15s    0.5s    Element Should Contain    id:subs-youtube-list    Search Hit Channel

The Episodes Of A Podcast Open Five First Then Twenty More And One Downloads
    [Tags]    c43
    Search For Podcasts
    ${row}=    The Show Row    The Fake Hour
    ${toggle}=    Set Variable    ${row}//button[contains(@class,'search-episodes-toggle')]
    Element Attribute Value Should Be    ${toggle}    aria-expanded    false
    Scroll Element Into The Middle    ${toggle}
    Click Button    ${toggle}
    Wait Until Element Is Visible    ${row}//li[contains(@class,'search-episode')]
    Element Attribute Value Should Be    ${toggle}    aria-expanded    true
    Wait Until Keyword Succeeds    10s    0.5s    Element Count Should Be    ${row}//li[contains(@class,'search-episode')]    5
    Wait Until Keyword Succeeds    10s    0.5s    The Pictures Of The Results Have Arrived
    Element Should Be Visible    ${row}//button[contains(@class,'search-episodes-more')]
    Element Text Should Be    ${row}//button[contains(@class,'search-episodes-more')]    +20 more
    # An episode is a picture row with the download icon (hover shows it on a computer), the duration and the date.
    ${first}=    Set Variable    xpath=(//*[@id='search-group-podcastindex-hits']/li[contains(.,'The Fake Hour')]//li[contains(@class,'search-episode')])[1]
    Element Should Contain    ${first}//span[contains(@class,'search-thumb-duration')]    10:01
    Element Attribute Value Should Be    ${first}//button[contains(@class,'search-thumb-download')]    aria-label    Download: Episode 1 of 7001
    Mouse Over    ${first}//div[contains(@class,'search-thumb')]
    Wait Until Keyword Succeeds    3s    0.2s    The Icon Is Shown    ${first}
    Open The Download Dialog With    ${first}//button[contains(@class,'search-thumb-download')]
    # The dialog names the episode and its show and has nothing to fill in (#140).
    Element Should Contain    id:dl-source    Episode 1 of 7001
    Element Should Contain    id:dl-search    The Fake Hour
    Confirm The Search Dialog
    The Dialog Is Gone
    Wait Until Keyword Succeeds    20s    0.5s
    ...    Element Should Contain    ${first}//p[contains(@class,'search-hit-result')]    queued as job #
    # The same episode again is the same job, like on the input page: "already in the system", or, when the stand-in
    # download has failed meanwhile, the same failed job queued again; either way job number and row stay the same.
    ${text}=    Get Text    ${first}//p[contains(@class,'search-hit-result')]
    ${job}=    Evaluate    __import__('re').search(r'job #(\\d+)', $text).group(1)
    Open The Download Dialog With    ${first}//button[contains(@class,'search-thumb-download')]
    Confirm The Search Dialog
    The Dialog Is Gone
    Wait Until Keyword Succeeds    5s    0.5s
    ...    Element Should Contain    ${first}//p[contains(@class,'search-hit-result')]    job #${job}
    Element Should Not Contain    ${first}//p[contains(@class,'search-hit-result')]    failed
    # An episode that only the directory knows says so instead of failing silently.
    ${third}=    Set Variable    xpath=(//*[@id='search-group-podcastindex-hits']/li[contains(.,'The Fake Hour')]//li[contains(@class,'search-episode')])[3]
    Mouse Over    ${third}//div[contains(@class,'search-thumb')]
    Open The Download Dialog With    ${third}//button[contains(@class,'search-thumb-download')]
    Confirm The Search Dialog
    # The refusal stays inside the dialog next to the button, where the person is looking (#140).
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:dl-error    not in the feed
    Element Should Be Visible    id:download-dialog
    Close The Search Dialog
    # Then twenty more per click, until the list ends.
    Click Button    ${row}//button[contains(@class,'search-episodes-more')]
    Wait Until Keyword Succeeds    10s    0.5s    Element Count Should Be    ${row}//li[contains(@class,'search-episode')]    25
    Click Button    ${row}//button[contains(@class,'search-episodes-more')]
    Wait Until Keyword Succeeds    10s    0.5s    Element Count Should Be    ${row}//li[contains(@class,'search-episode')]    30
    Wait Until Element Is Not Visible    ${row}//button[contains(@class,'search-episodes-more')]
    # Closing hides the list; opening it again does not ask the server again.
    Scroll Element Into The Middle    ${toggle}
    Click Button    ${toggle}
    Wait Until Element Is Not Visible    ${row}//li[contains(@class,'search-episode')][1]
    Scroll Element Into The Middle    ${toggle}
    Click Button    ${toggle}
    Wait Until Element Is Visible    ${row}//li[contains(@class,'search-episode')][1]
    Element Count Should Be    ${row}//li[contains(@class,'search-episode')]    30

The Podcast Actions Work With The Keyboard
    [Tags]    c43
    Search For Podcasts
    ${row}=    The Show Row    The Fake Hour
    ${subscribe}=    Set Variable    ${row}//button[contains(@class,'search-subscribe-button')]
    ${toggle}=    Set Variable    ${row}//button[contains(@class,'search-episodes-toggle')]
    Set Focus To Element    ${subscribe}
    Press Keys    NONE    ENTER
    Wait Until Element Is Visible    css:dialog#download-dialog[open] #dl-show    timeout=10s
    Element Attribute Value Should Be    ${subscribe}    aria-haspopup    dialog
    ${field}=    Execute Javascript    return document.activeElement.type + ':' + document.activeElement.value;
    Should Be Equal    ${field}    text:The Fake Hour
    # Escape closes the dialog and puts the focus back on the button.
    Press Keys    NONE    ESCAPE
    The Dialog Is Gone
    Wait Until Keyword Succeeds    2s    0.1s    Element Should Be Focused    ${subscribe}
    # The next stop is the episodes toggle; Enter opens the list.
    Press Keys    NONE    TAB
    Element Should Be Focused    ${toggle}
    Press Keys    NONE    ENTER
    Wait Until Keyword Succeeds    10s    0.5s    Element Count Should Be    ${row}//li[contains(@class,'search-episode')]    5
    # The first episode's icon is the next stop after the toggle, and shows with the focus.
    Wait Until Keyword Succeeds    10s    0.5s    The Pictures Of The Results Have Arrived
    ${icon}=    Set Variable    ${row}//li[contains(@class,'search-episode')][1]//button[contains(@class,'search-thumb-download')]
    Set Focus To Element    ${toggle}
    Press Keys    NONE    TAB
    Element Should Be Focused    ${icon}
    Wait Until Keyword Succeeds    3s    0.2s    The Icon Is Shown    ${row}//li[contains(@class,'search-episode')][1]

On A Phone The Show Row Fits And The Podcast Actions Are Touch Targets
    [Documentation]    #136: 120 to 140 px artwork on a 360 px phone, Subscribe and Episodes 44 px high and inside the screen, the
    ...    editor and the episode list open without scrolling sideways.
    [Tags]    c43
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Open Search Page
    Search For Podcasts
    ${row}=    The Show Row    The Fake Hour
    ${thumb}=    Bounding Box    ${row}//div[contains(@class,'search-thumb')]
    Should Be True    120 <= ${thumb}[width] <= 140    msg=The artwork is ${thumb}[width] px wide.
    FOR    ${class}    IN    search-subscribe-button    search-episodes-toggle
        ${box}=    Bounding Box    ${row}//button[contains(@class,'${class}')]
        Should Be True    ${box}[height] >= 44    msg=${class} is ${box}[height] px high.
        Should Be True    ${box}[x] + ${box}[width] <= 360    msg=${class} runs past the screen: ${box}
    END
    Page Should Not Scroll Sideways    The podcast results    360    strict=${TRUE}
    Scroll Element Into The Middle    ${row}//button[contains(@class,'search-subscribe-button')]
    Open The Download Dialog With    ${row}//button[contains(@class,'search-subscribe-button')]    dl-show
    Page Should Not Scroll Sideways    The subscribe dialog    360    strict=${TRUE}
    Close The Search Dialog
    Scroll Element Into The Middle    ${row}//button[contains(@class,'search-episodes-toggle')]
    Click Button    ${row}//button[contains(@class,'search-episodes-toggle')]
    Wait Until Keyword Succeeds    5s    0.2s    Element Attribute Value Should Be
    ...    ${row}//button[contains(@class,'search-episodes-toggle')]    aria-expanded    true
    Wait Until Keyword Succeeds    10s    0.5s    Element Count Should Be    ${row}//li[contains(@class,'search-episode')]    5
    Wait Until Keyword Succeeds    10s    0.5s    The Pictures Of The Results Have Arrived
    ${icon}=    Set Variable    ${row}//li[contains(@class,'search-episode')][1]//button[contains(@class,'search-thumb-download')]
    Wait Until Keyword Succeeds    3s    0.2s    The Icon Is Shown    ${row}//li[contains(@class,'search-episode')][1]
    ${size}=    Bounding Box    ${icon}
    Should Be True    ${size}[width] >= 44 and ${size}[height] >= 44    msg=The icon is ${size}[width] x ${size}[height] px.
    Page Should Not Scroll Sideways    The open episode list    360    strict=${TRUE}

# #159: nothing is ticked for an account without a stored choice, "Select all" ticks only the usable sources and
# follows the single boxes, the button is off with nothing ticked, and the last submitted choice belongs to the
# account on the server: it comes back after a reload and in a fresh sign-in, and another account does not see it.
Nothing Is Ticked At First And Select All Follows The Single Boxes
    [Tags]    c159
    [Teardown]    Back To The Admin And Check The Console
    Make A Helper Account    chooser
    Log Out
    Sign In As    chooser    ${HELPER_PASSWORD}
    Open The Search Page Of The Signed In User
    ${n}=    Checked Sources
    Should Be Equal As Integers    ${n}    0
    Element Attribute Value Should Be    id:search-options-toggle    data-count    0
    Element Should Not Be Visible    id:search-sources-hint
    Element Should Be Enabled    id:search-submit
    Open The Search Options
    Element Should Contain    id:search-options-head    Select all
    ${state}=    The All Box Says
    Should Be Equal    ${state}    none
    Click Element    id:search-sources-all
    ${n}=    Checked Sources
    Should Be Equal As Integers    ${n}    7    msg=Select all must tick the seven usable sources and not the two that are off.
    ${stray}=    Get Element Count    css:#search-sources input:disabled:checked
    Should Be Equal As Integers    ${stray}    0
    ${state}=    The All Box Says
    Should Be Equal    ${state}    all
    Element Should Not Be Visible    id:search-sources-hint
    Element Should Be Enabled    id:search-submit
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    ${state}=    The All Box Says
    Should Be Equal    ${state}    some
    Element Attribute Value Should Be    id:search-options-toggle    data-count    6
    Click Element    id:search-sources-all
    ${state}=    The All Box Says
    Should Be Equal    ${state}    all
    Click Element    id:search-sources-all
    ${n}=    Checked Sources
    Should Be Equal As Integers    ${n}    0
    # Nothing ticked is no error by itself (#160): the hint waits for a search attempt, the button stays on.
    Element Should Not Be Visible    id:search-sources-hint
    Element Should Be Enabled    id:search-submit

The Last Submitted Choice Comes Back After A Reload And In A Fresh Session But Not For Another User
    [Tags]    c159
    [Teardown]    Back To The Admin And Check The Console
    Make A Helper Account    chooser2
    Make A Helper Account    other159
    Log Out
    Sign In As    chooser2    ${HELPER_PASSWORD}
    Open The Search Page Of The Signed In User
    Search With Only These Sources    archive    slow
    # Ticking without searching is not a choice: the page is left and opened again.
    Open The Search Options
    Select Checkbox    xpath=//div[@id='search-sources']//input[@value='many']
    Open The Search Page Of The Signed In User
    Sources Ticked Are    archive    slow
    ${state}=    The All Box Says
    Should Be Equal    ${state}    some
    Element Attribute Value Should Be    id:search-options-toggle    data-count    2
    # A fresh browser session of the same user: signed out and in again.
    Log Out
    Sign In As    chooser2    ${HELPER_PASSWORD}
    Open The Search Page Of The Signed In User
    Sources Ticked Are    archive    slow
    # Another user has no choice of their own.
    Log Out
    Sign In As    other159    ${HELPER_PASSWORD}
    Open The Search Page Of The Signed In User
    ${n}=    Checked Sources
    Should Be Equal As Integers    ${n}    0
    Element Should Be Enabled    id:search-submit

# #160: "Select all" is on the line of the word "Sources", right next to it (a computer and a phone), also while the
# panel is closed; it is still a real checkbox with its label.
Select All Sits On The Line Of The Word Sources
    [Tags]    c160
    Element Should Be Visible    id:search-sources-all
    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    false
    The Select All Box Is Next To Sources    1280
    Element Should Be Visible    css:label[for=search-sources-all]
    Element Should Contain    css:label[for=search-sources-all]    Select all

Select All Sits On The Line Of The Word Sources On A Phone
    [Tags]    c160
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Open Search Page
    The Select All Box Is Next To Sources    360

The Hint Waits For A Search Without A Source
    [Documentation]    #160: not shown at first or while ticking; shown (and the sources opened, "Select all" focused) after
    ...    a search is tried with nothing ticked; gone when one is ticked. The button stays on, nothing is sent.
    [Tags]    c160
    Wait For The Sources To Load
    Execute Javascript
    ...    document.querySelectorAll('#search-sources input').forEach(function (b) { b.checked = false; }); document.querySelector('#search-sources input').dispatchEvent(new Event('change', {bubbles: true}));
    ${n}=    Checked Sources
    Should Be Equal As Integers    ${n}    0
    Element Should Not Be Visible    id:search-sources-hint
    Element Should Be Enabled    id:search-submit
    Input Text    id:search-query    bunny
    Click Button    id:search-submit
    Wait Until Element Is Visible    id:search-sources-hint
    Element Should Contain    id:search-sources-hint    Please choose at least one source.
    Element Attribute Value Should Be    id:search-sources-hint    role    status
    Element Attribute Value Should Be    id:search-options-toggle    aria-expanded    true
    Element Should Be Focused    id:search-sources-all
    Wait For The Collapse
    Element Should Be Enabled    id:search-submit
    ${hits}=    Get Element Count    css:li.search-hit
    Should Be Equal As Integers    ${hits}    0    msg=A search without a source must send nothing.
    Element Attribute Value Should Be    id:search-results    aria-busy    false
    Select Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Element Should Not Be Visible    id:search-sources-hint
    # Unticking it again is no new attempt: the hint stays away until the next search.
    Unselect Checkbox    xpath=//div[@id='search-sources']//input[@value='archive']
    Element Should Not Be Visible    id:search-sources-hint
    # Enter in the field is an attempt too.
    Press Key    id:search-query    \\13
    Wait Until Element Is Visible    id:search-sources-hint
    Click Element    id:search-sources-all
    Element Should Not Be Visible    id:search-sources-hint

The Search Button Is Inside The Field And Enter Still Searches
    [Documentation]    #160: a magnifier icon button at the right end of the field, an accessible name in both languages,
    ...    Enter searches too; the field keeps its rounding.
    [Tags]    c160
    The Button Is Inside The Field    id:search-query    id:search-submit
    Element Attribute Value Should Be    id:search-submit    aria-label    Search
    Element Should Not Contain    id:search-submit    Search
    ${radius}=    Execute Javascript    return getComputedStyle(document.getElementById('search-query')).borderTopLeftRadius
    Should Be Equal    ${radius}    10px
    Tick Every Source
    Input Text    id:search-query    bunny
    Press Key    id:search-query    \\13
    Wait Until Keyword Succeeds    20s    0.5s    Search Shows Three Hits
    Wait For The Search To Finish
    Input Text    id:search-query    bunny
    Click Button    id:search-submit
    Wait Until Keyword Succeeds    20s    0.5s    Search Shows Three Hits
    Wait For The Search To Finish
    [Teardown]    Run Keywords    Use English    AND    The Browser Console Is Clean

The Search Button Has A German Name
    [Tags]    c160
    Click Element    id:lang
    Wait Until Keyword Succeeds    5s    0.2s    Element Attribute Value Should Be    id:search-submit    aria-label    Suchen
    [Teardown]    Run Keywords    Use English    AND    The Browser Console Is Clean

The Search Button Stays Inside The Field On A Phone
    [Tags]    c160
    [Teardown]    Close The Phone
    Open A Phone    360    740
    Open Search Page
    The Button Is Inside The Field    id:search-query    id:search-submit
    ${button}=    Bounding Box    id:search-submit
    Should Be True    ${button}[width] >= 44 and ${button}[height] >= 44    msg=The search button is no touch target: ${button}
    ${field}=    Bounding Box    id:search-query
    Should Be True    ${field}[x] + ${field}[width] <= 360    msg=The field runs past the screen: ${field}
    Page Should Not Scroll Sideways    The search page    360    strict=${TRUE}
    Tick Every Source
    Input Text    id:search-query    bunny
    Click Button    id:search-submit
    Wait Until Keyword Succeeds    20s    0.5s    Search Shows Three Hits
    Wait For The Search To Finish
