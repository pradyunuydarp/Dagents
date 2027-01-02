"""The Flower engine: federated rounds whose jobs and answers travel as Flower messages.

Three groups, all with the real planner:

- ``FlowerRunTests`` starts a real SuperLink and one SuperNode per site as
  local processes, and runs the toy study in a Flower run. The same study on
  the HTTP engine must give the same candidates and the same release decision.
  One more round has sites that refuse, change their update, stop or are gone.
- ``FlowerEngineTests`` and ``FlowerClientTests`` use a Flower ``Grid`` in this
  process, for replies no well-behaved node sends.
- ``WithoutFlowerTests`` needs no Flower: it checks what happens without it.

The first three skip without ``flwr``, which the ``flower`` extra installs.
Flower's usage reports and update check are off, and every address is on the
loopback interface.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from unittest import mock
import urllib.request

from dagents.common.domain.errors import ModelVerificationError, StoreUnavailableError
from dagents.common.infrastructure.flower_messages import FlowerNotInstalledError
from dagents.gma.adapters.flower_federation_engine import FlowerFederationEngine, discover_sites
from dagents.lma.adapters.flower_client import create_client_app
from dagents.lma.config import Settings as LmaSettings
from dagents.lma.di import LmaDeps, build_runtime
from dagents.tests.fixtures import flower_study as study
from dagents.tests.fixtures.gma_fixtures import (
    INITIAL_VERSION,
    SITES,
    STORE_ERROR_DETAIL,
    build_study,
    toy_manifest,
    toy_registry,
)
from dagents.tests.fixtures.toy_extension import TOY_CONDITION_ID, ToyLinearKind, toy_site_source
from dagents.tests.test_governance import dagentsc_available

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = "dagents.tests.fixtures.flower_study"

NO_FLOWER = "flwr is not installed; install the flower extra to run the Flower tests"
HAS_FLOWER = importlib.util.find_spec("flwr") is not None

if HAS_FLOWER:
    # Flower reads both when it is imported or started. Neither may leave this machine.
    os.environ["FLWR_TELEMETRY_ENABLED"] = "0"
    os.environ["FLWR_DISABLE_UPDATE_CHECK"] = "1"

#: The loopback ports this file may use. ``test_agent_network_flow.py`` uses 9800 to 9899.
PORT_RANGE = range(9700, 9800)


def norm(values: dict[str, float]) -> float:
    return math.sqrt(sum(value * value for value in values.values()))


def needs_flower(test: type) -> type:
    test = unittest.skipUnless(dagentsc_available(), "dagentsc binary is not available")(test)
    return unittest.skipUnless(HAS_FLOWER, NO_FLOWER)(test)


# ---------------------------------------------------------------------------
# A real SuperLink and real SuperNodes
# ---------------------------------------------------------------------------


def free_ports(count: int) -> list[int]:
    found: list[int] = []
    for port in PORT_RANGE:
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
        found.append(port)
        if len(found) == count:
            return found
    raise RuntimeError(f"fewer than {count} free ports in {PORT_RANGE}")


class FlowerFederation:
    """A SuperLink, one SuperNode per site and one run of the study app, each started by this test."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.out = directory / "out"
        self.out.mkdir()
        self._processes: list[subprocess.Popen[bytes]] = []
        self._bin = Path(sys.executable).parent
        self._env = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith(("LMA_", "GMA_", "FLWR_", "TOY_")) and not name.lower().endswith("_proxy")
        }
        self._env.update(
            PATH=f"{self._bin}{os.pathsep}{os.environ.get('PATH', '')}",
            PYTHONPATH=str(REPO_ROOT),
            NO_PROXY="127.0.0.1,localhost",
            no_proxy="127.0.0.1,localhost",
            FLWR_HOME=str(directory / "home"),
            FLWR_TELEMETRY_ENABLED="0",
            FLWR_DISABLE_UPDATE_CHECK="1",
            FLWR_SUPEREXEC_TASK_POLL_INTERVAL="0.25",
            TOY_FLOWER_OUT=str(self.out),
        )

    def _write_app(self) -> Path:
        """The Flower app: two names that point at the fixture module."""
        app = self.directory / "app"
        package = app / "toy_study"
        package.mkdir(parents=True)
        (app / "pyproject.toml").write_text(
            "[build-system]\nrequires = ['hatchling']\nbuild-backend = 'hatchling.build'\n"
            "[project]\nname = 'toy-study'\nversion = '1.0.0'\nlicense = 'Apache-2.0'\ndependencies = []\n"
            "[tool.hatch.build.targets.wheel]\npackages = ['.']\n"
            "[tool.flwr.app]\npublisher = 'dagents'\n"
            "[tool.flwr.app.components]\n"
            "serverapp = 'toy_study.server:app'\nclientapp = 'toy_study.client:app'\n"
            "[tool.flwr.app.config]\nout = ''\n",
            encoding="utf-8",
        )
        (package / "__init__.py").write_text("", encoding="utf-8")
        for half in ("server", "client"):
            (package / f"{half}.py").write_text(
                f"from {FIXTURE} import {half}_app\n\napp = {half}_app()\n", encoding="utf-8"
            )
        return app

    def _start(self, name: str, command: list[str], **extra: str) -> None:
        with open(self.directory / f"{name}.log", "wb") as log:
            self._processes.append(
                subprocess.Popen(
                    command,
                    cwd=self.directory,
                    env={**self._env, **extra},
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            )

    def run(self) -> dict[str, object]:
        link, *node_ports = free_ports(1 + len(study.CONNECTED))
        address = f"127.0.0.1:{link}"
        home = self.directory / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            f'[superlink]\ndefault = "local"\n\n[superlink.local]\naddress = "{address}"\ninsecure = true\n',
            encoding="utf-8",
        )
        self._start(
            "superlink",
            [
                str(self._bin / "flower-superlink"), "--insecure", "--host", "127.0.0.1", "--port", str(link),
                "--disable-runtime-dependency-installation",
            ],
        )  # fmt: skip
        self._wait(lambda: self._healthy(address), 20, "the SuperLink did not start")
        extensions = {study.STRICT_SITE: f"{FIXTURE}:StrictToyExtension"}
        faults = {study.TAMPER_SITE: "tamper", study.CRASH_SITE: "crash"}
        for site, port in zip(study.CONNECTED, node_ports):
            self._start(
                site,
                [
                    str(self._bin / "flower-supernode"), "--insecure", "--superlink", address,
                    "--host", "127.0.0.1", "--port", str(port),
                ],
                LMA_SITE_ID=site,
                LMA_CONDITION_ID=TOY_CONDITION_ID,
                LMA_STUDY_ID="toy-study",
                LMA_CAPABILITIES="profile,evaluate,train",
                LMA_SITE_SOURCE="toy_static",
                LMA_EXTENSIONS=extensions.get(site, f"{FIXTURE}:RecordingToyExtension"),
                TOY_FLOWER_FAULT=faults.get(site, ""),
            )  # fmt: skip
        submitted = subprocess.run(
            [str(self._bin / "flwr"), "run", str(self._write_app()), "local", "--run-config", f"out='{self.out}'"],
            cwd=self.directory,
            env=self._env,
            capture_output=True,
            timeout=30,
        )
        if submitted.returncode != 0:
            raise AssertionError(f"flwr run failed: {submitted.stdout.decode()}{submitted.stderr.decode()}")
        report = self.out / "study.json"
        self._wait(report.exists, 120, "the run wrote no report")
        return json.loads(report.read_text(encoding="utf-8"))

    def _wait(self, ready: object, seconds: float, message: str) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if ready():  # type: ignore[operator]
                return
            time.sleep(0.05)
        raise AssertionError(f"{message}\n{self.logs()}")

    @staticmethod
    def _healthy(address: str) -> bool:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(f"http://{address}/health", timeout=1) as answer:
                return bool(answer.status == 200)
        except OSError:
            return False

    def logs(self) -> str:
        return "\n".join(
            f"--- {path.name}\n{path.read_text(errors='replace')[-3000:]}" for path in sorted(self.directory.glob("*.log"))
        )

    def lines(self, name: str) -> list[dict[str, object]]:
        """The JSON lines a site's ClientApp wrote, or none when it wrote nothing."""
        path = self.out / name
        return [json.loads(line) for line in path.read_text("utf-8").splitlines()] if path.exists() else []

    def stop(self) -> None:
        """Stop the processes this test started and the ones they started, by pid.

        A SuperLink starts its helper in a session of its own, so a signal to
        the SuperLink's process group does not reach it.
        """
        started = {process.pid for process in self._processes}
        found = started | descendants(started)
        for sent in (signal.SIGTERM, signal.SIGKILL):
            for pid in found:
                try:
                    os.kill(pid, sent)
                except ProcessLookupError:
                    pass
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and any(process.poll() is None for process in self._processes):
                time.sleep(0.05)


