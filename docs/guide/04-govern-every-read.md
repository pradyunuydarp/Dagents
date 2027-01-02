# Step 4: Govern every read

The **Ethical Guard** stands between your code and your records. For each
request it asks the planner what protection every field needs, applies that
protection to the records, drops every field the request did not ask for, and
writes an audit record. The planner makes the decision. The Guard applies it
and records it. The planner returns one of three decisions: `permit`, `narrow`
(some fields are protected or withheld) or `deny`. The design follows GRAILS
(Kulkarni and Ramanathan, AIES 2025), described in
[Privacy and data governance](../learn/02-privacy-and-governance.md).

## The four boundaries

A request carries the boundary it is checked at. The same Guard serves all four,
and the audit log records which one made each decision.

| Boundary | When | Who asks, usually | Granularity | Where in the example |
|---|---|---|---|---|
| `before_read` | Before records are read at a source | A person at the source, or the round's code | `row` | `StoreSite.read`, and the worker before it runs a job |
| `before_train` | Before training or evaluation uses the records | The coordinator | `table` | The worker, when it is offered a job |
| `before_send` | Before anything leaves the source | The coordinator | `table` or `model_update` | `StoreSite.summary`, and the worker before it returns a result |
| `before_release` | Before a candidate model or rule is released | The release committee | `model_update` | `Coordinator.release_check` |

## What happens in one guarded read

```mermaid
sequenceDiagram
  participant App as Your code at the store
  participant Store as The store
  participant Guard as Guard (GovernanceService)
  participant Planner as dagentsc
  participant Audit as Audit log
  App->>Store: orders()
  Store-->>App: the store's orders
  App->>Guard: enforce(request, orders)
  Guard->>Planner: governance restrict (JSON on standard input)
  Planner-->>Guard: plan: trust, a strategy per field, decision
  Guard->>Guard: apply each strategy, drop fields not requested
  Guard->>Audit: append a record linked to the previous one
  Guard-->>App: GuardDecision: permitted, payload, withheld fields, audit id
```

If the planner cannot be reached, runs past its limits, or answers with a plan
the Guard cannot apply, the Guard skips the middle steps, denies the request
and still writes the audit record. If applying the plan to the records fails,
for example on an integer too large for a float, the Guard denies the request
in the same way.

## 1. Build the request

A `RestrictionRequest` says who is asking, at which boundary, for which fields,
at which granularity and for which purpose. In the example, each store builds
one in `StoreSite`:

<!-- source: examples/getting-started/shop/store_site.py -->
```python
class StoreSite:
    """One store, acting as its own local agent."""

    def __init__(self, store: OrderStore) -> None:
        self.site_id = store.site_id
        self.store = store
        # Each store has its own Guard and its own audit log.
        self.governance = GovernanceService()

    def registration(self) -> SiteRegistration:
        """How this store enrols in the study."""
        return SiteRegistration(
            site_id=self.site_id,
            capabilities=["evaluate"],
            feature_contract_version=CONTRACT_VERSION,
            approved_conditions=["order_returns"],
            cohort_size=self.store.count(),
            enrolled=True,
        )

    def read(self, requester: Requester, fields: list[str], purpose: str) -> GuardDecision:
        """Read orders for someone at this store, through the Guard (before_read)."""
        request = RestrictionRequest(
            request_id=f"{self.site_id}:read:{requester.requester_id}",
            boundary="before_read",
            requester=requester,
            classification=self.governance.get_classification(CLASSIFICATION.classification_id),
            requested_fields=fields,
            granularity="row",
            cohort_size=self.store.count(),
            declared_purpose=purpose,
            approved_purposes=APPROVED_PURPOSES,
        )
        return self.governance.enforce(request, self.store.orders())
```

- `GovernanceService()` holds the Guard and an in-memory audit log. Each store
  creates its own, so each store has its own audit chain.
- `get_classification` returns the classification the extension registered in
  Step 2.
