"""The prompts of the camera side: the context blocks of every camera description (stamp, infrared, known persons,
head count) and the prompts of the live description and of the analysis of stored events.

The files lie in the plugin's ``prompts/<lang>/camera/`` (apart from the tool fragments in ``prompts/<lang>/``, which
``load_plugin_instructions`` reads); the image agent's prompts of the core stay in ``prompts/<lang>/vision/``.
"""

from ....lib.prompt_loader import prompt_language
from .config import PLUGIN_DIR


def _camera_prompt(name: str, lang: str | None) -> str:
    """``prompts/<lang>/camera/<name>.txt`` of the plugin, stripped; ``lang`` None: the turn's prompt language."""
    path = PLUGIN_DIR / "prompts" / (lang or prompt_language()) / "camera" / f"{name}.txt"
    return path.read_text(encoding="utf-8").strip()


def get_vision_stamp_context_prompt(lang: str | None = None) -> str:
    """Kontext-Baustein für jede Vigilantia-Beschreibung: die Bilder tragen den eingebrannten Zeitstempel (Ort,
    Linse, Zeit) unten links; ohne den Hinweis liest das VLM ihn als Schild in der Szene vor.
    In ``camera/vision_stamp_context.txt``."""
    return _camera_prompt("vision_stamp_context", lang)


def get_vision_ir_context_prompt(lang: str | None = None) -> str:
    """Kontext-Baustein für Infrarot-/Graustufen-Aufnahmen: verhindert, dass
    das VLM IR-Helligkeiten als reale Farben beschreibt ("helles T-Shirt").
    In ``camera/vision_ir_context.txt``."""
    return _camera_prompt("vision_ir_context", lang)


def get_vision_identity_context_prompt(
    names: list[str], lang: str | None = None
) -> str:
    """Identitäts-Kontext für VLM-Beschreibungen: die sicher erkannten
    Personen als Fakt voranstellen, damit das VLM sie beim Namen nennt.
    SSoT für Alert-Beschreibung UND Live-Teleprompter. In
    ``camera/vision_identity_context.txt`` ({names})."""
    return _camera_prompt("vision_identity_context", lang).replace("{names}", ", ".join(names))


def get_vision_headcount_context_prompt(
    count: int, lang: str | None = None
) -> str:
    """Personenzahl-Kontext für VLM-Beschreibungen: die von YOLO gezählten
    Personen als Fakt mitgeben, damit das VLM auch verdeckte/abgewandte
    Personen im Hintergrund beschreibt statt nur die vorderste. In
    ``camera/vision_headcount_context.txt`` ({count})."""
    return _camera_prompt("vision_headcount_context", lang).replace("{count}", str(count))


def get_vision_continuous_prompt(lang: str | None = None) -> str:
    """Prompt für die Dauer-Beschreibung des Live-Teleprompters. In
    ``camera/vision_continuous.txt``."""
    return _camera_prompt("vision_continuous", lang)


def get_vision_event_single_prompt(lang: str | None = None) -> str:
    """Prompt für die Einzelbild-Analyse eines gespeicherten Vision-Events
    (Casus-Button). In ``camera/vision_event_single.txt``."""
    return _camera_prompt("vision_event_single", lang)


def get_vision_event_sequence_prompt(lang: str | None = None) -> str:
    """Prompt für die Sequenz-Analyse eines Vorkommnisses (mehrere Keyframes
    in Zeitreihenfolge — Szene + was sich verändert). Genutzt vom Cluster-/
    Bulk-Describe. In ``camera/vision_event_sequence.txt``."""
    return _camera_prompt("vision_event_sequence", lang)


def get_vision_event_summary_prompt(lang: str | None = None) -> str:
    """Prompt für die Zusammenfassung eines ganzen Vorkommnisses am Burst-Ende
    (kurzer Ablauf ohne Bildnummern — die Bilder zeigt der Film). In
    ``camera/vision_event_summary.txt``."""
    return _camera_prompt("vision_event_summary", lang)
