"""Take one site's model update for a round: ask the planner, record the answer, store the update."""

from __future__ import annotations

from dagents.common.application.federation import FederatedRoundController
from dagents.common.domain.errors import RoundConflict
from dagents.common.domain.federation import UpdateReceipt, UpdateUpload
from dagents.gma.application.model_registry import ModelRegistry, UnknownModelKind
from dagents.gma.infrastructure.update_store import UpdateStore, checked_update


class UpdateIntake:
    """The one way an update reaches the update store.

    Params:
    - `rounds`: holds the round, asks the planner and records its answer.
    - `models`: names the model kind of the round's starting model.
    - `updates`: where a permitted update is kept.
    """

    def __init__(self, rounds: FederatedRoundController, models: ModelRegistry, updates: UpdateStore) -> None:
        self._rounds = rounds
        self._models = models
        self._updates = updates

    def store(self, round_id: str, site_id: str, upload: UpdateUpload) -> UpdateReceipt:
        """Store one site's update and return its digest.

        The audit chain gets one record for every upload to a stored round:
        the permit is written before the update is, and every refusal is
        written too, also when only the update's values are wrong. The record
        names the site and never holds the update.

        Raises ``KeyError`` for an unknown round, :class:`NotSelected` for a
        site the plan did not select, and :class:`RoundConflict` for any other
        refusal.
        """
        record = self._rounds.get_round(round_id)
        if record is None:
            raise KeyError(f"unknown round: {round_id}")
        version = record.manifest.model_version
        name = self._models.kind_of(version)
        problem: RoundConflict | None = None
        kind = None
        if name is None:
            problem = RoundConflict(f"round {round_id} starts from {version}, which is not registered")
        else:
            try:
                kind = self._models.kind(name)
            except UnknownModelKind:
                problem = RoundConflict(f"round {round_id} starts from a model of a kind no extension contributes")
        trainable = bool(getattr(kind, "trainable", False))
        if kind is not None and trainable:
            try:
                checked_update(record, upload, kind)
            except RoundConflict as error:
                problem = error
        self._rounds.check_step(
            record,
            {
                "kind": "store_update",
                "site_id": site_id,
                "job_digest": upload.job_digest,
                "already_stored": self._updates.get(round_id, site_id) is not None,
                "model_kind": name or "unregistered",
                # Without a kind the refusal below says what is wrong.
                "trainable": trainable or kind is None,
            },
            requester_id=site_id,
            record_permit=problem is None,
        )
        if problem is None:
            assert kind is not None  # a missing kind is a problem
            try:
                return self._updates.put(record, site_id, upload, kind)
            except RoundConflict as error:
                # A discard or a second upload finished between the check and the write.
                problem = error
        self._rounds.refuse_step(round_id, problem, requester_id=site_id)


__all__ = ["UpdateIntake"]
