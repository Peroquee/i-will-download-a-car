*** Settings ***
Documentation     The channel popup (#150): every video of a YouTube channel as tiles, opened from the channel name of a
...               YouTube hit in the search. The stand-in listing (tests/ui/test_c60_ui_robot.py, `StandInTiles`) gives 60
...               videos a day apart, two finished live streams for the hit's channel and marks two of the videos as
...               already downloaded / queued. The rules of the listing, the cache and the routes are in the unit
...               tests; here the page: the tiles and their pictures, scrolling, the marks, the selection and the one
...               download dialog, the Videos | Livestreams switch, the keyboard and a phone.
Library           Collections
Resource          resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Setup        Open The Search Page And The Popup
Test Teardown     Finish The Popup Case

*** Variables ***
${TILE}           css:#cp-grid li.tile

*** Keywords ***
Open The Search Page And The Popup
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Wait Until Element Is Not Visible    id:js-warning
    Use English
    Wait Until Element Is Visible    id:search-options-toggle
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    id:search-options-summary    sources
    Search For Bunny
    Scroll Element Into The Middle    css:.search-channel-link
    Click Button    css:.search-channel-link
    Wait Until Element Is Visible    css:dialog#channel-popup[open] #cp-grid li.tile    timeout=15s
    Wait For The Collapse

Finish The Popup Case
    Run Keyword And Ignore Error    Press Keys    NONE    ESCAPE
    The Browser Console Is Clean

Tile Count
    ${n}=    Get Element Count    ${TILE}
    RETURN    ${n}

Tile With Title
    [Arguments]    ${text}
    RETURN    xpath=//ul[@id='cp-grid']/li[contains(.,'${text}')]

*** Test Cases ***
The Channel Name Of A YouTube Hit Opens A Popup With The First Page Of Tiles
    Element Text Should Be    id:cp-title    Blender
    ${n}=    Tile Count
    Should Be Equal As Integers    ${n}    24
    Element Should Contain    ${TILE}    Popup video 1
    # newest first: video 1 is a day old, video 24 is three weeks and three days old
    ${titles}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('#cp-grid .tile-title')).map(function (n) { return n.textContent.split(' with ')[0]; });
    Should Be Equal    ${titles}[0]    Popup video 1
    Should Be Equal    ${titles}[23]    Popup video 24
    Element Should Contain    css:#cp-grid li.tile .tile-meta    yesterday
    Element Should Contain    css:#cp-grid li.tile .tile-meta    views
    Element Should Be Visible    css:#cp-grid li.tile .search-thumb-duration
    Element Text Should Be    id:cp-download    Download (0)
    Element Should Be Disabled    id:cp-download

The Pictures Are The Apps Own And Nothing Is Fetched From YouTube
    Wait Until Keyword Succeeds    10s    0.5s    The Visible Tile Pictures Have Arrived
    ${sources}=    Execute Javascript
    ...    return Array.from(document.querySelectorAll('#cp-grid img')).map(function (i) { return i.getAttribute('src'); });
    FOR    ${src}    IN    @{sources}
        Should Start With    ${src}    /api/search/thumb?source=archive&item_id=pop
    END

