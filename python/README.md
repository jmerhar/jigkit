# jigkit

The shared foundations of small self-hosted web apps built on FastAPI, async SQLAlchemy and
Svelte: settings, database, migrations, logging, health checks and test fixtures, each hardened
once instead of copied between applications.

```bash
pip install "jigkit[db]"
```

| Module | Extra | What it gives an application |
|---|---|---|
| `jigkit.settings` | — | `AppSettings`: blank environment values mean unset, `X` or `X_FILE` for secrets (never both), a validated `TZ`, a data directory |
| `jigkit.db` | `db` | an async engine with SQLite's pragmas (foreign keys, WAL, busy timeout), a session factory, a commit-or-roll-back `session_scope` whose `write=True` takes SQLite's write lock up front, for a read-then-write no other writer comes between and for savepoints |
| `jigkit.models` | `db` | a declarative `Base` with deterministic constraint names, `UtcDateTime`, `TimestampMixin` |
| `jigkit.migrations` | `db` | the whole of an Alembic `env.py`, with foreign keys off during SQLite table rebuilds and checked afterwards; `schema_is_current`, for a worker that waits for another process's migrations |
| `jigkit.crypto` | `crypto` | `EncryptedText`: a text column stored encrypted, with its key in an owner-only file in the data directory (`Vault`), and optionally read as unset when that key is lost (`clear` then replaces the value) |
| `jigkit.logging` | — | `configure_logging(settings)`: the stream and a file in the data directory that starts afresh daily or at a size cap, is compressed, and is kept for a year within a total budget (`jigkit.logrotate`); a level that changes at runtime; credential-carrying HTTP client loggers kept quiet |
| `jigkit.healthcheck` | — | `python -m jigkit.healthcheck URL --expect database=connected`, a container health probe |
| `jigkit.secrets` | — | `load_or_create_secret`, a generated secret kept owner-only in the data directory |
| `jigkit.sinks` | — | `Point` (timestamp with an explicit precision), `Outcome`, the `Sink` protocol, the neutral spooled form |
| `jigkit.spool`, `jigkit.delivery` | — | a bounded on-disk queue per destination, and write-now-or-spool-and-replay |
| `jigkit.influx` | `influx` | InfluxDB 3 and 2.x sinks: line protocol in each batch's precision, and SQL reads from InfluxDB 3 |
| `jigkit.heartbeat` | `heartbeat` | a push-monitor heartbeat after delivered writes, at most once per interval |
| `jigkit.web` | `web` | FastAPI building blocks: a fail-closed access policy, write guard, security headers, SPA serving, health router, PWA manifest and its route, `serve()` and `SideServer` (a second listener in the same process) |
| `jigkit.scheduler` | — | `Schedule`: jobs on their own intervals, with failures reported and wake-ups; `TickLoop`: one function on a fixed tick |
| `jigkit.notify` | `notify` | Apprise delivery off the event loop, with a body in text, Markdown or HTML, and URL redaction for logs |
| `jigkit.ratelimit` | — | `RateLimiter`: a token bucket per client with bounded memory |
| `jigkit.refusals` | — | `NOT_AUTHENTICATED`, `SETUP_REQUIRED`: the `detail` codes the npm package's client knows |
| `jigkit.retry` | — | `retry_after`: the wait a Retry-After header asks for, as seconds or a date, within bounds |
| `jigkit.auth` | `auth` | Argon2id passwords, a bounded failed-login throttle, the session cookie |
| `jigkit.auth.sessions` | `auth`, `db` | logins in the database as hashed, revocable tokens with a sliding expiry, extended at most once per refresh interval in the request's transaction, or not at all with `extend=False` |
| `jigkit.auth.invitations` | `auth`, `db` | one-time links, kept as hashes, for someone to choose their own password, for a new account or a reset |
| `jigkit.auth.passkeys` | `passkeys`, `db` | WebAuthn ceremonies to add a passkey and log in with one, a bounded in-memory challenge store, `PasskeyMixin` |
| `jigkit.testing` | `testing` | a pytest plugin (`data_dir`, `no_network`), migration checks run through the application's own `env.py`, a recording stand-in HTTP server, and a software passkey authenticator (with `passkeys`) |

PostgreSQL is supported through the `postgres` extra. Python 3.14 or newer.

See the [repository](https://github.com/jmerhar/jigkit) for the changelog and documentation.
