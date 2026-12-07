"""The settings of the Portal form (``config.SETTINGS`` and the fields of the visit conversation): which fields the
form has with which defaults and bounds, how an empty field and a value are read, and that a value outside its bounds
is refused when the form is saved. What each value does is tested where it works: the announcement in
``test_portal_channel.py``, the connection in ``test_portal_backchannel.py``, the listening in
``test_portal_listening.py``."""

import asyncio

import pytest
from fake_portal_microphone import use_setting

from aifred.lib import agent_config, plugin_admin
from aifred.lib import config as core_config
from aifred.lib.credential_broker import broker
from aifred.lib.plugin_base import NumberRange
from aifred.lib.user_error import Invalid
from aifred.plugins.channels.portal_channel import PortalChannel, config
from aifred.plugins.channels.portal_channel.utterances import DetectorSettings

# The form, field by field: environment key, default, bounds (minimum, maximum, whole numbers only) and the group whose fields
# stand in one row. The order is the form's order of the number fields: the microphone path, then the visit's numbers.
FIELDS = [
    ("PORTAL_LEAD_SILENCE_MS", "500", NumberRange(0, 5000, integer=True), "announcement"),
    ("PORTAL_TAIL_SILENCE_MS", "500", NumberRange(0, 5000, integer=True), "announcement"),
    ("PORTAL_START_DB", "12", NumberRange(1, 60), "start"),
    ("PORTAL_START_MIN_MS", "200", NumberRange(20, 2000, integer=True), "start"),
    ("PORTAL_END_SILENCE_MS", "3000", NumberRange(20, 30000, integer=True), "end"),
    ("PORTAL_END_DB", "6", NumberRange(1, 40), "end"),
    ("PORTAL_UTTERANCE_LEAD_MS", "300", NumberRange(20, 5000, integer=True), "utterance"),
    ("PORTAL_UTTERANCE_MAX_S", "30", NumberRange(1, 600), "utterance"),
    ("PORTAL_ECHO_TAIL_MS", "800", NumberRange(0, 5000, integer=True), ""),
    ("PORTAL_NOISE_WINDOW_S", "5", NumberRange(2, 60), "noise"),
    ("PORTAL_NOISE_PERCENT", "20", NumberRange(1, 99, integer=True), "noise"),
    ("PORTAL_NOISE_WARMUP_S", "1", NumberRange(0.1, 2), "noise"),
    ("PORTAL_SMOOTHING_MS", "100", NumberRange(20, 1000, integer=True), "noise"),
    ("PORTAL_MIC_TIMEOUT_S", "10", NumberRange(1, 120), "timeouts"),
    ("PORTAL_CONNECT_TIMEOUT_S", "10", NumberRange(1, 120), "timeouts"),
    ("PORTAL_STRANGER_FROM_HOUR", "7", NumberRange(0, 23, integer=True), "strangers"),
    ("PORTAL_STRANGER_TO_HOUR", "22", NumberRange(0, 23, integer=True), "strangers"),
    ("PORTAL_VISIT_PAUSE_S", "180", NumberRange(0, 3600), "visit"),
    ("PORTAL_VISIT_MAX_SENTENCES", "5", NumberRange(1, 20, integer=True), "visit"),
    ("PORTAL_VISIT_MAX_DURATION_S", "180", NumberRange(10, 1800), "visit"),
    ("PORTAL_VISIT_ANSWER_WAIT_S", "10", NumberRange(2, 60), "visit"),
    ("PORTAL_VISIT_RETENTION_DAYS", format(core_config.SESSION_TRASH_RETENTION_DAYS, "g"), NumberRange(1, 3650, integer=True), ""),
    ("PORTAL_INWARD_FROM_HOUR", "7", NumberRange(0, 23, integer=True), "inward"),
    ("PORTAL_INWARD_TO_HOUR", "22", NumberRange(0, 23, integer=True), "inward"),
]

