# jigkit

The runtime foundations shared by small self-hosted web apps. One repository, two packages
released under one version: Python `jigkit` in `python/` (published to PyPI) and npm
`@jmerhar/jigkit` in `js/`.

## This repository is public, and its packages are published permanently

Nothing private goes into a commit, a comment, a test fixture, a docstring or a package: no
employer or internal names, hostnames, registries or tooling; no names of private projects; no
personal locations, providers or paths. Examples use generic names (`myapp`, `owners`, `pets`).
A release on PyPI or npm can never be replaced, only yanked.

## Writing for readers of this repository

Commit messages, comments, docstrings, READMEs, the changelog and test comments must make sense
to someone who has only this repository. Describe jigkit in its own terms: what the code does
and the standing reason why. Never lean on what such a reader cannot see: particular
deployments or hosts, the applications that use jigkit or the code it was taken from, systems
something replaced, other sessions or "the brief", "in production", or where a test's expected
value came from. Name another project only by linking its public repository.

## Layout

```
python/src/jigkit/
  settings.py      AppSettings: blank = unset, X / X_FILE secrets, TZ, database URL
  db.py            async engine with SQLite pragmas, session factory, session_scope(write=)
  models.py        Base (naming convention), UtcDateTime, TimestampMixin
  migrations.py    run_migrations(): the whole of an application's alembic/env.py;
                   schema_is_current(), wait_for_current_schema()
  crypto.py        Vault, EncryptedText: text columns encrypted at rest (extra crypto)
  logging.py       configure_logging(), apply_level()
  logrotate.py     DailyRotatingFileHandler: daily or at a size cap, gzip, retention and budget
  healthcheck.py   python -m jigkit.healthcheck URL --expect KEY=VALUE
  secrets.py       load_or_create_secret()
  sinks.py         Point (timestamp + explicit precision), Outcome, Sink, dump/load_points
  spool.py         bounded on-disk queue of batches; one per destination
  delivery.py      write now, or spool and replay oldest first; DeliveryEvents
  influx/          InfluxDB 3 and 2.x sinks, line protocol, SQL reads (extra influx)
  heartbeat.py     push-monitor heartbeat after delivered writes (extra heartbeat)
  web/             FastAPI building blocks: access.py (AccessPolicy), guard.py, spa.py, health.py,
                   manifest.py, server.py (serve, SideServer) (extra web)
  scheduler.py     Schedule (jobs on their own intervals), TickLoop (one job on a fixed tick)
  notify.py        AppriseSender, redact_url (extra notify)
  ratelimit.py     RateLimiter
  refusals.py      NOT_AUTHENTICATED, SETUP_REQUIRED: refusal codes, the same in api.ts
  retry.py         retry_after(): the wait a Retry-After header asks for
  auth/            passwords.py, throttle.py, cookies.py (extra auth); sessions.py
                   (SessionMixin, SessionStore; extras auth and db); invitations.py
                   (InvitationMixin, InvitationStore; extras auth and db); passkeys.py (extras
                   passkeys and db)
  testing/         pytest plugin (data_dir, no_network), migration checks, stand-in HTTP server,
                   RecordingSender, SoftAuthenticator (passkeys.py)
python/tests/
  sample_app/      a small application with its own Alembic project, for the migration tests
js/src/            the npm package: storage.ts, theme.ts, i18n/ (index, build, testing), api.ts,
                   format.ts, passkeys.ts, clipboard.ts, auth/svelte/, clipboard/svelte/ and
                   nav/svelte/ (Svelte components), styles/base.css;
                   one subpath export each, built by svelte-package
js/tests/          Vitest, in jsdom
copier.yml         the template's questions; template/ is what it renders
template/          a new application (backend, frontend, Dockerfile, CI); *.jinja files are
                   rendered. bin/check-template.sh renders one and runs its make check and image
bin/               every script the Makefile and CI run that is jigkit's own
devtools.toml      the shared scripts fetched from jmerhar/devtools into .devtools/ (gitignored)
docs/ideas/        possible later additions, written up but not built
```

## Things worth knowing