def descendants(roots: set[int]) -> set[int]:
    """The pids of every process below ``roots``."""
    listing = subprocess.run(["ps", "-eo", "pid=,ppid="], capture_output=True, text=True, check=True).stdout
    parents = {int(pid): int(parent) for pid, parent in (line.split() for line in listing.splitlines())}
    found: set[int] = set()
    while True:
        more = {pid for pid, parent in parents.items() if parent in roots | found} - found
        if not more:
            return found
        found |= more


def study_over_http(*, training_rounds: int) -> dict[str, object]:
    """The study of ``run_rounds`` on a GMA with the HTTP engine, in this process."""
    gma = build_study()
    try:
        state = gma.state
        asyncio.run(state.ensure_recovered())  # as the first round write of a new GMA does
        for site in SITES:
            state.rounds.register_site(study.registration(site))
        found = study.run_rounds(state.rounds, state.models, state.releases, training_rounds=training_rounds)
        return json.loads(json.dumps(found))
    finally:
        gma.close()


@needs_flower
class FlowerRunTests(unittest.TestCase):
    """One Flower run with real processes, read by every test below."""

    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        directory = tempfile.TemporaryDirectory(prefix="dagents-flower-")
        cls.addClassCleanup(directory.cleanup)
        cls.federation = FlowerFederation(Path(directory.name))
        cls.addClassCleanup(cls.federation.stop)
        cls.report = cls.federation.run()
        if "error" in cls.report:
            raise AssertionError(f"the run failed: {cls.report['error']}\n{cls.federation.logs()}")
        cls.http = study_over_http(training_rounds=1)

    def test_every_connected_site_enrols_with_its_own_registration(self) -> None:
        self.assertEqual(sorted(self.report["registrations"]), sorted(study.CONNECTED))
        for site, registration in self.report["registrations"].items():
            self.assertEqual((registration["site_id"], registration["cohort_size"]), (site, 30))

    def test_the_study_decides_the_same_as_over_http(self) -> None:
        self.assertEqual(self.report["study"], self.http)

    def test_the_study_trained_a_model_and_decided_on_it(self) -> None:
        found = self.report["study"]
        finished = found["rounds"]["training-1"]
        self.assertEqual({row[1] for row in finished["results"]}, {"completed"})
        self.assertEqual(sorted(finished["weights"]), list(SITES))
        self.assertEqual(finished["calls"], [[site, "run", "completed"] for site in SITES])
        start, trained = found["params"].values()
        self.assertNotEqual(start, trained)
        self.assertEqual(found["release"]["action"], "release")
        self.assertEqual(found["release"]["metrics_source"], "rounds")

    def test_a_candidate_is_never_released_by_the_rounds(self) -> None:
        self.assertEqual(self.report["study"]["released"], ["toy-threshold-v1", "toy-threshold-v1"])
        self.assertEqual(self.report["study"]["release"]["candidate_status"], "candidate")

    def test_each_faulty_site_leaves_a_recorded_result(self) -> None:
        faults = self.report["faults"]
        self.assertEqual(faults["selected"], sorted(study.FAULT_ROUND_SITES))
        self.assertEqual([row[0] for row in faults["results"]], sorted(study.FAULT_ROUND_SITES))
        self.assertEqual(
            {row[0]: row[1] for row in faults["results"]},
            {
                "site-a": "completed",
                "site-b": "completed",
                study.CRASH_SITE: "failed",
                study.GONE_SITE: "failed",
                study.STRICT_SITE: "rejected",
                study.TAMPER_SITE: "failed",
            },
        )
        reasons = faults["reasons"]
        self.assertIn("minimum_cohort", reasons[study.STRICT_SITE])
        self.assertIn("digest", reasons[study.TAMPER_SITE])
        self.assertIn("not connected", reasons[study.GONE_SITE])
        self.assertIn("error 2", reasons[study.CRASH_SITE])
        self.assertNotIn("hunter2", json.dumps(self.report))
        self.assertEqual(faults["contributing"], ["site-a", "site-b"])
        self.assertEqual(sorted(faults["weights"]), ["site-a", "site-b"])

    def test_the_faulty_sites_did_not_change_the_candidate(self) -> None:
        kind = ToyLinearKind()
        updates = [self.update_sent(site, "faults") for site in ("site-a", "site-b")]
        weights = self.report["faults"]["weights"]
        expected = kind.combine(kind.initial_params(), zip((weights["site-a"], weights["site-b"]), updates))
        self.assertEqual(self.report["fault_params"], expected)

    def update_sent(self, site: str, group: str) -> dict[str, float]:
        """The update in the site's reply to one round."""
        messages = self.federation.lines(f"{site}.messages.jsonl")
        replies = self.federation.lines(f"{site}.replies.jsonl")
        (index,) = [i for i, message in enumerate(messages) if message["group"] == group]
        (record,) = replies[index]["sent"]["arrays"].values()
        return record

    def test_a_site_that_was_not_selected_gets_no_job(self) -> None:
        groups = [message["group"] for message in self.federation.lines("site-c.messages.jsonl")]
        self.assertEqual(groups, ["dagents-enrolment", "baseline", "training-1", "validation"])

    def test_only_the_bounded_update_leaves_a_site(self) -> None:
        for site in SITES:
            raw = self.federation.lines(f"{site}.raw.jsonl")
            sent = [
                record
                for reply in self.federation.lines(f"{site}.replies.jsonl")
                for record in reply["sent"]["arrays"].values()
            ]
            with self.subTest(site=site):
                self.assertEqual(len(sent), len(raw))
                self.assertGreater(norm(raw[0]), 1.0)
                for update in sent:
                    self.assertLessEqual(norm(update), 1.0 + 1e-9)
                text = json.dumps(self.federation.lines(f"{site}.replies.jsonl"))
                for value in raw[0].values():
                    self.assertNotIn(repr(value), text)

    def test_a_refusing_site_sends_no_update(self) -> None:
        for reply in self.federation.lines(f"{study.STRICT_SITE}.replies.jsonl"):
            self.assertEqual(reply["sent"]["arrays"], {})

    def test_the_coordinator_kept_one_intact_audit_chain_and_no_updates(self) -> None:
        intact, count = self.report["audit"]
        self.assertTrue(intact)
        self.assertGreater(count, 0)
        self.assertEqual(self.report["pending_updates"], [])


