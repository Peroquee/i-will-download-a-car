*** Settings ***
Documentation     The input page is one field; "Continue" opens the download dialog (#140) with only the fields of
...               what was pasted. What the page and the dialog refuse, before and after the server is asked.
Resource    resources/common.resource
Suite Setup       Open The App And Sign In As Admin
Suite Teardown    Close All Browsers
Test Teardown     The Browser Console Is Clean
Test Setup        Open Input Page

*** Variables ***
# Provoked on purpose: every case here submits something the server must refuse (422).
${CONSOLE_IGNORE}    the server responded with a status of 422
${MAGNET}    magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa

*** Test Cases ***
An Empty Field Asks For A Link And Opens No Dialog
    Submit The Form
    Assert Field Error    link-error    Please fill this in.
    Assert Field Invalid    link
    Wait Until Element Is Not Visible    id:download-dialog

The Video Dialog Requires A Channel And A Title
    Open The Dialog    https://www.youtube.com/watch?v=aqz-KE-bpKQ    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Input Text    id:f-channel    ${EMPTY}
    Input Text    id:f-yt-title    ${EMPTY}
    Submit The Dialog
    Assert Field Error    f-channel-error    Please fill this in.
    Assert Field Error    f-yt-title-error    Please fill this in.
    Assert Field Invalid    f-channel
    Assert Field Invalid    f-yt-title
    Element Should Be Visible    id:download-dialog

A YouTube Address That Is Neither A Video Nor A Channel Is Refused
    Input Text    id:link    https://www.youtube.com/playlist?list=PL123
    Submit The Form
    Assert Field Error    link-error    neither a video nor a channel
    Assert Field Invalid    link
    Wait Until Element Is Not Visible    id:download-dialog

The Magnet Dialog Asks For The Media Type First And Then For Its Fields
    Open The Dialog    ${MAGNET}    magnet
    Element Should Be Disabled    id:dl-submit
    Element Should Not Be Visible    css:.type-fields[data-type=movies]
    Choose The Media Type    movies
    Element Should Be Enabled    id:dl-submit
    Submit The Dialog
    Assert Field Error    f-movie-title-error    Please fill this in.
    Assert Field Error    f-year-error    Please fill this in.
    Element Should Be Visible    id:download-dialog

The Movie Package Checkbox Is Only Shown For Movies
    Open The Dialog    ${MAGNET}    magnet
    Choose The Media Type    movies
    Element Should Be Visible    id:movie-paket
    Choose The Media Type    series
    Element Should Not Be Visible    id:movie-paket
    Choose The Media Type    movies
    Element Should Be Visible    id:movie-paket

An Invalid Magnet Link Is Refused By The Server Inside The Dialog
    Open The Dialog    magnet:?xt=urn:btih:not-a-valid-hash    magnet
    Choose The Media Type    movies
    Input Text    id:f-movie-title    A Film
    Input Text    id:f-year    2000
    Submit The Dialog
    Assert Field Error    dl-error    This is not a valid magnet link.
    Element Should Be Visible    id:download-dialog

A Year Outside The Range Is Refused
    Open The Dialog    ${MAGNET}    magnet
    Choose The Media Type    movies
    Input Text    id:f-movie-title    A Film
    Input Text    id:f-year    1066
    Submit The Dialog
    Assert Field Error    f-year-error    Year between 1870
    Assert Field Invalid    f-year

A Season Must Be A Season Range Or List
    Open The Dialog    ${MAGNET}    magnet
    Choose The Media Type    series
    Input Text    id:f-series-title    A Show
    Input Text    id:f-season    x
    Submit The Dialog
    Assert Field Error    f-season-error    Invalid season.
    Assert Field Invalid    f-season

The Podcast Dialog Requires A Folder And A Choice
    Open The Dialog    https://example.org/feed.xml    feed
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-podcast    Seeded Podcast
    Input Text    id:f-podcast    ${EMPTY}
    Submit The Dialog
    Assert Field Error    f-podcast-error    Please fill this in.
    Assert Field Error    pc-episode-error    Please choose an episode or subscribe to the podcast.

A Non Https Feed Address Is Refused Before The Dialog Opens
    Input Text    id:link    ftp://example.org/feed
    Submit The Form
    Assert Field Error    link-error    The app cannot use this.
    Assert Field Invalid    link
    Wait Until Element Is Not Visible    id:download-dialog

Fixing The Link And Continuing Clears Its Error
    Submit The Form
    Assert Field Error    link-error    Please fill this in.
    Input Text    id:link    ${MAGNET}
    Element Should Not Be Visible    id:link-error
    Submit The Form
    Wait Until Element Is Visible    id:dl-magnet
    Assert Field Valid    link

A Valid YouTube Link Is Looked Up And Queued
    Open The Dialog    https://www.youtube.com/watch?v=aqz-KE-bpKQ    video
    Wait Until Keyword Succeeds    20s    0.5s    Textfield Value Should Be    id:f-yt-title    Big Buck Bunny
    Textfield Value Should Be    id:f-channel    Blender Foundation
    Submit The Dialog
    Wait For Job Result
    Wait Until Element Is Not Visible    id:download-dialog

A Valid Magnet Link Becomes A Job
    Open The Dialog    ${MAGNET}    magnet
    Choose The Media Type    movies
    Input Text    id:f-movie-title    A Film
    Input Text    id:f-year    2000
    Submit The Dialog
    Wait For Job Result
    Wait Until Element Is Not Visible    id:download-dialog
