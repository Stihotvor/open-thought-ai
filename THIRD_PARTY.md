# Third-party software

Planned dependencies. Update this list when a dependency is added.

| Component | License | Use |
|---|---|---|
| ESP-IDF and Espressif components | Apache-2.0 | Firmware platform |
| FastAPI, Starlette, Uvicorn | MIT / BSD-3 | Server |
| Jinja2 | BSD-3 | Web templates |
| htmx | 0BSD | Web UI |
| SQLAlchemy, Alembic | MIT | Postgres access |
| openai (Python SDK) | Apache-2.0 | Client for LiteLLM |
| mcp (Python SDK) | MIT | MCP client |
| LiteLLM | MIT (core) | Model proxy |
| Silero VAD | MIT | Voice activity detection |
| Piper | MIT | Local TTS (via LiteLLM) |

## Vendored in the web UI

esp-web-tools 10.5.2, Apache-2.0, https://github.com/esphome/esp-web-tools (npm `esp-web-tools@10.5.2`, tarball integrity `sha512-i5qsHv1bnrb/9gmKEN7qIaDTMOMy6OctrgFVXStrU2s79erY2Z7IKydveNk0eDhQTarfwyR4eXspOUIF6kYawg==`, checked against `npm view`). Files from `dist/web/` in `server/src/ota_server/web/static/vendor/esp-web-tools/`, with the `LICENSE`. Only the ESP32-C3 chip stub is kept. File names carry the build hash, so a new version changes them.

| File | sha256 |
|---|---|
| install-button.js | 6838875cf08da30226350e4a09c47613f08dc35173b5347231ab92b0b406f0e3 |
| install-dialog-ChRWE6GU.js | eafa63234f09779380ca2421c1c91e2cd4dbf3ec375a07d14541f75f317ac25a |
| styles-BiOOVrm2.js | 07726c7af52ea64ae1a58472f6500509d2b6bac8456daa04e4ec8edd6c7ed814 |
| index-rScOpSrP.js | b603a9211a8e77bfc43c930781d9d32f5c5178a6c19081057c331594ca4e67a6 |
| port-3AmrEwYL.js | a24fbcd4455cddf8813db5498307e26f0212e04ca13dacef7afc1db1d142b921 |
| no-port-picked-DPUnbpty.js | a7f6dcca6c5877a1089edcdc6295e4790066144a586e2d55a1632d0c45de3acd |
| esp32c3-81Rr-aQE.js | 6fab8199779972b2f5bbc22ca6f1febb92f16513fd96fea1467b49a90f2b22b3 |
| cdc-acm-CgpHa-zp.js | ad0f207804567b19ffa0bc67fe8eb32d8c5adb319f98ceaaf2f2c32ac1f37936 |
| ch34x-O7hnS6Rn.js | 5bc0a29207883051141d647c0e9d31a720ff1d140fa4a305b0ce10d9c9144599 |
| cp210x-CD3hAcBr.js | 212647712fb2fbf9b5f2b20dd76c199af19e77f79a00f1c87f63031108d1a6bf |
| ftdi-E6n0R6W9.js | ee9c3ea0499db60e4cce277ae8f07fd9edd695f4827ecbe544621e84a0bbe981 |
