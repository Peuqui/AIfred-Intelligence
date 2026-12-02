"""The Horarium's chat tools (lib/horarium_tools.py, core since Paket 7): create, list, update, delete jobs via LLM."""

import asyncio
import json
from typing import Any

import pytest

from aifred.lib.i18n import t
from aifred.lib.core_tool_groups import HORARIUM
from aifred.lib.horarium_tools import horarium_tool_status, horarium_tools
from aifred.lib.plugin_base import PluginContext
from aifred.lib.scheduler import get_job_store

# The tool answers the model, which reads English.
NEEDS_A_CHANNEL = t("error_fixed_text_needs_announce", lang="en")


@pytest.fixture
def ctx():
    return PluginContext(
        agent_id="aifred",
        lang="de",
        session_id="test_session",
        max_tier=4,
        source="browser",
    )


@pytest.fixture(autouse=True)
def temp_job_store(tmp_path, monkeypatch, channels_on):
    """Use a temp database and a temp workspace for all tests; the channels the tests deliver on are switched on (a job's
    channel must be, job_problem)."""
    import aifred.lib.scheduler as sched
    channels_on("email", "freeecho2", "telegram")
    monkeypatch.setattr("aifred.lib.file_manager.DOCUMENTS_DIR", tmp_path / "documents")
    sched._job_store = sched.JobStore(tmp_path / "test_jobs.db")
    yield
    sched._job_store = None


def _run(coro):
    """Helper to run async tool executors."""
    return asyncio.new_event_loop().run_until_complete(coro)


def _stored_payload(job_id: int) -> dict[str, Any]:
    job = get_job_store().get(job_id)
    assert job is not None, f"job {job_id} is not in the store"
    return job.payload


