# Local Monitoring Agent (LMA)

The LMA runs next to one data source. Records are read, profiled, governed and
used for local model work inside it, and only what the source's own Guard
permits leaves it. The framework's architecture page,
[`docs/agents/lma-gma-architecture.md`](../../docs/agents/lma-gma-architecture.md),
shows where the LMA fits, and every endpoint is in the
[API reference](../../docs/reference/api/agents.md#the-local-monitoring-agent).

## Two ways to start it

| | Generic LMA | LMA for one site |
|---|---|---|
| Started with | No `LMA_SITE_ID` | `LMA_SITE_ID` and `LMA_CONDITION_ID`, or `LmaDeps(site=SiteConfig(...))` in code |
| Records | Sent in each request, or read from a registered source | Read from the site's own source, as the site's database role |
| Guard | Plans against a classification registered with `PUT` or contributed by an extension, and refuses (`409`) a request whose classification is not registered or differs. `LMA_ALLOW_INLINE_CLASSIFICATIONS=1` turns the check off | The same, with the condition pack's classification. The check cannot be turned off |
| Routes | Health, profiling, model runs, sources, bundles and runs, the Guard and the audit log | All of those, plus the site and federated job routes below |

A generic LMA answers `404` on the site and job routes.

## Run it

From the `dagents` package on PyPI, whose wheels for Linux x86_64, Linux
aarch64 and macOS arm64 include the planner:

```bash
pip install "dagents[lma]"
dagents-lma
```

From a clone of the repository, with the planner built:

```bash
export DAGENTSC_BIN=$PWD/bindings/ocaml/_build/default/bin/dagentsc.exe
PYTHONPATH=. .venv/bin/uvicorn dagents.lma.main:app --port 8010
```

`PYTHONPATH=. .venv/bin/python -m dagents.lma` does the same as `dagents-lma`.
Both listen on `--host` and `--port`, else `LMA_API_HOST` and `LMA_API_PORT`,
else `127.0.0.1:8010`. The guide's
[Install the package](../../docs/guide/00-install.md) page covers the package,
its extras and platforms without a planner.

`dagents/lma/main.py` builds the app with `create_app(Settings.from_env())`.
Nothing reads the environment when a module is imported, so one process can
build several LMAs, one per site:

```python
from dagents.lma.app_factory import LmaDeps, create_app
from dagents.lma.config import Settings
from dagents.lma.domain.site_config import SiteConfig

app = create_app(
    Settings(site_token="...", coordinator_token="...", gma_token="..."),
    LmaDeps(registry=registry, site=SiteConfig(site_id="site-a", condition_id="my_condition"),
            source=my_source, network=network),
)
```

`create_app` sets everything up at once, because an app called in process
through `httpx.ASGITransport` gets no lifespan events. Objects passed in
`LmaDeps` (the registry, the site, the source, the audit sink, the job log and
the agent network) belong to the caller; objects the LMA builds from its
settings are closed when it shuts down under uvicorn.
`examples/getting-started/shop/agents.py` builds two LMAs and a GMA this way.

The Docker image (`dagents/lma/Dockerfile`) builds `dagentsc` in a first stage
and copies it onto `PATH`. Without the planner, or with a planner file whose
SHA-256 is not the one `DAGENTSC_SHA256` requires, the Guard denies every
request and every federated job is refused, and the LMA logs a warning when it
is built.

## Settings

`Settings.from_env()` loads `env/.env.shared` and `env/.env.lma` without
replacing variables already set, then reads the variables below. It loads the
files only from a source tree: a checkout, or an image that copies `dagents/`
and `env/` side by side. An installed `dagents` package reads only the process
environment.

| Variable | Default | Meaning |
|---|---|---|
| `LMA_APP_NAME`, `LMA_APP_ENV`, `LMA_LOG_LEVEL` | `dagents-lma`, `development`, `info` | Names and logging |
| `LMA_API_HOST`, `LMA_API_PORT` | none | Where `dagents-lma` listens, and where uvicorn serves the LMA in the container; the app itself does not read them |
| `LMA_SITE_ID`, `LMA_CONDITION_ID` | none | The site the LMA serves and its condition pack. Without `LMA_SITE_ID` the LMA is generic |
| `LMA_STUDY_ID`, `LMA_REPORTING_PURPOSE` | the condition id, the pack's first approved purpose | Who asks for the site's summary and why; the label-rate decision uses them |
| `LMA_PROFILE_FIELDS` | every field of the contract | Comma-separated fields the running profile tracks |
| `LMA_CAPABILITIES`, `LMA_POLICY_VERSION` | none, `site-policy-v1` | What the site's registration says. A round selects only sites that have every capability in its `required_capabilities` |
| `LMA_EXTENSIONS` | none | `module:attribute,...`: extensions loaded into this LMA's own registry. Without it the LMA reads the default registry |
| `LMA_SITE_SOURCE` | none | The name of a site source factory an extension contributes (`site_sources()`). The LMA reads the site's records through it |
| `LMA_DATABASE_URL`, `LMA_SITE_ROLE` | none | The site's database and the role every operation acts as. Never shown in a log or a response |
| `LMA_AUDIT_TABLE`, `LMA_AUDIT_ANCHOR_TABLE` | none | Where the audit chain is kept in that database; in memory without them |
| `LMA_JOB_LOG_TABLE` | none | Where the job log is kept in that database; in memory without it |
| `LMA_NOISE_SECRET` | a new one each start | The secret key of the Guard's noise, at least 32 characters |
| `LMA_AUDIT_SIGNING_KEY` | none | The Ed25519 key that signs each audit record: 32 random bytes in base64 (`openssl rand -base64 32`). Without it the records are not signed |
| `LMA_AUDIT_VERIFY_KEYS` | none | Comma-separated public keys of earlier signing keys |
| `LMA_ALLOW_INLINE_CLASSIFICATIONS` | `0` | `1` lets a Guard request bring its own classification instead of the registered one. For local experiments with a generic LMA. An LMA started for a site ignores it and logs a warning |
| `LMA_GMA_ENDPOINT`, `LMA_GMA_TOKEN` | none | The GMA's address and the GMA `site` token bound to this site. The LMA reads the released model there and sends training updates there |
| `LMA_SITE_TOKEN`, `LMA_COORDINATOR_TOKEN` | none | The tokens this LMA accepts, for the `site` and `coordinator` scopes |
| `LMA_REQUIRE_TOKENS` | `0` | `1` refuses to start without a token |
| `LMA_SOURCE_MAX_STALENESS_MS` | `30000` | How long the LMA keeps the records it read before it asks the source for its version again |
| `LMA_STATEMENT_TIMEOUT_MS` | `15000` | The statement timeout of each database operation |
| `DAGENTSC_BIN` | none | The planner to start. Without it, the planner in the package, then `dagentsc` on `PATH` |
| `DAGENTSC_SHA256` | none | The SHA-256 the planner file must have, as 64 hexadecimal digits. With another hash the runner starts no planner, so the Guard denies every request |
| `DAGENTSC_TIMEOUT_SECONDS` | `10` | How long one planner call may run, in seconds. The runner stops a call past it, and the Guard denies the request |
| `DAGENTSC_MAX_INPUT_BYTES`, `DAGENTSC_MAX_OUTPUT_BYTES` | `16777216` each | The most bytes one planner call may send the planner, and the most the planner may print. Past either, the Guard denies the request |

`env/.env.lma` sets only the names, the port and the GMA address. Set the rest
in the environment; never commit a token, a key or a database address.

The `DAGENTSC_*` settings are read by the planner runner, so they apply to
every Dagents process that calls the planner. The LMA refuses to start when a
limit is zero, negative or not a number, or when `DAGENTSC_SHA256` is not 64
hexadecimal digits: `create_app` raises `ValueError` with the variable's name,
and `dagents-lma` prints it and exits with status 1. It also refuses a noise
secret shorter than 32 characters, a signing or verify key that is not 32 bytes
in base64, and a signing key when `LmaDeps` hands over an audit sink, because
that sink signs its own records. The guide's
[Planner settings](../../docs/guide/08-deploy.md#planner-settings) section
explains the defaults and how to pin the hash.

## Postgres tables

The LMA does not create its tables, and the package has no migrations. Before
you start an LMA with `LMA_AUDIT_TABLE` or `LMA_JOB_LOG_TABLE`, create the
tables they name. Create them as `LMA_SITE_ROLE`, so that role owns them. The
login in `LMA_DATABASE_URL` must be a member of that role, and the role must be
allowed to create tables in the schema.

For a site role `site_north` that owns the schema `site_north`, with
`LMA_AUDIT_TABLE=site_north.lma_audit`,
`LMA_AUDIT_ANCHOR_TABLE=site_north.lma_audit_anchor` and
`LMA_JOB_LOG_TABLE=site_north.lma_jobs`:

```sql
set role site_north;

create table site_north.lma_audit (
  seq bigint generated always as identity primary key,
  audit_id text not null unique,
  recorded_at bigint not null,
  boundary text not null,
  decision text not null,
  permitted boolean not null,
  record jsonb not null,
  previous_digest text not null unique,
  digest text not null unique
);

create table site_north.lma_audit_anchor (
  id boolean primary key default true check (id),
  seq bigint not null,
  digest text not null,
  record_count bigint not null,
  verified_at timestamptz not null default now()
);

create table site_north.lma_jobs (
  contribution_id bigint generated always as identity primary key,
  round_id text not null check (length(round_id) between 1 and 200),
  phase text not null check (length(phase) between 1 and 64),
  payload jsonb not null,
  submitted_at timestamptz not null default now()
);

reset role;
```

The anchor table is optional. Without `LMA_AUDIT_ANCHOR_TABLE`, the LMA keeps
the anchor in memory, and the first check of the audit chain after a restart
reads every record.

When a table is missing, every route that reads or writes the audit chain or
the job log answers `503` `store_not_set_up`. In 0.1.0a1 its message ends with
"Apply the migrations."; it means that a table in this section is missing.

## Routes

Each route has a short path and an `/api/v1` path that run the same handler.
The site and job routes, in their `/api/v1` form:

| Route | Token scope | What it does |
|---|---|---|
| `GET /site` | `site`, `coordinator` | Describe the site: condition, classification, label field, record count, and the source by kind and location, never a host |
| `GET /site/summary` | `site`, `coordinator` | Counts, and the label rate only when the site's Guard permits it (`label_rate_status`). The decision joins the audit chain, once per labelled count |
| `GET /site/profile` | `site` | The running profile, for the site's own staff |
| `POST /site/source:refresh` | `site` | Ask the source for its version now; call it after a write |
| `GET /site/model`, `POST /site/model:evaluate` | `site` | The released model, read from the GMA and checked by its model kind; its metrics on the site's labelled records |
| `POST /governance/restrictions:probe` | `site` | What the Guard would release over the site's first records, never the rows |
| `GET /governance/audit:summary` | `site`, `coordinator` | Whether the audit chain verifies, its length, how many records are signed and the public key |
| `GET /federation/registration` | `coordinator` | How the site enrols, with its current record count |
| `POST /federation/jobs:offer` | `coordinator` | Check a job before reading any data; accept or refuse it with the reason. The LMA's own planner decides (`dagentsc federation job check`), and a refusal joins the audit chain and the job log |
| `POST /federation/jobs:execute` | `coordinator` | Check the job again and run it once, on the Guard's payload |
| `POST /federation/jobs:run` | `coordinator` | Both steps in one call: check the job and, when the site accepts it, run it. The GMA's HTTP engine sends this one |
| `GET /federation/jobs?limit=20` | `site` | The job log, newest first |

With tokens configured, every other route except `/health` needs the `site`
token. Without tokens the LMA answers every caller and logs a warning.

## What a site's LMA refuses

- A request that embeds a source definition in `dataset` (`403`). Inline
  records and a registered `source_id` still work.
- A source registration that is not `inline`, or that sets a connection option
  other than `rows` or `documents`: databases, roles, credentials and SQL come
  from configuration only (`403`).
- A federated job its planner does not permit: for another site or condition,
  with a digest, a model or a code version that does not match, or with fields
  the site did not approve. The answer is `accepted: false` with the reason.

Every LMA refuses a Guard request whose classification is not registered or
differs from the registered one (`409`), and the audit chain records it. The
source endpoints show each connection option's value as `[redacted]`, except
`role`, `sslmode` and `connect_timeout`.

## Audit records: what is recorded, noise and signatures

The LMA keeps one audit chain. It holds every Guard decision, the
one about the site's label rate included, and every classification and job the
planner refuses.

**Noise.** The Guard's `add_noise` strategy needs a secret key, so a caller
cannot compute the noise and subtract it. Set `LMA_NOISE_SECRET` (for example
`openssl rand -base64 32`). The same request on the same value then always gets
the same noise, and whoever holds the key can compute it again in an audit.
Each record of a request that got noise names the key in `noise_key_id`.
Without the setting, the LMA makes a new key each time it starts. This is not
calibrated differential privacy: a caller that sends many request ids can
average the noise away.

**Signatures.** With `LMA_AUDIT_SIGNING_KEY`, the LMA signs each record with
Ed25519. It needs the `signing` extra (`pip install "dagents[signing]"`). To
change the key, put the old public key in `LMA_AUDIT_VERIFY_KEYS`, so the older
records still verify. Someone who can write to the database but does not hold
the key cannot change a signed record. The chain alone cannot show that its
newest records were removed, or that all of it was replaced with an unsigned
chain. For that, keep the `public_key`, `record_count` and `signed_count` of
`GET /governance/audit:summary` somewhere else and compare them. The
[API reference](../../docs/reference/api/agents.md#lma-get-api-v1-governance-audit) has the full rules.

## As a Flower ClientApp

An LMA can also answer a Flower run instead of serving HTTP. The application's
client module holds two lines, and the SuperNode's environment holds the
`LMA_*` settings:

```python
from dagents.lma.adapters.flower_client import create_client_app

app = create_client_app()
```

The jobs arrive as Flower messages and go through the service behind
`jobs:run`, so the site makes the same checks. The reply holds the result and,
for a completed training job, the update the `before_send` Guard returned. An
error leaves the site as a code only. It needs `pip install "dagents[flower]"`.
[The GMA's README](../gma/README.md#rounds-over-flower) describes the other
side and the limits, including why a SuperNode should run only signed apps.

## Errors

The LMA answers its own errors as `{"detail": ..., "code": ...}`: `401`
`unauthorized`, `403` `forbidden`, `404` `not_found` (no site, or no released
model), `409` `conflict`, `502` `bad_gateway` (the GMA answered with an error),
`503` `planner_unavailable`, `store_unavailable`, `store_not_set_up` or
`agent_unavailable` (the GMA did not answer). No `detail` holds a host, a
token or a connection string.

## Layout

- `domain/`: pure models, including `SiteConfig`
- `application/`: `site_service.py` (summary, profile, probe, model in use),
  `federation_jobs.py` (offer and execute), `monitoring_service.py` (profiling,
  model runs, sources)
- `adapters/`: `gma_link.py` (calls to the GMA), `http_update_channel.py`
  (training updates to the GMA's update store), `flower_client.py` (the LMA as
  a Flower ClientApp)
- `infrastructure/`: `job_log.py` (`InMemoryJobLog`, `PostgresJobLog`), and
  in-memory bundles, runs and telemetry
- `app_factory.py`, `routes.py`, `config.py`, `di.py`, `main.py`: wiring
