"""What every engine that collects clipped updates for the GMA does after the dispatch.

An engine moves a round's jobs to the sites and the answers back. Two engines
in this package do so: :class:`~dagents.gma.adapters.http_federation_engine.HttpFederationEngine`
over the LMAs' HTTP API and
:class:`~dagents.gma.adapters.flower_federation_engine.FlowerFederationEngine`
as Flower messages. Both keep each site's clipped update in the GMA's update
store, and both inherit the rest from :class:`StoredUpdateEngine`: the results
and calls of recent rounds, the aggregation, the discard and the answers that
round recovery needs.

The model kind an extension contributes combines the updates
(``ModelKind.combine``), so no averaging rule lives here.

**Aggregation.** An analytics or evaluation round makes metrics only. For a
training round the engine:

1. loads the starting model and checks its digest;
2. when no update is stored for the round, returns the candidate an earlier
   attempt registered: ``<version_prefix>+<round_id>`` in the model registry
   with the round's starting version as its parent. It loads that version
   and checks its digest. It does this only when the GMA's round store keeps
   round ids across a restart (``round_ids_survive_restart``), as the table
   ``GMA_ROUND_TABLE`` names does. Then no other
   round can have used the id, and a registration request has no parent
   field, so only this round's aggregation can have registered the version.
   With the default round store in memory, a restart frees every round id
   while a model store in Postgres keeps the versions, so the engine never
   takes this step;
3. otherwise checks, for each site the planner accepted, that an update is
   stored, that the model kind's digest of it equals the digest stored with
   it and the digest the site reported, and that the planner gave the site a
   weight;
4. calls ``kind.combine(start.params, [(weight, update), ...])``;
5. registers ``<version_prefix>+<round_id>`` as a candidate through the model
   registry (the planner's ``aggregated`` lifecycle event). When the name is
   taken, the registry returns the stored version if its contents are the
   same, and raises :class:`ModelVersionConflict` if they differ.

Every failed check raises :class:`AggregationRefused`, so no candidate is
made from an update that cannot be traced to a site. After that refusal, and
after a name that holds another model, the engine deletes the round's stored
updates, because no retry of the round can pass. Any other error, such as a
model store that cannot be reached, keeps them, so a retry can combine them
again. After a successful aggregation the updates stay until the round
controller has stored the round as aggregated and calls
:meth:`StoredUpdateEngine.discard`. A retry after a failure between the two
combines the kept updates again and gets the registered candidate back from
step 5. After a restart that lost the updates, step 2 returns it.

When the planner refuses aggregation (for example ``quorum_not_met``), the
round controller raises before it calls the engine, so the updates stay until
the round is discarded or closed.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import threading
import time
from typing import Iterable, Mapping

from dagents.common.application.federation import weighted_metrics
from dagents.common.domain.errors import AggregationRefused, ModelVerificationError
from dagents.common.domain.federation import (
    PHASE_TASKS,
    AggregationReadiness,
    CandidateModel,
    DispatchCall,
    FederatedJob,
    JobAcceptance,
    JobModel,
    JobRun,
    RoundManifest,
    RoundPlan,
    RoundSubmission,
    SiteResult,
)
from dagents.common.extensions.registry import ModelKind
from dagents.gma.application.model_registry import (
    ModelRegistry,
    ModelStatusConflict,
    ModelVersionConflict,
    ModelVersionExists,
    UnknownModelKind,
)
from dagents.gma.infrastructure.update_store import StoredUpdate, UpdateStore

#: How many rounds' results and dispatch calls the engine keeps.
DEFAULT_HISTORY = 256


@dataclass
class RoundState:
    """One round's results and dispatch calls, as the controller collects them."""

    results: list[SiteResult] = field(default_factory=list)
    calls: list[DispatchCall] = field(default_factory=list)


def round_job(manifest: RoundManifest, plan: RoundPlan, model: JobModel, site_id: str) -> FederatedJob:
    """The job one selected site is sent: the manifest, the planner's round digest and the starting model."""
    return FederatedJob(
        round_id=manifest.round_id,
        site_id=site_id,
        manifest=manifest,
        manifest_digest=plan.round_digest,
        task=PHASE_TASKS[manifest.phase],
        parameters={"model": model.model_dump(mode="json")},
    )