- **Migrations keep foreign keys off while they run, then run `PRAGMA foreign_key_check`.**
  SQLite's batch mode rebuilds a table by dropping it, and with foreign keys on the drop fires
  every `ON DELETE` rule pointing at it. `tests/test_migrations.py` shows Alembic's stock
  environment losing rows where jigkit's keeps them.
- **The migration checks run Alembic in a subprocess** from the application's directory, as a
  container entrypoint does, with a filtered environment so a developer's own variables cannot
  point them at a real database. Coverage follows them through `patch = ["subprocess"]`.
- **The plugin is loaded from `tests/conftest.py`, not with `-p`,** so coverage is already
  running when it is imported.
- **A point's timestamp always comes from its source, with its precision.** A write is sent in
  the batch's own precision, or the finest one in a mixed batch; nothing is left for the server
  to stamp on arrival, which would record when a backlog was replayed.
- **`load_points` also reads the four-element form, in seconds**, which spools written before
  points carried a precision still hold.
- **Plain SQLite transactions are the sqlite3 driver's own; `session_scope(factory,
  write=True)` is the one change to them.** The driver runs each read on its own and begins a
  transaction at the first write, waiting under the busy timeout for the lock, so another
  writer can come between a read and the write that depends on it, and savepoints have no
  transaction to live in. `write=True` begins with `BEGIN IMMEDIATE` and holds the lock to the
  end. The template's `get_db` uses it for every request but GET, HEAD and OPTIONS, and for
  none whose endpoint is marked `@read_only`: one that waits on the network, such as a test
  notification, would otherwise hold the lock for as long as it waits. `SessionStore.find`
  extending a stale session, at most once per refresh interval, writes in the request's
  transaction, so even a GET then holds the lock until it ends; the template's `get_session`
  passes `extend=False` for a `@read_only` endpoint.
- **Session cookies never read X-Forwarded-Proto themselves.** The Secure flag follows the
  request's scheme, which uvicorn sets from a proxy it believes (`FORWARDED_ALLOW_IPS`); reading
  the header directly would let any client choose it.
- **The web pieces are building blocks, not a framework.** An application keeps its own app
  factory and lifespan, and applies what it wants; `mount_spa` goes last because its catch-all
  answers whatever no route matched.
- **A scheduler's interval is always the application's own.** `TickLoop` and `Job` take it
  without a default, and `AppSettings` has no tick setting: a default here would change every
  application that relied on it whenever it moved.
- Each module imports only what its extra provides; `import jigkit` imports nothing else.

- **The template is checked as the application it renders,** by `bin/check-template.sh` in CI:
  rendered with a long name, on this checkout's jigkit, through its own `make check` and up to a
  running image. jigkit's ruff skips `template/`. A line whose wrapping depends on the
  application's name breaks `ruff format --check` in some applications, so a name goes into a
  short statement of its own (a constant, a variable) rather than a long call.
- **The released template is checked weekly** by `.github/workflows/released-template.yml`,
  which runs the same check on the latest release tag: new applications render from it, and the
  shared tooling it fetches moves on, so a failure there means a release is due.
- **The template pins the release copier renders from** (`_commit`), so it needs no change per
  release; rendered from a later commit it pins the release before.

## Commands

```bash
make install
make check
make test ARGS="tests/test_migrations.py -k rebuild"
make test-js ARGS="tests/i18n.test.ts"
make check-template        # needs Docker, and an npm registry that serves @jmerhar/jigkit
make build                 # sdist and wheel into python/dist, checked with twine
make release V=X.Y.Z       # commit and tag; `git push origin main vX.Y.Z` publishes
```

## Releasing

`make release` runs jmerhar/devtools' `release.sh`, which writes the version into every manifest
devtools.toml's `[version]` lists, dates the changelog's Unreleased section, commits and tags.
Pushing the tag runs `.github/workflows/release.yml`: it tests, builds, publishes to PyPI by
trusted publishing (environment `pypi`, no token) and to npmjs from environment `npm` (trusted
publishing once npmjs names it, `NPM_TOKEN` until then, with provenance either way), and creates
the GitHub release from the changelog. Between releases the manifests keep the version last
released; a release of fixes alone is a patch (0.2.1), and one that adds anything a minor (0.3.0).
