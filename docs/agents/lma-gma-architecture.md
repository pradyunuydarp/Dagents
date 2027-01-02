# LMA and GMA architecture

## Summary

Dagents runs two kinds of agent:

- **LMA** (local monitoring agent): one per data source, such as a tenant, a
  database, a service, an event stream or a hospital. It is the boundary of
  the source's data: records are read, profiled, governed and used for local
  model work inside it.
- **GMA** (global monitoring agent): one per study or fleet. It enrols the
  LMAs, plans and dispatches federated rounds, combines what the LMAs return,
  keeps the model versions, and decides on release with a person's approval.

Both agents ask the OCaml planner (`dagentsc`) for every deterministic
decision and apply the answer. They call each other only through their HTTP
APIs.

## Why this exists

Consumer products such as Watchdog and Datalytics need a framework that can:

- run models next to each data source, without moving the source's records;
- combine source-level results and run aggregate models across sources;
- govern every read, every training run and everything that leaves a source;
- generate the Kubernetes workloads for all of this.

The agents do not replace a product's own services. They wrap around them as
an execution and coordination layer.

## Two ways to start an LMA

| | Generic LMA | LMA for one site |
|---|---|---|
| Started with | No `LMA_SITE_ID` | `LMA_SITE_ID` and `LMA_CONDITION_ID`, or a `SiteConfig` in `LmaDeps` |
| Records | Sent in each request, or read from a registered source | Read from the site's own source (`SiteRecordSource`), as the site's database role |
| Guard | Plans against a registered classification, and refuses a request whose classification is not registered or differs. `LMA_ALLOW_INLINE_CLASSIFICATIONS=1` turns this off for experiments | The same, with the condition pack's classification. It cannot be turned off |
| Routes | Profiling, model runs, sources, bundles and runs, the Guard, the audit log | All of those, plus the site routes (`/site`, `/site/summary`, `/site/profile`, `/site/source:refresh`, `/site/model`, `/site/model:evaluate`, `/governance/restrictions:probe`, `/governance/audit:summary`) and the federated job routes (`/federation/registration`, `/federation/jobs:offer`, `/federation/jobs:execute`, `/federation/jobs:run`, `/federation/jobs`) |
| Lock-down | None | A request may not embed a source in `dataset` or register a source that names a database, a role, a credential or SQL |

A generic LMA answers `404` on the site and job routes. One process can serve
several LMAs, one per site: `create_app(settings, deps)` builds each one with
its own services and shares nothing between them.

The GMA works the same way. A GMA with nothing configured runs the in-process
simulator engine, keeps everything in memory, answers every caller and lets
nobody approve a release. `GMA_ENGINE=http` and `GMA_SITE_ENDPOINTS` make it
dispatch rounds to the LMAs over HTTP.

