"""One module per search source (issue #86). Every module here must be registered in
`ytp.search.REGISTRY` and have a fixtures folder `tests/fixtures/search/<name>/`; the registry
test refuses an adapter without its paperwork."""