# ---------------------------------------------------------------------------
# A Grid in this process
# ---------------------------------------------------------------------------


def site_client(site_id: str, *, registry: object = None, mods: list[object] | None = None, source: object = None) -> object:
    """One site's real ClientApp, with a real LMA runtime behind it, as a function of a message."""
    from flwr.app import Context, RecordDict

    def build(channel_factory: object) -> object:
        return build_runtime(
            LmaSettings(
                site_id=site_id,
                condition_id=TOY_CONDITION_ID,
                study_id="toy-study",
                capabilities=("profile", "evaluate", "train"),
            ),
            LmaDeps(
                registry=registry or toy_registry(),
                source=source or toy_site_source(None, "unused", site_id),
                channel_factory=channel_factory,
            ),
        )

    app = create_client_app(build=build, mods=mods or [])
    context = Context(run_id=1, node_id=0, node_config={}, state=RecordDict(), run_config={})
    return lambda message: app(message, context)


@needs_flower
class FlowerEngineTests(unittest.TestCase):
    """What the coordinator records for each kind of reply."""

    NODES = {"site-a": 101, "site-b": 102, "site-c": 103}

    def setUp(self) -> None:
        self.grid = study.loopback_grid({node: site_client(site) for site, node in self.NODES.items()})
        self.gma = self.coordinator()

    def coordinator(self, **options: object) -> study.Coordinator:
        settings = {"nodes": self.NODES, "reply_timeout_s": 0.3, "poll_interval_s": 0.01, **options}
        gma = study.coordinator(
            lambda models, updates: FlowerFederationEngine(self.grid, models=models, updates=updates, **settings)
        )
        for site in SITES:
            gma.controller.register_site(study.registration(site))
        self.digests = study.register_start_models(gma.models)
        return gma

    def train(self, round_id: str = "r1", **overrides: object) -> dict[str, object]:
        manifest = toy_manifest(round_id, "training", INITIAL_VERSION, self.digests[INITIAL_VERSION], **overrides)
        return study.run_one(self.gma.controller, manifest)

    def failed_site(self, view: dict[str, object], site: str = "site-c") -> str:
        """Check that only ``site`` failed and that the other two made the candidate; returns the reason."""
        outcome = {row[0]: row[1] for row in view["results"]}
        self.assertEqual(outcome, {**{name: "completed" for name in SITES}, site: "failed"})
        self.assertEqual(view["contributing"], [name for name in SITES if name != site])
        self.assertIn([site, "run", "failed"], view["calls"])
        reason = view["reasons"][site]
        self.assertTrue(reason)
        return reason

    def replace(self, answer: object, site: str = "site-c") -> None:
        self.grid.nodes[self.NODES[site]] = answer

    def changed(self, change: object, site: str = "site-c") -> None:
        """Let ``site`` answer as usual, and change its reply before the coordinator sees it."""
        honest = self.grid.nodes[self.NODES[site]]
        self.replace(lambda message: change(message, honest(message)), site)

    def test_a_round_completes_and_results_hold_no_vector(self) -> None:
        view = self.train()
        self.assertEqual({row[1] for row in view["results"]}, {"completed"})
        record = self.gma.controller.get_round("r1")
        for result in record.results:
            self.assertTrue(result.update_digest)
            self.assertNotIn("w.x1", result.model_dump_json())
        self.assertTrue(all(call.status_code is None and call.ms >= 0 for call in record.dispatch))
        self.assertEqual(self.gma.updates.pending_rounds(), [])
        self.assertEqual(self.gma.models.require("toy-linear+r1").status, "candidate")

    def test_rounds_that_build_on_each_other_decide_the_same_as_over_http(self) -> None:
        gma = study.coordinator(
            lambda models, updates: FlowerFederationEngine(
                self.grid, nodes=self.NODES, models=models, updates=updates, poll_interval_s=0.01
            )
        )
        for site in SITES:
            gma.controller.register_site(study.registration(site))
        found = study.run_rounds(gma.controller, gma.models, gma.releases, training_rounds=3)
        self.assertEqual(json.loads(json.dumps(found)), study_over_http(training_rounds=3))
        self.assertEqual(len({json.dumps(params) for params in found["params"].values()}), 4)

    def test_only_selected_sites_are_messaged(self) -> None:
        self.train(invited=("site-a", "site-b"))
        self.assertEqual(sorted(node for node, _, _ in self.grid.sent), [101, 102])
        self.assertEqual({kind for _, kind, _ in self.grid.sent}, {"train.dagents_job"})
        self.assertEqual({item.group_id for item in self.grid.metadata}, {"r1"})

    def test_a_silent_node_is_recorded_after_the_time_limit(self) -> None:
        self.replace(lambda message: None)
        self.assertIn("no answer within", self.failed_site(self.train()))

    def test_a_node_that_is_not_connected_is_not_messaged(self) -> None:
        self.grid.offline.add(103)
        self.assertIn("not connected", self.failed_site(self.train()))
        self.assertNotIn(103, [node for node, _, _ in self.grid.sent])

    def test_a_site_without_a_node_is_recorded(self) -> None:
        self.gma = self.coordinator(nodes={"site-a": 101, "site-b": 102})
        self.assertIn("no Flower node", self.failed_site(self.train()))

    def test_a_message_flower_did_not_accept_is_recorded(self) -> None:
        self.grid.ids = lambda ids: ["" if node == 103 else value for value, (node, _, _) in zip(ids, self.grid.sent)]
        self.assertIn("did not accept", self.failed_site(self.train()))

    def test_grid_errors_fail_every_site_and_show_no_address(self) -> None:
        for method in ("get_node_ids", "push_messages", "pull_messages"):
            with self.subTest(method=method):
                round_id = f"r-{method.replace('_', '-')}"
                manifest = toy_manifest(round_id, "training", INITIAL_VERSION, self.digests[INITIAL_VERSION])
                broken = mock.patch.object(self.grid, method, side_effect=RuntimeError(STORE_ERROR_DETAIL))
                with broken, self.assertLogs("dagents.gma.adapters.flower_federation_engine", "WARNING") as logs:
                    self.gma.controller.dispatch_round(manifest)
                record = self.gma.controller.get_round(round_id)
                self.assertEqual([r.participation for r in record.results], ["failed"] * 3)
                for text in (record.model_dump_json(), "".join(logs.output)):
                    self.assertNotIn("hunter2", text)

    def test_an_error_reply_shows_no_detail(self) -> None:
        from flwr.app import Error, Message

        self.replace(lambda message: Message(Error(2, STORE_ERROR_DETAIL), reply_to=message))
        with self.assertLogs("dagents.gma.adapters.flower_federation_engine", "WARNING") as logs:
            reason = self.failed_site(self.train())
        self.assertIn("error 2", reason)
        self.assertNotIn("example", reason)
        self.assertNotIn("hunter2", "".join(logs.output))

    def test_a_reply_that_is_not_an_answer_is_recorded(self) -> None:
        from flwr.app import ConfigRecord, Message, RecordDict

        contents = {
            "empty": RecordDict(),
            "text": RecordDict({"dagents.run": ConfigRecord({"json": "{"})}),
            "fields": RecordDict({"dagents.run": ConfigRecord({"json": "{}"})}),
            "number": RecordDict({"dagents.run": ConfigRecord({"json": 3})}),
        }
        for name, content in contents.items():
            with self.subTest(name):
                self.replace(lambda message, content=content: Message(content, reply_to=message))
                self.assertIn("could not be read", self.failed_site(self.train(f"r-{name}")))

    def test_an_answer_for_another_site_or_round_is_refused(self) -> None:
        honest = self.grid.nodes[103]
        for number, (part, changes) in enumerate(
            (
                ("acceptance", {"site_id": "site-a"}),
                ("acceptance", {"round_id": "other"}),
                ("result", {"site_id": "site-a"}),
                ("result", {"round_id": "other"}),
            )
        ):
            with self.subTest(part=part, **changes):
                self.replace(honest)
                self.changed(lambda message, reply: study.edited_answer(reply, part, **changes))
                self.assertIn("another site or round", self.failed_site(self.train(f"r-{number}")))

    def test_a_reply_from_another_node_is_refused(self) -> None:
        def from_another_node(message: object, reply: object) -> object:
            reply.metadata.__dict__["_src_node_id"] = 101
            return reply

        self.changed(from_another_node)
        self.assertIn("another Flower node", self.failed_site(self.train()))

    def test_an_update_changed_on_the_way_is_refused(self) -> None:
        self.changed(lambda message, reply: study.changed_update(reply))
        self.assertIn("digest", self.failed_site(self.train()))

    def test_a_completed_result_needs_the_update_its_digest_names(self) -> None:
        def without_update(message: object, reply: object) -> object:
            for name in list(reply.content.array_records):
                del reply.content[name]
            return reply

        self.changed(without_update)
        self.assertIn("no update", self.failed_site(self.train()))

    def test_a_refusal_that_carries_an_update_is_refused(self) -> None:
        self.changed(lambda message, reply: study.edited_answer(reply, participation="rejected"))
        self.assertIn("carried an update", self.failed_site(self.train()))

    def test_an_update_with_unknown_names_or_shapes_is_refused(self) -> None:
        import numpy
        from flwr.app import Array

        def renamed(message: object, reply: object) -> object:
            for record in reply.content.array_records.values():
                record["w.x9"] = record.pop("w.x2")
            return reply

        def reshaped(message: object, reply: object) -> object:
            for record in reply.content.array_records.values():
                record["w.x2"] = Array(numpy.zeros((2, 2)))
            return reply

        honest = self.grid.nodes[103]
        for name, change in {"renamed": renamed, "reshaped": reshaped}.items():
            with self.subTest(name):
                self.replace(honest)
                self.changed(change)
                self.failed_site(self.train(f"r-{name}"))

    def test_an_evaluation_answer_with_an_update_is_refused(self) -> None:
        start = self.digests[INITIAL_VERSION]
        honest = self.grid.nodes[103]

        def with_update(message: object) -> object:
            import numpy
            from flwr.app import Array, ArrayRecord

            reply = honest(message)
            reply.content["dagents.update"] = ArrayRecord({"bias": Array(numpy.asarray(0.5))})
            return reply

        self.replace(with_update)
        view = study.run_one(self.gma.controller, toy_manifest("e1", "evaluation", INITIAL_VERSION, start))
        self.failed_site(view)

    def test_a_model_that_does_not_verify_stops_the_round_before_any_message(self) -> None:
        manifest = toy_manifest("bad", "training", INITIAL_VERSION, "sha256:" + "0" * 64)
        with self.assertRaises(ModelVerificationError):
            self.gma.controller.dispatch_round(manifest)
        self.assertEqual(self.grid.sent, [])

    def test_the_settings_are_checked(self) -> None:
        for options in (
            {"nodes": {"site-a": 1, "site-b": 1}},
            {"reply_timeout_s": 0},
            {"reply_timeout_s": float("nan")},
            {"poll_interval_s": 0},
        ):
            with self.subTest(options), self.assertRaises(ValueError):
                self.coordinator(**options)


