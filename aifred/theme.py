"""
Dark Theme Configuration for AIfred Intelligence (Gradio-Style)

COLORS ist die einzige Quelle aller Kern-Farben. Python liest sie als ``COLORS["name"]``,
CSS/JS/HTML als ``var(--aifred-name)`` (``css_variables()`` erzeugt die Variablen).
Eine neue Farbe des Kerns gehört hierher, nie als Hex-Wert in den Code. Ein Plugin bringt seine
eigenen Farben in seinem Ordner mit (``theme.json``, als ``--<plugin>-<name>``,
``plugin_registry.plugin_theme_css``).
"""

# Hybrid Dark Theme - GitHub Professional + Matrix Debug Console
# Delegation to a sub-agent: the task goes out to the right, the report comes
# back to the left. Drawn in COLORS["primary"] wherever it appears (bubble
# transcript title, debug console), so core renders it without knowing the plugin.
DELEGATION_ICON = "⇄"

COLORS = {
    # === FLÄCHEN (3 Stufen: Seite < Karte/Panel/Popup < Eingabe/erhöht) ===
    "page_bg": "#0d1117",        # Seite, Debug-Konsole (darkest)
    "card_bg": "#161b22",        # Karten, Chat-Bubble der KI, Popups, eingelassene Flächen
    "input_bg": "#21262d",       # Eingaben, User-Bubble, erhöhte Flächen (Zeilen, Pillen)
    "collapsible_bg": "#262c35",  # Aufklappbereich in einer Antwort (Denkprozess, Quellen): deutlich heller als die Bubble
    "media_bg": "#000000",       # Hinter Bildern, Videos und Frames
    "backdrop": "rgba(0, 0, 0, 0.85)",  # Abdunkelung hinter einem Dialog über dem Bild (Zuschnitt)

    # === RAHMEN ===
    "border": "#30363d",         # Normaler Rahmen (subtle but visible)
    "border_light": "#484f58",   # Hellerer Rahmen, Popup-Rahmen

    # === TEXT (4 Stufen, alle ≥ 4,1:1 auf input_bg) ===
    "text_primary": "#e6edf3",   # Haupttext (almost white), Tipp-Text
    "answer_text": "#d9dee4",   # Antworten der Agenten: eine Spur dunkler als text_primary (Peuqui 09.11.2026)
    "text_soft": "#cccccc",      # Fließtext in Listen und Editoren
    "text_secondary": "#aaaaaa",  # Beschriftungen, Hinweise (7:1 auf card_bg)
    "text_muted": "#7d8590",     # Gedämpft: inaktiv, Nebensächliches (4,6:1 auf card_bg)
    "text_on_accent": "#ffffff",  # Text auf farbigen Flächen (Buttons, Badges)

    # === AKZENTE ===
    "primary": "#e67700",        # AIfred-Orange (Marke, Schalter, Hervorhebung)
    "primary_hover": "#ff9500",  # Brighter orange on hover
    "primary_active": "#cc6a00",  # Darker on click
    "primary_bg": "rgba(230, 119, 0, 0.15)",  # Semi-transparent orange background (15% opacity)
    "accent_blue": "#58a6ff",    # Links, Info
    "accent_cyan": "#56d4dd",    # Sekundärer Info-Akzent (Quellen, Audio)
    "accent_purple": "#a371f7",  # Sonderfälle (Vision/Tools)
    "accent_success": "#3fb950", # Erfolg, aktiv
    "accent_warning": "#d29922", # Warnung, gedämpftes Gold
    "accent_gold": "#FFD700",    # Glühbirnen und Überschriften der Hilfe-Texte
    "accent_amber": "#FFA500",   # Speed-/Aktiv-Markierung
    # Farben der alten Reflex-Oberfläche (Radix Themes 3.2.1, dunkel): Orange (accent-9) und helles Grau (gray-a11)
    "radix_solid_orange": "#f76b15",
    "radix_soft_gray_text": "#ffffffaf",
    # Buttons and icons as on the Reflex page (Radix Themes 3, dark; Peuqui 14.11.2026: proposal A): the "soft" variant
    # (no rim, a faint tint, the text in the colour's step 11) and every icon in the colour of what it means
    # (frontend/src/assets/controls.css). Step 11 of each Radix scale is its readable text colour.
    "button_soft_bg": "rgba(255, 255, 255, 0.07)",        # gray-a3
    "button_soft_bg_hover": "rgba(255, 255, 255, 0.11)",  # gray-a4
    "button_primary_bg": "rgba(247, 107, 21, 0.16)",      # orange-a3
    "button_danger_bg": "rgba(255, 23, 63, 0.14)",        # red-a3
    "radix_orange_text": "#ffa057",   # orange-11: main actions, editing
    "radix_red_text": "#ff6369",      # red-10: deleting, stopping
    "radix_amber_text": "#ffca16",    # amber-11: warning triangle, incognito hat (a bright yellow; not accent_amber)
    "radix_teal_text": "#0bd8b6",     # teal-11: reloading, switching on and off
    "radix_green_text": "#3dd68c",    # green-11: adding, confirmed
    "radix_blue_text": "#70b8ff",     # blue-11: moving data (download, upload, links)
    "radix_yellow_text": "#f5d90a",   # yellow-11: files and documents
    "radix_violet_text": "#baa7ff",   # violet-11: memory, knowledge, the models
    "radix_cyan_text": "#4ccce6",     # cyan-11: audio, pictures, video
    "icon_neutral": "#c9b8a6",        # navigation and settings: a warm grey, never white
    "icon_off": "#a35829",            # a switched-off icon (crossed out): the AIfred orange, muted (orange-8), not grey
    "gpu_mark_text": "#fcd34d",  # GPU-Etikett am Mikrofon: Schrift (amber-300, wie in Agent-Orc)
    "gpu_mark_border": "#f59e0b",  # GPU-Etikett am Mikrofon: Rand (amber-500, wie in Agent-Orc)
    "danger": "#ef1c3f",         # Fehler, Löschen (Karminrot wie Agent-Orc; 4,0:1 auf card_bg)
    "user_name": "#ea5f50",      # Name des Users im Chat (Rotorange, bewusst nicht danger; 4,5:1 auf input_bg)
    # The chat history's own panel (between page_bg and card_bg, as the Reflex page's "Chat History" box)
    "chat_panel_bg": "#11161d",
    # Every agent's bubble neutral as on the Reflex page (card_bg, a faint light rim); its own colour (agents.json
    # "color") only as a stripe at the left and in its name.
    "agent_bubble_border": "rgba(255, 255, 255, 0.1)",

    # === WARNUNGS-FLÄCHEN (braun, 3 Stufen: Grund, Schalter, Hover) ===
    "warning_bg": "#2d1f00",
    "warning_bg_mid": "#3d2a00",
    "warning_bg_hover": "#4d3500",

    # === DEBUG CONSOLE (Matrix/Hacker Terminal) ===
    "debug_text": "#00ff41",     # Matrix neon green
    "debug_border": "#1a4d1a",   # Dark green (subtle)
    "debug_accent": "#00aa00",   # Medium green (for header)
}


