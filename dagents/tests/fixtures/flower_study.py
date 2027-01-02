"""The toy study over Flower: what the tests of the Flower engine share.

- :func:`run_rounds` runs a small study on a round controller, whatever its
  engine, so the HTTP engine and the Flower engine run the same code.
- :func:`coordinator` builds the coordinator's services around an engine.
- :func:`client_app` and :func:`server_app` are the two halves of the Flower
  app that the test with real processes starts.
- :class:`LoopbackGrid` is a Flower ``Grid`` in this process, for the cases
  that need a reply no well-behaved node sends.

Importing this module needs no ``flwr``; calling the Flower parts does.

The client half reads two settings of its own: ``TOY_FLOWER_OUT``, a
directory for the files the test reads, and ``TOY_FLOWER_FAULT`` (``tamper``
or ``crash``).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from dagents.common.application.decision_log import DecisionLog
from dagents.common.application.federation import FederatedRoundController
from dagents.common.application.governance_service import GovernanceService
from dagents.common.domain.federation import (
    ModelVersionRegistration,
    ReleaseEvaluationRequest,
    SiteRegistration,
)
from dagents.gma.application.model_registry import ModelRegistry
from dagents.gma.application.release_service import ReleaseService
from dagents.gma.di import build_governance_service, build_round_controller
from dagents.gma.infrastructure.postgres_models import InMemoryModelStore
from dagents.gma.infrastructure.update_store import InMemoryUpdateStore
from dagents.tests.fixtures.gma_fixtures import (
    CAPABILITIES,
    INITIAL_PARAMS,
    INITIAL_VERSION,
    SITES,
    STORE_ERROR_DETAIL,
    THRESHOLD_PARAMS,
    THRESHOLD_VERSION,
    toy_manifest,
    toy_registry,
)
from dagents.tests.fixtures.toy_extension import (
    TOY_CLASSIFICATION,
    TOY_CONDITION_ID,
    TOY_CONTRACT,
    ToyExtension,
    ToyLinearKind,
)
from dagents.tests.test_gma_release import COMMITTEE

OUT_VARIABLE = "TOY_FLOWER_OUT"
FAULT_VARIABLE = "TOY_FLOWER_FAULT"

#: A site whose own classification asks for more records than it has.
STRICT_SITE = "site-strict"
#: A site whose node changes the update after the Guard bounded it.
TAMPER_SITE = "site-tamper"
#: A site whose ClientApp raises an error outside the LMA, whose text names an address.
CRASH_SITE = "site-crash"
#: An enrolled site whose node is not connected.
GONE_SITE = "site-gone"

CONNECTED = (*SITES, STRICT_SITE, TAMPER_SITE, CRASH_SITE)
#: The invited sites of the round with faults. ``site-c`` is connected and not invited.
FAULT_ROUND_SITES = ("site-a", "site-b", CRASH_SITE, GONE_SITE, STRICT_SITE, TAMPER_SITE)


# ---------------------------------------------------------------------------
# Extensions
# ---------------------------------------------------------------------------


def _append(name: str, entry: Any) -> None:
    """Add one line of JSON to a file in ``TOY_FLOWER_OUT``, when it is set."""
    out = os.environ.get(OUT_VARIABLE)
    if out:
        with open(Path(out) / name, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")


class RecordingLinearKind(ToyLinearKind):
    """The toy linear model. It also writes each raw update to a file that stays at the site."""

    def train(self, params: Mapping[str, Any], records: list[Mapping[str, Any]], label_field: str) -> Any:
        outcome = super().train(params, records, label_field)
        _append(f"{os.environ.get('LMA_SITE_ID', 'site')}.raw.jsonl", outcome.update)
        return outcome


class RecordingToyExtension(ToyExtension):
    def model_kinds(self) -> list[Any]:
        return [RecordingLinearKind(), *(kind for kind in super().model_kinds() if kind.kind != "toy_linear")]


class StrictToyExtension(ToyExtension):
    """The toy extension with a minimum cohort of 50, above the 30 records a toy site holds."""

    def classifications(self) -> list[Any]:
        return [TOY_CLASSIFICATION.model_copy(update={"minimum_cohort": 50})]


# ---------------------------------------------------------------------------
# The coordinator and the study
# ---------------------------------------------------------------------------


@dataclass
class Coordinator:
    """The coordinator's services around one engine."""

    controller: FederatedRoundController
    models: ModelRegistry
    releases: ReleaseService
    updates: InMemoryUpdateStore
    governance: GovernanceService


