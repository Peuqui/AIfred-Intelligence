"""Nachträgliches Gesichts-Lernen aus gespeicherten Vision-Events.

Der Live-Pfad (Popup ``+ taggen``) hat das InsightFace-Embedding direkt aus
dem SSE-Event — für die Chronik liegt es im Store: das Embedding, das beim
Erkennen entstand, wird zu jedem Gesichts-Ereignis gespeichert
(``VisionStore.get_event_embedding``). Dieser Helper hängt es der Person an
und setzt die Event-Zuordnung; ein Bild wird dafür nicht mehr gebraucht.

Genutzt vom Personarium („Unzugeordnete Gesichter" → Zuordnen + Lernen).
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np

from ....lib.user_error import Invalid, Missing
from .config import PLUGIN_DIR, VISION_EMBEDDING_DUPLICATE_SIM

logger = logging.getLogger(__name__)


def _stored_embedding(store: Any, event_id: int) -> np.ndarray:
    """Das beim Erkennen gespeicherte Embedding des Ereignisses; ohne eins
    (Ereignis aus der Zeit davor) gibt es nichts zu lernen."""
    embedding: np.ndarray | None = store.get_event_embedding(event_id)
    if embedding is None:
        raise Invalid("face_embedding_missing", catalog=PLUGIN_DIR, event=event_id)
    return embedding


def _shared_recognizer() -> Any:
    """Recognizer über den Watcher beziehen (SSOT: Schwellen aus den
    Plugin-Settings + geteilter Embedding-Cache mit Epoch-Reload)."""
    from .vision_watcher import get_default_watcher
    return get_default_watcher().detection.face_recognizer


def _match_and_assign(
    store: Any,
    events: list[dict[str, Any]],
    recognizer: Any,
    *,
    require_face_id: int | None = None,
) -> dict[str, int]:
    """Gemeinsamer Kern von Cluster-Sweep und manuellem Re-Match: die
    gespeicherten Embeddings der Events gegen die Embedding-DB matchen,
    SICHERE Treffer zuordnen (nur Event → Person, KEIN neues Embedding — Lernen bleibt
    eine bewusste Nutzer-Entscheidung). ``require_face_id`` beschränkt
    auf Treffer genau dieser Person (Sweep). Returnt ``{name: count}``
    der zugeordneten Events."""
    resolved: dict[str, int] = {}
    for ev in events:
        try:
            embedding = _stored_embedding(store, int(ev["id"]))
        except Invalid:
            logger.warning("event %s has no stored embedding, not re-matched", ev["id"])
            continue
        match = recognizer.match(embedding)
        if match.confidence_band != "known":
            continue
        if require_face_id is not None and int(match.face_id) != require_face_id:
            continue
        store.set_event_face_id(int(ev["id"]), int(match.face_id))
        # Auch der sichere Re-Match hakt die Aufnahme ab — sonst käme ein
        # face_unsure-Event im Nachtag-Grid endlos wieder hoch (dort zählt
        # der event_type, nicht die inzwischen gesetzte face_id).
        store.confirm_event_identity(int(ev["id"]))
        resolved[match.name or "?"] = resolved.get(match.name or "?", 0) + 1
    return resolved


def _resolve_cluster_siblings(
    store: Any, cluster_id: str, *, exclude_id: int, face_id: int,
) -> int:
    """Nach einem manuellen Enroll die übrigen unzugeordneten Gesichts-
    Events DESSELBEN Vorkommnisses gegen die (frisch erweiterte)
    Embedding-DB matchen und bei sicherem Treffer derselben Person
    zuordnen. Fremde/unsichere Gesichter bleiben bewusst unzugeordnet
    (zweiter Besucher im selben Vorkommnis!). Returnt die Anzahl
    aufgelöster Geschwister-Events."""
    siblings = store.list_untagged_face_events(cluster_id, exclude_id=exclude_id)
    if not siblings:
        return 0
    resolved = _match_and_assign(
        store, siblings, _shared_recognizer(),
        require_face_id=face_id,
    )
    return sum(resolved.values())


def rematch_untagged_faces() -> dict[str, Any]:
    """Manueller Re-Match (Personarium-Button): die Ereignisse hinter allen offenen Karten
    (``personarium.open_faces``: unbekannte und unsicher erkannte, nicht verworfen, nicht bestätigt) erneut
    gegen die aktuelle Embedding-DB erkennen und sichere Treffer zuordnen — ohne neue Embeddings. Die
    Bilanz passt damit zu den Karten, die die Seite zeigt. Sinnvoll, nachdem der Nutzer die guten Crops
    gelernt hat: der Rest desselben Besuchers wird abgehakt, übrig bleibt nur echt Unbekanntes/Unbrauchbares.

    Returnt ``{"checked": int, "resolved": int, "by_name": {name: n}}``.
    """
    from .personarium import open_faces
    from .vision_store import VisionStore

    store = VisionStore()
    found = [store.get_event(event_id) for card in open_faces() for event_id in card.member_ids]
    events = [event for event in found if event is not None]  # one deleted meanwhile (another page) is gone
    if not events:
        return {"checked": 0, "resolved": 0, "by_name": {}}
    by_name = _match_and_assign(
        store, events, _shared_recognizer(),
    )
    resolved = sum(by_name.values())
    logger.info(
        "rematch_untagged_faces: %d/%d resolved (%s)",
        resolved, len(events), by_name,
    )
    return {"checked": len(events), "resolved": resolved, "by_name": by_name}


def confirm_group_events(event_ids: list[int], face_id: int) -> None:
    """Events, die hinter derselben Personarium-Karte stehen (gleiche Crop-
    Datei), der Person zuordnen und als geklärt markieren. Es entsteht kein
    weiteres Embedding — die Karte zeigt dasselbe Bild."""
    from .vision_store import VisionStore

    store = VisionStore()
    for event_id in event_ids:
        store.set_event_face_id(int(event_id), int(face_id))
        store.confirm_event_identity(int(event_id))


def enroll_face_from_event(
    event_id: int,
    *,
    face_id: int | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """Gesicht eines gespeicherten Events einer Person zuordnen UND als
    Embedding lernen.

    Entweder ``face_id`` (bestehende Person) oder ``name`` (bestehende oder
    neue Person — Name-Dedup wie beim Popup-Enroll) angeben.

    Ablauf: gespeichertes Embedding des Ereignisses → ``add_embedding`` +
    ``set_event_face_id`` + Recognizer-Invalidierung.

    Ist der Person schon ein Embedding mit Ähnlichkeit ≥
    ``VISION_EMBEDDING_DUPLICATE_SIM`` bekannt, wird die Aufnahme nur
    zugeordnet, nicht neu gelernt (``embedding_skipped``).

    Returnt ``{face_id, name, is_new, quality, siblings_resolved,
    embedding_skipped, similarity}``. Wirft ``Missing`` bei unbekanntem Event und
    ``Invalid``, wenn zum Event kein Embedding gespeichert ist.
    """
    from .vision_filters.face_recognize import bump_enrollment_epoch
    from .vision_store import VisionStore

    if (face_id is None) == (name is None):
        raise ValueError("exactly one of face_id / name required")

    store = VisionStore()
    event = store.get_event(int(event_id))
    if not event:
        raise Missing("no_event", catalog=PLUGIN_DIR, event=event_id)
    cls = dict(event.get("classification") or {})

    embedding = _stored_embedding(store, int(event_id))

    is_new = False
    if face_id is None:
        assert name is not None
        clean = name.strip()
        if not clean:
            raise Invalid("person_needs_name", catalog=PLUGIN_DIR)
        is_new = store.get_face_by_name(clean) is None
        face_id = store.get_or_create_face(clean, enrolled_by="personarium")
        resolved_name = clean
    else:
        rec = store.get_face_by_id(int(face_id))
        if not rec:
            raise Invalid("no_person", catalog=PLUGIN_DIR, person=face_id)
        resolved_name = str(rec.get("name") or "")

    # Ein fast gleiches Embedding bringt nichts Neues und gewichtet nur diese
    # Pose stärker — die Aufnahme wird trotzdem zugeordnet und abgehakt.
    similarity = store.max_embedding_similarity(int(face_id), embedding)
    embedding_skipped = similarity >= VISION_EMBEDDING_DUPLICATE_SIM
    if not embedding_skipped:
        store.add_embedding(
            int(face_id), embedding,
            quality_score=float(cls["detection_score"]),
            crop_url=str(cls.get("crop_url") or ""),
        )
    store.set_event_face_id(int(event_id), int(face_id))
    # Menschliche Bestätigung festhalten: bei face_unsure-Aufnahmen ist die
    # face_id schon vorher gesetzt (Kandidat der Erkennung), „erledigt"
    # wäre daran also nicht ablesbar — die Aufnahme käme im Nachtag-Grid
    # immer wieder hoch.
    store.confirm_event_identity(int(event_id))
    # Lebende Recognizer informieren — nächstes Frame erkennt die Person.
    bump_enrollment_epoch()

    # Geschwister-Events desselben Vorkommnisses gleich mit auflösen —
    # sonst taucht der Cluster im Personarium mit dem nächstbesten Crop
    # sofort wieder als „unzugeordnet" auf.
    siblings_resolved = 0
    cluster_id = str(event.get("cluster_id") or "")
    if cluster_id:
        siblings_resolved = _resolve_cluster_siblings(
            store, cluster_id,
            exclude_id=int(event_id), face_id=int(face_id),
        )

    logger.info(
        "enrolled face from event %d → face_id=%d name=%s (is_new=%s, "
        "siblings_resolved=%d)",
        event_id, face_id, resolved_name, is_new, siblings_resolved,
    )
    return {
        "face_id": int(face_id),
        "name": resolved_name,
        "is_new": is_new,
        "quality": float(cls["detection_score"]),
        "siblings_resolved": siblings_resolved,
        "embedding_skipped": embedding_skipped,
        "similarity": similarity,
    }