def failed_result(job: FederatedJob, reason: str) -> SiteResult:
    """The result recorded for a site whose run failed or gave no usable answer."""
    return SiteResult(
        round_id=job.round_id,
        site_id=job.site_id,
        job_digest=job.manifest_digest,
        participation="failed",
        local_evidence_pointer=f"unreachable://{job.site_id}#{reason}",
        refusal_reason=reason,
    )


def not_accepted(job: FederatedJob, reason: str) -> tuple[JobAcceptance, SiteResult]:
    """What is recorded for a site that gave no usable answer to its job: not accepted, and failed."""
    refused = JobAcceptance(round_id=job.round_id, site_id=job.site_id, accepted=False, reason=reason)
    return refused, failed_result(job, reason)


def site_outcome(job: FederatedJob, answer: JobRun) -> tuple[JobAcceptance, SiteResult]:
    """Check that a site's answer is for its job, and return the acceptance and the result to record.

    A site that refused the job gets a ``rejected`` result with its reason, so
    the round's evidence has no gap. An answer for another site or round, or
    an accepted job without a result, is recorded as ``failed``.
    """
    acceptance, result = answer.acceptance, answer.result
    if acceptance.site_id != job.site_id or acceptance.round_id != job.round_id:
        return not_accepted(job, "the LMA answered the offer for another site or round")
    if not acceptance.accepted:
        rejected = SiteResult(
            round_id=job.round_id,
            site_id=job.site_id,
            job_digest=job.manifest_digest,
            participation="rejected",
            refusal_reason=acceptance.reason or None,
        )
        return acceptance, rejected
    if result is None:
        return acceptance, failed_result(job, "the LMA accepted the job but returned no result")
    if result.site_id != job.site_id or result.round_id != job.round_id:
        return acceptance, failed_result(job, "the LMA returned a result for another site or round")
    return acceptance, result


def run_outcome(answer: JobRun) -> str:
    """A run call's outcome: ``refused``, or the participation of the result the site returned."""
    if not answer.acceptance.accepted:
        return "refused"
    return answer.result.participation if answer.result is not None else "failed"