def registration(site_id: str) -> SiteRegistration:
    return SiteRegistration(
        site_id=site_id,
        capabilities=list(CAPABILITIES),
        feature_contract_version=TOY_CONTRACT.version,
        approved_conditions=[TOY_CONDITION_ID],
        policy_version="toy-policy-1",
        cohort_size=30,
        enrolled=True,
    )


def coordinator(build_engine: Callable[[ModelRegistry, InMemoryUpdateStore], Any]) -> Coordinator:
    """A coordinator with in-memory stores, one audit chain and the engine ``build_engine`` returns."""
    extensions = toy_registry()
    governance = build_governance_service(registry=extensions, strict_classifications=True)
    decisions = DecisionLog(governance.guard.audit)
    models = ModelRegistry(InMemoryModelStore(), extensions, decisions=decisions)
    updates = InMemoryUpdateStore()
    controller = build_round_controller(build_engine(models, updates), decisions=decisions)
    releases = ReleaseService(controller, models, governance, extensions)
    return Coordinator(controller, models, releases, updates, governance)


def register_start_models(models: ModelRegistry) -> dict[str, str]:
    """The toy rule as the released model, and the linear model's start as a candidate. Returns their digests."""
    rule = models.register(
        THRESHOLD_VERSION,
        ModelVersionRegistration(kind="toy_threshold", params=dict(THRESHOLD_PARAMS), requested_status="released"),
    )
    start = models.register(
        INITIAL_VERSION, ModelVersionRegistration(kind="toy_linear", params=dict(INITIAL_PARAMS))
    )
    return {THRESHOLD_VERSION: rule.model.digest, INITIAL_VERSION: start.model.digest}


def round_view(controller: FederatedRoundController, round_id: str) -> dict[str, Any]:
    """The parts of a round that must not depend on the transport, plus each site's reason."""
    record = controller.get_round(round_id)
    assert record is not None
    return {
        "status": record.status,
        "selected": list(record.plan.selected_sites),
        "round_digest": record.plan.round_digest,
        "accepted": {item.site_id: item.accepted for item in record.acceptances},
        "results": [
            [r.site_id, r.participation, r.contributed_examples, r.metrics, r.update_norm, r.update_digest]
            for r in record.results
        ],
        "reasons": {r.site_id: r.refusal_reason for r in record.results},
        "calls": sorted([call.site_id, call.step, call.outcome] for call in record.dispatch),
    }


def run_one(controller: FederatedRoundController, manifest: Any) -> dict[str, Any]:
    """Dispatch and aggregate one round, and return what it decided."""
    round_id = manifest.round_id
    controller.dispatch_round(manifest)
    readiness = controller.evaluate_readiness(round_id)
    candidate = controller.aggregate(round_id)
    view = round_view(controller, round_id)
    view["weights"] = dict(readiness.site_weights)
    view["candidate"] = [candidate.candidate_version, candidate.artifact_digest, candidate.metrics]
    view["contributing"] = list(candidate.contributing_sites)
    return view


def run_rounds(
    controller: FederatedRoundController, models: ModelRegistry, releases: ReleaseService, *, training_rounds: int
) -> dict[str, Any]:
    """A baseline evaluation, the training rounds, a validation and a release decision. Returns JSON."""
    digests = register_start_models(models)
    rounds = {
        "baseline": run_one(
            controller, toy_manifest("baseline", "evaluation", THRESHOLD_VERSION, digests[THRESHOLD_VERSION])
        )
    }
    version, digest = INITIAL_VERSION, digests[INITIAL_VERSION]
    versions = {version: digest}
    for number in range(1, training_rounds + 1):
        name = f"training-{number}"
        rounds[name] = run_one(controller, toy_manifest(name, "training", version, digest))
        version, digest = rounds[name]["candidate"][:2]
        versions[version] = digest
    rounds["validation"] = run_one(controller, toy_manifest("validation", "evaluation", version, digest))
    released_before = models.released()
    release = releases.evaluate(
        f"training-{training_rounds}",
        ReleaseEvaluationRequest(
            candidate_version=version,
            condition_id=TOY_CONDITION_ID,
            metrics_from_round="validation",
            baseline_from_round="baseline",
            change_from_version=INITIAL_VERSION,
            rollback_version=THRESHOLD_VERSION,
            release_requester=COMMITTEE,
            declared_purpose="toy_research",
        ),
    )
    released_after = models.released()
    return {
        "rounds": rounds,
        "params": {name: models.load(name, known).params for name, known in versions.items()},
        "statuses": {name: models.require(name).status for name in versions},
        "release": {
            "action": release.decision.action,
            "gates": [[g.gate_id, g.outcome, g.observed, g.threshold] for g in release.decision.gate_results],
            "metrics_source": release.metrics_source,
            "candidate_status": release.candidate_status,
        },
        "released": [released_before and released_before.version, released_after and released_after.version],
        # Every decision the coordinator recorded, and whether it was permitted. Sites answer in any order, so the rows are sorted.
        "audit": sorted(
            [item.boundary, item.correlation_id or "", item.requester_id, item.permitted]
            for item in controller.decisions.audit.list_recent(500)
        ),
    }


