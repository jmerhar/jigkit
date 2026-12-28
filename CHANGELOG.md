# Changelog

All notable changes to jigkit are recorded here. The Python and npm packages share one version.

## 0.28.0 — 2026-12-28

### Added

- `@jmerhar/jigkit/clipboard`: `copyText(text)` copies and says whether it worked, false where
  the page is offered no clipboard (one not served over https) or the browser refuses it.
- `CopyButton` in `@jmerhar/jigkit/clipboard/svelte`: a button that copies a text. It says it is
  copied only while its text is still the one it copied, so a button whose text changes never
  claims a copy of something else, and when nothing could be copied it says so in a status
  message beside it (`copy-status`, which base.css hides while empty). The words, icons, classes
  and an icon-only form with its own name for a screen reader are the application's.

## 0.27.0 — 2026-12-26

### Added

- `Sender.send`, `AppriseSender.send` and `RecordingSender.send` take
  `body_format="text" | "markdown" | "html"`, passed to Apprise, which converts the body for each
  destination: Markdown becomes HTML for email and is sent as written to the rest. `Sent`
  records it. A call without it sends plain text, as before.

### Fixed

- The template's Dependabot configuration names the minor and patch update types on each
  update's own group, which it lists first. Dependabot took the majors group, matching every
  dependency, as the more specific one and opened a pull request for each minor release, which
  failed for packages released in lockstep. An application rendered earlier gets this with
  `copier update`, or by adding `update_types = ["minor", "patch"]` to each
  `[[dependabot.update]]` in its devtools.toml and running `make devtools-fix`. A widened version
  range, which has no semver type, then comes as a pull request of its own.

## 0.26.0 — 2026-12-25

Upgrading: plain SQLite transactions behave as in 0.25.1, left to the sqlite3 driver: each read
runs on its own and a transaction begins at the first write. Only code that asks for
`session_scope(factory, write=True)` changes. In a plain session a savepoint (`begin_nested()`)
behaves as in 0.25.1: one taken before any write opens the transaction, and releasing it commits
everything; inside `write=True` it is an ordinary savepoint. The template's `alembic.ini` names
its scripts as `%(here)s/alembic`; an application rendered earlier can make the same change,
which `schema_is_current` needs when it is given the ini file from another working directory.

### Added

- `jigkit.crypto` (extra `crypto`, which brings `db`): `EncryptedText(vault)`, a text column
  stored as Fernet ciphertext and read back as the string written, `None` staying NULL. A
  `Vault` is created at import time and given its key at startup with `vault.load(path)`, which
  keeps an owner-only secret in the data directory through `load_or_create_secret` and derives
  the key from it with HKDF-SHA256; earlier secrets passed after it still decrypt. A value that
  no key decrypts raises `DecryptionError`, and a vault used before it has a key raises
  `VaultNotConfiguredError`. Migrations render the column as `sa.Text()`. SQL cannot filter or
  compare the plaintext.
- `EncryptedText(vault, on_error="none")` reads a value that no key decrypts, as after a lost key
  file, as None instead, so the application can ask for it again; a function in place of
  `"none"` is called with the error first, to tell an unreadable value from one never set.
  Either way a WARNING is logged once per stored value. Assigning None is no change to the ORM,
  so `jigkit.crypto.clear(row, "column")` replaces such a value with NULL.
- `jigkit.migrations.schema_is_current(url, script_location)`: whether a database is at its
  migrations' head, for a process that leaves running them to another; a database that does not
  exist yet, or has no version table, is not current. `script_location` is the script directory
  or the alembic.ini file, whose `version_locations` are then followed. `wait_for_current_schema`
  checks until it is, up to a timeout, and keeps waiting through errors from the driver or the
  network, such as a database that is locked or still starting, and through asyncpg's own errors
  when SQLAlchemy lets them through unwrapped.
- `session_scope(factory, write=True)`: on SQLite each transaction in the block, including one
  begun after a commit inside it, begins with `BEGIN IMMEDIATE`. It waits for the write lock
  under the busy timeout and holds it to the end, so no other writer comes between the block's
  reads and its writes, and savepoints inside it work. Other backends, and a factory bound to a
  connection, begin as usual; a factory bound to nothing is refused.
  `jigkit.db.is_writing(session)` tells such a session apart.
- `jigkit.db.is_database_locked(error)`: whether an error is SQLite's "database is locked".

### Changed

- `SessionStore.find(..., extend=False)` finds a session without extending its expiry, for a
  request that should take no write lock. Extending, at most once per refresh interval for a
  session, is a write in the request's transaction, which on SQLite then holds the lock until
  the request ends.
