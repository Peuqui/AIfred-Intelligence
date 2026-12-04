"""Regression: die Kontextfuellung wird ueberall gleich gerechnet.

Bug (2026-09-07, Peuqui): Die Kompression mass den System-Prompt mit einer
Startup-Schaetzung eines ANDEREN Bauers (``get_agent_system_prompt``) und ohne
die Schalter des kommenden Turns. Ohne Tools-Schicht lag sie um ~8.000 Tokens
zu hoch — bei 16k Kontext 45 % des Fensters. Folge: Der Ausloeser feuerte bei
gemeldeten 70 %, obwohl real 24 % anlagen.

Zweiter Teil desselben Fehlers: Der Ausloeser rechnete System + Tools +
History, die Auswahlschleife nur History. Sie lief deshalb gar nicht erst an,
die Kompression fasste null Nachrichten zusammen und legte eine
Zusammenfassung ohne Inhalt in der llm_history ab.
"""

import asyncio

from aifred.lib import context_manager
from aifred.lib.agent_config import get_agent_config
from aifred.lib.config import HISTORY_COMPRESSION_TARGET, HISTORY_COMPRESSION_TRIGGER
from aifred.lib.perf_metrics import InferenceWork
from aifred.lib.prompt_loader import agent_system_prompt, conversation_situation, get_direct_prompt_tokens


class TestPromptSizeFollowsTurnFlags:
    """Gemessen wird der Prompt, den der Turn wirklich baut."""

    def test_measures_the_direct_prompt_builder(self):
        # Gegen den alten Fehler: gemessen wird der Prompt des gemeinsamen Bauers mit dem
        # Tokenizer, nicht irgendein anderer Bauer mit einer Heuristik.
        aifred = get_agent_config("aifred")
        assert aifred is not None and aifred.tools   # the prompt before the toolkit is built follows the agent's list
        expected = context_manager.count_tokens_with_tokenizer(agent_system_prompt(
            "aifred", conversation_situation("de"), "de", answer_channel="browser", external=False, tools=aifred.tools, memory=True,
        ))
        assert get_direct_prompt_tokens("aifred", "de", memory=True) == expected


class _FakeClient:
    """Merkt sich, was zur Zusammenfassung geschickt wurde."""

    def __init__(self) -> None:
        self.seen_prompt: str | None = None

    async def chat_stream(self, model, messages, options):
        self.seen_prompt = messages[0].content
        yield {"type": "content", "text": "Zusammenfassung des bisherigen Gespraechs. " * 30}
        yield {"type": "done", "metrics": {"work": InferenceWork(decode_tokens=20, decode_s=2.0).to_dict()}}


def _compress(llm_history, *, context_limit, system_prompt_tokens, toolkit_tokens):
    """Laeuft die Kompressionspruefung, meldet was das LLM zu sehen bekam."""

    async def run():
        client = _FakeClient()
        history = [
            {"role": m["role"], "content": m["content"]} for m in llm_history
        ]
        async for _ in context_manager.summarize_history_if_needed(
            history=history,
            llm_client=client,
            model_name="Test-Modell",
            context_limit=context_limit,
            llm_history=llm_history,
            system_prompt_tokens=system_prompt_tokens,
            detected_language="de",
            toolkit_tokens=toolkit_tokens,
        ):
            pass
        return client

    return asyncio.run(run())


def _history(pairs: int) -> list[dict]:
    out: list[dict] = []
    for i in range(pairs):
        out.append({"role": "user", "content": f"Frage {i}: " + "Wortfüllung " * 60})
        out.append({"role": "assistant", "content": f"Antwort {i}: " + "Wortfüllung " * 60})
    return out


class TestTriggerAndSelectionUseOneYardstick:
    def test_fixed_overhead_makes_the_loop_select(self):
        # DER Bugfall: System-Prompt und Tools tragen die Fuellung ueber den
        # Ausloeser, die History allein liegt unter dem Ziel. Vorher waehlte die
        # Schleife nichts aus und fasste eine leere Konversation zusammen.
        llm_history = _history(2)
        context_limit = 16384
        history_tokens = context_manager.estimate_tokens(llm_history)
        assert history_tokens < int(context_limit * HISTORY_COMPRESSION_TARGET), (
            "Testaufbau: die History muss unter dem Ziel liegen"
        )
        system_prompt_tokens = int(context_limit * HISTORY_COMPRESSION_TRIGGER) - history_tokens

        client = _compress(
            llm_history,
            context_limit=context_limit,
            system_prompt_tokens=system_prompt_tokens,
            toolkit_tokens=0,
        )

        assert client.seen_prompt is not None, "Kompression haette laufen muessen"
        # Der entscheidende Punkt: es ging echter Gespraechstext mit.
        assert "Frage 0" in client.seen_prompt

    def test_no_trigger_below_threshold(self):
        # Die realen Werte aus dem Vorfall nach dem Fix: 2.247 + 542 + History
        # bleiben deutlich unter dem Ausloeser — hier darf nichts passieren.
        client = _compress(
            _history(2),
            context_limit=16384,
            system_prompt_tokens=2247,
            toolkit_tokens=542,
        )
        assert client.seen_prompt is None, "unter dem Ausloeser darf nicht komprimiert werden"