# ---------------------------------------------------------------------------
# The Flower app of the run with real processes
# ---------------------------------------------------------------------------


def _message_log(site: str) -> Callable[..., Any]:
    """A Flower mod that writes down every message a site's node gets and every reply it sends."""

    def mod(message: Any, context: Any, call_next: Callable[..., Any]) -> Any:
        entry = {
            "type": message.metadata.message_type,
            "group": message.metadata.group_id,
            "pid": os.getpid(),
            "received": wire_values(message.content),
        }
        _append(f"{site}.messages.jsonl", entry)
        reply = call_next(message, context)
        _append(f"{site}.replies.jsonl", {"sent": wire_values(reply.content) if reply.has_content() else None})
        return reply

    return mod


def _fault(name: str) -> Callable[..., Any]:
    """A Flower mod for one misbehaving node."""

    def mod(message: Any, context: Any, call_next: Callable[..., Any]) -> Any:
        if message.metadata.message_type.endswith("dagents_registration"):
            return call_next(message, context)
        if name == "crash":
            raise RuntimeError(STORE_ERROR_DETAIL)
        return changed_update(call_next(message, context))

    return mod


def changed_update(reply: Any, change: float = 0.25) -> Any:
    """``reply`` with ``change`` added to every value of the update it carries."""
    import numpy
    from flwr.app import Array

    for record in reply.content.array_records.values():
        for name in list(record):
            record[name] = Array(numpy.asarray(record[name].numpy() + change))
    return reply


def edited_answer(reply: Any, part: str = "result", **changes: Any) -> Any:
    """``reply`` with fields of the site's result, or of its acceptance, changed."""
    record = reply.content["dagents.run"]
    answer = json.loads(record["json"])
    answer[part].update(changes)
    record["json"] = json.dumps(answer)
    return reply


def wire_values(content: Any) -> dict[str, Any]:
    """Everything a Flower message's content holds, as JSON."""
    return {
        "configs": {key: dict(record) for key, record in content.config_records.items()},
        "arrays": {
            key: {name: array.numpy().tolist() for name, array in record.items()}
            for key, record in content.array_records.items()
        },
        "metrics": {key: dict(record) for key, record in content.metric_records.items()},
    }


def client_app() -> Any:
    """The client half: a site's LMA, built from the ``LMA_*`` variables of its SuperNode."""
    from dagents.lma.adapters.flower_client import create_client_app

    site = os.environ["LMA_SITE_ID"]
    fault = os.environ.get(FAULT_VARIABLE, "")
    # The log is the outermost mod, so it sees what leaves the process.
    return create_client_app(mods=[_message_log(site), *([_fault(fault)] if fault else [])])


def server_app() -> Any:
    """The server half: the coordinator. It writes what the study returned to ``study.json``."""
    from flwr.serverapp import ServerApp

    app = ServerApp()

    @app.main()
    def main(grid: Any, context: Any) -> None:
        out = Path(str(context.run_config["out"]))
        try:
            report = _study_over_flower(grid)
        except BaseException as error:  # noqa: BLE001 - the test reads the failure from the file
            report = {"error": f"{type(error).__name__}: {error}"}
        partial = out / "study.partial"
        partial.write_text(json.dumps(report), encoding="utf-8")
        partial.replace(out / "study.json")

    return app