- The template's `get_db` begins every request but GET, HEAD and OPTIONS as a writing
  transaction, unless its endpoint is marked `@read_only`, as sending a test notification is, so
  a request that waits on the network does not hold the write lock; `get_session` does not
  extend the login session for such an endpoint.
- The template's `alembic.ini` sets `script_location = %(here)s/alembic`.

## 0.25.1 — 2026-12-08

### Fixed

- `DailyRotatingFileHandler` loses no lines when the file system refuses a rotation: a file it
  cannot compress stays uncompressed under its day's name, one it cannot rename goes on growing
  until the next rotation, a failure while pruning is ignored, and a removed log directory is
  made again. A compression the process did not finish leaves no partial file behind.

### Changed

- The template's application writes its rotating log file, `data/logs/<app>.log`, through
  `configure_logging(settings)`, set up again at startup for a reloading development server,
  which turns the file off.

## 0.25.0 — 2026-12-08

### Added

- `jigkit.logrotate.DailyRotatingFileHandler`: a log file that starts afresh at local midnight or
  at a size cap, compresses each finished file (`app.2026-12-08.log.gz`), and removes finished
  files past a retention period or while all of them exceed a total budget.
- `AppSettings` names a log file in the data directory, `data_dir/logs/<log_filename>`, with
  `LOG_FILE`, `LOG_TO_FILE`, `LOG_MAX_MB` (10), `LOG_RETENTION_DAYS` (365) and `LOG_BUDGET_MB`
  (100).
- `configure_logging(settings)` takes the level, the file, its limits and the time zone from the
  settings, and `name=` gives a second long-running process a file of its own.

### Changed

- `configure_logging`'s file rotates with `DailyRotatingFileHandler`: daily or at 10 MB, kept a
  year within 100 MB, unless told otherwise.

### Removed

- `configure_logging`'s `backup_count`, and `BACKUP_COUNT`; `retention_days` and `budget_bytes`
  bound the files instead.

## 0.24.0 — 2026-12-08

### Added

- `jigkit.retry.retry_after`: the seconds a response's Retry-After asks a client to wait, read as
  seconds or as an HTTP date in any of RFC 9110's three forms, with a default for a missing,
  unreadable or past value, and kept between a minimum and a maximum. It needs no extra.

## 0.23.1 — 2026-12-08

### Fixed

- `SideServer` starts again after `stop()`, where a second `start()` returned without serving;
  and a start that fails or is cancelled closes its port and leaves no task running.

## 0.23.0 — 2026-12-08

### Added

- `jigkit.web.SideServer`: a second listener for one small ASGI app, such as a webhook route on a
  port of its own, started and stopped inside the application's lifespan so it shares its
  services. It has `serve()`'s logging, forwarded-header and Server-header behaviour, refuses a
  port it cannot bind, and leaves the process's signals to the main server.

### Changed

- The template names its Python version in `.python-version`; `make venv` builds the backend's
  virtualenv from it, and `make lint` checks the image, `requires-python` and CI agree with it.

## 0.22.0 — 2026-11-29

### Changed

- The template's Dependabot config puts each ecosystem's majors in a pull request of their own,
  beside the one of minor and patch releases; GitHub Actions majors are merged once green.
- The template's interface builds from `@jmerhar/frontend-config`'s Vite, Vitest and TypeScript
  presets, keeping only its own plugins, test files and coverage exclusions, and is linted with its
  ESLint presets in `bin/test-frontend.sh` and `make lint`.
- The template's `package.json` decides every install script under `allowScripts`, which
  `make lint` requires.

## 0.21.0 — 2026-11-16

### Added

- `ClientOptions.invalid`: the reason for FastAPI's list of validation errors in place of
  "invalid", and `fieldMessages`, which joins each error's message, for it.

### Changed

- The template refuses a request without a login with `jigkit.refusals.NOT_AUTHENTICATED`.
- The template takes devtools' npm targets (`node-modules`, `lockfile`) and generates its
  `.github/dependabot.yml` and `codecov.yml` from `devtools.toml`, which `make lint` keeps in
  step.

## 0.20.0 — 2026-11-16

### Added

- `jigkit.refusals`: `NOT_AUTHENTICATED` (401) and `SETUP_REQUIRED` (409), the `detail` codes
  for a request without a login and one before first-run setup; `@jmerhar/jigkit/api` exports
  the same two.
- `ClientOptions.refused`: turns a refusal into the application's own error, such as one that
  sends the interface to its login, instead of an `ApiError`.
