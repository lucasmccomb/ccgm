# verify-setup: platform templates

Read only the section for the detected platform. Every `[headless]` step may run on any machine. Every `[live]` step runs only on the test runner under a recorded grant (`live-testing-guard.md`).

## Web (SPA, SSR, static site)

- Boot `[headless]`: start the dev or preview server in the background on a fixed port. Poll the URL with `curl --fail --silent` every second, up to 60 seconds. Never `sleep N`.
- Drive `[headless]`: write a Playwright script (or reuse an existing `e2e/` spec) that launches Chromium with `headless: true`, visits the changed route, performs the user action, and saves a screenshot to a temp directory. Restrict to one browser project; the repo's full matrix belongs to CI.
- Inspect: assert on rendered text or a role, not on exit code alone. Print the screenshot path and the asserted string.
- Auth: use the repo's test mode, a seeded fixture user, or a stubbed API. Ask the user once if none exists.
- Chrome extension: load it into headless Chromium with `--load-extension` under Playwright's persistent context (`channel: 'chromium'`). Headed Chrome is `[live]`.

## Backend (HTTP service, Worker, CLI daemon)

- Boot `[headless]`: run the service locally (`wrangler dev --local --port N`, `node server.js`, `uvicorn`, `docker compose up -d`). Poll a health route or log line.
- Drive `[headless]`: `curl` or a request-client script against the routes the change touches, with a seeded local database (local D1, SQLite file, a container). Cover one success and one error path.
- Inspect: status code and a field of the JSON body. Print both.
- Secrets: never read real keys. A route that needs a third-party secret goes under **Not covered**, or runs against a local stub.

## CLI or library

- Boot: build once. Drive: run the binary on a fixture input in a temp directory. Inspect: exact stdout and exit code.

## iOS, Android, desktop app

All `[live]`: launching an app or simulator takes focus and opens a window. Headless parts still run anywhere: build, unit tests, and logic exercised through a test target that opens no UI and claims no capture device.

- iOS: `xcodebuild build` and tests `[headless]` when no simulator boots; `xcrun simctl` and UI tests `[live]`.
- Android: `./gradlew assembleDebug` and JVM unit tests `[headless]`; emulator and instrumented tests `[live]`.
- Desktop (macOS, Electron, Tauri): build `[headless]`; launch, screenshot, and input driving `[live]`.
- Write the `[live]` section as: steps, "runs only on the test runner with a recorded grant", and a pointer to the identity check in `live-testing-guard.md`.

## Teardown (all platforms)

Kill the PID Boot recorded, then confirm the port is free (`lsof -i :PORT` prints nothing). Remove temp screenshots and traces the run created.