@needs_flower
class DiscoveryTests(unittest.TestCase):
    """Which node speaks for which site."""

    def discover(self, nodes: dict[int, object], sites: tuple[str, ...] = SITES) -> dict[str, int]:
        found = discover_sites(study.loopback_grid(nodes), sites=sites, timeout_s=0.3, poll_interval_s=0.01)
        return {site: entry.node_id for site, entry in found.items()}

    def test_each_site_is_found_once(self) -> None:
        nodes = {100 + index: site_client(site) for index, site in enumerate(reversed(SITES))}
        self.assertEqual(self.discover(nodes), {"site-a": 102, "site-b": 101, "site-c": 100})

    def test_a_site_two_nodes_claim_and_an_unexpected_site_are_left_out(self) -> None:
        nodes = {1: site_client("site-a"), 2: site_client("site-a"), 3: site_client("site-b"), 4: site_client("site-z")}
        with self.assertLogs("dagents.gma.adapters.flower_federation_engine", "WARNING") as logs:
            self.assertEqual(self.discover(nodes), {"site-b": 3})
        self.assertIn("site-a", "".join(logs.output))

    def test_a_node_that_answers_badly_is_left_out(self) -> None:
        from flwr.app import Error, Message

        nodes = {
            1: site_client("site-a"),
            2: lambda message: None,
            3: lambda message: Message(Error(2, STORE_ERROR_DETAIL), reply_to=message),
        }
        with self.assertLogs("dagents.gma.adapters.flower_federation_engine", "WARNING") as logs:
            self.assertEqual(self.discover(nodes), {"site-a": 1})
        self.assertNotIn("hunter2", "".join(logs.output))