- `RecordingSender.titles`: the title of every message it recorded.

## 0.19.0 — 2026-11-16

### Added

- `jigkit.scheduler.Schedule`: several `Job`s, each on its own interval counted from when it
  started, a job able to move its own next run (`due_in`), each failure reported to a `Reporter`
  (`LoggingReporter` by default) while the other jobs carry on, and jobs marked `on_wake` run
  at once when an event is set (`wait_or_wake`).

### Changed

- `TickLoop` is a `Schedule` with one job: its interval counts from when a tick started, so a
  tick that took longer than the interval is followed by the next at once. It takes a `clock`
  beside its `sleep`.

### Removed

- `AppSettings.scheduler_tick_seconds`. An application declares its own interval, as a setting
  or a constant, so a change of default can never change how often its work runs.

## 0.18.0 — 2026-11-14

### Fixed

- A label's input keeps its height when the field sits in a row beside a taller one.

## 0.17.0 — 2026-11-09

### Changed

- The template's header is `AppNav`, with `@lucide/svelte` icons and the theme and language
  in the account's menu; its two pages are links (`#/`, `#/account`).

## 0.16.0 — 2026-11-09

### Added

- `AppNav` in `@jmerhar/jigkit/nav/svelte`: an application's navigation, with its pages, a
  drop-down per menu and the account's menu with switches such as the theme and the language.
  On a wide screen it is one bar across the top; on a phone the pages become a tab bar along
  the bottom, and a "More" tab lists the rest. Entries can carry an icon and a count.
- base.css styles `AppNav` (`app-*`) and sizes icons (`svg.lucide`, `svg.icon`) to the text
  beside them, in buttons, headings, figure labels and alerts.

## 0.15.0 — 2026-11-09

### Added

- The template serves its manifest with `manifest_router`, so a rendered application can be
  added to a phone's home screen.
- `manifest_router(displays=...)`: an app can offer more than one way to open, such as
  `fullscreen`, which a page asks for with `?display=`; `web_manifest(display=...)` likewise.

## 0.14.0 — 2026-11-09

### Added

- `jigkit.web.manifest_router`: `GET /manifest.webmanifest` for adding an application to a
  home screen, in the language the browser prefers, with an optional name the application has
  been given.
- The template's home-screen icon, with its rendered PNGs and `make app-icons`, and the
  manifest and touch-icon links in `index.html`.

## 0.13.0 — 2026-11-08

### Added

- `jigkit.auth.invitations`: `InvitationMixin` and `InvitationStore`, one-time links for
  someone to choose their own password, for an account an administrator made or to reset one.
  Only the token's hash is kept, an owner has at most one live invitation, and redeeming it
  deletes it.
- `WelcomeForm` in `@jmerhar/jigkit/auth/svelte`: choosing a password from such a link, typed
  twice, with the account's login shown.

## 0.12.0 — 2026-11-06

### Fixed

- The base stylesheet draws a drop-down menu's arrow as a chevron that points down while closed
  and up while open; its two halves were drawn on the wrong sides. A select's arrow is the same
  chevron, in each theme's muted colour.

### Changed

- The template imports the base stylesheet in place of its own copy, and its header folds
  behind a menu button on a narrow screen.

## 0.11.0 — 2026-11-06

### Added

- `@jmerhar/jigkit/styles/base.css`, a base stylesheet an application imports before its own
  rules: the colours as custom properties (light, and dark for the device or a chosen theme),
  form controls (a select's arrow is drawn clear of its edge rather than the native one, and
  checkboxes, colour and file inputs are sized to match), buttons (`secondary`, `danger`,
  `link`, `small`), cards, `grid` tables with a scroll container, alerts, tags, chips, tabs,
  figures at a glance (`kpis`), and a header whose navigation, with drop-down groups
  (`nav-menu`), folds behind a menu button on a narrow screen. The class names are the ones the
  Svelte login components carry.

### Fixed

- An application rendered from the template with a long description passes its own lint: the
  description is no longer written into Python source, and the API's summary is read from the
  package metadata pyproject.toml sets. The template check renders with a long description.

## 0.10.0 — 2026-11-02

### Added

- A copier template for a new application on jigkit and devtools (`copier copy gh:jmerhar/jigkit
  myapp`): a FastAPI backend and a Svelte interface with password and passkey
  logins, first-run setup, revocable sessions, English and European Portuguese, Apprise
  notifications and a notes table, with migrations, tests at full coverage, a Dockerfile,
  compose files and a CI workflow. It pins the release it is rendered from. CI renders it and
  runs the new application's own checks, on the current jigkit, up to a running image.

