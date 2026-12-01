"""The prompts of the camera side: the context blocks of every camera description (stamp, infrared, known persons,
head count) and the prompts of the live description and of the analysis of stored events.

Split off ``prompt_loader`` (whose rest serves the chat); it moves into the camera plugin in a later step. The prompt
files stay in ``prompts/<lang>/vision/`` for now (that folder is also the image agent's of the core).
"""

from ....lib.prompt_loader import PROMPTS_DIR, prompt_language


def get_vision_stamp_context_prompt(lang: str | None = None) -> str:
    """Kontext-Baustein für jede Vigilantia-Beschreibung: die Bilder tragen den eingebrannten Zeitstempel (Ort,
    Linse, Zeit) unten links; ohne den Hinweis liest das VLM ihn als Schild in der Szene vor.
    In ``prompts/{lang}/vision/vision_stamp_context.txt``."""
    if lang is None:
        lang = prompt_language()
    prompt_file = PROMPTS_DIR / lang / "vision" / "vision_stamp_context.txt"
    with open(prompt_file, 'r', encoding='utf-8') as f:
        return f.read().strip()


def get_vision_ir_context_prompt(lang: str | None = None) -> str:
    """Kontext-Baustein für Infrarot-/Graustufen-Aufnahmen: verhindert, dass
    das VLM IR-Helligkeiten als reale Farben beschreibt ("helles T-Shirt").
    In ``prompts/{lang}/vision/vision_ir_context.txt``."""
    if lang is None:
        lang = prompt_language()
    prompt_file = PROMPTS_DIR / lang / "vision" / "vision_ir_context.txt"
    with open(prompt_file, 'r', encoding='utf-8') as f:
        return f.read().strip()


def get_vision_identity_context_prompt(
    names: list[str], lang: str | None = None
) -> str:
    """Identitäts-Kontext für VLM-Beschreibungen: die sicher erkannten
    Personen als Fakt voranstellen, damit das VLM sie beim Namen nennt.
    SSoT für Alert-Beschreibung UND Live-Teleprompter. In
    ``prompts/{lang}/vision/vision_identity_context.txt`` ({names})."""
    if lang is None:
        lang = prompt_language()
    prompt_file = PROMPTS_DIR / lang / "vision" / "vision_identity_context.txt"
    with open(prompt_file, 'r', encoding='utf-8') as f:
        return f.read().strip().replace("{names}", ", ".join(names))


def get_vision_headcount_context_prompt(
    count: int, lang: str | None = None
) -> str:
    """Personenzahl-Kontext für VLM-Beschreibungen: die von YOLO gezählten
    Personen als Fakt mitgeben, damit das VLM auch verdeckte/abgewandte
    Personen im Hintergrund beschreibt statt nur die vorderste. In
    ``prompts/{lang}/vision/vision_headcount_context.txt`` ({count})."""
    if lang is None:
        lang = prompt_language()
    prompt_file = PROMPTS_DIR / lang / "vision" / "vision_headcount_context.txt"
    with open(prompt_file, 'r', encoding='utf-8') as f:
        return f.read().strip().replace("{count}", str(count))


def get_vision_continuous_prompt(lang: str | None = None) -> str:
    """Prompt für die Dauer-Beschreibung des Live-Teleprompters. In
    ``prompts/{lang}/vision/vision_continuous.txt``."""
    if lang is None:
        lang = prompt_language()
    prompt_file = PROMPTS_DIR / lang / "vision" / "vision_continuous.txt"
    with open(prompt_file, 'r', encoding='utf-8') as f:
        return f.read().strip()


def get_vision_event_single_prompt(lang: str | None = None) -> str:
    """Prompt für die Einzelbild-Analyse eines gespeicherten Vision-Events
    (Casus-Button). In ``prompts/{lang}/vision/vision_event_single.txt``."""
    if lang is None:
        lang = prompt_language()
    prompt_file = PROMPTS_DIR / lang / "vision" / "vision_event_single.txt"
    with open(prompt_file, 'r', encoding='utf-8') as f:
        return f.read().strip()


def get_vision_event_sequence_prompt(lang: str | None = None) -> str:
    """Prompt für die Sequenz-Analyse eines Vorkommnisses (mehrere Keyframes
    in Zeitreihenfolge — Szene + was sich verändert). Genutzt vom Cluster-/
    Bulk-Describe. In ``prompts/{lang}/vision/vision_event_sequence.txt``."""
    if lang is None:
        lang = prompt_language()
    prompt_file = PROMPTS_DIR / lang / "vision" / "vision_event_sequence.txt"
    with open(prompt_file, 'r', encoding='utf-8') as f:
        return f.read().strip()


def get_vision_event_summary_prompt(lang: str | None = None) -> str:
    """Prompt für die Zusammenfassung eines ganzen Vorkommnisses am Burst-Ende
    (kurzer Ablauf ohne Bildnummern — die Bilder zeigt der Film). In
    ``prompts/{lang}/vision/vision_event_summary.txt``."""
    if lang is None:
        lang = prompt_language()
    prompt_file = PROMPTS_DIR / lang / "vision" / "vision_event_summary.txt"
    with open(prompt_file, 'r', encoding='utf-8') as f:
        return f.read().strip()
