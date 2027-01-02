"""The GMA's HTTP engine: a round's jobs go to each site's LMA through its HTTP API.

This is the generic part of a parameter-averaging runtime. The engine moves
jobs and checks updates; how updates are combined comes from the model kind an
extension contributes (``ModelKind.combine``), so no averaging rule lives here.

**Dispatch.** For each site the plan selected, with up to ``concurrency`` sites
at a time:

1. The job carries the round's starting model in ``parameters["model"]``,
   read from the model registry with its digest checked against the
   manifest's ``model_artifact_digest``. A model that does not verify stops
   the dispatch before any site is called.
2. ``POST /api/v1/federation/jobs:run``: one call in which the site checks
   the job (the offer) and, when it accepts, runs it (the execution). A
   refusal becomes a ``rejected`` result with the site's reason. While the
   job runs, the LMA sends its clipped update to the GMA's update store. The
   LMA's ``jobs:offer`` and ``jobs:execute`` routes take the same two steps
   in two calls; one call per site saves a round trip and a second copy of
   the job.

A missing LMA address, a timeout or an HTTP error becomes a ``failed`` result
whose ``refusal_reason`` says the run failed, with the LMA's status and error
code, and the site counts as not having accepted the job. It never holds the
LMA's error detail, which can name a database host or a hosting vendor; the
engine logs the detail with addresses removed. Each call is recorded as a
:class:`DispatchCall` (site, step ``run``, status, milliseconds, outcome), in
the order the calls finished. Results come back sorted by site.

**Aggregation** and the discard are the same for every engine that keeps the
sites' updates in the GMA's update store. They are in
:mod:`dagents.gma.adapters.stored_update_engine`.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import threading
from typing import Callable, Mapping, TypeVar

from dagents.common.domain.federation import (
    DispatchCall,
    FederatedJob,
    JobAcceptance,
    RoundManifest,
    RoundPlan,
    RoundSubmission,
    SiteResult,
)
from dagents.common.infrastructure.agent_client import AgentError, AgentNetwork, CallLog, without_addresses
from dagents.gma.adapters.stored_update_engine import (
    DEFAULT_HISTORY,
    RoundState,
    StoredUpdateEngine,
    not_accepted,
    round_job,
    run_outcome,
    site_outcome,
)
from dagents.gma.application.model_registry import ModelRegistry
from dagents.gma.infrastructure.update_store import UpdateStore

logger = logging.getLogger(__name__)

T = TypeVar("T")


class HttpFederationEngine(StoredUpdateEngine):
    """Dispatch a round's jobs to the LMAs over HTTP and aggregate their updates.

    Params:
    - `network`: the agents the GMA can call; each site's LMA is
      ``network.lma(site_id, token)``.
    - `models`: the model registry. Jobs carry its models; candidates go into it.
    - `updates`: the update store the LMAs upload to.
    - `lma_tokens`: the coordinator token to send to each site's LMA.
    - `concurrency`: how many sites are called at once.
    - `round_ids_survive_restart`: see :class:`StoredUpdateEngine`.
    """

    name = "http"

    def __init__(
        self,
        network: AgentNetwork,
        *,
        models: ModelRegistry,
        updates: UpdateStore,
        lma_tokens: Mapping[str, str] | None = None,
        concurrency: int = 3,
        history: int = DEFAULT_HISTORY,
        round_ids_survive_restart: bool = False,
    ) -> None:
        if not isinstance(concurrency, int) or concurrency < 1:
            raise ValueError("the dispatch concurrency must be a whole number of at least 1")
        super().__init__(
            models=models, updates=updates, history=history, round_ids_survive_restart=round_ids_survive_restart
        )
        self._network = network
        self._tokens = dict(lma_tokens or {})
        self._concurrency = concurrency

    # --- FederationEngine ---------------------------------------------------------

    def submit_round(self, manifest: RoundManifest, plan: RoundPlan) -> RoundSubmission:
        """Offer the round's job to every selected site, and run it where it was accepted.

        Raises :class:`ModelVerificationError` when the starting model is not
        in the registry or does not match the manifest's digest; no site is
        called then.
        """
        model = self._models.load(manifest.model_version, manifest.model_artifact_digest)
        sites = list(plan.selected_sites)
        state = RoundState()
        record_lock = threading.Lock()

        def run(site_id: str) -> tuple[JobAcceptance, SiteResult]:
            return self._run_site(round_job(manifest, plan, model, site_id), state, record_lock)

        if sites:
            with ThreadPoolExecutor(
                max_workers=min(self._concurrency, len(sites)), thread_name_prefix="gma-dispatch"
            ) as executor:
                outcomes = list(executor.map(run, sites))
        else:
            outcomes = []

        return self._submitted(manifest, plan, outcomes, state)

    # --- Dispatch -------------------------------------------------------------------

    def _run_site(
        self, job: FederatedJob, state: RoundState, record_lock: threading.Lock
    ) -> tuple[JobAcceptance, SiteResult]:
        site_id = job.site_id
        client = self._network.lma(site_id, self._tokens.get(site_id))

        def record(step: str, log: CallLog, outcome: str) -> None:
            last = log.calls[-1] if log.calls else None
            call = DispatchCall(
                site_id=site_id,
                step=step,  # type: ignore[arg-type]
                status_code=last.status if last is not None else None,
                ms=max(0.0, last.ms) if last is not None else 0.0,
                outcome=outcome,  # type: ignore[arg-type]
            )
            with record_lock:
                state.calls.append(call)

        answer, error = self._call("run", record, lambda: client.run_job(job), run_outcome)
        if answer is None:
            return not_accepted(job, f"the job run failed: {_failure(error, site_id, job.round_id)}")
        return site_outcome(job, answer)

    @staticmethod
    def _call(
        step: str,
        record: Callable[[str, CallLog, str], None],
        call: Callable[[], T],
        outcome: Callable[[T], str],
    ) -> tuple[T | None, AgentError | None]:
        """Make one call to an LMA, record it, and return its answer or the error."""
        with CallLog() as log:
            try:
                answer = call()
            except AgentError as error:
                record(step, log, "failed")
                return None, error
        record(step, log, outcome(answer))
        return answer, None


def _failure(error: AgentError | None, site_id: str, round_id: str) -> str:
    """Why a call to an LMA failed, as results may show it: who answered, the status and the code.

    Results reach the coordinator and an application's users. The LMA's own
    detail can quote a store error that names a database host or a hosting
    vendor, so it goes only to the log, with addresses removed.
    """
    assert error is not None
    logger.warning(
        "site %s, round %s: %s", site_id, round_id, without_addresses(str(error))
    )
    return error.without_detail()


__all__ = ["DEFAULT_HISTORY", "HttpFederationEngine"]