# Before the numbers the form has the language and the three tones (choices, no numbers); between them stand the visit
# conversation's switch, the switch for the answer after a recording, the agent and the three spoken texts (no numbers
# either).
CHOICES = ["PORTAL_LANGUAGE", "PORTAL_START_TONE", "PORTAL_END_TONE", "PORTAL_HEARD_TONE"]
CONVERSATION = [
    "PORTAL_VISIT_ENABLED", "PORTAL_REPLY_LISTEN", "PORTAL_VISIT_AGENT",
    "PORTAL_GREETING_KNOWN", "PORTAL_GREETING_STRANGER", "PORTAL_FAREWELL",
]

# The whole form in its order: the language, the tones, the microphone path's numbers, the visit's switch, the answer's
# switch, the agent of the visit, its numbers, the spoken texts, the days the visits are kept and the hours of the
# delivery inward.
FORM_ORDER = [
    *CHOICES,
    *(key for key, *_ in FIELDS[:15]),
    *CONVERSATION[:3],
    *(key for key, *_ in FIELDS[15:21]),
    *CONVERSATION[3:],
    *(key for key, *_ in FIELDS[21:]),
]


def test_the_form_has_exactly_these_fields_in_this_order() -> None:
    fields = PortalChannel().credential_fields
    assert [field.env_key for field in fields] == FORM_ORDER
    assert all(field.number is None and field.options for field in fields[:len(CHOICES)])
    assert not any(field.is_secret or field.is_password for field in fields)       # settings.json, not the .env


def test_the_settings_of_the_list_are_the_number_fields_of_the_form_in_the_same_order() -> None:
    numbers = [field for field in PortalChannel().credential_fields if field.number is not None]
    assert [(definition.env_key, definition.default_text) for definition in config.SETTINGS] == [(key, default) for key, default, _, _ in FIELDS]
    assert [definition.env_key for definition in config.SETTINGS] == [field.env_key for field in numbers]


def test_a_group_stands_in_one_row_so_its_fields_are_neighbours() -> None:
    groups = [field.group for field in PortalChannel().credential_fields if field.group]
    assert [group for index, group in enumerate(groups) if index == 0 or group != groups[index - 1]] == list(dict.fromkeys(groups))


# The text a label ends with, per unit and language (a count has none).
UNIT_TEXT = {
    "ms": {"de": "ms", "en": "ms"}, "s": {"de": "s", "en": "s"}, "dB": {"de": "dB", "en": "dB"}, "%": {"de": "%", "en": "%"},
    "hour": {"de": "Uhr", "en": "hour of day"}, "day": {"de": "Tage", "en": "days"}, "count": {"de": "", "en": ""},
}