class StoredUpdateEngine:
    """The part of a :class:`FederationEngine` that follows the dispatch. A subclass adds ``name`` and ``submit_round``.

    Params:
    - `models`: the model registry. Jobs carry its models; candidates go into it.
    - `updates`: where the sites' clipped updates wait for the aggregation.
    - `history`: how many rounds' results and dispatch calls are kept.
    - `round_ids_survive_restart`: whether the GMA's round store keeps its
      records, and so keeps each round id used, after the process stops.
      Only then does an aggregation without stored updates return the
      candidate an earlier attempt registered, and only then does
      :meth:`candidate_registered` answer true. The GMA sets it from the
      round store's ``survives_restart`` attribute.
    """

    #: The engine's name, which a subclass sets.
    name: str
    #: Every result comes from a site's own answer to its job, so the round
    #: controller refuses results posted through the results route.
    collects_results = True

    def __init__(
        self,
        *,
        models: ModelRegistry,
        updates: UpdateStore,
        history: int = DEFAULT_HISTORY,
        round_ids_survive_restart: bool = False,
    ) -> None:
        if not isinstance(round_ids_survive_restart, bool):
            raise TypeError("round_ids_survive_restart must be True or False")
        self._models = models
        self._updates = updates
        self._round_ids_survive_restart = round_ids_survive_restart
        self._history = history
        self._rounds: OrderedDict[str, RoundState] = OrderedDict()
        self._lock = threading.Lock()

    def _submitted(
        self,
        manifest: RoundManifest,
        plan: RoundPlan,
        outcomes: Iterable[tuple[JobAcceptance, SiteResult]],
        state: RoundState,
    ) -> RoundSubmission:
        """Keep the round's results and calls, and describe the dispatch. Acceptances and results are sorted by site."""
        found = list(outcomes)
        acceptances = sorted((acceptance for acceptance, _ in found), key=lambda item: item.site_id)
        state.results = sorted((result for _, result in found), key=lambda item: item.site_id)
        self._remember(manifest.round_id, state)
        dispatched = [acceptance.site_id for acceptance in acceptances if acceptance.accepted]
        return RoundSubmission(
            round_id=manifest.round_id,
            engine=self.name,
            dispatched_sites=dispatched,
            acceptances=acceptances,
            message=f"{len(dispatched)} of {len(plan.selected_sites)} selected sites accepted the job",
        )

    def collect_results(self, round_id: str) -> list[SiteResult]:
        with self._lock:
            state = self._rounds.get(round_id)
            return list(state.results) if state is not None else []

    def dispatch_calls(self, round_id: str) -> list[DispatchCall]:
        """The calls made to the LMAs for a round, in the order they finished."""
        with self._lock:
            state = self._rounds.get(round_id)
            return list(state.calls) if state is not None else []

    def aggregate(
        self, manifest: RoundManifest, readiness: AggregationReadiness, results: list[SiteResult]
    ) -> CandidateModel:
        """Average the metrics; for a training round, combine the stored updates into a candidate.

        A training round with no stored updates whose candidate an earlier
        attempt registered gets that candidate back, when the round store
        keeps round ids across a restart (see ``round_ids_survive_restart``).

        Raises :class:`AggregationRefused` when the starting model does not
        verify or cannot be trained, when the registered candidate does not
        verify, or when an accepted site's update is missing, changed, does
        not match the site's reported digest or has no planner weight. Raises
        :class:`ModelVersionConflict` when the candidate's name holds another
        model, as after a restart that freed a round id the model store still
        uses. The round's updates are deleted after both, because no retry of
        the round can pass. Other errors keep them, and so does a successful
        aggregation: the round controller calls :meth:`discard` once it has
        stored the round.
        """
        round_id = manifest.round_id
        metrics_only = CandidateModel(
            round_id=round_id,
            candidate_version=f"{manifest.model_version}+{round_id}",
            parent_version=manifest.model_version,
            aggregation_method=manifest.aggregation.kind,
            contributing_sites=list(readiness.accepted_sites),
            site_weights=dict(readiness.site_weights),
            contributed_examples=readiness.accepted_examples,
            metrics=weighted_metrics(readiness, results),
            produced_at=int(time.time()),
        )
        if manifest.phase != "training":
            return metrics_only
        try:
            version, digest = self._training_candidate(manifest, readiness, results)
        except AggregationRefused:
            self.discard(round_id)
            raise
        except ModelVersionConflict as error:
            # A status that changed while the request ran, or a store that
            # answers out of step, can pass on a retry, so they keep the
            # updates. A name that holds another model cannot.
            if not isinstance(error, (ModelStatusConflict, ModelVersionExists)):
                self.discard(round_id)
            raise
        return metrics_only.model_copy(
            update={
                "candidate_version": version,
                "artifact_uri": f"registry://models/{version}",
                "artifact_digest": digest,
            }
        )

    def discard(self, round_id: str) -> None:
        """Delete the round's stored updates; later uploads for it are refused."""
        self._updates.discard(round_id)

    def candidate_registered(self, manifest: RoundManifest) -> bool:
        """Whether a training round's candidate is in the model registry, as its aggregation registers it.

        The candidate is ``<version_prefix>+<round_id>``, with the round's
        starting version as its parent and the prefix of the starting model's
        kind. The answer is false when the round store does not keep round
        ids across a restart (``round_ids_survive_restart``), because a round
        with the same id that ran before the restart may have registered the
        version. Round recovery after a restart tells the planner the answer.
        """
        if manifest.phase != "training" or not self._round_ids_survive_restart:
            return False
        kind_name = self._models.kind_of(manifest.model_version)
        if kind_name is None:
            return False
        try:
            kind = self._models.kind(kind_name)
        except UnknownModelKind:
            return False
        return self._registered_candidate(manifest, kind) is not None

    def pending_update_ages(self, now: float) -> dict[str, float]:
        """For each round with stored updates, in id order, the age in seconds of its oldest update."""
        return self._updates.pending_ages(now)

    def _remember(self, round_id: str, state: RoundState) -> None:
        with self._lock:
            self._rounds[round_id] = state
            self._rounds.move_to_end(round_id)
            while len(self._rounds) > self._history:
                self._rounds.popitem(last=False)

    # --- Aggregation ----------------------------------------------------------------

    def _training_candidate(
        self, manifest: RoundManifest, readiness: AggregationReadiness, results: list[SiteResult]
    ) -> tuple[str, str]:
        """The candidate's version and digest: the registered one, or one combined from the updates now."""
        round_id = manifest.round_id
        try:
            start = self._models.load(manifest.model_version, manifest.model_artifact_digest)
            kind = self._models.kind(start.kind)
        except (ModelVerificationError, UnknownModelKind) as error:
            raise AggregationRefused(f"the starting model of {round_id} cannot be used: {error}") from error
        if not getattr(kind, "trainable", False):
            raise AggregationRefused(f"training starts from a {kind.kind} model, which cannot be trained")
        stored = self._updates.updates(round_id)
        if not stored:
            version = self._registered_candidate(manifest, kind)
            if version is not None:
                try:
                    model = self._models.load(version)
                except ModelVerificationError as error:
                    raise AggregationRefused(f"the registered candidate {version} cannot be used: {error}") from error
                return model.version, model.digest
        return self._combine(manifest, readiness, results, start, kind, stored)

    def _registered_candidate(self, manifest: RoundManifest, kind: ModelKind) -> str | None:
        """``<version_prefix>+<round_id>``, when it can only be the candidate an earlier attempt of this round registered.

        That holds when the round store keeps round ids across a restart and
        the registry holds the version with the round's starting version as
        parent. Without such a round store, a round with the same id that ran
        before a restart may have registered the version from other updates,
        so this returns ``None`` without reading the registry.
        """
        if not self._round_ids_survive_restart:
            return None
        version = f"{kind.version_prefix}+{manifest.round_id}"
        stored = self._models.get(version)
        if stored is None or stored.parent_version != manifest.model_version:
            return None
        return version

    def _combine(
        self,
        manifest: RoundManifest,
        readiness: AggregationReadiness,
        results: list[SiteResult],
        start: JobModel,
        kind: ModelKind,
        stored: Mapping[str, StoredUpdate],
    ) -> tuple[str, str]:
        round_id = manifest.round_id
        reported = {result.site_id: result for result in results}
        weighted: list[tuple[float, dict[str, float]]] = []
        for site_id in sorted(readiness.accepted_sites):
            update = stored.get(site_id)
            if update is None:
                raise AggregationRefused(f"no update from {site_id} is stored for round {round_id}")
            try:
                digest = kind.update_digest(update.update)
            except ValueError as error:
                raise AggregationRefused(f"the stored update from {site_id} cannot be checked: {error}") from error
            if digest != update.digest:
                raise AggregationRefused(f"the stored update from {site_id} changed after it was received")
            result = reported.get(site_id)
            if result is None or result.update_digest != update.digest:
                raise AggregationRefused(
                    f"the update stored for {site_id} does not match the digest the site reported"
                )
            weight = readiness.site_weights.get(site_id)
            if weight is None:
                raise AggregationRefused(f"the planner gave no weight for {site_id}")
            weighted.append((float(weight), dict(update.update)))
        try:
            params = kind.combine(start.params, weighted)
        except (TypeError, ValueError) as error:
            raise AggregationRefused(f"the model kind {kind.kind} could not combine the updates: {error}") from error
        version = f"{kind.version_prefix}+{round_id}"
        model = self._models.register_candidate(version, kind.kind, dict(params), manifest.model_version)
        return model.version, model.digest


__all__ = [
    "DEFAULT_HISTORY",
    "RoundState",
    "StoredUpdateEngine",
    "failed_result",
    "not_accepted",
    "round_job",
    "run_outcome",
    "site_outcome",
]