## 0.9.0 — 2026-11-02

### Added

- `@jmerhar/jigkit/auth/svelte`: Svelte 5 components for logging in, which take the
  application's words and API calls as props and carry class names for its stylesheet:
  `LoginForm` (a password, a passkey from a button or from the login field's autofill, offered
  first on a browser that has used one), `SetupForm` (the first account, after fields of the
  application's own), `PasskeyOffer` (setting a passkey up in one tap after a password login)
  and `PasskeyList` (an account's passkeys, added and removed). Svelte is an optional peer
  dependency.
- `passkeyMemory` in `@jmerhar/jigkit/passkeys`: whether a passkey was used on this browser and
  whether the offer to set one up was turned down, under an application's prefix.

### Changed

- The npm package is built with `svelte-package`, and type-checked with `svelte-check`.

## 0.8.2 — 2026-11-02

### Fixed

- The release workflow publishes the npm package from its packed file by path. 0.8.1 reached
  PyPI only as well; `@jmerhar/jigkit` starts at 0.8.2.

## 0.8.1 — 2026-11-02

### Fixed

- The release workflow creates the directory it packs the npm package into, so the npm package
  is published with each release. 0.8.0 reached PyPI only; `@jmerhar/jigkit` starts at 0.8.1,
  identical to the Python package's 0.8.0 apart from the version.

## 0.8.0 — 2026-11-02

### Added

- `@jmerhar/jigkit`, the npm package, with one entry point per module:
  - `storage`: local storage that never throws;
  - `theme`: `applyTheme`, `chosenTheme`, `chooseTheme`;
  - `i18n`: `createLanguage` over an application's Paraglide runtime, and `match`;
  - `i18n/build`: `paraglideOptions`;
  - `i18n/testing`: `catalogueProblems`, which reads messages with variants and can let a
    translation leave placeholders out, `placeholders` and `texts`;
  - `api`: `ApiClient`, `ApiError`, `writeHeader`;
  - `format`: euros, `parseAmount`, percentages in basis points, days, moments,
    `calendarDate`, `whichDay`, `zoneCity`, `fileSize`;
  - `passkeys`: `browserAuthenticator`, `dismissed`, `deviceName`.

## 0.7.0 — 2026-11-02

### Added

- `jigkit.web.AccessPolicy`: a fail-closed access policy, mounted once as a global dependency.
  Every route needs a credential (an application's own check, sync or async) unless it is
  declared open by method and full path template; `route_templates(app)` and
  `AccessPolicy.unknown(app)` let a test hold the declarations to the real route table.
- `jigkit.auth.passkeys` (extras `passkeys` and `db`): the WebAuthn ceremonies that add a
  passkey (`registration_options`, `verify_registration`) and log in with one
  (`authentication_options`, `parse_login`, `verify_login`), with every bad answer raised as
  `PasskeyRejected`; `relying_party` from the public URL or the request; `Ceremonies`, the
  challenges waiting for their answer, bounded and expiring; `hold_ceremony` and
  `clear_ceremony` for the cookie carrying a ceremony's key; and `PasskeyMixin` for an
  application's passkey table.
- `jigkit.testing.passkeys.SoftAuthenticator`: a software authenticator with real ES256 keys,
  for testing passkey routes end to end.

## 0.6.0 — 2026-11-02

### Removed

- `jigkit.auth`'s first-run setup token helpers (`resolve_setup_token`, `setup_token_matches`,
  `SETUP_TOKEN_DISABLED`). Applications built on jigkit do not guard first-run setup with a
  token; a lock against two simultaneous setups is the application's own.

## 0.5.1 — 2026-11-02

### Fixed

- The `web` extra accepts any FastAPI from 0.141 below 1.0, rather than below 0.144, so an
  application can move to a newer FastAPI without waiting for jigkit. The suite passes on
  FastAPI 0.162 with Starlette 1.10.

## 0.5.0 — 2026-11-02

### Added

- `jigkit.auth` (extra `auth`):
  - `hash_password` and `verify_password` (Argon2id with a length floor), and
    `burn_password_check`, so a login naming nobody takes as long as a wrong password;
  - `LoginThrottle`: failed logins per address in a sliding minute, forgotten on success, with
    bounded memory;
  - `resolve_setup_token` and `setup_token_matches`: a generated first-run token, `off` to
    disable it, and a constant-time comparison;
  - `issue_session_cookie`, `clear_session_cookie` and `cookie_secure`: an HttpOnly, SameSite=Lax
    cookie whose Secure flag follows the request's own scheme, never a raw forwarded header.
- `jigkit.auth.sessions` (extras `auth` and `db`): `SessionMixin` for an application's session
  table, and `SessionStore`, which keeps hashed tokens with a sliding expiry and opens, finds,
  ends and prunes them.

## 0.4.0 — 2026-11-02

### Added

- `MigrationProject.assert_parent_rebuilds_keep_children` takes `extra_rows`: further rows for a
  table, each a synthetic row with the given values on top, for a constraint one row per table
  cannot meet (a settlement between two different households, an attachment owned by exactly one
  of two parents). `overrides` can then point a column at one of them.

## 0.3.1 — 2026-11-02

### Fixed

- `jigkit.logging` holds `httpx2` and `httpcore2` at WARNING too, beside `httpx` and
  `httpcore`. jigkit's InfluxDB sinks and heartbeat use httpx2, which logs every request's URL
  at INFO under its own name, so at INFO a push monitor's token reached the log.

## 0.3.0 — 2026-11-02

### Added

- `jigkit.web` (extra `web`), building blocks for a FastAPI application:
  - `install_write_guard`: a write under the API needs `X-Requested-With` and the
    application's own Origin;
  - `install_security_headers`: nosniff, a same-origin referrer, no framing;
  - `mount_spa`: the built app with immutable assets, an uncached shell and a 404 for unknown
    API paths;
  - `health_router`: `/health` that queries the database and answers 503 when it cannot;
  - `web_manifest`, `manifest_response` and `preferred_language`: the PWA manifest;
  - `serve`: uvicorn, believing forwarded headers only from `FORWARDED_ALLOW_IPS`.
- `jigkit.scheduler`: `TickLoop`, in-process work on a fixed tick that survives a failing tick.
- `jigkit.notify` (extra `notify`): `AppriseSender`, which sends off the event loop, and
  `redact_url`; `jigkit.testing.notify.RecordingSender` for tests.
- `jigkit.ratelimit`: `RateLimiter`, a token bucket per client with bounded memory.

## 0.2.0 — 2026-11-01

### Added

- `jigkit.sinks`: `Point`, whose timestamp the caller always sets with an explicit `Precision`;
  `Outcome` (OK, RETRY, REJECT); the `Sink` protocol (write, check, flush, close); and
  `dump_points` / `load_points`, the neutral form a backlog waits in.
- `jigkit.spool`: a bounded, durable on-disk queue of batches, with refused batches kept apart
  in `rejected/`. One spool per destination.
- `jigkit.delivery`: write now, or spool and replay oldest first with growing pauses; counts
  each outcome through an application's own `DeliveryEvents`.
- `jigkit.influx` (extra `influx`): line protocol to InfluxDB 3 and 2.x in each batch's own
  precision, the OK / RETRY / REJECT classification of a write, and SQL reads from InfluxDB 3
  with a cached catalogue of tables, tags and fields.
- `jigkit.heartbeat` (extra `heartbeat`): calls a push monitor's URL after delivered writes, at
  most once per interval, logging only its host.
- `jigkit.testing.http`: a real stand-in HTTP server that records every request.

## 0.1.0 — 2026-11-01

### Added

- `jigkit.settings`: `AppSettings`, with blank environment values treated as unset, `X` or
  `X_FILE` for secrets (setting both is an error), a validated `TZ`, and a default SQLite URL in
  the data directory. `tzdata` is a dependency, so `TZ` validates in images without system
  zone data.
- `jigkit.logging`: stream and rotating file handlers, runtime level changes, and HTTP client
  loggers held at WARNING so request URLs and headers are not logged.
- `jigkit.healthcheck`: a container health probe, `python -m jigkit.healthcheck URL --expect
  KEY=VALUE`.
- `jigkit.secrets`: `load_or_create_secret`, created atomically with owner-only permissions.
- `jigkit.db` and `jigkit.models` (extra `db`): an async engine with SQLite's pragmas, a
  commit-or-roll-back `session_scope`, a declarative `Base` with deterministic constraint names,
  `UtcDateTime` and `TimestampMixin`.
- `jigkit.testing` (extra `testing`): a pytest plugin with `data_dir` and `no_network`.
- `jigkit.migrations` and `jigkit.testing.migrations`: an Alembic environment that keeps foreign
  keys off while SQLite rebuilds a table, and checks that run an application's migrations in a
  subprocess — models against migrations, a single head, and rebuilding every referenced table
  without losing the rows pointing at it.