def _study_over_flower(grid: Any) -> dict[str, Any]:
    from dagents.gma.adapters.flower_federation_engine import FlowerFederationEngine, discover_sites

    found = discover_sites(grid, sites=CONNECTED, timeout_s=40.0, poll_interval_s=0.05)
    nodes = {site: entry.node_id for site, entry in found.items()}
    nodes[GONE_SITE] = max(nodes.values()) - 1
    gma = coordinator(
        lambda models, updates: FlowerFederationEngine(
            grid, nodes=nodes, models=models, updates=updates, reply_timeout_s=40.0, poll_interval_s=0.05
        )
    )
    for entry in found.values():
        gma.controller.register_site(entry.registration)
    gma.controller.register_site(registration(GONE_SITE))
    study = run_rounds(gma.controller, gma.models, gma.releases, training_rounds=1)
    start = gma.models.require(INITIAL_VERSION)
    faults = run_one(
        gma.controller,
        toy_manifest("faults", "training", INITIAL_VERSION, start.digest, invited=FAULT_ROUND_SITES),
    )
    return {
        "study": study,
        "faults": faults,
        "fault_params": gma.models.load(*faults["candidate"][:2]).params,
        "registrations": {site: entry.registration.model_dump(mode="json") for site, entry in found.items()},
        "audit": [gma.governance.audit_chain_intact(), gma.governance.audit_record_count()],
        "pending_updates": gma.updates.pending_rounds(),
    }


# ---------------------------------------------------------------------------
# A Grid in this process
# ---------------------------------------------------------------------------

COORDINATOR_NODE = 1


def loopback_grid(nodes: Mapping[int, Callable[[Any], Any]]) -> Any:
    """A Flower ``Grid`` whose nodes are functions in this process: a message in, a reply or ``None`` out.

    It makes real Flower messages and serializes each one, so a record Flower
    cannot carry fails here too. A message reads its run and node from
    ``TaskIdentity``, which is private to Flower 1.47: a real run sets it in each
    process, and here the grid does.
    """
    from flwr.app import Message
    from flwr.serverapp import Grid
    from flwr.supercore.task_identity import TaskIdentity

    def act_as(node_id: int) -> None:
        TaskIdentity.task_id, TaskIdentity.run_id, TaskIdentity.node_id = 1, 1, node_id

    class LoopbackGrid(Grid):
        def __init__(self) -> None:
            self.nodes = dict(nodes)
            self.offline: set[int] = set()
            self.sent: list[tuple[int, str, dict[str, Any]]] = []
            self.metadata: list[Any] = []
            self.replies: list[Any] = []
            self.ids: Callable[[list[str]], list[str]] = lambda ids: ids
            act_as(COORDINATOR_NODE)

        def set_run(self, run: Any) -> None:
            raise NotImplementedError

        @property
        def run(self) -> Any:
            raise NotImplementedError

        def create_message(self, *args: Any, **kwargs: Any) -> Message:
            raise NotImplementedError

        def send_and_receive(self, messages: Iterable[Message], *, timeout: float | None = None) -> Iterable[Message]:
            raise NotImplementedError

        def get_node_ids(self) -> list[int]:
            return [node for node in self.nodes if node not in self.offline]

        def push_messages(self, messages: Iterable[Message]) -> list[str]:
            ids = []
            for message in messages:
                node = message.metadata.dst_node_id
                message.metadata.__dict__["_message_id"] = message.object_id
                ids.append(message.metadata.message_id)
                self.sent.append((node, message.metadata.message_type, wire_values(message.content)))
                self.metadata.append(message.metadata)
                act_as(node)
                try:
                    reply = self.nodes[node](message)
                finally:
                    act_as(COORDINATOR_NODE)
                if reply is not None:
                    reply.deflate()
                    self.replies.append(reply)
            return self.ids(ids)

        def pull_messages(self, reply_to_message_ids: Iterable[str] | None = None, *, message_ids: Any = None) -> Any:
            wanted = set(reply_to_message_ids or ())
            ready = [r for r in self.replies if r.metadata.reply_to_message_id in wanted]
            self.replies = [r for r in self.replies if r not in ready]
            return ready

    return LoopbackGrid()


__all__ = [
    "CONNECTED",
    "CRASH_SITE",
    "Coordinator",
    "FAULT_ROUND_SITES",
    "FAULT_VARIABLE",
    "GONE_SITE",
    "OUT_VARIABLE",
    "RecordingToyExtension",
    "STRICT_SITE",
    "StrictToyExtension",
    "TAMPER_SITE",
    "changed_update",
    "client_app",
    "coordinator",
    "loopback_grid",
    "edited_answer",
    "register_start_models",
    "registration",
    "round_view",
    "run_one",
    "run_rounds",
    "server_app",
    "wire_values",
]