A site can also join while the GMA runs. `GMA_JOINABLE_SITE_ENDPOINTS` lists,
in the same `SITE=URL` form, the sites that may join and the one address each
may use. The study operator sends that address to
`PUT /api/v1/federation/sites/{site_id}/address`, and the GMA adds it to its
agent network; then a site refresh enrols the site, and the summaries and
round dispatch call it, as for a configured site. The GMA keeps the address in
memory, so a restarted GMA needs it again. `DELETE` on the same path removes a
joined address. The rules are in [`dagents/gma/README.md`](../../dagents/gma/README.md#sites-that-join-while-the-gma-runs).

## Responsibilities

| LMA | GMA |
|---|---|
| Read and profile the source's records; keep a running profile, rebuilt when the source's version changes | Enrol each configured LMA from its own registration (`POST /federation/sites:refresh`) |
| Apply the Guard at `before_read`, `before_train` and `before_send`, and keep the site's audit chain | Plan each round, check quorum, and keep round records and the coordinator's audit chain, which holds every planner decision about a round or a model version, refusals included |
| Report counts, and a label rate only when the site's Guard permits it and has recorded the decision | Report what every site says about itself (`GET /federation/sites/summaries`), never a record |
| Check each offered job before reading any data, run accepted jobs on the Guard's payload, and log each job | Offer each selected site its job, ask it to run, and record the status of every call |
| Send a training job's clipped update to the GMA, never into a result | Hold training updates in a write-only store until the round is aggregated or discarded, then delete them |
| | Combine updates with the model kind's `combine` and the planner's weights into a candidate |
| | Run the `before_release` Guard and the release gates, and approve a release only when the planner's lifecycle rule allows it: the approver is named and did not ask for the release |

## One training round, call by call

```mermaid
sequenceDiagram
  participant Op as Study operator
  participant GMA
  participant LMA as LMA, one per site
  participant P as dagentsc
  Op->>GMA: POST /api/v1/federation/rounds with the manifest
  GMA->>P: federation round step, then round plan
  GMA->>LMA: POST /api/v1/federation/jobs:run with the job and the model
  LMA->>P: federation job check, then the before_train Guard
  LMA->>P: job check again, before_read Guard, local training, before_send Guard
  LMA->>GMA: PUT /api/v1/federation/rounds/ROUND/updates/SITE
  GMA->>P: federation round step, store_update
  GMA-->>LMA: the update digest
  LMA-->>GMA: JobRun: the JobAcceptance and the SiteResult with the norm and digest only
  GMA->>P: federation aggregate readiness with the selected sites
  GMA-->>Op: RoundRecord with results, acceptances, dispatch rows and the readiness
  Op->>GMA: POST /api/v1/federation/rounds/ROUND:aggregate
  GMA->>P: federation round step, and aggregate readiness again
  GMA->>P: federation model lifecycle, event aggregated
  GMA-->>Op: CandidateModel; the round's updates are deleted
```

Before it reads any data, the LMA computes the digests of the job's model and
code, and its own planner decides (`dagentsc federation job check`) that:

- the job is for this site, its round and its condition;
- the task matches the round's phase;
- the job carries the manifest's model, and its digest and code digest match;
- a model kind of the site's extensions runs the model, and can train it for a
  training job;
- the job's digest is the manifest's round digest;
- the contract version and the fields are ones the site approved.

Then the `before_train` Guard runs. The planner makes the same check again
before the job runs. A refusal is an answer with its reason, and the site's
audit chain and job log record it. A planner failure refuses the job.

The planner decides each step of a round (`dagentsc federation round step`), and
the GMA's controller applies the answer and records each refusal in the
coordinator's audit chain. The rules: a round id is used once
(`409`), only sites the plan selected may report (`403`), an `aggregated` or
`closed` round takes no more results (`409`), and readiness counts only the
selected sites. With the HTTP engine every result comes from an LMA, so a
result posted to the results route answers `409`. A round is aggregated once
and takes one release decision (`409` for a second). A `GET` of readiness
stores nothing. An update reaches the store only through `UpdateIntake`, over
HTTP and over Flower. The update upload runs on a small thread pool of the GMA's own,
so an upload never waits for the server threads that the dispatches hold.

## Calls between agents

`dagents/common/infrastructure/agent_client.py` gives one client for both
transports:

| Transport | Built with | A call goes through |
|---|---|---|
| In process | `AgentNetwork.in_process()` and `add_app(...)` | The agent's real routes, request checks and token checks, through `httpx.ASGITransport`, on one event-loop thread, without a socket |
| Over HTTP | `AgentNetwork.over_http({name: base_url})` | HTTP, with one kept-alive client per agent |

The agents are named `gma` and `lma:<site_id>`. The typed clients
(`network.gma(token)`, `network.lma(site_id, token)`) have one method per
route and return the domain models.

- **Timeouts.** A call times out after 30 seconds, and after 120 seconds for
  a job's execution, a round's dispatch, a site refresh and the site
  summaries.
- **Errors.** A response that is not 2xx raises `AgentError` with `status`,
  `code` and `detail`. No answer, a timeout, or a `502`, `503` or `504` without
  a JSON `code` raises `AgentUnavailableError`. No error holds a host, a port or
  the body of an answer that is not JSON.
- **Repeat once.** Over HTTP, a call is sent once more when a kept-alive
  connection closed before the answer came. These routes refuse a repeat with
  `409`, so a repeat of them cannot act twice: a round dispatch with a used
  round id, a second update upload from a site, a second offer or execution of
  the same job at an LMA, a second aggregate of a round, a second release
  evaluation of a round, and an approval of a version that is no longer a
  candidate. The other routes that change state store the same thing again, or
  add one more record (a Guard enforcement or a probe adds an audit record).
- **Call log.** Inside `with CallLog() as log:`, each call is recorded as
  `{service, site_id, method, path, status, ms}`, where `path` is the route
  template, never a host.
- **In process, mind the threads.** The agents' sync handlers share one thread
  limiter (64 tokens by default). An application that hosts its agents caps
  the requests it lets in, and calls the clients from a thread, never from the
  network's event loop. `close()` stops the loop.

## Tokens and errors

An agent started with tokens needs `Authorization: Bearer <token>` on every
route except `/health`. Each token has one scope:

| Agent | Scope | Held by |
|---|---|---|
| LMA | `site` | The site's own staff and applications |
| LMA | `coordinator` | The GMA, for the registration and job routes |
| GMA | `admin` | The study operator |
| GMA | `approver`, with a name | A person who approves releases (`GMA_APPROVER_TOKENS`). The GMA records the name with the approval. An approval with the `admin` token is refused (`409`), because that token names nobody |
| GMA | `site`, bound to one site | That site's LMA, for its own update upload, the released model, and the reports of an agent registered with its own site in `scope.site` |

A missing or unknown token answers `401`, a token of the wrong scope `403`.
Without tokens an agent answers every caller and logs a warning;
`LMA_REQUIRE_TOKENS=1` and `GMA_REQUIRE_TOKENS=1` make it refuse to start.

The agents answer their own errors as `{"detail": ..., "code": ...}` with the
codes `unauthorized`, `forbidden`, `not_found`, `conflict`,
`aggregation_refused`, `invalid_request`, `planner_unavailable`,
`store_unavailable`, `store_not_set_up`, `agent_unavailable` and `bad_gateway`
(LMA) or `agent_error` (GMA). No `detail` holds a host, a token or a connection
string. The full table is in the API reference, under
[Tokens, errors and calls between agents](../reference/api/agents.md#tokens-errors-and-calls-between-agents).

## What each agent stores

| Agent | In Postgres, when configured | In memory |
|---|---|---|
| LMA | The audit chain and the job log, written as the site's role | The records it read and the running profile |
| GMA | The model registry, the coordinator's audit chain, the rounds and the site enrolments, written as the coordinator's role; with `GMA_UPDATE_TABLE`, the pending training updates, written as a separate update role | What its settings put in no table: by default enrolments, rounds and pending training updates. Joined site addresses and runtime classifications always |

With the default stores, a GMA restart during a round loses the round and its
updates, so the round cannot be aggregated. Model versions, release decisions
and audit chains survive. With `GMA_ROUND_TABLE`, `GMA_ENROLMENT_TABLE` and
`GMA_UPDATE_TABLE`, a restarted GMA recovers before it takes a round write:
the planner's `federation round recover` rule keeps each unfinished round or
closes it, and the study goes on. A round cut during its dispatch is closed,
and the operator runs it again under a new id. Before each dispatch the GMA
asks the same rule about rounds whose stored updates are older than
`GMA_UPDATE_MAX_AGE_SECONDS` (24 hours by default with `GMA_UPDATE_TABLE`,
which needs `GMA_ENGINE=http`). The
[GMA README](../../dagents/gma/README.md#recovery-after-a-restart) lists what
resumes at each point of a study. Recovery assumes one GMA process: stop the
old one before you start the new one.

## The audit chains

Each agent keeps one audit chain, in which each record holds the hash of the
record before it. The Guard's decisions are in it, and every refusal the planner
decides, recorded before the caller gets the error.

- **Signatures.** With `LMA_AUDIT_SIGNING_KEY` or `GMA_AUDIT_SIGNING_KEY`, the
  agent signs each record with Ed25519. Someone who can write to the database
  but does not hold the key cannot change a signed record.
- **Noise.** The Guard's noise comes from a secret key
  (`LMA_NOISE_SECRET`, `GMA_NOISE_SECRET`), and the record names the key. The
  holder of the key can compute the noise again; a caller cannot.

The rules for checking a chain are in the API reference, under
[Read the audit log](../reference/api/agents.md#lma-get-api-v1-governance-audit).

## Repository shape

```text
dagents/
├── common/
│   ├── domain/            federation.py, site.py, errors.py: the shared contracts
│   ├── application/       governance, the decision log, noise and signatures, the round controller, the worker, the ports
│   ├── extensions/        the extension registry: contracts, classifications, packs, model kinds, site sources
│   └── infrastructure/    agent_client.py, agent_auth.py, postgres_lease.py, dagents_runner.py, sources
├── gma/
│   ├── adapters/          http_federation_engine.py, flower_federation_engine.py, stored_update_engine.py
│   ├── application/       model_registry.py, release_service.py, update_intake.py, site_directory.py
│   ├── domain/
│   ├── infrastructure/    update_store.py, postgres_models.py, postgres_rounds.py
│   └── app_factory.py, routes.py, config.py, di.py, main.py
└── lma/
    ├── adapters/          gma_link.py, http_update_channel.py, flower_client.py
    ├── application/       site_service.py, federation_jobs.py, monitoring_service.py
    ├── domain/            site_config.py
    ├── infrastructure/    job_log.py
    └── app_factory.py, routes.py, config.py, di.py, main.py
```

`domain/` stays pure. Storage and messaging sit behind interfaces, so in-memory
delivery can be replaced by a database or a message broker without changing
the layout.

## Contracts

The shared protobuf contract for profiling, model execution, deployment
planning, workload generation and source registration is in
`contracts/grpc/dagents/agents/v1/lma_gma.proto`. The HTTP contracts of the
site, job, round, update and model version routes are the Pydantic models in
`dagents/common/domain/federation.py` and `dagents/common/domain/site.py`, and
every endpoint is in the [API reference](../reference/api/agents.md).

## Current limits

- Messaging is in memory, and broker-backed delivery is later work.
- The GMA's enrolments, rounds and updates are in memory unless their table
  settings are set. A GMA keeps its round state across a restart only as one
  process with one uvicorn worker.
- The in-process engine is a simulator. The HTTP engine moves jobs and
  updates; it is not a secure-aggregation protocol, and the GMA sees each
  site's clipped update.
- The Flower engine (`FlowerFederationEngine`) moves the same jobs and updates
  as Flower messages, and the coordinator sees each site's clipped update there
  too. It runs inside a Flower `ServerApp`; the GMA service has no setting for
  it.
- An audit chain cannot show by itself that its newest records were removed, or
  that all of it was replaced with an unsigned chain. Keep the public key and
  the record count somewhere else.
- The Guard's noise is not calibrated differential privacy, and there is no
  privacy budget: many requests can average it away.
- The approver's name comes from a token, but the requester's is what the
  holder of the `admin` token sends.
- The agents have no body-size or rate limits of their own. Run them on a
  private network, behind the application that calls them.
