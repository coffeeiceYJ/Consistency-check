# Source publication and local cleanup

Goal: publish only runtime source, portable dependency setup and current documentation to the user-authorized empty repository coffeeiceYJ/Consistency-check, then delete verified obsolete local files.

Authorization: the user explicitly requested upload and deletion. Execute directly in this session. No delegated work or additional approval handoff is needed.

- [ ] Make LiSSA an explicitly pinned Git submodule and retain legacy local dependency lookup.
- [ ] Update launch/build scripts to work without bundled local environments or Maven binaries.
- [ ] Publish an allowlist: src, bridge, four runtime/build scripts, package metadata and current docs. Exclude demos, tests, reports, caches, credentials and third-party source copies.
- [ ] Run local regressions and a source-only installation/real bridge smoke check, without paid API calls.
- [ ] Check allowlisted contents for secrets and publish through the GitHub connector. Verify remote tree and source hashes.
- [ ] Delete exact obsolete paths only after resolving them within Consistency. Retain current runtime environment, original materials, reference repositories, current demos/PPT, and the latest positive and partial validation evidence.
- [ ] Record upload and deletion receipts locally.
