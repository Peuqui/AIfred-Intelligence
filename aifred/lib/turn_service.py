"""A turn on the server: one message of a session and everything up to the finished reply.

The turn runs as a task of the server's event loop, independent of any open tab; the clients of
the session follow it through its event stream (``lib/session_events.py``). Each change goes to
the session file at once (load, change, save under ``session_rmw_lock``), so debug lines the
tools write meanwhile (``debug_bus``) are never overwritten.

Events of a turn, in order: ``turn_started`` (the user's entry), ``session_config`` (after a
mode switch or a sticky address), ``agent_started``, ``token`` (text pieces, bundled),
``tool_status``, ``message_added`` (the finished reply), ``turn_finished``; ``turn_rejected``
instead when the turn cannot start, ``message_queued`` for a message that waits behind it,
``message_interjected`` (its entry) when the agent takes a waiting message in between two tool rounds.
``debug`` lines arrive throughout, ``turn_phase`` while the turn works without text (Automatik call,
image description, compression, the pages of a web search; ``debug_bus.report_phase``),
``session_title`` after the first exchange. In a multi-agent
mode ``agent_started`` … ``message_added`` repeat for every agent that speaks. A reply read aloud
adds ``tts``, ``tts_pause`` and ``tts_speak`` (the playlist), ``notice`` (a message for the user)
and, once the reading is over, ``message_updated`` (the bubble with what was spoken); these may
come after ``turn_finished``.

Covered: the direct answer of one agent with tools and memory, addressee and language, mode switch,
history compression, sticky addressing, title, the multi-agent modes (``lib/turn_debate.py``), the
spoken reply in the browser (``lib/reply_speech.py``), images (seen by the answering agent or
described once, ``_look_at_images``). A message of a channel, a scheduled job or an alert runs the same
turn (``TurnOrigin``, from ``message_processor.process_inbound``); its caller delivers the replies.

Every model call of a turn runs through the same three steps, for the direct answer here and for
each speaker of a debate: build (``AgentCall``), stream (``stream_call``), finish (``finish_call``).
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from . import session_events, turn_files
from .browser_push import LATEST_WINS_KINDS
from .config import LLAMASWAP_BACKENDS, TURN_TOKEN_EVENT_INTERVAL_S
from .debug_bus import debug, report_phase, session_scope
from .logging_utils import log_exception, log_message
from .mode_lineups import (
    apply_config_changes,
    current_author,
    mode_lineup,
    public_config,
)
from .model_gate import ModelKey, model_gate
from .prompt_loader import get_language
from .runtime_settings import (
    RuntimeSettings,
    effective_automatik_id,
    effective_model_id,
)
from .user_error import Conflict, Invalid, UserError

if TYPE_CHECKING:
    from ..backends.base import Interjections, LLMOptions, MessageContent
    from .agent_config import AgentConfig
    from .llm_pipeline import PipelineResult
    from .reply_speech import ReplySpeech
    from .turn_debate import TurnPlan
    from .turn_images import TurnImage


class TurnRejected(Exception):
    """The turn cannot start; ``reason`` is a stable key for the client, ``refusal`` the reason in words (it reaches
    the client in the UI language)."""

    def __init__(self, reason: str, refusal: UserError) -> None:
        super().__init__(str(refusal))
        self.reason = reason
        self.refusal = refusal


@dataclass(frozen=True)
class TurnOrigin:
    """A message from outside the chat: a channel, a scheduled job, an alert (``process_inbound``).

    Its bubble and what the model reads are built by the channel side; the rights of its sender go to
    every agent's tools of the turn.
    """

    chat_entry: dict[str, Any]       # the bubble (message_processor.build_inbound_chat_entry)
    llm_text: str                    # the user turn as the model reads it: wrapped as an external message
    max_tier: int                    # the highest tool tier the sender may reach (security.resolve_tier_for_sender)
    trust: str                       # owner or external (security.resolve_trust_label)
    metadata: dict[str, Any]         # the channel's extras the tools read (delivery channel of a job, …)
    pinned_agent: str | None = None  # a wake word or a job names who answers, whoever the text addresses
    task: bool = False               # AIfred wrote the text as a task (job, alert): no intent detection
    reads_intent: bool = True        # False: the channel's words are never read for a mode switch or an addressee
                                     # (foreign speakers, e.g. a visitor at the door); the channel picks the agent
                                     # itself via metadata["wake_agent"]
    language: str | None = None      # the language of a turn whose intent is skipped for the channel
                                     # (BaseChannel.turn_language); None = the interface's


@dataclass(frozen=True)
class TurnRequest:
    session_id: str
    text: str
    source: str = "browser"
    images: tuple[str, ...] = ()   # URLs of the images uploaded for this message (lib/turn_images.py)
    origin: TurnOrigin | None = None   # None: the message was written in the chat


@dataclass(frozen=True)
class TurnReply:
    """A reply of the turn, as a channel delivers it."""

    agent: str
    text: str        # without thinking (PipelineResult.text_clean)
    silent: bool     # a tool already answered by acting (silent_reply, e.g. playback started): the channel says nothing
    bubble: str      # the timestamp of its bubble: a speaking channel keeps what it spoke there


@dataclass(frozen=True)
class TurnOutcome:
    status: str                  # done | rejected | error
    agent: str | None            # who the message went to; None when the turn ended before routing
    replies: tuple[TurnReply, ...]


def submit_turn(request: TurnRequest) -> bool:
    """Start the turn now, or queue it behind the session's running turn; True when it waits.

    The queue is the session's pending messages (session_storage), the same one dictation and
    injection use: a turn that ends starts the next waiting message, with or without a tab.
    """
    from .pipeline_registry import is_pipeline_running
    from .session_storage import queue_pending_message

    if is_pipeline_running(request.session_id):
        queue_pending_message(request.session_id, request.text, request.images)
        session_events.publish(request.session_id, "message_queued", {"text": request.text, "images": list(request.images)})
        return True
    start_turn(request)
    return False


def _saves_history(event: session_events.SessionEvent) -> bool:
    """Whether the event closes what the history holds of the running turn: its start, or a bubble that ends an
    answer. A bubble from outside the turn (``ends_turn`` False: an alert, a job's part) leaves the answer open."""
    return event.kind == "turn_started" or (event.kind == "message_added" and event.data.get("ends_turn") is not False)


def running_turn_events(session_id: str) -> list[session_events.SessionEvent]:
    """What a page that opens in the middle of a turn needs to show the answer being written, from the replay: the
    phase, and what the speaking agent has produced since the history last grew (``agent_started``, its ``token``
    pieces joined into one event, the state of its tools). The history holds everything up to the last
    ``turn_started`` / ``message_added``. The page feeds them to the handler of its stream and follows the stream
    from ``last_event_id`` on."""
    events = session_events.replay_after(session_id, 0)
    saved = max((at for at, event in enumerate(events) if _saves_history(event)), default=-1)
    live = [event for event in events if event.kind == "turn_phase"]
    # A run of tokens is joined once at its end: adding piece by piece copied the text for every token, quadratic in
    # a long answer (04.12.2026: a page opening in an hours-long recensio stopped the event loop for up to 4.5 s).
    pieces: list[str] = []
    last_token_id = 0

    def close_pieces() -> None:
        if pieces:
            live.append(session_events.SessionEvent(last_token_id, "token", {"text": "".join(pieces)}))
            pieces.clear()

    for event in events[saved + 1:]:
        if event.kind == "token":
            pieces.append(event.data["text"])
            last_token_id = event.id
        elif event.kind in ("agent_started", "tool_status", turn_files.EVENT_KIND):
            close_pieces()
            live.append(event)
    close_pieces()
    return live


def end_session_activity(session_id: str) -> None:
    """The session's turn, its reading aloud and what its tabs play end (before its chat is cleared or it goes)."""
    from . import reply_speech
    from .pipeline_registry import cancel_pipeline

    cancel_pipeline(session_id)
    reply_speech.discard(session_id)
    session_events.publish(session_id, "stop", {})


def start_turn(request: TurnRequest) -> asyncio.Task[TurnOutcome]:
    """Run the turn as a task of the current loop; an earlier turn of the session is cancelled."""
    return asyncio.create_task(run_turn(request), name=f"turn-{request.session_id[:8]}")


async def run_turn(request: TurnRequest) -> TurnOutcome:
    """Run the turn in the current task (it becomes the session's pipeline: a stop cancels it). A task that is the
    session's pipeline already (a job's run, whose closing turn runs inline) keeps it: whoever registered the task
    unregisters it and starts the waiting message when everything is over, not this turn in the middle of it."""
    from .pipeline_registry import is_registered, register_pipeline, unregister_pipeline

    session_id = request.session_id
    task = asyncio.current_task()
    assert task is not None
    owns_registration = not is_registered(session_id, task)
    register_pipeline(session_id, task)
    turn_id = uuid.uuid4().hex
    status = "done"
    routing = _Routing()
    with session_scope(session_id):
        try:
            await _run(request, turn_id, routing)
        except TurnRejected as rejection:
            status = "rejected"
            debug(f"⚠️ {rejection.refusal}")
            session_events.publish(session_id, "turn_rejected",
                                   {"reason": rejection.reason, "message": rejection.refusal.message(get_language())})
        except asyncio.CancelledError:
            status = "cancelled"
            debug("⏹️ Turn cancelled")
            raise
        except Exception as error:  # noqa: BLE001 — boundary of the turn: the client sees the error, the log keeps the traceback
            status = "error"
            log_exception("Turn failed", error)
            debug(f"❌ Turn failed: {error}")
        finally:
            if owns_registration:
                unregister_pipeline(session_id, task)
            session_events.publish(session_id, "turn_finished", {"turn_id": turn_id, "status": status})
            if owns_registration:
                await start_next_turn(session_id)
    return TurnOutcome(status, routing.agent, tuple(routing.replies))


async def start_next_turn(session_id: str) -> None:
    """The next message waiting in the session's queue becomes the next turn, on the server's loop
    (a channel's turn ends on the message hub's). Only the chat queues (``submit_turn``, dictation,
    injection): a waiting message is one written in the chat."""
    from .session_storage import pop_pending_message

    # The session file is read and written whole: in a thread. Starting the turn stays on the loop.
    pending = await asyncio.to_thread(pop_pending_message, session_id)
    if pending is not None:
        session_events.on_home_loop(start_turn, TurnRequest(session_id, pending.text, images=pending.images))


@dataclass
class _Routing:
    """What the caller of a turn learns of it: who it went to and the replies, filled as it runs."""

    agent: str | None = None
    replies: list[TurnReply] = field(default_factory=list)


# ── The turn ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TurnContext:
    """What every model call of a turn shares."""

    session_id: str
    view: RuntimeSettings
    llm_client: Any
    user_text: str        # as written: memory recall
    llm_user_text: str    # stamped, the last llm_history entry
    intent: _Intent
    source: str
    mode: str             # the session's multi-agent mode (after a switch): labels the bubbles
    memory_enabled: bool  # the agents use their long-term memory (the session is not incognito)
    stamp: str            # the turn's time stamp (message_builder.user_turn_stamp)
    origin: TurnOrigin | None   # a message from outside the chat: its sender's rights for the tools
    replies: list[TurnReply]    # the turn's replies so far (finish_call), for the caller of run_turn
    # The images the answering agent sees itself in its request; empty when the turn has none or a
    # description of them joined the user turn (_look_at_images).
    seen_images: tuple[TurnImage, ...] = ()
    calls: list[AgentCall] = field(default_factory=list)   # the turn's model calls so far (stream_call)
    # The agent working with tools takes in the messages the user sends meanwhile, between two tool rounds
    # (interjection_source), in every mode: the session allows it and the turn is the chat's own (a channel's or a
    # job's reply goes to someone else, with that sender's rights; a message written in the chat does not belong in it).
    interjections: bool = False

    @property
    def external_sender(self) -> bool:
        return external_sender(self.source, self.origin)

    @property
    def answer_channel(self) -> str:
        return answer_channel(self.source, self.origin)


def answer_channel(source: str, origin: TurnOrigin | None) -> str:
    """Where the turn's answer arrives: a job's delivery channel (read aloud in rooms, say), else the
    message's."""
    from .security import DELIVERY_CHANNEL_KEY

    delivery: str = origin.metadata.get(DELIVERY_CHANNEL_KEY, "") if origin else ""
    return delivery or source


def external_sender(source: str, origin: TurnOrigin | None) -> bool:
    """The turn's message is not the owner's (security.in_owner_context: a stranger, a webhook's payload): its
    prompts carry the security boundary. The chat (no origin) is the owner's."""
    from .security import in_owner_context

    return not in_owner_context(source, origin.trust if origin else "owner")


async def _run(request: TurnRequest, turn_id: str, routing: _Routing) -> None:
    from . import turn_debate
    from .calibration_gate import is_calibration_active
    from .formatting import build_user_chat_entry
    from .llm_client import LLMClient
    from .message_builder import stamp_user_turn, user_turn_stamp
    from .prompt_loader import turn_language
    from .runtime_settings import load_runtime_settings
    from .session_storage import get_session_config
    from .turn_images import bubble_images, bubble_text, history_text, session_images

    session_id = request.session_id
    user_text = request.text.strip()
    try:
        images = session_images(session_id, list(request.images))
    except Invalid as error:
        raise TurnRejected("images", error) from error
    if not user_text and not images:
        raise TurnRejected("empty", Invalid("nothing_to_send"))
    if is_calibration_active():
        raise TurnRejected("calibration", Conflict("calibration_running"))
    view = load_runtime_settings()
    if not view.agent_tuning["aifred"].model_id:
        raise TurnRejected("no_model", Conflict("no_model"))

    session_events.clear_replay(session_id, keep=LATEST_WINS_KINDS)
    origin = request.origin
    if origin is None:
        entry = build_user_chat_entry(bubble_text(user_text, images, view.ui_language), bubble_images(images))
    else:
        entry = origin.chat_entry
    stamp = user_turn_stamp()
    llm_user_text = stamp_user_turn(history_text(user_text, images) if origin is None else origin.llm_text, stamp)
    await asyncio.to_thread(_append, session_id, chat=[entry], llm=[{"role": "user", "content": llm_user_text}])
    session_events.publish(session_id, "turn_started", {"turn_id": turn_id, "user_entry": entry})
    debug("📨 User request received")

    llm_client = LLMClient(backend_type=view.backend_type, base_url=view.backend_url)
    language_token = turn_language.set(None)   # set to the turn's language once the intent is known
    try:
        # The intent detection reads a person's words: a task's text is AIfred's own template, and a channel that
        # reads no intent has foreign speakers with a pinned agent — neither switches a mode nor names an addressee.
        skip_reason: str | None = None
        if origin is not None and origin.task:
            skip_reason = "a task of the system"
        elif origin is not None and not origin.reads_intent:
            skip_reason = "the channel reads no intent"
        if skip_reason is not None:
            # A task's language stays the interface's; a channel that reads no intent speaks its own (its turn_language).
            language, source = view.ui_language, "(UI)"
            if origin is not None and not origin.task and not origin.reads_intent and origin.language:
                language, source = origin.language, "(channel)"
            debug(f"🎯 Intent skipped ({skip_reason}), Lang: {language.upper()} {source}")
            intent = _Intent(None, language, {}, False, 0.0)
        else:
            intent = await _detect_intent(session_id, view, llm_client, user_text)
        turn_language.set(intent.language)
        # The session file is read and written whole (a long chat is MBs): in threads, not on the event loop.
        config = await asyncio.to_thread(get_session_config, session_id)
        if intent.mode_switch:
            config = await asyncio.to_thread(_apply_mode_switch, session_id, intent)
            if intent.is_pure_command:
                routing.replies.append(await asyncio.to_thread(_confirm_mode_switch, session_id, config, intent))
                return
        agent, config = await asyncio.to_thread(
            _route, session_id, config, intent.addressed_to, origin.pinned_agent if origin else None,
        )
        routing.agent = agent
        mode = config["multi_agent_mode"]
        plan = turn_debate.plan_turn(mode, agent, intent.addressed_to, mode_lineup(config))
        models = turn_models(view, plan)
        async with _model_slot(session_id, models):
            seen: tuple[TurnImage, ...] = ()
            if images:
                seen, llm_user_text = await _look_at_images(session_id, view, plan, images, user_text, llm_user_text, intent.language)
            memory_enabled = not config["incognito"]
            if not memory_enabled:
                debug("🔒 Incognito mode (no memory)")
            ctx = TurnContext(
                session_id, view, llm_client, user_text, llm_user_text, intent, request.source, mode, memory_enabled, stamp,
                origin, routing.replies, seen,
                interjections=config["interjections"] and origin is None,
            )
            await _compress(ctx, plan.agents, plan.responder is None)
            if plan.responder is None:
                await turn_debate.run_symposion(ctx, plan)
            else:
                answer = await _respond(ctx, plan.responder)
                # The debate starts from the answer; without one there is nothing to critique.
                if answer is not None and plan.debate:
                    await turn_debate.run_debate(ctx, plan, answer.text)
            if ctx.calls:
                # Inside the turn's place at the gate: the model of its last call is the loaded one. A title that queued up
                # behind another session's turn later made the backend swap the models twice (16.11.2026: 8:54 min lost).
                await _title(session_id, view, ctx.calls[-1])
    finally:
        turn_language.reset(language_token)
        await llm_client.close()


# ── The models of a turn ─────────────────────────────────────────────────


def turn_models(view: RuntimeSettings, plan: TurnPlan) -> ModelKey:
    """The models the turn calls: its agents' and the Automatik's (its helper steps). The agent a sub-agent
    delegates to may call another model; the plan cannot know it."""
    return frozenset({effective_automatik_id(view), *(agent_model(view, agent) for agent in plan.agents)})


@asynccontextmanager
async def _model_slot(session_id: str, models: ModelKey) -> AsyncIterator[None]:
    """Run as one of the turns that call ``models`` (lib/model_gate.py): a turn with other big models waits
    here until the running ones are done, so the backend does not swap the models with every request."""
    waited = False

    def on_wait(blockers: tuple[str, ...]) -> None:
        nonlocal waited
        waited = True
        report_phase("model_wait")
        debug(f"⏳ Waiting for the models {', '.join(sorted(models))}: turns with other models run ({', '.join(blockers)})")

    async with model_gate().hold(models, label=session_id[:8], on_wait=on_wait):
        if waited:
            report_phase("")
            debug(f"▶️ Models {', '.join(sorted(models))} are free")
        yield


# ── Intent, language, mode switch ────────────────────────────────────────


@dataclass(frozen=True)
class _Intent:
    addressed_to: str | None
    language: str
    mode_switch: dict[str, Any]
    is_pure_command: bool
    load_time: float


async def _detect_intent(session_id: str, view: RuntimeSettings, llm_client: Any, user_text: str) -> _Intent:
    """Addressee, language and a requested mode switch in one Automatik call.

    A URL-only message and one of images only skip the call: the UI language applies.
    """
    from .config import AUTOMATIK_LLM_NUM_CTX
    from .intent_detector import (
        detect_query_intent_and_addressee,
        format_intent_result,
        format_mode_switch_summary,
    )

    if not user_text or re.fullmatch(r"https?://\S+", user_text):
        debug(f"🎯 Intent skipped ({'URL' if user_text else 'image'}-only), Lang: {view.ui_language.upper()} (UI)")
        return _Intent(None, view.ui_language, {}, False, 0.0)

    automatik = effective_automatik_id(view)
    # Same model as AIfred: the same context as its preload, or the backend reloads it twice.
    same_model = automatik == effective_model_id(view, "aifred")
    num_ctx = (view.agent_tuning["aifred"].max_context or None) if same_model else AUTOMATIK_LLM_NUM_CTX
    async with _model_slot(session_id, frozenset({automatik})):
        report_phase("intent")
        await _announce_cold_start(view, automatik)
        addressed_to, language, mode_switch, pure, _raw, load_time = await detect_query_intent_and_addressee(
            user_text, automatik, llm_client, automatik_num_ctx=num_ctx,
        )
        report_phase("")
    switch = format_mode_switch_summary(mode_switch, lang="en") if mode_switch else "–"   # a debug line: English
    debug(f"🎯 {format_intent_result(addressed_to, language)}, Switch: {switch}, PureCmd: {'yes' if pure else 'no'}")
    return _Intent(addressed_to, language, mode_switch, pure, load_time)


async def _announce_cold_start(view: RuntimeSettings, model: str) -> None:
    """Tell the user why the first call is slow when llama-swap has to load the model."""
    if view.backend_type not in LLAMASWAP_BACKENDS:
        return
    from .service_status import LlamaSwapError, running_models

    base_url = view.backend_url.rstrip("/").removesuffix("/v1")
    try:
        loaded = [entry.name for entry in await asyncio.to_thread(running_models, base_url)]
    except LlamaSwapError as error:
        log_message(f"⚠️ Cold-start check: llama-swap does not answer: {error}", "warning")
        return
    if model not in loaded:
        debug(f"🔄 Model Cold Start ({model}) — loading into VRAM, this may take a while")


def _apply_mode_switch(session_id: str, intent: _Intent) -> dict[str, Any]:
    from .intent_detector import format_mode_switch_summary

    config = apply_config_changes(session_id, intent.mode_switch)
    debug(f"🔧 Mode switch: {format_mode_switch_summary(intent.mode_switch, lang='en')}")
    session_events.publish(session_id, "session_config", public_config(config))
    return config


def _confirm_mode_switch(session_id: str, config: dict[str, Any], intent: _Intent) -> TurnReply:
    """A message that only switched the mode gets a confirmation instead of an answer."""
    from .agent_config import get_agent_label
    from .formatting import build_assistant_chat_entry
    from .i18n import t
    from .intent_detector import format_mode_switch_summary

    parts = [format_mode_switch_summary(intent.mode_switch, lang=intent.language)]
    author = current_author(config)
    if "active_agent" not in intent.mode_switch and author is not None:
        parts.append(f"{t('mode_switch_agent', lang=intent.language)}: {get_agent_label(author)}")
    text = f"✅ **{' · '.join(parts)}**"
    entry = build_assistant_chat_entry(text, "system")
    entry["mode"] = "mode_switch"
    _append(session_id, chat=[entry], llm=[{"role": "assistant", "content": text}])
    session_events.publish(session_id, "message_added", {"entry": entry})
    return TurnReply("system", text, silent=False, bubble=str(entry["timestamp"]))


def _route(
    session_id: str, config: dict[str, Any], addressed_to: str | None, pinned: str | None,
) -> tuple[str | None, dict[str, Any]]:
    """The agent that answers and the session's config afterwards: the one a wake word or a job pinned, else the
    one addressed in the message, else the author of the current mode (None when nobody was chosen for it).

    An explicit address sticks: it becomes the author of the current debate mode, or the standard mode's agent,
    for the next turns (mode_lineups.apply_config_changes). The symposion has no author: an address there
    only decides who answers when no participant is chosen.
    """
    from .agent_config import BASE_AGENT, get_agent_label

    if pinned and addressed_to and pinned != addressed_to:
        debug(f"🎯 Wake-Override: {get_agent_label(pinned)} (the message addressed {get_agent_label(addressed_to)})")
    chosen = pinned or addressed_to
    mode = config["multi_agent_mode"]
    # In a debate mode, addressing AIfred by name asks for his answer alone (turn_debate.plan_turn): one turn, not
    # the author of the mode's line-up (that would replace the author in every new session too).
    alone = mode != "standard" and addressed_to == BASE_AGENT
    if chosen and mode != "symposion" and not alone and chosen != current_author(config):
        agent_identity(chosen)   # a gone agent is refused out loud, not stored
        config = apply_config_changes(session_id, {"active_agent": chosen})
        session_events.publish(session_id, "session_config", public_config(config))
    agent = chosen or current_author(config)
    if chosen:
        debug(f"{get_agent_label(chosen)} Direct addressing")
    return agent, config


# ── Images ───────────────────────────────────────────────────────────────


async def _look_at_images(
    session_id: str,
    view: RuntimeSettings,
    plan: TurnPlan,
    images: list[TurnImage],
    user_text: str,
    llm_user_text: str,
    lang: str,
) -> tuple[tuple[TurnImage, ...], str]:
    """Who looks at the turn's images.

    When one agent answers alone and its model can see (``vision_routing.sees_images_itself``), it gets the
    images in its request. Every other turn (a debate, the symposion, a model that cannot see) gets ONE
    description in the user turn, so all its agents work from the same basis; who writes it is rule A
    (``vision_routing.image_describer``): the describer list first, then the seeing main model.
    Returns the images the answering agent sees itself and the user turn as the history keeps it.
    """
    from .vision_routing import sees_images_itself

    main_model = agent_model(view, plan.responder or "aifred")
    if plan.responder is not None and not plan.debate and await asyncio.to_thread(sees_images_itself, main_model):
        debug(f"📷 VL Direct ({len(images)} image(s)) → {main_model}")
        return tuple(images), llm_user_text
    described = await _with_description(session_id, view, main_model, images, user_text, llm_user_text, lang)
    if described != llm_user_text:
        _rewrite_user_turn(session_id, described)
    return (), described


async def _with_description(
    session_id: str, view: RuntimeSettings, main_model: str, images: list[TurnImage], user_text: str, llm_text: str, lang: str,
) -> str:
    """``llm_text`` with ONE description of ``images`` added (it captures what ``user_text`` asks); who writes it is rule
    A (``vision_routing.image_describer``): the describer list first, then the seeing main model. Without any describer
    the text stays as it is and the page says so."""
    from .i18n import t
    from .remote_describers import endpoint
    from .turn_images import describe_images, description_block
    from .vision_routing import (
        Describer,
        NoVisionModelError,
        describe_with_second_attempt,
        eviction_notice,
        image_describer,
    )

    def choose() -> Describer:
        describer = image_describer(main_model)
        if describer.evicts_chat_model:
            debug(eviction_notice(describer.model))
        return describer

    try:
        describer = await asyncio.to_thread(choose)
    except NoVisionModelError as error:
        debug(f"⚠️ Vision: {error} — the image goes on without a description")
        session_events.publish(session_id, "notice", {"level": "warning", "text": t("vision_no_describer", lang=view.ui_language)})
        return llm_text
    report_phase("images")
    if endpoint(describer.model) is None:   # a describer of another machine loads there
        await _announce_cold_start(view, describer.model)
    debug(f"📷 Image description ({len(images)} image(s)) → {describer.model}")
    description = await describe_with_second_attempt(
        describer, choose, lambda chosen: describe_images(images, user_text, lang, chosen.model, view),
    )
    report_phase("")
    return f"{llm_text}\n\n{description_block(description, lang)}"


# ── History compression ──────────────────────────────────────────────────


async def _compress(ctx: TurnContext, agents: list[str], symposion: bool) -> None:
    """Before the turn: compress when the history would crowd the smallest context of the turn's
    agents, measured with the largest of their system prompts (who speaks when is open yet), in the
    situation the turn starts with (the symposion's rules, else the answer to the user)."""
    from .agent_config import agent_display_name
    from .prompt_loader import get_direct_prompt_tokens, load_prompt

    lang = ctx.intent.language
    situation = (
        load_prompt("shared/symposion", lang=lang, participants=", ".join(agent_display_name(agent) for agent in agents))
        if symposion else None
    )
    context_limit = min(agent_context(ctx.view, agent)[0] for agent in agents)
    prompt_tokens = await asyncio.to_thread(lambda: max(
        get_direct_prompt_tokens(agent, lang, memory=ctx.memory_enabled, situation=situation) for agent in agents
    ))
    # The first speaker summarizes: its model is the one that runs next.
    await compress_history(ctx, agent_model(ctx.view, agents[0]), context_limit, prompt_tokens, 0, "Pre-Message Compression")


async def compress_history(
    ctx: TurnContext,
    model: str,
    context_limit: int,
    system_prompt_tokens: int,
    toolkit_tokens: int,
    label: str,
) -> None:
    """Compress the session's history when it would crowd ``context_limit``; ``model``, the one that
    speaks next, summarizes (no second model to load in between)."""
    from .context_manager import summarize_history_if_needed
    from .session_storage import load_session, session_rmw_lock, update_chat_data

    data = ((await asyncio.to_thread(load_session, ctx.session_id)) or {}).get("data", {})
    compressing = False   # the summary can fail after it began: the phase ends after the loop
    async for event in summarize_history_if_needed(
        history=data["chat_history"],
        llm_client=ctx.llm_client,
        model_name=model,
        context_limit=context_limit,
        llm_history=data.get("llm_history", []),
        system_prompt_tokens=system_prompt_tokens,
        detected_language=ctx.intent.language,
        toolkit_tokens=toolkit_tokens,
    ):
        if event["type"] == "debug":
            debug(event["message"])
        elif event["type"] == "progress":
            compressing = True
            report_phase("compress")
        elif event["type"] == "history_update":
            def replace_history(event: dict[str, Any] = event) -> list[dict[str, Any]]:
                with session_rmw_lock:
                    current = (load_session(ctx.session_id) or {}).get("data", {})
                    llm_history: list[dict[str, Any]] = event.get("llm_history") or current.get("llm_history", [])
                    update_chat_data(
                        session_id=ctx.session_id,
                        chat_history=event["chat_history"],
                        llm_history=llm_history,
                        debug_messages=current.get("debug_messages", []),
                    )
                return llm_history

            llm_history = await asyncio.to_thread(replace_history)
            session_events.publish(ctx.session_id, "history_replaced", {"chat_history": event["chat_history"]})
            debug(f"✅ {label}: {len(event['chat_history'])} UI / {len(llm_history)} LLM messages")
    if compressing:
        report_phase("")


# ── An agent's model call: build, stream, finish ─────────────────────────


@dataclass(frozen=True)
class AgentCall:
    """One model call of an agent, ready to stream."""

    agent: str
    label: str              # display name: bubble and events
    emoji: str
    model: str              # the effective model id the request goes to
    messages: list[dict[str, Any]]
    options: LLMOptions
    toolkit: Any
    prompt_tokens: int      # system prompt and messages, without the tool schemas
    tool_budget: int        # tokens a single tool result may take (tool_output_cap)
    log_label: str          # names the call in debug and log lines ("AIfred Refinement")


def agent_identity(agent: str) -> AgentConfig:
    from .agent_config import get_agent_config

    config = get_agent_config(agent)
    if config is None:
        raise TurnRejected("agent", Invalid("unknown_agent", agent=agent))
    return config


def agent_model(view: RuntimeSettings, agent: str) -> str:
    """The model the agent's requests go to: its own, else AIfred's (the inheritance rule)."""
    return effective_model_id(view, agent) or effective_model_id(view, "aifred")


def agent_context(view: RuntimeSettings, agent: str) -> tuple[int, str]:
    """The agent's context window and where it comes from (the lookup wants the base model id)."""
    from .agent_settings import get_agent_base_model_id
    from .context_window import get_agent_num_ctx

    return get_agent_num_ctx(agent, view, get_agent_base_model_id(view, agent))


def measure_prompt(messages: list[dict[str, Any]], toolkit: Any, model: str) -> tuple[int, int, int]:
    """Tokens of the system prompt, of the other messages and of the tool schemas."""
    from .context_manager import estimate_tokens, estimate_toolkit_tokens

    system = estimate_tokens([m for m in messages if m["role"] == "system"], model_name=model)
    history = estimate_tokens([m for m in messages if m["role"] != "system"], model_name=model)
    return system, history, estimate_toolkit_tokens(toolkit, model_name=model)


async def agent_toolkit(ctx: TurnContext, agent: str) -> tuple[str, Any]:
    """The agent's recalled memories and tools for this turn, within the rights of the message's
    sender (a channel's tier and trust; the chat's own are the full ones). The tools get the session's
    conversation: the web search ranks its hits against it (until 08.11.2026 only the Reflex chat gave it)."""
    from .agent_memory import prepare_agent_toolkit

    origin = ctx.origin
    history = await asyncio.to_thread(session_llm_history, ctx.session_id)
    if origin is None:
        return await prepare_agent_toolkit(
            agent, ctx.user_text, lang=ctx.intent.language, memory_enabled=ctx.memory_enabled,
            session_id=ctx.session_id, llm_history=history, source=ctx.source,
        )
    return await prepare_agent_toolkit(
        agent, ctx.user_text, lang=ctx.intent.language, memory_enabled=ctx.memory_enabled,
        session_id=ctx.session_id, llm_history=history, source=ctx.source,
        max_tier=origin.max_tier, metadata=origin.metadata, trust=origin.trust,
    )


def session_llm_history(session_id: str) -> list[dict[str, Any]]:
    from .session_storage import load_session

    history: list[dict[str, Any]] = (load_session(session_id) or {}).get("data", {}).get("llm_history", [])
    return history


async def _respond(ctx: TurnContext, agent: str) -> PipelineResult | None:
    """The agent answers the user directly with its full toolkit; the finished reply is saved."""
    call = await _direct_call(ctx, agent)
    result = await stream_call(ctx, call)
    if result is None:
        return None
    await finish_call(ctx, call, result, mode="direct", load_time=ctx.intent.load_time)
    debug("────────────────────")
    return result


def toolkit_names(toolkit: Any) -> list[str]:
    """The names of the tools a call really has (its prompt explains only those); none without a toolkit."""
    return [tool.name for tool in toolkit.tools] if toolkit is not None else []


async def _direct_call(ctx: TurnContext, agent: str) -> AgentCall:
    """The direct answer's call: the agent's direct prompt, the history from its perspective, the
    memories right before the question; the turn's images in the question when the agent sees them."""
    from .agent_settings import (
        THINKING_OFF,
        resolve_agent_temperature,
        thinking_fields,
        thinking_mode,
    )
    from .context_manager import estimate_tokens
    from .formatting import format_number
    from .llm_client import build_llm_options
    from .message_builder import build_messages_from_llm_history, inject_before_question
    from .prompt_loader import agent_system_prompt, answer_situation
    from .tool_output_cap import compute_budget
    from .turn_images import seeing_content, seeing_question, seeing_task

    view, lang = ctx.view, ctx.intent.language
    config = agent_identity(agent)
    model = agent_model(view, agent)
    debug(f"{config.emoji} {config.display_name}-LLM: {model} ({view.backend_type})")
    num_ctx, ctx_source = agent_context(view, agent)
    debug(f"   🎯 Context: {format_number(num_ctx)} ({ctx_source})")

    memory_ctx, toolkit = await agent_toolkit(ctx, agent)
    # The agent thinks as its own row says for the model it runs on (Peuqui 07.11.2026: AIfred's
    # choice does not apply to the other agents).
    thinking = thinking_mode(view, agent, model)
    seen = list(ctx.seen_images)
    situation, answers_user = answer_situation(ctx.source, lang)
    if seen:
        # The agent sees the images itself: how to look at them is part of its situation (the question stays
        # in the message).
        situation = f"{situation}\n\n{seeing_task(bool(ctx.user_text.strip()), lang)}"
    system_prompt = agent_system_prompt(
        agent, situation, lang, answer_channel=ctx.answer_channel, external=ctx.external_sender, tools=toolkit_names(toolkit),
        memory=ctx.memory_enabled, answers_user=answers_user,
    )
    question = seeing_question(seen, ctx.user_text, ctx.stamp, lang) if seen else ctx.llm_user_text
    messages: list[dict[str, Any]] = [*build_messages_from_llm_history(
        (await asyncio.to_thread(session_llm_history, ctx.session_id))[:-1], question, perspective=agent, detected_language=lang,
    )]
    if seen:
        # The agent sees the images itself: they go into its request (in front of the question as
        # the history builder left it, with the persona's reminder), never into the history.
        messages[-1] = {"role": "user", "content": seeing_content(seen, messages[-1]["content"], no_think=thinking == THINKING_OFF)}
    messages.insert(0, {"role": "system", "content": system_prompt})
    memory_tokens = 0
    if memory_ctx:
        # After the system prompt, right before the question: the prefix cache keeps the history.
        inject_before_question(messages, memory_ctx)
        memory_tokens = await asyncio.to_thread(estimate_tokens, [{"content": memory_ctx}])
        debug(f"🧠 Memory context injected ({format_number(memory_tokens)} tok, before question)")

    temperature = resolve_agent_temperature(view, agent)
    # In a thread: the tokenizer counts the whole history (a second per 200,000 tokens).
    system_tokens, history_tokens, tool_tokens = await asyncio.to_thread(measure_prompt, messages, toolkit, model)
    total = system_tokens + tool_tokens + history_tokens
    debug(
        f"📊 Prompt: System {format_number(system_tokens)} + Tools {format_number(tool_tokens)} + "
        f"History {format_number(history_tokens)} = {format_number(total)} / {format_number(num_ctx)} tok"
    )
    debug(f"🌡️ Temperature: {format_number(temperature, 1)}")
    enable_thinking, reasoning_effort = thinking_fields(thinking)
    options = replace(
        build_llm_options(view, agent, model, temperature, num_ctx),
        enable_thinking=enable_thinking, reasoning_effort=reasoning_effort,
    )
    return AgentCall(
        agent, config.display_name, config.emoji, model, messages, options, toolkit,
        prompt_tokens=system_tokens + history_tokens,
        tool_budget=compute_budget(num_ctx, system_tokens, history_tokens, memory_tokens, tool_tokens),
        log_label=config.display_name,
    )


def interjection_source(ctx: TurnContext, call: AgentCall) -> Interjections | None:
    """What the tool loop of ``call`` asks between two tool rounds for the messages the user sent meanwhile; None when
    the turn takes none in (``TurnContext.interjections``) or the call has no tool loop.

    Every waiting message is taken in, in order, whoever it names and whatever mode the session is in (Peuqui
    19.11.2026): the agent at work gets it, the others read it in the history. Its images the agent's model sees
    itself when it can, as with an image sent at the start of a turn; otherwise one description of them joins the
    message (``_with_description``).
    """
    if not ctx.interjections or not call.toolkit:
        return None
    return _SessionInterjections(ctx, call)


class _SessionInterjections:
    """The session's waiting messages for the tool loop of one call (``interjection_source``)."""

    def __init__(self, ctx: TurnContext, call: AgentCall) -> None:
        self.ctx = ctx
        self.call = call

    async def waiting(self) -> bool:
        from .session_storage import peek_pending_message

        return await asyncio.to_thread(peek_pending_message, self.ctx.session_id) is not None

    async def take(self) -> list[MessageContent]:
        from .formatting import build_user_chat_entry
        from .message_builder import stamp_user_turn, user_turn_stamp
        from .prompt_loader import load_prompt
        from .session_storage import peek_pending_message, pop_pending_message
        from .turn_images import (
            bubble_images,
            bubble_text,
            history_text,
            seeing_content,
            seeing_question,
            session_images,
        )
        from .vision_routing import sees_images_itself

        lang = self.ctx.intent.language
        taken: list[MessageContent] = []
        while (pending := await asyncio.to_thread(peek_pending_message, self.ctx.session_id)) is not None:
            try:
                images = session_images(self.ctx.session_id, list(pending.images))
            except Invalid:
                break   # an image gone meanwhile: the message waits, its own turn refuses it out loud
            if await asyncio.to_thread(pop_pending_message, self.ctx.session_id) is None:
                break
            text = pending.text.strip()
            stamp = user_turn_stamp()
            entry = build_user_chat_entry(bubble_text(text, images, self.ctx.view.ui_language), bubble_images(images))
            llm_text = stamp_user_turn(history_text(text, images), stamp)
            content: MessageContent
            sees = bool(images) and await asyncio.to_thread(sees_images_itself, self.call.model)
            if sees:
                debug(f"📷 VL Direct ({len(images)} image(s)) → {self.call.model}")
                question = load_prompt("utility/interjection", lang=lang, text=seeing_question(images, text, stamp, lang))
                content = seeing_content(images, question, no_think=self.call.options.enable_thinking is False)
            else:
                if images:
                    llm_text = await _with_description(self.ctx.session_id, self.ctx.view, self.call.model, images, text, llm_text, lang)
                content = load_prompt("utility/interjection", lang=lang, text=llm_text)
            await asyncio.to_thread(_append, self.ctx.session_id, chat=[entry], llm=[{"role": "user", "content": llm_text}])
            session_events.publish(self.ctx.session_id, "message_interjected", {"entry": entry})
            debug(f"💬 Message taken in by {self.call.log_label} between two tool rounds")
            taken.append(content)
        # The answer goes on in a new bubble below the messages (the loop split it before them).
        session_events.publish(self.ctx.session_id, "agent_started",
                               {"agent": self.call.agent, "display_name": self.call.label, "emoji": self.call.emoji})
        return taken


async def stream_call(ctx: TurnContext, call: AgentCall) -> PipelineResult | None:
    """Stream the call to the clients; None when the pipeline ends without a result.

    A cancelled stream keeps what had arrived as an interrupted bubble, in every mode. A reply to the
    chat is read aloud while it streams when the settings want it (``reply_speech``); a channel speaks
    its reply itself.
    """
    from . import reply_speech
    from .context_manager import LoopCompression
    from .function_calling import history_arguments
    from .llm_pipeline import run_llm_stream
    from .tool_output_cap import budget_var

    ctx.calls.append(call)
    turn_files.forget(ctx.session_id)
    if call.toolkit:
        call.toolkit.begin_request()
        debug(f"🔧 Toolkit: {[tool.name for tool in call.toolkit.tools]} for {call.log_label}")
    budget_var.set(call.tool_budget)
    # Several agents speak in a multi-agent turn: their tool lines carry the speaker.
    tool_agent = call.log_label if ctx.mode != "standard" else ""
    speech = None
    if ctx.origin is None:
        speech = await reply_speech.begin(ctx.session_id, call, ctx.view, ctx.intent.language, ctx.view.ui_language)
    session_events.publish(
        ctx.session_id, "agent_started", {"agent": call.agent, "display_name": call.label, "emoji": call.emoji},
    )
    stream = _TokenStream(ctx.session_id, speech)
    open_round = _OpenRound()
    result: PipelineResult | None = None
    streamed = False
    try:
        async for event in run_llm_stream(
            ctx.llm_client, call.model, call.messages, call.options, call.log_label,
            source=ctx.source, toolkit=call.toolkit, on_debug=debug,
            compression=LoopCompression(ctx.intent.language),
            interjections=interjection_source(ctx, call), note_language=ctx.view.ui_language,
        ):
            if event["type"] == "tool_round":
                # Closed before the write: a stop during the write must not keep the round a second time.
                open_round = _OpenRound()
                await asyncio.to_thread(_keep_tool_round, ctx.session_id, call.agent, event)
            elif event["type"] == "tool_call_done":
                open_round.done.append(event["call"])
                open_round.running = None
            elif event["type"] == "bubble_part":
                stream.flush()
                await asyncio.to_thread(_post_bubble_part, ctx, call, event)
                stream.bubble_text = ""
            else:
                if event["type"] == "tool_call":
                    open_round.running = {"name": event["name"], "arguments": history_arguments(event["arguments"])}
                result = await _handle_stream_event(ctx.session_id, event, stream, tool_agent) or result
        streamed = True
    except asyncio.CancelledError:
        _keep_open_round(ctx.session_id, call.agent, open_round, ctx.intent.language)
        _save_partial(ctx.session_id, call.agent, stream.bubble_text, ctx.view.ui_language)
        raise
    finally:
        # A reply without a result becomes no bubble: its reading ends with it.
        if speech is not None:
            speech.end(complete=streamed and result is not None)
    stream.flush()
    if result is not None:
        debug(result.debug_msg)
    return result


def _keep_result_files(entry: dict[str, Any], artifacts: list[Any]) -> None:
    """The files the bubble's turn wrote go onto its entry (``files``): the list of the session's files is made of them."""
    files = turn_files.artifact_files(artifacts)
    if files:
        entry["files"] = files


def _post_bubble_part(ctx: TurnContext, call: AgentCall, event: dict[str, Any]) -> None:
    """What the agent wrote before a message the user sent meanwhile, as a bubble of its own above that message (the
    ``bubble_part`` of the pipeline). Chat only: its tool rounds are in the llm history already (``_keep_tool_round``)."""
    from .bubble import render_bubble
    from .formatting import build_agent_panel_entry

    content = render_bubble(event["text"], event["artifacts"], model_name=f"{call.label} ({call.model})")
    entry = build_agent_panel_entry(call.agent, content, lang=ctx.intent.language)
    _keep_result_files(entry, event["artifacts"])
    _append(ctx.session_id, chat=[entry], llm=[])
    session_events.publish(ctx.session_id, "message_added", {"entry": entry})
    turn_files.forget(ctx.session_id)


@dataclass
class _OpenRound:
    """The tool round in progress: its calls that finished and the one running. A finished round goes into the llm
    history whole (``_keep_tool_round``); a stop in the middle keeps what there is (``_keep_open_round``)."""

    done: list[dict[str, str]] = field(default_factory=list)
    running: dict[str, str] | None = None


def _keep_open_round(session_id: str, agent: str, open_round: _OpenRound, lang: str) -> None:
    """The round a stop interrupted, into the llm history: its finished calls with their results, the call that was
    running with the note that it did not finish. Continuing after the stop, the model knows where it stood (Peuqui
    04.12.2026: stopping is the pause, "weiter" continues)."""
    from .prompt_loader import load_prompt

    calls = list(open_round.done)
    if open_round.running is not None:
        calls.append({**open_round.running, "result": load_prompt("utility/tool_call_stopped", lang=lang)})
    if not calls or _session_gone(session_id):
        return
    _keep_tool_round(session_id, agent, {"text": "", "calls": calls})
    debug(f"⏹️ Interrupted tool round kept: {len(open_round.done)} finished, {int(open_round.running is not None)} stopped")


def _keep_tool_round(session_id: str, agent: str, event: dict[str, Any]) -> None:
    """A tool round of ``agent`` into the session's llm history, as soon as its calls ran: the next request of
    the loop (and a cancelled turn) finds it there, and a message the user sends meanwhile lands behind it.
    Not in the chat: the bubble shows the tools its own way."""
    from .history_entries import new_call_id, round_entry, tool_result_entry

    ids = [new_call_id() for _ in event["calls"]]
    calls = [
        {"id": call_id, "type": "function", "function": {"name": call["name"], "arguments": call["arguments"]}}
        for call_id, call in zip(ids, event["calls"], strict=True)
    ]
    results = [tool_result_entry(call_id, call["result"]) for call_id, call in zip(ids, event["calls"], strict=True)]
    _append(session_id, chat=[], llm=[round_entry(agent, event["text"], calls), *results])


async def finish_call(
    ctx: TurnContext,
    call: AgentCall,
    result: PipelineResult,
    *,
    mode: str,
    round_num: int | None = None,
    load_time: float = 0.0,
) -> dict[str, Any]:
    """Save the reply as a bubble (marker, mode, round) and in the llm history, tell the clients;
    what is read of it goes onto the bubble when its reading is over.

    ``load_time`` is the intent call's model load of this turn: the first answer carries it.
    """
    from . import reply_speech
    from .bubble import render_bubble
    from .formatting import assistant_history_entry, build_agent_panel_entry

    content = render_bubble(result.text, result.artifacts, model_name=f"{call.label} ({call.model})")
    metadata = {**result.metadata_dict}
    if load_time and metadata:
        metadata["load_time"] = metadata.get("load_time", 0.0) + load_time
    entry = build_agent_panel_entry(
        call.agent, content, mode=mode, round_num=round_num, metadata=metadata,
        marker=_marker(ctx.mode, mode, round_num, ctx.view.ui_language), lang=ctx.intent.language,
    )
    _keep_result_files(entry, result.artifacts)
    history_entry = assistant_history_entry(call.agent, result.answer_text)
    await asyncio.to_thread(_append, ctx.session_id, chat=[entry], llm=[history_entry] if history_entry else [])
    session_events.publish(ctx.session_id, "message_added", {"entry": entry})
    turn_files.forget(ctx.session_id)
    reply_speech.keep_on(ctx.session_id, call, entry)
    ctx.replies.append(TurnReply(call.agent, result.text_clean, result.silent_reply, str(entry["timestamp"])))
    return entry


def _mode_label(mode: str, lang: str) -> str:
    """The label of a bubble's mode; empty for a direct answer."""
    from .i18n import t

    labels = {
        "auto_consensus": t("auto_consensus_label", lang=lang),
        "tribunal": t("multi_agent_tribunal", lang=lang),
        "refinement": t("refinement_label", lang=lang),
        "synthesis": t("salomo_synthesis_label", lang=lang),
        "verdict": t("salomo_verdict_label", lang=lang),
        "critical_review": t("critical_review_label", lang=lang),
        "recensio": t("recensio_label", lang=lang),
        "correctura": t("correctura_label", lang=lang),
        "symposion": t("multi_agent_symposion", lang=lang),
    }
    return labels[mode].rstrip(":") if mode in labels else ""


def _marker(turn_mode: str, mode: str, round_num: int | None, lang: str) -> str:
    """The line above a multi-agent step, e.g. "[Auto-Konsens: Synthese R1]"; empty for a direct
    answer. The turn's mode goes in front unless the step's label already names it. Text and look
    as the markers already stored in the session files."""
    label = _mode_label(mode, lang)
    if not label:
        return ""
    prefix = ""
    if turn_mode != "standard" and mode not in ("auto_consensus", "tribunal", "symposion") and mode != turn_mode:
        turn_label = _mode_label(turn_mode, lang)
        if turn_label:
            prefix = f"{turn_label}: "
    suffix = f" R{round_num}" if round_num else ""
    return (
        f"<span style='color: rgba(255, 255, 255, 0.6); font-style: italic; font-size: 12px;'>"
        f"[{prefix}{label}{suffix}]</span>\n\n"
    )


class _TokenStream:
    """Text pieces of the answer, sent as ``token`` events at most every TURN_TOKEN_EVENT_INTERVAL_S
    and, while the reply is read aloud, each at once to its reading.

    The tool notes (the status line of each call, ``bubble.tool_note_markup``) go into the streamed text where the call
    happened, as they stand in the saved bubble; they are no part of the answer, so ``text`` and the reading have
    none."""

    def __init__(self, session_id: str, speech: ReplySpeech | None) -> None:
        self.session_id = session_id
        self.speech = speech
        self.text = ""          # what the model wrote
        self.bubble_text = ""   # the same with the tool notes: what the streaming bubble shows
        self._pending = ""
        self._sent_at = 0.0

    def add_note(self, markup: str) -> None:
        """A paragraph of its own, sent at once: the call it tells of is what the turn waits for now."""
        paragraph = f"\n\n{markup}\n\n"
        self.bubble_text += paragraph
        self._pending += paragraph
        self.flush()

    def add(self, piece: str) -> None:
        self.text += piece
        self.bubble_text += piece
        if self.speech is not None:
            self.speech.feed(piece)
        self._pending += piece
        if time.monotonic() - self._sent_at >= TURN_TOKEN_EVENT_INTERVAL_S:
            self.flush()

    def flush(self) -> None:
        if self._pending:
            session_events.publish(self.session_id, "token", {"text": self._pending})
            self._pending = ""
        self._sent_at = time.monotonic()


async def _handle_stream_event(session_id: str, event: dict[str, Any], stream: _TokenStream, tool_agent: str) -> Any:
    """Turn one pipeline event into events and debug lines; returns the result when it arrives.

    ``tool_agent`` names the speaker in front of its tool calls (empty: the one agent of the turn).
    """
    from .bubble import tool_note_markup
    from .context_manager import estimate_tokens
    from .debug_format import format_tool_call, format_tool_result
    from .formatting import format_number

    kind = event["type"]
    if kind == "content":
        stream.add(event["text"])
    elif kind == "ttft":
        debug(f"⚡ TTFT: {format_number(event['value'], 2)}s")
    elif kind == "tool_call_start":
        stream.flush()
        _tool_status(session_id, event["status"])
    elif kind == "tool_call":
        debug(f"🔧 {format_tool_call(event.get('name', ''), event.get('arguments', ''), agent=tool_agent)}")
        # The live line gives way to the note, which stays where the call happened (the saved bubble has it there too).
        _tool_status(session_id, "")
        if event["status"]:
            stream.add_note(tool_note_markup(event["status"]))
    elif kind == "turn_files":
        turn_files.publish(session_id, event["files"], event["deleted"])
    elif kind == "tool_progress":
        if event.get("message"):
            debug(event["message"])
    elif kind == "tool_result":
        result = event.get("result", "") or ""
        # In a thread: a tool result can be hundreds of thousands of characters.
        tokens = await asyncio.to_thread(estimate_tokens, [{"content": result}]) if result else 0
        debug(f"   ↳ {format_tool_result(result, token_count=tokens)}")
        _tool_status(session_id, "")
    elif kind == "debug":
        if event.get("message"):
            debug(event["message"])
    elif kind == "progress":
        # The compression inside the tool loop: begun with its phase, ended with "".
        report_phase(event["phase"])
    elif kind == "pipeline_result":
        return event["result"]
    return None


def _tool_status(session_id: str, text: str) -> None:
    """The live line of a call in flight (below the streamed text); "" ends it. The call's note in the text itself
    (``_TokenStream.add_note``) comes when the call is complete."""
    session_events.publish(session_id, "tool_status", {"text": text}, replaces=frozenset({"tool_status"}))


def _session_gone(session_id: str) -> bool:
    """Deleting a chat cancels its turn and moves the file to the trash: the gone chat gets nothing more of it (a
    write would create the file anew)."""
    from .session_storage import get_session_path

    if get_session_path(session_id).exists():
        return False
    debug(f"⚠️ Rest of the stopped turn dropped: session {session_id[:8]} was deleted")
    return True


def _save_partial(session_id: str, agent: str, text: str, lang: str) -> None:
    """A cancelled answer keeps what had streamed (tool notes included, as the bubble showed it), marked as interrupted
    (as in the browser), and the files it wrote (the bar of the session's files is made of the saved bubbles: before
    04.12.2026 a stop dropped them from it); the model's history gets it without the notes (``assistant_history_entry``)."""
    from .i18n import t

    if not text.strip() or _session_gone(session_id):
        return
    files = [file.to_dict() for file in turn_files.files_of(session_id)]
    post_bubble(session_id, agent, f"{text}\n\n{t('generation_interrupted', lang=lang)}", lang, in_history=True, files=files)
    debug(f"⚠️ Partial response rescued ({len(text)} chars) after aborted generation")


def post_bubble(
    session_id: str, agent: str, content: str, lang: str, *, in_history: bool, files: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """An agent's bubble that no model call wrote (a rescued partial answer, a transcript, a note):
    saved, told to the clients, and in the llm history when the model should know it; ``files`` are those it wrote."""
    from .formatting import assistant_history_entry, build_agent_panel_entry

    entry = build_agent_panel_entry(agent, content, lang=lang)
    if files:
        entry["files"] = files
    history_entry = assistant_history_entry(agent, content) if in_history else None
    _append(session_id, chat=[entry], llm=[history_entry] if history_entry else [])
    session_events.publish(session_id, "message_added", {"entry": entry})
    return entry


# ── Session file and title ───────────────────────────────────────────────


def _rewrite_user_turn(session_id: str, content: str) -> None:
    """The turn's user entry of the llm history gets ``content`` (the description of its images)."""
    from .session_storage import load_session, session_rmw_lock, update_chat_data

    with session_rmw_lock:
        data = (load_session(session_id) or {}).get("data", {})
        llm_history = list(data.get("llm_history", []))
        assert llm_history and llm_history[-1]["role"] == "user", "the turn's user entry is the last one"
        llm_history[-1] = {"role": "user", "content": content}
        update_chat_data(
            session_id=session_id,
            chat_history=data.get("chat_history", []),
            llm_history=llm_history,
            debug_messages=data.get("debug_messages", []),
        )


def _append(session_id: str, *, chat: list[dict[str, Any]], llm: list[dict[str, Any]]) -> None:
    """Append entries to the session's chat and llm history in one load-change-save."""
    from .session_storage import load_session, session_rmw_lock, update_chat_data

    with session_rmw_lock:
        data = (load_session(session_id) or {}).get("data", {})
        update_chat_data(
            session_id=session_id,
            chat_history=[*data.get("chat_history", []), *chat],
            llm_history=[*data.get("llm_history", []), *llm],
            debug_messages=data.get("debug_messages", []),
        )


async def _title(session_id: str, view: RuntimeSettings, call: AgentCall) -> None:
    """After the first exchange the session gets a title, from the model of the turn's last call with its context:
    that model is the loaded one, nothing reloads for the title. Runs inside the turn's place at the model gate (after
    the reply is out), so no other turn gets in between and the title never makes the models swap."""
    from .session_storage import get_session_title, load_session
    from .session_title import first_exchange, generate_session_title

    if await asyncio.to_thread(get_session_title, session_id):
        return
    stored = await asyncio.to_thread(load_session, session_id)
    exchange = first_exchange((stored or {}).get("data", {}).get("llm_history", []))
    if exchange is None:
        return
    with session_scope(session_id):
        debug("Generating session title...")
        try:
            title = await generate_session_title(
                *exchange, session_id, lang=view.ui_language,
                model_override=call.model, num_ctx_override=call.options.num_ctx or 0,
            )
        except Exception as error:  # noqa: BLE001 — a missing title is logged, the turn is done
            log_exception("Session title failed", error)
            return
    if title:
        session_events.publish(session_id, "session_title", {"title": title})