def _mix(name: str, percent: int, other: str | None = None) -> str:
    """``percent`` of the colour ``name``, the rest ``other`` or see-through: CSS's ``color-mix(in srgb, …)``,
    worked out here because browsers before Chrome 111 drop it (the Android 6 tablet)."""
    def channels(key: str) -> tuple[int, int, int]:
        value = COLORS[key].lstrip("#")
        return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)

    if other is None:
        red, green, blue = channels(name)
        return f"rgba({red}, {green}, {blue}, {percent / 100:g})"
    mixed = (round(a * percent / 100 + b * (100 - percent) / 100) for a, b in zip(channels(name), channels(other)))
    return "#" + "".join(f"{channel:02x}" for channel in mixed)


# The tints of the colours above (see _mix).
COLORS.update({
    "primary_tint": _mix("primary", 18),            # a switch that is on
    "primary_tint_strong": _mix("primary", 24),     # … under the mouse
    "primary_tint_border": _mix("primary", 55),
    "primary_glow": _mix("primary_hover", 70),      # the divider's glow
    "success_glow": _mix("accent_success", 70),     # … of the "read up to here" line
    "danger_tint": _mix("danger", 22),
    "danger_tint_strong": _mix("danger", 38),
    "warning_tint": _mix("accent_warning", 22),
    "warning_tint_strong": _mix("accent_warning", 38),
    "warning_notice_bg": _mix("accent_warning", 22, "page_bg"),
    "amber_tint_border": _mix("accent_amber", 45),
    "yellow_tint": _mix("radix_yellow_text", 25),
    "shadow": _mix("media_bg", 50),
    "wave_middle": _mix("accent_amber", 50, "primary_active"),
})


def css_variables() -> str:
    """``:root``-Block mit einer Variable je COLORS-Eintrag (``--aifred-text-primary``, …).

    Das Stylesheet der Oberfläche (/api/app/theme.css), JS und HTML-Seiten lesen die Farben ausschließlich über diese Variablen;
    geändert wird nur COLORS.
    """
    lines = (f"    --aifred-{name.replace('_', '-')}: {value};" for name, value in COLORS.items())
    return ":root {\n" + "\n".join(lines) + "\n}"


def fold_mark_css() -> str:
    """Das Aufklapp-Zeichen (``fold_mark.css``) für die Oberfläche (/api/app/theme.css) und den Chat-Export."""
    from pathlib import Path

    return Path(__file__).with_name("fold_mark.css").read_text(encoding="utf-8")