- `cohort_size` is the number of records the request concerns. The planner
  requires it at `column`, `table` and `model_update` granularity when the
  classification sets a minimum cohort.

## 2. Describe the requester

Trust comes from the requester's attributes. An attribute is something your
application has checked, such as a staff id. Mark it `verified=True` only when
your application has checked it.

<!-- source: examples/getting-started/step2_guard_check.py -->
```python
"""Step 2: read orders at one store through the Guard, as three different people."""

from dagents.common.domain.governance import KyuAttribute, Requester

from shop.extension import install
from shop.store import load_store
from shop.store_site import StoreSite

install()
north = StoreSite(load_store("store-north"))

REQUESTERS = [
    # Staff whose identity and training the store has checked.
    Requester(
        requester_id="analyst-anna",
        requester_kind="human",
        attributes=[
            KyuAttribute(attribute_id="staff_id", verified=True),
            KyuAttribute(attribute_id="data_training", verified=True),
        ],
        compliance_history=0.9,
    ),
    # Staff with a checked identity but no data training on record.
    Requester(
        requester_id="new-hire-ben",
        requester_kind="human",
        attributes=[
            KyuAttribute(attribute_id="staff_id", verified=True),
            KyuAttribute(attribute_id="data_training", verified=False),
        ],
        compliance_history=0.5,
    ),
    # Someone whose identity nobody has checked.
    Requester(
        requester_id="contractor-cy",
        requester_kind="human",
        attributes=[KyuAttribute(attribute_id="staff_id", verified=False)],
        compliance_history=0.5,
    ),
]
FIELDS = ["order_value", "category", "customer_age_band", "returned"]

for requester in REQUESTERS:
    decision = north.read(requester, FIELDS, purpose="returns_quality_review")
    plan = decision.plan
    print(f"{requester.requester_id}: trust {plan.assessment.trust}, decision {plan.decision}, permitted {decision.permitted}")
    for restriction in plan.field_restrictions:
        print(f"  {restriction.field:<18} {restriction.sensitivity:<7} {restriction.strategy}")
    if decision.permitted:
        print("  first two rows:", decision.payload[:2])
    else:
        print("  reason:", decision.message)
    print()

audit = north.governance
print(f"Audit log at store-north: {audit.audit_record_count()} records, chain intact: {audit.audit_chain_intact()}")
```

The planner gives each requester a score from 0 to 1: 0.7 times the share of
attribute weight that is verified (an unverified attribute counts a quarter),
plus 0.3 times the compliance history. Below 0.4 the trust is `low`, below 0.75
it is `moderate`, and from 0.75 it is `high`. A requester with no attributes
always scores 0.

## 3. Run it

```bash
PYTHONPATH=. .venv/bin/python examples/getting-started/step2_guard_check.py
```

Expected output:

<!-- output: examples/getting-started/step2_guard_check.py -->
```text
analyst-anna: trust high, decision narrow, permitted True
  order_value        high    generalize:1
  category           low     allow_full
  customer_age_band  medium  allow_full
  returned           medium  allow_full
  first two rows: [{'order_value': 50.0, 'category': 'shoes', 'customer_age_band': '18-24', 'returned': False}, {'order_value': 60.0, 'category': 'electronics', 'customer_age_band': '18-24', 'returned': False}]

new-hire-ben: trust moderate, decision narrow, permitted True
  order_value        high    redact
  category           low     allow_full
  customer_age_band  medium  generalize:1
  returned           medium  generalize:1
  first two rows: [{'category': 'shoes', 'customer_age_band': '18-*', 'returned': False}, {'category': 'electronics', 'customer_age_band': '18-*', 'returned': False}]

contractor-cy: trust low, decision deny, permitted False
  order_value        high    refuse
  category           low     allow_full
  customer_age_band  medium  redact
  returned           medium  redact
  reason: the restriction planner denied this request

Audit log at store-north: 3 records, chain intact: True
```

How to read it:

- **analyst-anna** has two verified attributes (score 0.97, trust `high`).
  `order_value` is high sensitivity, so it is generalized: 53.57 becomes 50.0.
  The other fields come back unchanged. The decision is `narrow`: permitted,
  with changes.
- **new-hire-ben** has one unverified attribute (score 0.59, trust
  `moderate`). `order_value` is redacted and does not appear in the rows. The
  medium fields are generalized: `18-24` becomes `18-*`. A yes/no value is not
  changed by generalizing.
- **contractor-cy** has nothing verified (score 0.33, trust `low`).
  `order_value` is refused, and one refused field denies the whole request.
- The rows never contain `order_id` or `customer_postcode`, because nobody
  asked for them.
- Three requests wrote three audit records, and the chain verifies.

| Strategy | What the Guard does |
|---|---|
| `allow_full` | Returns the value unchanged |
| `generalize:1` | Rounds a number to the nearest 10; keeps the first 3 characters of a text and adds `*` |
| `redact` | Leaves the field out |
| `aggregate_only:N` | Returns one summary row (a count and means) instead of the records, and nothing for fewer than N records |
| `clip_contribution:B` | Scales a number or vector down so its size is at most B |
| `add_noise:S` | Adds random noise of scale S, drawn with the agent's secret key ([section 9](#9-keep-the-noise-secret)) |
| `refuse` | Leaves the field out and denies the whole request |

## 4. Change the policy, not the code

Open `examples/getting-started/shop/contract.py` and change
`"order_value": "high"` to `"order_value": "medium"`. Run `step2_guard_check.py` again.
Expected changes:

- analyst-anna gets `order_value` in full (`allow_full`, decision `permit`).
- new-hire-ben gets it generalized (`generalize:1`) instead of redacted.
- contractor-cy is now permitted: `order_value`, `customer_age_band` and
  `returned` are redacted and only `category` comes back.

No code changed. Undo the change before you go on, because Step 6 depends on
the original classification.

## 5. The Guard over HTTP

The LMA exposes the same Guard. An agent accepts only a classification that is
registered with it, so a caller cannot send a weaker policy of its own. An
extension registers one with the agent (`LMA_EXTENSIONS`). The LMA from Step 1
has no extension and keeps what you register in memory, so send it the
`classification.json` of Step 2 again if you restarted it:

```bash
curl -s -X PUT http://127.0.0.1:8010/api/v1/governance/classifications/retail-orders \
  -H 'Content-Type: application/json' -d @classification.json
```

Then send the request and the records together. The request has the same fields
as above, with the classification written out in full. Save this as
`enforce.json`:

```json
{
  "request": {
    "request_id": "store-north:read:analyst-anna",
    "boundary": "before_read",
    "requester": {
      "requester_id": "analyst-anna",
      "requester_kind": "human",
      "attributes": [
        {"attribute_id": "staff_id", "verified": true},
        {"attribute_id": "data_training", "verified": true}
      ],
      "compliance_history": 0.9
    },
    "classification": {
      "classification_id": "retail-orders",
      "field_sensitivity": {
        "order_value": "high", "customer_age_band": "medium", "loyalty_member": "medium",
        "returned": "medium", "items": "low", "category": "low", "model_update": "high"
      },
      "default_sensitivity": "high",
      "regulations": ["GDPR"],
      "minimum_cohort": 20
    },
    "requested_fields": ["order_value", "category"],
    "granularity": "row",
    "cohort_size": 2,
    "declared_purpose": "returns_quality_review",
    "approved_purposes": ["order_returns", "returns_quality_review"]
  },
  "payload": [
    {"order_id": "N-001", "customer_postcode": "10115", "order_value": 53.57, "category": "shoes"},
    {"order_id": "N-002", "customer_postcode": "10179", "order_value": 56.57, "category": "electronics"}
  ]
}
```

```bash
curl -s -X POST http://127.0.0.1:8010/api/v1/governance/restrictions:enforce \
  -H 'Content-Type: application/json' -d @enforce.json
```

The answer, shortened:

```json
{
    "request_id": "store-north:read:analyst-anna",
    "boundary": "before_read",
    "permitted": true,
    "payload": [
        {"order_value": 50.0, "category": "shoes"},
        {"order_value": 60.0, "category": "electronics"}
    ],
    "withheld_fields": [],
    "transformed_fields": ["order_value"],
    "message": "permitted with restrictions"
}
```

The full answer also holds the plan, with the reason for each strategy, such as
`sensitivity=high trust=high granularity=row -> generalize:1`. Read the audit
log with `GET /api/v1/governance/audit?limit=1`. It returns `chain_intact` and
the newest records. Use `POST /api/v1/governance/restrictions:plan` to see a
decision without enforcing it. That call writes no audit record.

Now change `"order_value": "high"` to `"order_value": "low"` in `enforce.json`
and send it again. The agent answers `409`, and no Guard runs:

```json
{"detail":"the request's classification retail-orders differs from the one registered with this agent","code":"conflict"}
```

The planner compares the two classifications (`dagentsc governance policy`).
The refusal joins the audit chain as a `policy_check` record, with the caller's
`requester_id`. A classification that is not registered at all gets the same
status, with `classification retail-orders is not registered with this agent`.

The LMA runs
inside the source's boundary, because the records travel to it. The endpoints
are in the API reference, under [LMA governance](../reference/api/agents.md#lma-governance).

Three things change when the agent is configured:

- **Tokens.** An agent started with tokens needs the header
  `Authorization: Bearer <token>` on every route except `/health`. The Guard
  routes of an LMA take its `site` token ([Step 8](08-deploy.md#6-who-may-call-the-agents-and-services)).
- **The extension's classification wins.** A classification registered over
  HTTP cannot replace one an extension contributes: the agent answers `409`
  and records the refusal. For a local experiment,
  `LMA_ALLOW_INLINE_CLASSIFICATIONS=1` (or `GMA_ALLOW_INLINE_CLASSIFICATIONS=1`)
  lets a request bring its own. An LMA started for a site ignores the setting,
  and so does a GMA whose extensions contribute a condition pack.
- **The records stay at the site.** An LMA started for a site reads its records
  from its own source, so a caller does not send them. Use the probe below.

## 6. Ask a site's LMA what the Guard would release

An LMA started for a site (Step 6 builds two) serves
`POST /api/v1/governance/restrictions:probe`. The caller sends who asks, the
boundary, the granularity, the fields and the purpose. The LMA adds the site's
classification and the condition pack's approved purposes, runs the Guard over
the site's first `record_limit` records (5 by default, at most 20), and records
the decision in the site's audit chain. The answer says what the Guard would
release, never the records:

```json
{
  "boundary": "before_read",
  "granularity": "row",
  "requested_fields": ["order_value", "category"],
  "record_limit": 5,
  "requester": {
    "requester_id": "analyst-anna",
    "requester_kind": "human",
    "attributes": [
      {"attribute_id": "staff_id", "verified": true},
      {"attribute_id": "data_training", "verified": true}
    ],
    "compliance_history": 0.9
  },
  "declared_purpose": "returns_quality_review"
}
```

At store-north's LMA, from the example in Step 6, the answer, with the plan
shortened:

```json
{
    "request_id": "probe:store-north:a43955ecf37b4edfaa516f87b9ad010a",
    "boundary": "before_read",
    "permitted": true,
    "plan": {
        "decision": "narrow",
        "field_restrictions": [
            {"field": "order_value", "strategy": "generalize:1"},
            {"field": "category", "strategy": "allow_full"}
        ]
    },
    "released_count": 5,
    "released_fields": ["order_value", "category"],
    "withheld_fields": [],
    "transformed_fields": ["order_value"],
    "audit_id": "05122876dcf34f31af65be7c29a0e597",
    "message": "permitted with restrictions"
}
```

The request id and the audit id are new for every call. Then
`GET /api/v1/governance/audit:summary` answers, in an LMA without a signing key:

```json
{"chain_intact": true, "record_count": 1, "signed_count": 0, "signing_key_id": null, "public_key": null}
```

It says whether the site's chain verifies, how many decisions it holds and how
many of them are signed (section 8), without the decisions. The GMA reads the
same summary from every site (Step 6). The probe and the summary are in the API
reference, under [LMA site](../reference/api/agents.md#lma-site).

## 7. The Guard fails closed

Run `step2_guard_check.py` with a planner path that does not exist:

```bash
DAGENTSC_BIN=/no/such/dagentsc PYTHONPATH=. .venv/bin/python examples/getting-started/step2_guard_check.py
```

Expected output (the lines that start with `restriction planner failed` are the
log, on standard error):

```text
restriction planner failed for store-north:read:analyst-anna: dagentsc could not be started: [Errno 2] No such file or directory: '/no/such/dagentsc'
analyst-anna: trust low, decision deny, permitted False
  reason: The planner could not be reached, so the Guard denied the request.

restriction planner failed for store-north:read:new-hire-ben: dagentsc could not be started: [Errno 2] No such file or directory: '/no/such/dagentsc'
new-hire-ben: trust low, decision deny, permitted False
  reason: The planner could not be reached, so the Guard denied the request.

restriction planner failed for store-north:read:contractor-cy: dagentsc could not be started: [Errno 2] No such file or directory: '/no/such/dagentsc'
contractor-cy: trust low, decision deny, permitted False
  reason: The planner could not be reached, so the Guard denied the request.

Audit log at store-north: 3 records, chain intact: True
```

The Guard denies every request and records every denial. Never add a fallback
that permits a request when the planner fails.

## 8. Choose where the audit log is kept, and sign it

`GovernanceService()` keeps its audit log in memory. Pass your own sink to keep
it elsewhere:

| Sink | Where | Use it for |
|---|---|---|
| `InMemoryAuditLog` | This process | Tests and examples. Appends take a lock, so concurrent requests keep one chain |
| `PostgresAuditSink` | A table in the source's own schema, written as the source's role | A deployment with Postgres (Step 3) |
| Your own class | Anywhere | Implement `append`, `list_recent`, `count`, `signed_count` and `verify_chain` from the `AuditSink` protocol in `ethical_guard.py`. Call `seal` on each record before you store it, and check a chain with `ChainCheck` |

An LMA started from settings keeps its chain in Postgres when it has
`LMA_DATABASE_URL`, `LMA_SITE_ROLE` and `LMA_AUDIT_TABLE`; a GMA does the same
with `GMA_DATABASE_URL`, `GMA_DATABASE_ROLE` and `GMA_AUDIT_TABLE`. Without
them, each keeps its chain in memory.

Each record names the planner that decided: `planner_version` (the `dagents`
version) and `planner_sha256` (the SHA-256 of the planner binary). Its digest
covers its fields and the previous record's digest, so removing or editing a
record breaks every digest after it. Fields added after chains were first
stored are left out of the digest when they are empty, so older chains still
verify. `verify_chain()` recomputes the chain.

Anyone who can write to the store can also compute every digest again. A
**signature** closes that gap: it needs the agent's private key, which is not
in the store.

1. Install the `signing` extra: `pip install "dagents[signing]"` (it is part
   of `all`).
2. Make a key for each agent: `openssl rand -base64 32`.
3. Give it to the agent as `LMA_AUDIT_SIGNING_KEY` or `GMA_AUDIT_SIGNING_KEY`.
   In code, pass the keys to the sink:
   `InMemoryAuditLog(AuditKeys(key_bytes))`, or `keys=` for `PostgresAuditSink`.
4. Read the agent's `public_key` from `GET .../governance/audit:summary` once,
   when you set it up, and keep a copy somewhere else.

Each record then holds `signature` (Ed25519 over the digest) and
`signing_key_id`, and the check has three more rules:

- A signed record must carry a valid signature of a key the agent knows.
- After the first signed record, every later record must be signed too.
- To change the key, set the new one and put the old **public** key in
  `LMA_AUDIT_VERIFY_KEYS` or `GMA_AUDIT_VERIFY_KEYS`. Without it, the records
  signed with the old key no longer verify.

A signature does not show two things, so check them from outside the agent:

- **The newest records were removed.** Keep the last `record_count` and
  `digest` in a place the agent cannot write to, and compare.
- **The whole chain was replaced by an unsigned one.** Compare `signed_count`
  with `record_count`.

An agent that keeps its chain in Postgres without a signing key logs a warning
when it starts. A production audit store also needs append-only storage and
retention rules, which Dagents does not provide.

## 9. Keep the noise secret

`add_noise` hides a value only from someone who cannot work out the noise. So
the Guard draws it with a secret key:

- Set `LMA_NOISE_SECRET` or `GMA_NOISE_SECRET` to a random value of at least 32
  characters, such as the output of `openssl rand -base64 32`. In code, pass
  `noise=NoiseKey(secret_bytes)` to `GovernanceService`.
- Without the setting, the agent makes a new key each time it starts. The
  noise is as hard to guess, but nobody can compute it again after a restart.
- The audit record names the key in `noise_key_id` and never holds the key.
- The same request with the same value gets the same noise. A different value
  or scale gets unrelated noise.

This is not calibrated differential privacy. A caller who asks for the same
value under many request ids gets a new draw each time and can average them,
and the Guard keeps no privacy budget that would stop it.

## What can go wrong

| What you see | Why | What to do |
|---|---|---|
| `declared_purpose marketing is not an approved purpose`, every field `refuse` | The purpose is not in the `approved_purposes` list your code put on the request | Declare an approved purpose, or add the purpose to your list (`APPROVED_PURPOSES` in the example) after review |
| `cohort_size is required at table granularity when minimum_cohort is 20` | A table, column or model update request did not say how many records it concerns | Set `cohort_size` to the real number of records |
| `cohort_size 12 is below minimum_cohort 20` | The group is too small to describe | This is the policy working. Ask for a larger group or a row request with more protection |
| A field you expected comes back redacted for everyone | The field is not in the classification, so it is `high` by default | Add it to `field_sensitivity` with the sensitivity you have decided |
| Every decision is `deny` with "The planner could not be reached" | The planner is missing in this process, or it failed: the log line "restriction planner failed for ..." says why | Set `DAGENTSC_BIN` or put `dagentsc` on `PATH`. For a timeout, a size limit or a pinned hash, see [Planner settings](08-deploy.md#planner-settings) |
| Every decision is `deny` with "The planner's plan names a strategy the Guard cannot apply" | The planner comes from another version of Dagents than the package, so it sends a strategy this Guard does not know, or a `generalize` level above 308 | Use the planner from the same release as the package |
| A decision is `deny` with "The Guard could not apply the planner's plan to these records" | A record holds a value the strategy cannot be computed on, such as an integer too large for a float. The log line "the Guard could not apply the plan for ..." names the error's type | Check the records your source returns for that field |
| `409` with "the request's classification X differs from the one registered with this agent", or "classification X is not registered with this agent" | The request's inline classification is not the one registered under its id | Send the registered classification (`GET /api/v1/governance/classifications`), register yours, or change it in the extension |
| `chain_intact` is `false` after you changed a signing key | The agent does not know the key that signed the older records | Add the old public key to `LMA_AUDIT_VERIFY_KEYS` or `GMA_AUDIT_VERIFY_KEYS` |
| The agent stops at start with "LMA_AUDIT_SIGNING_KEY must hold 32 bytes in base64" or "LMA_NOISE_SECRET must be a random secret of at least 32 characters" | The value is too short, or the key is not base64 | Make one with `openssl rand -base64 32` |
| `503` with the code `planner_unavailable` from an agent's `restrictions:plan` | The agent cannot run `dagentsc` | Put the planner in the agent's container (Step 8) |

Next: [Step 5: Compute at each source and combine](05-compute-and-combine.md).