class TestHorariumTools:
    def test_provides_four_tools(self, ctx):
        tools = horarium_tools(ctx)
        names = [t.name for t in tools]
        assert "horarium_create" in names
        assert "horarium_list" in names
        assert "horarium_update" in names
        assert "horarium_delete" in names

    def test_tool_tiers(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        from aifred.lib.security import TIER_READONLY, TIER_WRITE_DATA
        assert tools["horarium_create"].tier == TIER_WRITE_DATA
        assert tools["horarium_list"].tier == TIER_READONLY
        assert tools["horarium_update"].tier == TIER_WRITE_DATA
        assert tools["horarium_delete"].tier == TIER_WRITE_DATA


class TestSchedulerCreate:
    def test_create_interval_job(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        result = _run(tools["horarium_create"].executor(
            name="test_job",
            schedule_type="interval",
            schedule_expr="3600",
            message="Check emails", keeps_notes=True,
        ))
        data = json.loads(result)
        assert data["success"] is True
        assert data["job_id"] == 1
        assert data["name"] == "test_job"
        assert data["next_run"] != ""

    def test_create_cron_job(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        result = _run(tools["horarium_create"].executor(
            name="morning_check",
            schedule_type="cron",
            schedule_expr="0 8 * * *",
            message="Summarize emails",
            delivery="announce",
            channel="telegram", keeps_notes=True,
        ))
        data = json.loads(result)
        assert data["success"] is True
        assert data["delivery"] == "announce"

    def test_create_once_job(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        result = _run(tools["horarium_create"].executor(
            name="reminder",
            schedule_type="once",
            schedule_expr="2026-04-01T10:00:00",
            message="Arzttermin!",
            delivery="review", keeps_notes=True,
        ))
        data = json.loads(result)
        assert data["success"] is True
        assert data["schedule_type"] == "once"

    def test_create_invalid_type(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        result = _run(tools["horarium_create"].executor(
            name="bad",
            schedule_type="invalid",
            schedule_expr="foo",
            message="test", keeps_notes=True,
        ))
        data = json.loads(result)
        assert "error" in data


class TestJobTier:
    """A job made in chat gets its creator's tier (at most the job default), never more than the creator has."""

    @staticmethod
    def _tools(max_tier):
        ctx = PluginContext(agent_id="aifred", lang="de", session_id="s", max_tier=max_tier, source="telegram")
        return {t.name: t for t in horarium_tools(ctx)}

    @staticmethod
    def _create(tools, **extra):
        return json.loads(_run(tools["horarium_create"].executor(
            name="j", schedule_type="interval", schedule_expr="3600", message="x", **extra, keeps_notes=True,
        )))

    def _tier(self, data):
        job = get_job_store().get(data["job_id"])
        assert job is not None
        return job.max_tier

    def test_an_owner_job_may_write_data(self):
        assert self._tier(self._create(self._tools(2))) == 2

    def test_a_browser_job_is_capped_at_the_job_default(self):
        assert self._tier(self._create(self._tools(4))) == 2

    def test_a_communicate_only_creator_gets_communicate(self):
        assert self._tier(self._create(self._tools(1))) == 1

    def test_a_job_can_be_set_lower(self):
        assert self._tier(self._create(self._tools(4), max_tier=0)) == 0

    def test_a_creator_cannot_grant_more_than_they_have(self):
        assert "error" in self._create(self._tools(1), max_tier=2)

    def test_update_keeps_the_tier_unless_asked(self):
        tools = self._tools(4)
        job_id = self._create(tools, max_tier=1)["job_id"]
        _run(tools["horarium_update"].executor(job_id=job_id, name="renamed"))
        assert self._tier({"job_id": job_id}) == 1
        _run(tools["horarium_update"].executor(job_id=job_id, max_tier=2))
        assert self._tier({"job_id": job_id}) == 2


class TestFixedText:
    def _create(self, ctx, **arguments):
        tool = next(t for t in horarium_tools(ctx) if t.name == "horarium_create")
        return json.loads(_run(tool.executor(
            name="Wecker", schedule_type="cron", schedule_expr="0 7 * * *", message="Guten Morgen", **arguments, keeps_notes=True,
        )))

    def test_a_fixed_text_on_the_pucks(self, ctx):
        data = self._create(ctx, delivery="announce", channel="freeecho2", recipient="*",
                            fixed_text=True, audio_type="alarm")
        payload = _stored_payload(data["job_id"])
        assert payload["fixed_text"] is True and payload["audio_type"] == "alarm" and payload["recipient"] == "*"

    def test_models_may_send_the_word_true(self, ctx):
        assert self._create(ctx, delivery="announce", channel="telegram", fixed_text="true")["success"]

    def test_a_fixed_text_needs_somewhere_to_go(self, ctx):
        assert self._create(ctx, fixed_text=True)["error"] == NEEDS_A_CHANNEL
        assert self._create(ctx, delivery="announce", fixed_text=True)["error"] == NEEDS_A_CHANNEL

    def test_nonsense_is_refused(self, ctx):
        assert "fixed_text" in self._create(ctx, delivery="announce", channel="email", fixed_text="ja")["error"]

    def test_update_can_switch_it_on_and_off(self, ctx):
        update = next(t for t in horarium_tools(ctx) if t.name == "horarium_update")
        job_id = self._create(ctx, delivery="announce", channel="email")["job_id"]
        _run(update.executor(job_id=job_id, fixed_text=True))
        assert _stored_payload(job_id)["fixed_text"] is True
        _run(update.executor(job_id=job_id, fixed_text=False))
        assert _stored_payload(job_id)["fixed_text"] is False

    def test_update_refuses_a_fixed_text_without_a_channel(self, ctx):
        update = next(t for t in horarium_tools(ctx) if t.name == "horarium_update")
        job_id = self._create(ctx)["job_id"]
        assert json.loads(_run(update.executor(job_id=job_id, fixed_text=True)))["error"] == NEEDS_A_CHANNEL

    def test_the_tool_names_the_channels_switched_on_and_all_rooms(self, ctx, channels_on):
        """The channel list comes from the channels switched on (the Horarium names none itself); one that speaks in
        rooms is marked, and the recipient says how to reach all rooms."""
        channels_on("freeecho2")
        tool = next(t for t in horarium_tools(ctx) if t.name == "horarium_create")
        parameters = tool.parameters["properties"]
        assert parameters["channel"]["description"].endswith(": freeecho2 (FreeEcho.2, spoken in rooms)")
        assert "'*'" in parameters["recipient"]["description"]
        channels_on()
        tool = next(t for t in horarium_tools(ctx) if t.name == "horarium_create")
        assert "freeecho2" not in tool.parameters["properties"]["channel"]["description"]


class TestSchedulerList:
    def test_list_empty(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        result = _run(tools["horarium_list"].executor())
        data = json.loads(result)
        assert data["jobs"] == []

    def test_list_after_create(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        _run(tools["horarium_create"].executor(
            name="job1", schedule_type="interval", schedule_expr="60", message="test1", keeps_notes=True,
        ))
        _run(tools["horarium_create"].executor(
            name="job2", schedule_type="cron", schedule_expr="0 8 * * *", message="test2", keeps_notes=True,
        ))
        result = _run(tools["horarium_list"].executor())
        data = json.loads(result)
        assert len(data["jobs"]) == 2
        names = [j["name"] for j in data["jobs"]]
        assert "job1" in names
        assert "job2" in names


class TestSchedulerUpdate:
    def _create(self, tools):
        return json.loads(_run(tools["horarium_create"].executor(
            name="report", schedule_type="cron", schedule_expr="15 7 * * *",
            message="Original text", delivery="announce", channel="email", keeps_notes=True,
        )))["job_id"]

    def test_list_shows_message(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        self._create(tools)
        job = json.loads(_run(tools["horarium_list"].executor()))["jobs"][0]
        assert job["message"] == "Original text"
        assert job["channel"] == "email"
        assert job["agent"] == "aifred"

    def test_update_changes_only_given_fields(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        job_id = self._create(tools)
        data = json.loads(_run(tools["horarium_update"].executor(
            job_id=job_id, schedule_expr="5 7 * * *",
        )))
        assert data["success"] is True
        assert data["job_id"] == job_id
        assert data["schedule_expr"] == "5 7 * * *"
        job = json.loads(_run(tools["horarium_list"].executor()))["jobs"][0]
        assert job["message"] == "Original text"
        assert job["channel"] == "email"
        assert job["expr"] == "5 7 * * *"

    def test_update_message_and_enabled(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        job_id = self._create(tools)
        data = json.loads(_run(tools["horarium_update"].executor(
            job_id=job_id, message="New text", enabled=False,
        )))
        assert data["enabled"] is False
        job = json.loads(_run(tools["horarium_list"].executor()))["jobs"][0]
        assert job["message"] == "New text"
        assert job["enabled"] is False

    def test_update_invalid_cron_leaves_job_unchanged(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        job_id = self._create(tools)
        data = json.loads(_run(tools["horarium_update"].executor(
            job_id=job_id, schedule_expr="not a cron",
        )))
        assert "error" in data
        job = json.loads(_run(tools["horarium_list"].executor()))["jobs"][0]
        assert job["expr"] == "15 7 * * *"

    def test_update_invalid_delivery(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        job_id = self._create(tools)
        data = json.loads(_run(tools["horarium_update"].executor(
            job_id=job_id, delivery="pigeon",
        )))
        assert "error" in data

    def test_update_nonexistent(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        data = json.loads(_run(tools["horarium_update"].executor(job_id=9999, name="x")))
        assert "error" in data


class TestSchedulerDelete:
    def test_delete_existing(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        create_result = _run(tools["horarium_create"].executor(
            name="to_delete", schedule_type="interval", schedule_expr="60", message="test", keeps_notes=True,
        ))
        job_id = json.loads(create_result)["job_id"]

        result = _run(tools["horarium_delete"].executor(job_id=job_id))
        data = json.loads(result)
        assert data["success"] is True
        assert data["name"] == "to_delete"

        # Verify deleted
        list_result = _run(tools["horarium_list"].executor())
        assert len(json.loads(list_result)["jobs"]) == 0

    def test_delete_nonexistent(self, ctx):
        tools = {t.name: t for t in horarium_tools(ctx)}
        result = _run(tools["horarium_delete"].executor(job_id=9999))
        data = json.loads(result)
        assert "error" in data


def _every_tool(ctx):
    """What an agent that was granted all of the Horarium's tools has."""
    return {tool.name for tool in horarium_tools(ctx)}


class TestPromptInstructions:
    def test_de_instructions(self, ctx):
        instr = HORARIUM.instructions("de", _every_tool(ctx))
        assert "horarium_create" in instr
        assert "cron" in instr

    def test_en_instructions(self, ctx):
        instr = HORARIUM.instructions("en", _every_tool(ctx))
        assert "horarium_create" in instr
        assert "cron" in instr

    def test_ui_status(self):
        assert "Creating" in horarium_tool_status("horarium_create", {"name": "test"}, "en")
        assert "Deleting" in horarium_tool_status("horarium_delete", {"job_id": 1}, "en")
        assert "Loading" in horarium_tool_status("horarium_list", {}, "en")


class TestScheduleEndInTheTool:
    """end_date: optional, a day or a moment, for cron and interval jobs; the model reads English errors."""

    @staticmethod
    def _tool(ctx, name):
        return next(tool.executor for tool in horarium_tools(ctx) if tool.name == name)

    def test_a_job_several_times_a_day_with_an_end(self, ctx):
        create = self._tool(ctx, "horarium_create")
        result = json.loads(_run(create(
            name="deals", schedule_type="cron", schedule_expr="0 8,14,20 * * *", message="Prüfe die Angebote",
            end_date="2099-11-30", keeps_notes=True,
        )))
        assert result["success"] is True and result["end_date"] == "2099-11-30"
        stored = get_job_store().get(result["job_id"])
        assert stored is not None and stored.ends_at == "2099-11-30"

    def test_without_an_end_the_job_has_none(self, ctx):
        create = self._tool(ctx, "horarium_create")
        result = json.loads(_run(create(name="x", schedule_type="cron", schedule_expr="0 8 * * *", message="m", keeps_notes=True)))
        assert result["end_date"] == ""

    @pytest.mark.parametrize("bad", ["30.11.2026", "morgen", "2026-11-30 18:00"])
    def test_a_bad_end_is_refused_in_english(self, ctx, bad):
        create = self._tool(ctx, "horarium_create")
        result = json.loads(_run(create(name="x", schedule_type="cron", schedule_expr="0 8 * * *", message="m", end_date=bad, keeps_notes=True)))
        assert result["error"] == t("error_invalid_ends_at", lang="en", value=bad)
        assert get_job_store().list_all() == []

    def test_a_one_shot_job_takes_no_end(self, ctx):
        create = self._tool(ctx, "horarium_create")
        result = json.loads(_run(create(
            name="x", schedule_type="once", schedule_expr="2099-01-01T10:00:00", message="m", end_date="2099-02-01", keeps_notes=True,
        )))
        assert result["error"] == t("error_ends_at_not_for_once", lang="en")

    def test_an_end_before_the_first_run_is_refused(self, ctx):
        create = self._tool(ctx, "horarium_create")
        result = json.loads(_run(create(name="x", schedule_type="cron", schedule_expr="0 8 * * *", message="m", end_date="2020-01-01", keeps_notes=True)))
        assert "never run" in result["error"] and "job not created" in result["error"]

    def test_update_sets_keeps_and_removes_the_end(self, ctx):
        create, update, listing = (self._tool(ctx, name) for name in ("horarium_create", "horarium_update", "horarium_list"))
        job_id = json.loads(_run(create(name="x", schedule_type="cron", schedule_expr="0 8 * * *", message="m", keeps_notes=True)))["job_id"]
        assert json.loads(_run(update(job_id=job_id, end_date="2099-12-31")))["end_date"] == "2099-12-31"
        assert json.loads(_run(update(job_id=job_id, message="neu")))["end_date"] == "2099-12-31"      # left out: stays
        assert json.loads(_run(listing()))["jobs"][0]["end_date"] == "2099-12-31"
        assert json.loads(_run(update(job_id=job_id, end_date="")))["end_date"] == ""                   # empty: no end

    def test_the_tools_offer_end_date_and_the_hints_name_the_list_of_hours(self, ctx):
        tools = {tool.name: tool for tool in horarium_tools(ctx)}
        for name in ("horarium_create", "horarium_update"):
            assert "end_date" in tools[name].parameters["properties"] and "end_date" not in tools[name].parameters.get("required", [])
        assert "0 8,14,20 * * *" in tools["horarium_create"].description
        for lang in ("de", "en"):
            instructions = HORARIUM.instructions(lang, set(tools))
            assert "0 8,14,20 * * *" in instructions and "end_date" in instructions


# ── Jobs with a plan ──────────────────────────────────────────

PLAN_PART_A: dict[str, Any] = {
    "id": "a", "title": "Teil A", "task": "Suche A", "positions": [{"id": "a1", "name": "Alpha"}],
}
PLAN_PART_B: dict[str, Any] = {
    "id": "b", "title": "Teil B", "task": "Suche B",
    "positions": [{"id": "b1", "name": "Beta"}, {"id": "b2", "name": "Gamma"}],
}
PLAN: dict[str, Any] = {
    "frame": "Preise beobachten",
    "parts": [PLAN_PART_A, PLAN_PART_B],
    "columns": [{"name": "preis", "type": "zahl"}],
}


def _tools_of(ctx) -> dict[str, Any]:
    return {tool.name: tool for tool in horarium_tools(ctx)}


def _call(tool, **arguments) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(_run(tool.executor(**arguments)))
    return data


def _create_plan_job(ctx, **more) -> int:
    data = _call(
        _tools_of(ctx)["horarium_create"], name="preise", schedule_type="cron", schedule_expr="0 7 * * *",
        message="Berichte", keeps_notes=True, **{**PLAN, **more},
    )
    assert data["success"] is True, data
    return int(data["job_id"])


class TestPlanCreate:
    def test_a_plan_is_stored_in_the_payload(self, ctx):
        job_id = _create_plan_job(ctx)
        payload = _stored_payload(job_id)
        assert {key: payload[key] for key in PLAN} == PLAN

    def test_a_job_without_plan_has_no_plan_fields(self, ctx):
        data = _call(_tools_of(ctx)["horarium_create"], name="x", schedule_type="interval",
                     schedule_expr="3600", message="m", keeps_notes=True)
        assert not {"frame", "parts", "columns"} & set(_stored_payload(data["job_id"]))

    @pytest.mark.parametrize("broken", [
        {"columns": [{"name": "status", "type": "text"}]},
        {"parts": [PLAN_PART_A, PLAN_PART_A]},
        {"parts": [{**PLAN_PART_A, "positions": []}]},
        {"columns": [{"name": "preis", "type": "kommazahl"}]},
        {"parts": "kein Array"},
        {"parts": []},
    ])
    def test_an_invalid_plan_is_refused_and_nothing_stored(self, ctx, broken):
        data = _call(
            _tools_of(ctx)["horarium_create"], name="x", schedule_type="cron", schedule_expr="0 7 * * *",
            message="m", keeps_notes=True, **{**PLAN, **broken},
        )
        assert "error" in data
        assert get_job_store().list_all() == []

    def test_parts_with_a_fixed_text_are_refused(self, ctx):
        data = _call(
            _tools_of(ctx)["horarium_create"], name="x", schedule_type="cron", schedule_expr="0 7 * * *",
            message="m", keeps_notes=True, fixed_text=True, delivery="announce", channel="telegram", **PLAN,
        )
        assert "error" in data

    def test_the_schema_has_the_shared_plan_fields(self, ctx):
        from aifred.lib.task_plan import plan_parameters_schema

        properties = _tools_of(ctx)["horarium_create"].parameters["properties"]
        assert {key: properties[key] for key in PLAN} == plan_parameters_schema()


class TestPlanUpdate:
    def _job(self, ctx) -> tuple[int, Any]:
        return _create_plan_job(ctx), _tools_of(ctx)["horarium_update"]

    def test_frame_is_replaced(self, ctx):
        job_id, update = self._job(ctx)
        assert _call(update, job_id=job_id, frame="Neuer Rahmen")["success"] is True
        payload = _stored_payload(job_id)
        assert payload["frame"] == "Neuer Rahmen"
        assert payload["parts"] == PLAN["parts"] and payload["message"] == "Berichte"

    def test_columns_are_replaced(self, ctx):
        job_id, update = self._job(ctx)
        columns = [{"name": "preis", "type": "zahl"}, {"name": "shop", "type": "link"}]
        assert _call(update, job_id=job_id, columns=columns)["success"] is True
        assert _stored_payload(job_id)["columns"] == columns

    def test_columns_with_an_unknown_type_are_refused(self, ctx):
        job_id, update = self._job(ctx)
        assert "error" in _call(update, job_id=job_id, columns=[{"name": "shop", "type": "datum"}])
        assert _stored_payload(job_id)["columns"] == PLAN["columns"]

    def test_part_add(self, ctx):
        job_id, update = self._job(ctx)
        part_c = {"id": "c", "title": "Teil C", "task": "Suche C", "positions": [{"id": "c1", "name": "Delta"}]}
        assert _call(update, job_id=job_id, part_add=part_c)["success"] is True
        assert _stored_payload(job_id)["parts"] == [PLAN_PART_A, PLAN_PART_B, part_c]

    def test_part_add_with_an_existing_id_is_refused(self, ctx):
        job_id, update = self._job(ctx)
        data = _call(update, job_id=job_id, part_add={**PLAN_PART_A, "title": "Anders"})
        assert "error" in data and "a" in data["error"]
        assert _stored_payload(job_id)["parts"] == PLAN["parts"]

    def test_part_update_replaces_the_part_of_the_same_id(self, ctx):
        job_id, update = self._job(ctx)
        new_b = {**PLAN_PART_B, "title": "Teil B neu", "positions": [{"id": "b1", "name": "Beta"}]}
        assert _call(update, job_id=job_id, part_update=new_b)["success"] is True
        assert _stored_payload(job_id)["parts"] == [PLAN_PART_A, new_b]

    def test_part_update_of_an_unknown_id_is_refused(self, ctx):
        job_id, update = self._job(ctx)
        assert "error" in _call(update, job_id=job_id, part_update={**PLAN_PART_A, "id": "z"})
        assert _stored_payload(job_id)["parts"] == PLAN["parts"]

    def test_part_remove(self, ctx):
        job_id, update = self._job(ctx)
        assert _call(update, job_id=job_id, part_remove="a")["success"] is True
        assert _stored_payload(job_id)["parts"] == [PLAN_PART_B]

    def test_part_remove_of_an_unknown_id_is_refused(self, ctx):
        job_id, update = self._job(ctx)
        assert "error" in _call(update, job_id=job_id, part_remove="z")
        assert _stored_payload(job_id)["parts"] == PLAN["parts"]

    def test_the_whole_plan_is_checked_after_a_change(self, ctx):
        job_id, update = self._job(ctx)
        assert "error" in _call(update, job_id=job_id, part_add={**PLAN_PART_B, "id": "c", "positions": []})
        assert "error" in _call(update, job_id=job_id, part_add={"id": "c", "title": "x"})
        assert "error" in _call(update, job_id=job_id, part_add="kein Objekt")
        assert _stored_payload(job_id)["parts"] == PLAN["parts"]

    def test_a_refused_change_does_not_save_the_other_fields(self, ctx):
        job_id, update = self._job(ctx)
        assert "error" in _call(update, job_id=job_id, message="neu", part_remove="z")
        assert _stored_payload(job_id)["message"] == "Berichte"

    def test_plan_and_message_change_together(self, ctx):
        job_id, update = self._job(ctx)
        assert _call(update, job_id=job_id, message="Neu", part_remove="b", frame="F")["success"] is True
        payload = _stored_payload(job_id)
        assert (payload["message"], payload["frame"], payload["parts"]) == ("Neu", "F", [PLAN_PART_A])

    def test_the_update_schema_offers_the_operations(self, ctx):
        properties = _tools_of(ctx)["horarium_update"].parameters["properties"]
        for key in ("frame", "columns", "part_add", "part_update", "part_remove"):
            assert key in properties
        assert properties["part_add"]["required"] == ["id", "title", "task", "positions"]
        assert properties["part_add"]["description"] != properties["part_update"]["description"]


class TestPlanList:
    def test_a_plan_job_shows_its_whole_plan(self, ctx):
        """In full, so a part_update can send a part back with only the wanted change."""
        _create_plan_job(ctx)
        job = _call(_tools_of(ctx)["horarium_list"])["jobs"][0]
        assert job["frame"] == "Preise beobachten"
        assert job["parts"] == [PLAN_PART_A, PLAN_PART_B]
        assert job["columns"] == [{"name": "preis", "type": "zahl"}]

    def test_a_job_without_plan_shows_none(self, ctx):
        _call(_tools_of(ctx)["horarium_create"], name="x", schedule_type="interval", schedule_expr="3600",
              message="m", keeps_notes=True)
        job = _call(_tools_of(ctx)["horarium_list"])["jobs"][0]
        assert not {"frame", "parts", "columns"} & set(job)


class TestOwnJobLock:
    """A run does not change or delete its own job; other jobs and the browser stay free."""

    @staticmethod
    def _ctx(source: str, job_id: int | None) -> PluginContext:
        return PluginContext(agent_id="aifred", lang="de", session_id="s", max_tier=4, source=source,
                             metadata={} if job_id is None else {"job_id": job_id})

    def _two_jobs(self, ctx) -> tuple[int, int]:
        return _create_plan_job(ctx), _create_plan_job(ctx)

    @pytest.mark.parametrize("operation", [{"name": "neu"}, {"part_remove": "a"}, {"frame": "x"}, {"enabled": False}])
    def test_update_of_the_own_job_is_refused(self, ctx, operation):
        own, _other = self._two_jobs(ctx)
        data = _call(_tools_of(self._ctx("scheduler", own))["horarium_update"], job_id=own, **operation)
        assert data == {"error": t("error_own_job_locked", lang="en")}
        job = get_job_store().get(own)
        assert job is not None and job.name == "preise" and job.enabled and job.payload["parts"] == PLAN["parts"]

    def test_delete_of_the_own_job_is_refused(self, ctx):
        own, _other = self._two_jobs(ctx)
        data = _call(_tools_of(self._ctx("scheduler", own))["horarium_delete"], job_id=own)
        assert data == {"error": t("error_own_job_locked", lang="en")}
        assert get_job_store().get(own) is not None

    def test_another_job_may_be_changed_and_deleted_from_a_run(self, ctx):
        own, other = self._two_jobs(ctx)
        tools = _tools_of(self._ctx("scheduler", own))
        assert _call(tools["horarium_update"], job_id=other, name="anders")["success"] is True
        assert _call(tools["horarium_delete"], job_id=other)["success"] is True

    def test_the_browser_may_change_and_delete_any_job(self, ctx):
        own, other = self._two_jobs(ctx)
        # The same job id in the metadata means nothing outside a run of the scheduler.
        tools = _tools_of(self._ctx("browser", own))
        assert _call(tools["horarium_update"], job_id=own, name="anders")["success"] is True
        assert _call(tools["horarium_delete"], job_id=other)["success"] is True

    @pytest.mark.parametrize("tool_name", ["horarium_update", "horarium_delete"])
    def test_the_own_job_stays_locked_when_the_id_arrives_as_text(self, ctx, tool_name):
        own, _other = self._two_jobs(ctx)
        data = _call(_tools_of(self._ctx("scheduler", own))[tool_name], job_id=str(own))
        assert data == {"error": t("error_own_job_locked", lang="en")}
        assert get_job_store().get(own) is not None

    @pytest.mark.parametrize("tool_name", ["horarium_update", "horarium_delete"])
    @pytest.mark.parametrize("bad", ["abc", "4.5", True, None, [1]])
    def test_an_id_that_is_no_whole_number_is_a_tool_error(self, ctx, tool_name, bad):
        own, _other = self._two_jobs(ctx)
        data = _call(_tools_of(self._ctx("scheduler", own))[tool_name], job_id=bad)
        assert "job_id" in data["error"] and get_job_store().get(own) is not None

    def test_a_scheduler_context_without_job_id_locks_nothing(self, ctx):
        own, _other = self._two_jobs(ctx)
        tools = _tools_of(self._ctx("scheduler", None))
        assert _call(tools["horarium_update"], job_id=own, name="anders")["success"] is True


class TestJobIdReachesTheToolContext:
    """The closing turn of a job run (and with it the toolkit's PluginContext) carries the job's id."""

    def test_job_id_arrives_in_the_plugin_context(self, monkeypatch):
        from datetime import datetime

        import aifred.lib.plugin_registry as registry
        from aifred.lib.agent_memory import prepare_agent_toolkit
        from aifred.lib.envelope import InboundMessage
        from aifred.lib.message_processor import _turn_origin
        from aifred.lib.security import TIER_WRITE_DATA

        message = InboundMessage(
            channel="scheduler", channel_id="c", sender="preise", text="t", timestamp=datetime.now(),
            metadata={"job_id": 42, "job_name": "preise"}, target_agent="aifred", task=True,
        )
        origin = _turn_origin(message, None, "Scheduler", "preise", False, TIER_WRITE_DATA)
        seen: list[PluginContext] = []

        def fake_collect(plugin_ctx):
            seen.append(plugin_ctx)
            return []

        monkeypatch.setattr(registry, "collect_plugin_tools", fake_collect)
        _run(prepare_agent_toolkit(
            "aifred", "q", memory_enabled=False, session_id="s", max_tier=origin.max_tier, source="scheduler",
            metadata=origin.metadata, trust=origin.trust,
        ))
        assert [(c.source, c.metadata["job_id"]) for c in seen] == [("scheduler", 42)]


class TestKeepsNotes:
    """The switch "keep a file" (Akte): the model must decide it when it creates a job, and may change it later."""

    @staticmethod
    def _tools(ctx):
        return {t.name: t for t in horarium_tools(ctx)}

    def _create(self, ctx, **arguments):
        return json.loads(_run(self._tools(ctx)["horarium_create"].executor(
            name="j", schedule_type="interval", schedule_expr="3600", message="x", **arguments,
        )))

    @staticmethod
    def _keeps(job_id):
        job = get_job_store().get(job_id)
        assert job is not None
        return job.keeps_notes

    def test_a_job_made_without_saying_is_refused_and_the_model_is_told_to_decide_or_ask(self, ctx):
        data = self._create(ctx)
        assert data["error"] == t("error_keeps_notes_required", lang="en")
        assert get_job_store().list_all() == []

    def test_the_switch_is_stored_as_given(self, ctx):
        assert self._keeps(self._create(ctx, keeps_notes=True)["job_id"]) is True
        assert self._keeps(self._create(ctx, keeps_notes=False)["job_id"]) is False
        assert self._keeps(self._create(ctx, keeps_notes="false")["job_id"]) is False   # models send the word

    def test_nonsense_is_refused(self, ctx):
        assert "keeps_notes" in self._create(ctx, keeps_notes="vielleicht")["error"]
        assert get_job_store().list_all() == []

    def test_create_answers_with_the_switch(self, ctx):
        assert self._create(ctx, keeps_notes=False)["keeps_notes"] is False

    def test_update_changes_it_only_when_given(self, ctx):
        tools = self._tools(ctx)
        job_id = self._create(ctx, keeps_notes=False)["job_id"]
        _run(tools["horarium_update"].executor(job_id=job_id, name="neu"))
        assert self._keeps(job_id) is False
        answer = json.loads(_run(tools["horarium_update"].executor(job_id=job_id, keeps_notes=True)))
        assert answer["keeps_notes"] is True and self._keeps(job_id) is True
        _run(tools["horarium_update"].executor(job_id=job_id, keeps_notes="false"))
        assert self._keeps(job_id) is False

    def test_update_refuses_nonsense_and_leaves_the_job_as_it_was(self, ctx):
        job_id = self._create(ctx, keeps_notes=True)["job_id"]
        answer = json.loads(_run(self._tools(ctx)["horarium_update"].executor(job_id=job_id, keeps_notes="vielleicht")))
        assert "keeps_notes" in answer["error"] and self._keeps(job_id) is True

    def test_list_shows_it(self, ctx):
        self._create(ctx, keeps_notes=True)
        self._create(ctx, keeps_notes=False)
        listed = json.loads(_run(self._tools(ctx)["horarium_list"].executor()))
        assert [job["keeps_notes"] for job in listed["jobs"]] == [True, False]

    def test_the_parameter_is_required_when_creating_and_optional_when_changing(self, ctx):
        tools = self._tools(ctx)
        create, update = tools["horarium_create"].parameters, tools["horarium_update"].parameters
        assert "keeps_notes" in create["required"] and "keeps_notes" not in update["required"]
        for schema in (create, update):
            assert schema["properties"]["keeps_notes"]["type"] == "boolean"
            assert "across runs" in schema["properties"]["keeps_notes"]["description"]

    def test_the_instructions_tell_the_model_to_ask_when_it_is_not_clear(self):
        for lang, phrase in (("de", "fragst du"), ("en", "ask")):
            assert "keeps_notes" in HORARIUM.instructions(lang, {"horarium_create"})
            assert phrase in HORARIUM.instructions(lang, {"horarium_create"})


class TestTheChannelIsCheckedWhenTheJobIsMade:
    """K4 (Paket 7): a job's channel must be switched on when the job is created or changed (job_problem); before, a
    placeholder a model copied or a channel that is off failed only at the job's time, with nobody watching."""

    @staticmethod
    def _create(ctx, channel: str) -> dict[str, Any]:
        tools = {tool.name: tool for tool in horarium_tools(ctx)}
        answer: dict[str, Any] = json.loads(_run(tools["horarium_create"].executor(
            name="x", schedule_type="interval", schedule_expr="3600", message="m", keeps_notes=False,
            delivery="announce", channel=channel,
        )))
        return answer

    def test_a_placeholder_or_a_channel_that_is_off_is_refused_in_english(self, ctx):
        for channel in ("<Kanal aus der Liste>", "discord"):
            data = self._create(ctx, channel)
            assert data == {"error": t("error_job_channel_not_on", lang="en", channel=channel,
                                       allowed="email, freeecho2, telegram")}
        assert get_job_store().list_all() == []

    def test_with_no_channel_on_it_says_so(self, ctx, channels_on):
        channels_on()
        assert self._create(ctx, "telegram") == {"error": t("error_job_channel_none_on", lang="en", channel="telegram")}

    def test_a_channel_that_is_on_is_taken(self, ctx):
        assert self._create(ctx, "telegram")["success"] is True

    def test_update_to_a_channel_that_is_off_leaves_the_job(self, ctx):
        job_id = self._create(ctx, "telegram")["job_id"]
        update = next(tool for tool in horarium_tools(ctx) if tool.name == "horarium_update")
        data = json.loads(_run(update.executor(job_id=job_id, channel="discord")))
        assert "discord" in data["error"]
        assert _stored_payload(job_id)["channel"] == "telegram"

    @pytest.mark.parametrize("lang", ["de", "en"])
    def test_the_instructions_show_no_placeholder_as_a_value(self, ctx, lang):
        """An example call with channel="<…>" invites the model to copy it: the examples name the channel in words."""
        import re

        text = HORARIUM.instructions(lang, {tool.name for tool in horarium_tools(ctx)})
        assert "horarium_create" in text and re.findall(r'="<[^"]*>"', text) == []