@pytest.mark.parametrize("lang", ["de", "en"])
def test_every_field_has_its_text_with_the_unit_and_an_explanation_in_both_languages(
    lang: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Agent:
        def __init__(self, display_name: str, tools: list[str]) -> None:
            self.display_name = display_name
            self.tools = tools           # the field offers the agents without tools, whatever agents.json holds

    monkeypatch.setattr(agent_config, "selectable_agents",
                        lambda: {"aifred": _Agent("AIfred", []), "hausbote": _Agent("Hausbote", [])})
    shown = plugin_admin.form("portal", lang).fields
    by_key = {field.key: field for field in shown}
    assert len(shown) == len(FIELDS) + len(CHOICES) + len(CONVERSATION)
    for field in shown[len(CHOICES):]:
        assert field.label != field.key, (lang, field.key)
        # the explanation is text (the form's light bulb shows it under the field), not a tooltip (on a phone there is no mouse-over)
        assert len(field.hint) > 40 and "portal_cred" not in field.hint, (lang, field.key)
    for definition in config.SETTINGS:
        field = by_key[definition.env_key]
        suffix = UNIT_TEXT[definition.unit][lang]
        assert field.label.endswith(f"({suffix})") if suffix else "(" not in field.label, (lang, field.label)
    switch, agent = by_key["PORTAL_VISIT_ENABLED"], by_key["PORTAL_VISIT_AGENT"]
    assert [(value, label) for value, label in switch.options] == [
        ("off", "Aus" if lang == "de" else "Off"), ("on", "An" if lang == "de" else "On"),
    ]
    assert agent.options and all(label for _value, label in agent.options)         # the switched-on agents, by name
    for key, reader in ((config.GREETING_KNOWN, config.greeting_known), (config.GREETING_STRANGER, config.greeting_stranger), (config.FAREWELL, config.farewell)):
        field = by_key[broker.get_env_key(config.SERVICE, key)]
        assert field.placeholder == reader()                                       # the placeholder shows the default


@pytest.mark.parametrize("definition", config.SETTINGS, ids=lambda definition: definition.key)
def test_an_empty_field_is_the_default(definition: config.Setting, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(definition.env_key, raising=False)
    assert config.setting(definition.key) == definition.default
    monkeypatch.setenv(definition.env_key, "")                # what the form saves for an empty field
    assert config.setting(definition.key) == definition.default


def test_a_value_is_read_in_the_unit_of_its_field_and_durations_are_converted_in_one_place(monkeypatch: pytest.MonkeyPatch) -> None:
    use_setting(monkeypatch, config.LEAD_SILENCE_MS, 750)
    use_setting(monkeypatch, config.UTTERANCE_MAX_S, 12.5)
    use_setting(monkeypatch, config.START_DB, 9)
    assert config.setting(config.LEAD_SILENCE_MS) == 750 and config.setting_seconds(config.LEAD_SILENCE_MS) == 0.75
    assert config.setting(config.UTTERANCE_MAX_S) == 12.5 and config.setting_seconds(config.UTTERANCE_MAX_S) == 12.5
    with pytest.raises(ValueError, match="not a duration"):
        config.setting_seconds(config.START_DB)
    with pytest.raises(ValueError, match="not a duration"):
        config.setting_seconds(config.STRANGER_FROM_HOUR)          # an hour of the day is no duration
    with pytest.raises(ValueError, match="not a duration"):
        config.setting_seconds(config.VISIT_MAX_SENTENCES)         # a count is no duration
    assert broker.get_env_key(config.SERVICE, config.LEAD_SILENCE_MS) == "PORTAL_LEAD_SILENCE_MS"


# ---- the visit conversation: the switch, the agent, the spoken texts ----------------------------------------------


def test_the_visit_switch_is_off_by_default_and_the_form_offers_off_and_on(monkeypatch: pytest.MonkeyPatch) -> None:
    field = next(field for field in PortalChannel().credential_fields if field.env_key == "PORTAL_VISIT_ENABLED")
    assert [(value, label) for value, label in field.options or []] == [("off", "portal_visit_off"), ("on", "portal_visit_on")]
    assert field.default == "off" and field.number is None
    monkeypatch.delenv(field.env_key, raising=False)
    assert config.visit_enabled() is False
    monkeypatch.setenv(field.env_key, "on")
    assert config.visit_enabled() is True
    monkeypatch.setenv(field.env_key, "")                # what the form saves for an empty field
    assert config.visit_enabled() is False


def test_the_agent_field_offers_only_the_agents_without_tools_and_defaults_to_the_door_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Agent:
        def __init__(self, display_name: str, tools: list[str]) -> None:
            self.display_name = display_name
            self.tools = tools

    monkeypatch.setattr(agent_config, "selectable_agents", lambda: {
        "aifred": _Agent("AIfred", []), "hausbote": _Agent("Hausbote", []), "codine": _Agent("Codine", ["write_file"]),
    })
    field = next(field for field in PortalChannel().credential_fields if field.env_key == "PORTAL_VISIT_AGENT")
    assert field.options == [("aifred", "AIfred"), ("hausbote", "Hausbote")] and field.default == "tuerdienst"
    monkeypatch.delenv(field.env_key, raising=False)
    assert config.visit_agent() == "tuerdienst"
    monkeypatch.setenv(field.env_key, "hausbote")
    assert config.visit_agent() == "hausbote"


def test_the_spoken_texts_left_empty_are_the_defaults_in_the_language_the_door_speaks(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (config.GREETING_KNOWN, config.GREETING_STRANGER, config.FAREWELL):
        monkeypatch.delenv(broker.get_env_key(config.SERVICE, key), raising=False)
    monkeypatch.setenv("PORTAL_LANGUAGE", "de")
    assert "{name}" in config.greeting_known() and "Butler AIfred" in config.greeting_known()
    assert "Butler AIfred" in config.greeting_stranger() and "{name}" not in config.greeting_stranger()
    assert "Auf Wiedersehen" in config.farewell()
    monkeypatch.setenv("PORTAL_LANGUAGE", "en")
    assert "{name}" in config.greeting_known() and "butler" in config.greeting_known()
    assert "butler" in config.greeting_stranger() and "{name}" not in config.greeting_stranger()
    assert "Goodbye" in config.farewell()


def test_a_spoken_text_set_in_the_form_is_read_as_it_is_with_its_placeholder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(broker.get_env_key(config.SERVICE, config.GREETING_KNOWN), "Hallo {name}!")
    assert config.greeting_known() == "Hallo {name}!"


def test_the_visits_are_kept_as_long_as_the_core_keeps_a_deleted_session_by_default() -> None:
    definition = next(definition for definition in config.SETTINGS if definition.key == config.VISIT_RETENTION_DAYS)
    assert definition.default == core_config.SESSION_TRASH_RETENTION_DAYS


def test_the_detector_gets_the_values_of_the_form_in_the_units_it_counts_in(monkeypatch: pytest.MonkeyPatch) -> None:
    assert DetectorSettings.from_form() == DetectorSettings(
        start_db=12.0, start_min_s=0.2, end_db=6.0, end_silence_s=3.0, lead_s=0.3, max_s=30.0,
        noise_window_s=5.0, noise_quantile=0.2, noise_warmup_s=1.0, smoothing_s=0.1,
    )
    for key, value in ((config.START_DB, 9), (config.START_MIN_MS, 100), (config.END_DB, 4), (config.END_SILENCE_MS, 1500),
                       (config.UTTERANCE_LEAD_MS, 200), (config.UTTERANCE_MAX_S, 12), (config.NOISE_WINDOW_S, 8),
                       (config.NOISE_PERCENT, 35), (config.NOISE_WARMUP_S, 0.5), (config.SMOOTHING_MS, 60)):
        use_setting(monkeypatch, key, value)
    assert DetectorSettings.from_form() == DetectorSettings(
        start_db=9.0, start_min_s=0.1, end_db=4.0, end_silence_s=1.5, lead_s=0.2, max_s=12.0,
        noise_window_s=8.0, noise_quantile=0.35, noise_warmup_s=0.5, smoothing_s=0.06,
    )


def test_the_warm_up_always_fits_into_the_window_of_the_background() -> None:
    window = next(definition for definition in config.SETTINGS if definition.key == config.NOISE_WINDOW_S)
    warmup = next(definition for definition in config.SETTINGS if definition.key == config.NOISE_WARMUP_S)
    assert warmup.number.maximum is not None and warmup.number.maximum <= window.number.minimum


def refusals() -> list[tuple[str, str]]:
    cases = []
    for key, _default, bounds, _group in FIELDS:
        cases.append((key, str(bounds.minimum - 1 if bounds.minimum >= 1 else -1)))          # below the minimum
        if bounds.maximum is not None:
            cases.append((key, str(bounds.maximum + 1)))                                        # above the maximum
        if bounds.integer:
            cases.append((key, "12.5"))                                                         # a whole number only
        cases.append((key, "bald"))                                                             # no number at all
    return cases


@pytest.mark.parametrize(("field", "value"), refusals())
def test_a_value_outside_its_bounds_is_refused_naming_the_value_before_anything_is_written(field: str, value: str) -> None:
    with pytest.raises(Invalid) as refused:
        asyncio.run(plugin_admin.save_form("portal", {field: value}))
    assert value in refused.value.message("de") and value in refused.value.message("en")


def test_the_bounds_themselves_and_an_empty_field_are_accepted() -> None:
    by_key = {field.env_key: field for field in PortalChannel().credential_fields}
    for key, _default, bounds, _group in FIELDS:
        edges = ["", format(bounds.minimum, "g"), *([format(bounds.maximum, "g")] if bounds.maximum is not None else [])]
        for value in edges:
            plugin_admin._check_number(by_key[key], key, value)       # raises Invalid when refused