A Tile Whose Picture Is Missing Is Not A Hole
    [Documentation]    The picture box has its own surface (not the dialog's colour) and shows the channel's letter; the
    ...    duration badge stays on top of it. (The stand-in serves every picture, so two are made "missing" here.)
    Wait Until Keyword Succeeds    10s    0.5s    The Visible Tile Pictures Have Arrived
    Make Two Pictures Missing
    ${tile}=    Tile With Title    Popup video 5
    Element Should Be Visible    ${tile}//span[contains(@class,'tile-fallback-letter')]
    Element Text Should Be    ${tile}//span[contains(@class,'tile-fallback-letter')]    B
    Element Should Be Visible    ${tile}//span[contains(@class,'search-thumb-duration')]
    ${box}=    Execute Javascript    return getComputedStyle(document.querySelector('#cp-grid li:nth-child(5) .search-thumb')).backgroundColor;
    ${dialog}=    Execute Javascript    return getComputedStyle(document.getElementById('channel-popup')).backgroundColor;
    Should Not Be Equal    ${box}    ${dialog}    msg=The picture box has the dialog's own colour: it is a hole.
    # the badge is painted above the fallback: the element at the badge's centre is the badge
    ${top}=    Execute Javascript
    ...    var b = document.querySelector('#cp-grid li:nth-child(5) .search-thumb-duration'); var r = b.getBoundingClientRect(); var e = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return e === b;
    Should Be True    ${top}

The Video That Is Already Downloaded Is Marked
    [Documentation]    Popup video 2 has a finished job (seeded); the "Queued" mark is in the unit and node tests, a waiting
    ...    download would change what the dashboard suite counts.
    ${done}=    Tile With Title    Popup video 2
    Element Text Should Be    ${done}//p[contains(@class,'tile-state')]    Already downloaded
    ${plain}=    Tile With Title    Popup video 4
    Element Text Should Be    ${plain}//p[contains(@class,'tile-state')]    ${EMPTY}

Scrolling Loads The Next Page And Never The Whole Channel At Once
    ${n}=    Tile Count
    Should Be Equal As Integers    ${n}    24
    Execute Javascript    var b = document.getElementById('cp-body'); b.scrollTop = b.scrollHeight;
    Wait Until Keyword Succeeds    10s    0.5s    Tile Count Should Be    48
    Execute Javascript    var b = document.getElementById('cp-body'); b.scrollTop = b.scrollHeight;
    Wait Until Keyword Succeeds    10s    0.5s    Tile Count Should Be    60
    Execute Javascript    var b = document.getElementById('cp-body'); b.scrollTop = b.scrollHeight;
    Sleep    0.5s
    Tile Count Should Be    60
    Element Should Not Be Visible    id:cp-more

Selected Tiles Go To The One Download Dialog And Are Queued
    ${first}=    Tile With Title    Popup video 5
    ${second}=    Tile With Title    Popup video 6
    Click Element    ${first}//label[contains(@class,'tile-select')]
    Click Element    ${second}//label[contains(@class,'tile-select')]
    Element Text Should Be    id:cp-download    Download (2)
    Open The Download Dialog With    id:cp-download
    Element Should Contain    id:dl-title    2
    Select From List By Value    id:sd0-target    video
    Confirm The Search Dialog
    Wait Until Keyword Succeeds    20s    0.5s    Element Should Contain    id:search-bulk-result    2 queued
    The Dialog Is Gone
    # the popup is still open behind it and the two tiles say what happened
    Element Should Be Visible    css:dialog#channel-popup[open]
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Contain    ${first}//p[contains(@class,'tile-state')]    job #

The Icon Of A Tile Downloads That Video Alone
    ${tile}=    Tile With Title    Popup video 9
    Mouse Over    ${tile}//div[contains(@class,'search-thumb')]
    Open The Download Dialog With    ${tile}//button[contains(@class,'search-thumb-download')]
    Element Should Contain    id:dl-source    Popup video 9
    Close The Search Dialog
    Element Should Be Visible    css:dialog#channel-popup[open]

The Switch Shows Finished Live Streams Of A Channel That Has Them
    Wait Until Keyword Succeeds    10s    0.5s    Element Should Be Visible    id:cp-tabs
    Element Attribute Value Should Be    id:cp-tab-videos    aria-pressed    true
    Click Button    id:cp-tab-streams
    Wait Until Keyword Succeeds    10s    0.5s    Tile Count Should Be    2
    Element Attribute Value Should Be    id:cp-tab-streams    aria-pressed    true
    Element Should Contain    ${TILE}    Finished stream 1
    Element Should Contain    css:#cp-grid li.tile .tile-meta    Live stream
    Click Button    id:cp-tab-videos
    Wait Until Keyword Succeeds    10s    0.5s    Tile Count Should Be    24

The Popup Works With The Keyboard And Gives The Focus Back
    [Documentation]    Tab reaches the tiles' tick boxes, Space ticks, Esc closes and the focus is back on the channel name.
    Set Focus To Element    css:#cp-grid li.tile .tile-check
    Press Keys    None    SPACE
    Element Text Should Be    id:cp-download    Download (1)
    Press Keys    None    ESCAPE
    Wait Until Element Is Not Visible    id:channel-popup
    Element Should Be Focused    css:.search-channel-link
    Press Keys    None    ENTER
    Wait Until Element Is Visible    css:dialog#channel-popup[open] #cp-grid li.tile    timeout=15s
    Element Text Should Be    id:cp-download    Download (0)

On A Phone The Tiles Are Two Columns And Nothing Scrolls Sideways
    [Documentation]    360 px: two tiles per row, the footer button inside the screen, no sideways scroll.
    [Teardown]    Close The Phone
    Press Keys    NONE    ESCAPE
    Open A Phone    360    740
    Go To    ${BASE_URL}/search
    Wait Until Element Is Visible    id:search
    Use English
    Search For Bunny
    Scroll Element Into The Middle    css:.search-channel-link
    Click Button    css:.search-channel-link
    Wait Until Element Is Visible    css:dialog#channel-popup[open] #cp-grid li.tile    timeout=15s
    Wait For The Collapse
    ${first}=    Bounding Box    xpath=(//ul[@id='cp-grid']/li)[1]
    ${second}=    Bounding Box    xpath=(//ul[@id='cp-grid']/li)[2]
    ${third}=    Bounding Box    xpath=(//ul[@id='cp-grid']/li)[3]
    Should Be True    abs(${first}[y] - ${second}[y]) < 4    msg=The first two tiles are not side by side: ${first} ${second}
    Should Be True    ${third}[y] > ${first}[y] + 40    msg=The third tile is not on the second row: ${third}
    Should Be True    ${second}[x] + ${second}[width] <= 360    msg=The second column runs past the screen: ${second}
    ${button}=    Bounding Box    id:cp-download
    Should Be True    ${button}[x] + ${button}[width] <= 360    msg=The footer button runs past the screen: ${button}
    Page Should Not Scroll Sideways    The channel popup    360    strict=${TRUE}

*** Keywords ***
Make Two Pictures Missing
    [Documentation]    What a picture that never arrives looks like: no loaded mark, the box's own "missing" class.
    Execute Javascript    document.querySelectorAll('#cp-grid li:nth-child(5) .search-thumb, #cp-grid li:nth-child(6) .search-thumb').forEach(function (box) { box.classList.remove('tile-loaded'); box.classList.add('search-thumb-missing'); });

Tile Count Should Be
    [Arguments]    ${expected}
    ${n}=    Tile Count
    Should Be Equal As Integers    ${n}    ${expected}
