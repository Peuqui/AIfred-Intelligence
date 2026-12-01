"""GPU release API (GET /gpu/holders, POST /gpu/release): the token, the form GPU-Orc reads, the status codes."""

from __future__ import annotations

from typing import Any

import pytest
from starlette.testclient import TestClient

from aifred.lib.api.app import api_app
from aifred.lib.gpu_release import GpuReleaseResult
from aifred.plugins.tools.vigilantia.vision_filters import face_detect

TOKEN = "test-gpu-release-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
HOLDER = {"item": "face-worker", "gpu_uuids": ["GPU-1"], "memory_mib": {"GPU-1": 892}, "busy": False}


class _Worker:
    def __init__(self, outcome: str) -> None:
        self.outcome = outcome
        self.asked: list[tuple[bool, str]] = []

    def holders(self) -> list[dict[str, Any]]:
        return [HOLDER]

    def release(self, *, force: bool, reason: str) -> GpuReleaseResult:
        self.asked.append((force, reason))
        return GpuReleaseResult("face-worker", self.outcome, "detail")


class _Detector:
    def __init__(self, worker: _Worker) -> None:
        self.worker = worker


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("GPU_RELEASE_API_TOKEN", TOKEN)
    monkeypatch.setattr(face_detect, "_default_detector", None)
    return TestClient(api_app)


def _with_worker(monkeypatch: pytest.MonkeyPatch, outcome: str) -> _Worker:
    worker = _Worker(outcome)
    monkeypatch.setattr(face_detect, "running_detector", lambda: _Detector(worker))
    return worker


def test_without_the_token_nothing_is_said_or_released(client: TestClient) -> None:
    assert client.get("/gpu/holders").status_code == 403
    assert client.post("/gpu/release", json={"items": "all", "reason": "x"}).status_code == 403
    wrong = {"Authorization": "Bearer nope"}
    assert client.get("/gpu/holders", headers=wrong).status_code == 403