@needs_flower
class FlowerClientTests(unittest.TestCase):
    """What a site's ClientApp does with a message, and what its reply holds."""

    def send(self, client: object, *, phase: str = "training", round_id: str = "r1") -> tuple[object, study.Coordinator]:
        grid = study.loopback_grid({7: client})
        gma = study.coordinator(
            lambda models, updates: FlowerFederationEngine(
                grid, nodes={"site-a": 7}, models=models, updates=updates, reply_timeout_s=0.3, poll_interval_s=0.01
            )
        )
        gma.controller.register_site(study.registration("site-a"))
        digests = study.register_start_models(gma.models)
        manifest = toy_manifest(
            round_id, phase, INITIAL_VERSION, digests[INITIAL_VERSION], invited=("site-a",), minimum_participants=1
        )
        gma.controller.dispatch_round(manifest)
        return gma.controller.get_round(round_id).results[0], gma

    def test_the_reply_holds_the_bounded_update_and_not_the_raw_one(self) -> None:
        replies = []
        honest = site_client("site-a")

        def client(message: object) -> object:
            reply = honest(message)
            replies.append(study.wire_values(reply.content))
            return reply

        result, _ = self.send(client)
        kind = ToyLinearKind()
        records = toy_site_source(None, "unused", "site-a").records()
        raw = kind.train(kind.initial_params(), records, "label").update
        (sent,) = replies[0]["arrays"].values()
        self.assertGreater(norm(raw), 1.0)
        self.assertLessEqual(norm(sent), 1.0 + 1e-9)
        self.assertEqual(kind.update_digest(sent), result.update_digest)
        for value in raw.values():
            self.assertNotIn(repr(value), json.dumps(replies))
        for value in sent.values():
            self.assertNotIn(repr(value), json.dumps(replies[0]["configs"]))

    def test_an_evaluation_reply_holds_no_update(self) -> None:
        result, gma = self.send(site_client("site-a"), phase="evaluation")
        self.assertEqual((result.participation, result.update_digest), ("completed", None))
        self.assertEqual(gma.updates.pending_rounds(), [])

    def test_a_round_offered_twice_runs_once(self) -> None:
        client = site_client("site-a")
        self.assertEqual(self.send(client)[0].participation, "completed")
        again, _ = self.send(client)
        self.assertEqual(again.participation, "failed")
        self.assertIn("(conflict)", again.refusal_reason)

    def test_an_error_at_the_site_sends_only_its_code(self) -> None:
        class BrokenSource(type(toy_site_source(None, "unused", "site-a"))):
            def records(self) -> list[dict[str, object]]:
                raise StoreUnavailableError(STORE_ERROR_DETAIL)

            count = version = records

        for source in (BrokenSource([]),):
            sent = []
            honest = site_client("site-a", source=source)

            def client(message: object) -> object:
                reply = honest(message)
                sent.append(study.wire_values(reply.content) if reply.has_content() else str(reply.error))
                return reply

            with self.assertLogs("dagents.lma", "WARNING"):
                result, _ = self.send(client)
            self.assertNotEqual(result.participation, "completed")
            self.assertNotIn("hunter2", json.dumps(sent))
            self.assertNotIn("hunter2", result.model_dump_json())

    def test_an_lma_that_cannot_start_sends_only_a_code(self) -> None:
        from flwr.app import Context, RecordDict

        def build(channel_factory: object) -> object:
            raise RuntimeError(STORE_ERROR_DETAIL)

        app = create_client_app(build=build)
        context = Context(run_id=1, node_id=0, node_config={}, state=RecordDict(), run_config={})
        with self.assertLogs("dagents.lma.adapters.flower_client", "ERROR") as logs:
            result, _ = self.send(lambda message: app(message, context))
        self.assertEqual(result.participation, "failed")
        self.assertIn("(server_error)", result.refusal_reason)
        self.assertNotIn("hunter2", "".join(logs.output))


