"""Ask the planner whether a stored round takes a step, and record the refusal.

A round takes a dispatch, a posted result, a site's update, an aggregation or
a release decision only in some states, and only from some sites. Those rules
are in the planner (``dagentsc federation round step``). This module sends it
the facts about the round and turns its refusal into the error a caller gets:
:class:`NotSelected` (403) for a site the plan did not select, and
:class:`RoundConflict` (409) for the rest.
"""

from __future__ import annotations

from typing import Any, NoReturn

from dagents.common.application.decision_log import COORDINATOR, CheckAnswer, DecisionLog, check_summary, parse_check
from dagents.common.domain.errors import DagentsError, NotSelected, RoundConflict
from dagents.common.domain.federation import RoundRecord
from dagents.common.infrastructure.dagents_runner import round_step


def round_facts(record: RoundRecord | None) -> dict[str, Any] | None:
    """What the planner reads of a stored round, or ``None`` when the id is not stored."""
    if record is None:
        return None
    return {
        "status": record.status,
        "phase": record.manifest.phase,
        "discard_reason": record.abandoned_reason,
        "selected_sites": list(record.plan.selected_sites),
        "round_digest": record.plan.round_digest,
        "decided": record.decision is not None,
    }


class RoundSteps:
    """The checks before a round changes.

    Params:
    - `decisions`: where refusals are recorded.
    """

    def __init__(self, decisions: DecisionLog) -> None:
        self._decisions = decisions

    def check(
        self,
        round_id: str,
        step: dict[str, Any],
        record: RoundRecord | None,
        *,
        requester_id: str = COORDINATOR,
        record_permit: bool = False,
    ) -> None:
        """Return when the round takes the step, and raise the planner's refusal otherwise.

        Params:
        - `record_permit`: record a permitted step too. Used for a step that no
          other audit record follows, such as a stored update.

        Call it before a store transaction opens, never inside one: the audit
        chain can share the store's connection.
        """
        facts = round_facts(record)
        answer = self._decisions.decide(
            "round_step",
            round_id,
            {"round_id": round_id, "round": facts, "step": step},
            lambda: parse_check("round step", round_step(round_id, step, facts)),
            check_summary,
            correlation_id=round_id,
            requester_id=requester_id,
            record_permit=record_permit,
        )
        if not answer.allowed:
            raise _error(answer)

    def refuse(self, round_id: str, error: DagentsError, *, requester_id: str = COORDINATOR) -> NoReturn:
        """Record a refusal that no planner question covers, then raise it.

        These come from checks on data, such as an update the model kind
        refuses, and from a race that only the store's transaction can settle.
        """
        self._decisions.refuse(
            "round_step", round_id, str(error), correlation_id=round_id, requester_id=requester_id
        )
        raise error


def _error(answer: CheckAnswer) -> DagentsError:
    return NotSelected(answer.reason) if answer.refusal == "site_not_selected" else RoundConflict(answer.reason)


__all__ = ["RoundSteps", "round_facts"]