def test_without_a_configured_token_it_is_unavailable(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GPU_RELEASE_API_TOKEN")
    assert client.get("/gpu/holders", headers=AUTH).status_code == 503


def test_holders_without_a_detector_is_empty_and_builds_none(client: TestClient) -> None:
    assert client.get("/gpu/holders", headers=AUTH).json() == {"holders": []}
    assert face_detect._default_detector is None


def test_holders_name_the_face_worker(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _with_worker(monkeypatch, "released")
    assert client.get("/gpu/holders", headers=AUTH).json() == {"holders": [HOLDER]}


@pytest.mark.parametrize(("outcome", "status"), [
    ("released", 200), ("not_running", 200), ("busy", 409), ("failed", 500),
])
def test_release_answers_one_result_with_the_status_gpu_orc_reads(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, outcome: str, status: int,
) -> None:
    worker = _with_worker(monkeypatch, outcome)
    answer = client.post("/gpu/release", headers=AUTH, json={"items": ["face-worker"], "force": True, "reason": "GLM lädt"})
    assert answer.status_code == status
    assert answer.json() == {"results": [{"item": "face-worker", "outcome": outcome, "detail": "detail"}]}
    assert worker.asked == [(True, "GLM lädt")]


def test_release_without_a_detector_is_not_running(client: TestClient) -> None:
    answer = client.post("/gpu/release", headers=AUTH, json={"items": "all", "reason": "GLM lädt"})
    assert answer.status_code == 200
    assert answer.json()["results"] == [{"item": "face-worker", "outcome": "not_running", "detail": "nothing runs"}]


@pytest.mark.parametrize("body", [
    {"items": ["tts"], "reason": "x"},
    {"items": ["face-worker", "face-worker"], "reason": "x"},
    {"items": [], "reason": "x"},
    {"items": "all", "reason": "   "},
    {"items": "all"},
    {"items": "all", "reason": "x", "force": "yes"},
    {"items": "all", "reason": "x", "extra": 1},
])
def test_a_body_gpu_orc_would_not_send_is_refused(client: TestClient, monkeypatch: pytest.MonkeyPatch, body: dict[str, Any]) -> None:
    worker = _with_worker(monkeypatch, "released")
    assert client.post("/gpu/release", headers=AUTH, json=body).status_code == 422
    assert worker.asked == []


# ── The items come from the plugins (5c-2a): GPU-Orc must notice nothing ──────────────────────────────────────────────
# The answers of the API before the change (core imported the face worker), recorded on the old code with the same
# stand-ins: (request, the detector's outcome or None for none built, HTTP status, answer).
_RECORDED: list[tuple[tuple[str, str, dict[str, Any] | None], str | None, int, dict[str, Any]]] = [
    (("get", "/gpu/holders", None), None, 200, {"holders": []}),
    (("post", "/gpu/release", {"items": "all", "reason": "x"}), None, 200,
     {"results": [{"item": "face-worker", "outcome": "not_running", "detail": "nothing runs"}]}),
    (("post", "/gpu/release", {"items": ["face-worker"], "reason": "x"}), None, 200,
     {"results": [{"item": "face-worker", "outcome": "not_running", "detail": "nothing runs"}]}),
    *[
        entry
        for outcome, status in (("released", 200), ("not_running", 200), ("busy", 409), ("failed", 500))
        for entry in (
            (("get", "/gpu/holders", None), outcome, 200, {"holders": [HOLDER]}),
            (("post", "/gpu/release", {"items": "all", "reason": "y", "force": True}), outcome, status,
             {"results": [{"item": "face-worker", "outcome": outcome, "detail": "detail"}]}),
            (("post", "/gpu/release", {"items": ["face-worker"], "reason": "y"}), outcome, status,
             {"results": [{"item": "face-worker", "outcome": outcome, "detail": "detail"}]}),
        )
    ],
]


@pytest.mark.parametrize(("request_", "outcome", "status", "answer"), _RECORDED)
def test_the_answers_are_the_ones_before_the_plugins_reported_the_items(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, request_: tuple[str, str, dict[str, Any] | None],
    outcome: str | None, status: int, answer: dict[str, Any],
) -> None:
    if outcome is not None:
        _with_worker(monkeypatch, outcome)
    method, path, body = request_
    response = client.get(path, headers=AUTH) if method == "get" else client.post(path, headers=AUTH, json=body)
    assert (response.status_code, response.json()) == (status, answer)


class _Item:
    def __init__(self, name: str) -> None:
        self.name = name

    def holders(self) -> list[dict[str, object]]:
        return [{"item": self.name, "gpu_uuids": ["GPU-2"], "memory_mib": None, "busy": True}]

    def release(self, *, force: bool, reason: str) -> GpuReleaseResult:
        return GpuReleaseResult(self.name, "released", reason)


class _Reporting:
    def __init__(self, name: str, *items: str) -> None:
        self.name = name
        self.gpu_release_items = {item: _Item(item) for item in items}


def test_an_item_a_plugin_reports_is_listed_and_released(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Until 5c-2a the core knew one item by name (the face worker); now every tool plugin reports its own."""
    from aifred.lib import plugin_registry

    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off", lambda: [_Reporting("other", "x-worker")])
    assert client.get("/gpu/holders", headers=AUTH).json() == {"holders": _Item("x-worker").holders()}
    answer = client.post("/gpu/release", headers=AUTH, json={"items": ["x-worker"], "reason": "GLM lädt"})
    assert (answer.status_code, answer.json()) == (200, {"results": [{"item": "x-worker", "outcome": "released", "detail": "GLM lädt"}]})
    assert client.post("/gpu/release", headers=AUTH, json={"items": ["face-worker"], "reason": "x"}).status_code == 422


def test_the_face_worker_is_reported_by_its_plugin_on_or_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its plugin switched off may leave the worker on a card: the item stays releasable (the core asks every plugin,
    on or off, as it did before by importing the worker)."""
    from aifred.lib import plugin_registry
    from aifred.lib.gpu_release import gpu_release_items

    monkeypatch.setattr(plugin_registry, "discover_tools", list)     # every tool plugin off: no plugin
    assert list(gpu_release_items()) == ["face-worker"]


def test_one_item_name_reported_by_two_plugins_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import plugin_registry
    from aifred.lib.gpu_release import gpu_release_items

    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off",
                        lambda: [_Reporting("one", "x-worker"), _Reporting("two", "x-worker")])
    with pytest.raises(RuntimeError, match="'x-worker' is reported by both plugins 'one' and 'two'"):
        gpu_release_items()