class WithoutFlowerTests(unittest.TestCase):
    """Flower is optional: nothing needs it until a Flower engine or client app is built."""

    def test_the_error_names_the_extra(self) -> None:
        missing = {name: None for name in list(sys.modules) if name == "flwr" or name.startswith("flwr.")}
        with mock.patch.dict(sys.modules, {**missing, "flwr": None}):
            with self.assertRaisesRegex(FlowerNotInstalledError, r"dagents\[flower\]"):
                FlowerFederationEngine(object(), nodes={}, models=None, updates=None)
            with self.assertRaisesRegex(FlowerNotInstalledError, r"dagents\[flower\]"):
                create_client_app()

    def test_importing_the_agents_does_not_import_flower(self) -> None:
        code = (
            "import sys; import dagents.gma.app_factory, dagents.lma.app_factory, "
            "dagents.gma.adapters.flower_federation_engine, dagents.lma.adapters.flower_client; "
            "sys.exit(any(name.split('.')[0] == 'flwr' for name in sys.modules))"
        )
        done = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr.decode())

    def test_only_the_flower_modules_import_flower(self) -> None:
        found = set()
        for path in (REPO_ROOT / "dagents").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "tests" not in path.parts and ("import flwr" in text or "from flwr" in text):
                found.add(path.name)
        self.assertEqual(found, {"flower_messages.py"})

    def test_the_extra_pins_the_minor_version_the_tests_ran_on(self) -> None:
        extras = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text("utf-8"))["project"]["optional-dependencies"]
        self.assertEqual(extras["flower"], ["flwr>=1.47.0,<1.48"])


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    unittest.main()
