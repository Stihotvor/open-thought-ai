# Issue #105: Run the firmware host tests and the firmware build in CI

Label: firmware. Found during #25.

Today `.github/workflows/server.yml` runs only the server checks. No CI job runs `make -C firmware/test` or the ESP-IDF build of `firmware/`.

## Done when
- [ ] A CI job runs `make -C firmware/test` on every PR that touches `firmware/`.
- [ ] A CI job builds the firmware with ESP-IDF (for example the `espressif/idf` container) on every PR that touches `firmware/`.
