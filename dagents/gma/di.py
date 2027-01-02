"""Builders for the Global Monitoring Agent's services.

:func:`dagents.gma.app_factory.create_app` calls these with what the GMA's
settings and dependencies give it; they hold no module-level state.
"""

from __future__ import annotations

from dagents.common.application.decision_log import DecisionLog
from dagents.common.application.ethical_guard import AuditSink
from dagents.common.application.federation import (
    FederatedRoundController,
    FederationEngine,
    InProcessFederationEngine,
    RoundRepository,
    SiteRegistry,
)
from dagents.common.application.governance_service import GovernanceService
from dagents.common.application.noise import NoiseKey
from dagents.common.extensions import ExtensionRegistry
from dagents.common.infrastructure.sources import DefaultSourceResolver
from dagents.gma.application.aggregation_service import AggregationService
from dagents.gma.infrastructure.persistence import (
    InMemoryAgentRegistryRepository,
    InMemoryControlPlaneRepository,
    InMemoryModelRunRepository,
    InMemoryTelemetryRepository,
)


def build_aggregation_service() -> AggregationService:
    """The LMA control plane: registrations, telemetry, deployments and aggregate model runs, in memory."""
    return AggregationService(
        registry=InMemoryAgentRegistryRepository(),
        telemetry_repository=InMemoryTelemetryRepository(),
        control_plane=InMemoryControlPlaneRepository(),
        model_runs=InMemoryModelRunRepository(),
        source_resolver=DefaultSourceResolver(),
    )


def build_governance_service(
    registry: ExtensionRegistry | None = None,
    audit: AuditSink | None = None,
    strict_classifications: bool = True,
    noise: NoiseKey | None = None,
) -> GovernanceService:
    """Build the GMA's Ethical Guard, which stands at the release boundary.

    Params:
    - `registry`: where extension classifications are looked up; the default
      registry when ``None``.
    - `audit`: the audit sink; in memory when ``None``.
    - `strict_classifications`: refuse a request whose classification is not
      the registered one. On by default, and always for a GMA with
      condition packs.
    - `noise`: the secret key behind the Guard's noise; a new one when ``None``.
    """
    return GovernanceService(audit=audit, registry=registry, strict_classifications=strict_classifications, noise=noise)


def build_round_controller(
    engine: FederationEngine | None = None,
    *,
    sites: SiteRegistry | None = None,
    rounds: RoundRepository | None = None,
    update_max_age_seconds: float | None = None,
    decisions: DecisionLog | None = None,
) -> FederatedRoundController:
    """Build the federated round controller.

    The default engine is the in-process simulator, which runs every site in
    this process. ``GMA_ENGINE=http`` gives it the GMA's HTTP engine instead
    (:class:`dagents.gma.adapters.http_federation_engine.HttpFederationEngine`),
    a Flower ``ServerApp`` passes its
    :class:`dagents.gma.adapters.flower_federation_engine.FlowerFederationEngine`,
    and an adapter for another runtime such as NVIDIA FLARE fits the same
    :class:`~dagents.common.application.federation.FederationEngine`
    interface; nothing above it changes.

    Params:
    - `sites`: where site enrolments are kept; a new in-memory registry when
      ``None``.
    - `rounds`: where round records are kept; a new in-memory repository when
      ``None``.
    - `update_max_age_seconds`: the age limit for stored updates. Before each
      dispatch the controller asks the planner about every round whose oldest
      stored update is older than it. ``None`` runs no age check.
    - `decisions`: where the planner's decisions about rounds are recorded; a
      log in memory when ``None``.
    """
    return FederatedRoundController(
        engine=engine or InProcessFederationEngine(),
        sites=sites,
        rounds=rounds,
        update_max_age_seconds=update_max_age_seconds,
        decisions=decisions,
    )
