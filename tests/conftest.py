import atexit
import os
import shutil
import tempfile
from pathlib import Path

# Before any aifred import: every test run gets its own data/ and never touches the checkout's.
# It starts with the files the repo tracks in data/, so tests see the repo's initial state.
_REPO_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="aifred-test-data-"))
for _tracked in ("agents.json", "user_mapping.json.example"):
    shutil.copy2(_REPO_DATA_DIR / _tracked, _TEST_DATA_DIR / _tracked)
os.environ["AIFRED_DATA_DIR"] = str(_TEST_DATA_DIR)
atexit.register(shutil.rmtree, _TEST_DATA_DIR, ignore_errors=True)

# Before any aifred import: pytest is a helper process, not the app. Without
# CLI mode the first log line of an imported aifred
# re-initialises data/logs/aifred_debug.log — every test run wiped the running
# service's live debug log (14.09.2026).
os.environ.setdefault("AIFRED_CLI_MODE", "1")

# Before any aifred import: the owner of sessions a channel opens. Read once at import (also as default
# arguments), and without it here the tests took the developer's .env (load_dotenv never overrides a set
# value); in a checkout without .env they failed (21.11.2026).
os.environ["MESSAGE_HUB_OWNER"] = "tester"

import pytest

@pytest.fixture(autouse=True, scope="session")
def _no_debug_log_file():
    """Tests dürfen nicht in die echte data/logs/aifred_debug.log schreiben.

    log_message() schreibt sonst Test-Output (room1, test-room, wohnzimmer,
    …) in die Produktions-Log-Datei. Für die Testdauer das Datei-Logging
    abschalten — Verhalten wird über Asserts geprüft, nicht über Log-Inhalt."""
    import aifred.lib.logging_utils as lu
    saved = lu.FILE_DEBUG_ENABLED
    lu.FILE_DEBUG_ENABLED = False
    yield
    lu.FILE_DEBUG_ENABLED = saved


@pytest.fixture(autouse=True, scope="session")
def _api_built_like_the_server():
    """Die API wird gebaut wie im Server (``build_api``): Sie hängt die Router ein, die die echte Registry meldet
    (``api/app.mount_plugin_routers``), einmal vor allen Tests. Ein Test, der die Registry durch Stellvertreter
    ersetzt, bekäme sonst deren Router oder gar keine."""
    from aifred.lib.api import build_api

    build_api()


@pytest.fixture(autouse=True)
def _own_settings_file(monkeypatch, tmp_path):
    """Jeder Test hat seine eigene settings.json: was ein Test global festhält (zuletzt gewählte Besetzung je
    Modus, lib/mode_lineups.py), erbt kein anderer."""
    from aifred.lib import settings

    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")


@pytest.fixture(autouse=True)
def _no_real_whisper_service(monkeypatch):
    """Tests dürfen den echten whisper-stt-Dienst weder abfragen noch den
    Container starten. Tests für den Client selbst überschreiben das gezielt."""
    from aifred.lib import stt_client

    def _no_container_start() -> tuple[bool, str]:
        raise AssertionError("Test darf den STT-Container nicht starten")

    # Port 9 (discard) — nichts antwortet, jede Anfrage scheitert sofort.
    blocked = stt_client.STTClient("http://127.0.0.1:9", "/nonexistent/docker-compose.yml")
    monkeypatch.setattr(blocked, "start_container", _no_container_start)
    monkeypatch.setattr(stt_client, "_default_client", blocked)


@pytest.fixture(autouse=True)
def _no_real_tts_service(monkeypatch):
    """Tests dürfen den echten TTS-Suite-Dienst nie treffen (ein start-Aufruf
    startete Container auf GPU 4). Der Default-Client zeigt auf eine tote
    Adresse: jeder Aufruf scheitert mit TTSSuiteUnreachable; systemctl läuft nie.
    (Der Client hat keine Schreibaufrufe mehr: AIfred schreibt nichts in die Suite.)
    Tests, die den Client brauchen, setzen einen eigenen mit MockTransport
    (oder ersetzen get_tts_client)."""
    from aifred.lib import tts_client
    from aifred.lib import tts_service

    def _no_systemctl() -> tuple[int, str]:
        raise AssertionError("Test darf den TTS-Dienst nicht per systemctl starten")

    monkeypatch.setattr(tts_client, "_default_client", tts_client.TTSClient("http://127.0.0.1:9"))
    monkeypatch.setattr(tts_client, "_systemctl_start", _no_systemctl)
    tts_service.reset_cache()
    yield
    tts_service.reset_cache()


@pytest.fixture(autouse=True)
def _no_real_gpu_orc(monkeypatch):
    """Tests dürfen den echten GPU-Orc nie fragen: ein /free gäbe STT- und
    TTS-Worker frei. Die Adresse ist eine tote (nicht leer: leer hieße „GPU-Orc
    aus“, und Tests liefen still ohne ihn); jeder Aufruf scheitert mit GpuOrcError.
    Tests, die GPU-Orc brauchen, setzen einen Fake (tests/fake_gpu_orc.py), dessen
    Server hier nach dem Test beendet wird."""
    from fake_gpu_orc import stop_fake_gpu_orcs

    from aifred.lib import gpu_orc_client

    monkeypatch.setattr(gpu_orc_client, "GPU_ORC_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(gpu_orc_client, "_default_client", gpu_orc_client.GpuOrcClient("http://127.0.0.1:9"))
    yield
    stop_fake_gpu_orcs()


@pytest.fixture(autouse=True)
def _no_real_remote_describers(monkeypatch):
    """Tests dürfen nie einen anderen Rechner fragen (VISION_REMOTE_HOSTS aus der .env der
    Produktion): keine Rechner. Tests, die etwas anderes brauchen, setzen ihr eigenes. Die
    Beschreiber-Liste steht in der eigenen settings.json jedes Tests (``_own_settings_file``)."""
    from aifred.lib import remote_describers

    monkeypatch.setattr(remote_describers, "VISION_REMOTE_HOSTS", "[]")


@pytest.fixture(autouse=True)
def _isolate_audit_db(tmp_path):
    """Tests dürfen nicht in die echte data/security/audit.db schreiben.

    ToolKit.execute_streaming() schreibt in seinem finally-Block IMMER eine
    Audit-Zeile — jeder Test, der ein Tool ausführt (test_tool_loop_breaker),
    legte so Dummy-Zeilen ({'content': 'A'}, {'a': 1, 'b': 2}) in die
    Produktiv-DB und verdrängte die echten Einträge aus der "Letzte 50"-
    Ansicht. Für die Testdauer auf tmp_path umbiegen."""
    import aifred.lib.security as sec
    saved_path = sec._audit_db_path
    saved_init = sec._audit_db_initialized
    sec._audit_db_path = tmp_path / "audit.db"
    sec._audit_db_initialized = False
    yield
    sec._audit_db_path = saved_path
    sec._audit_db_initialized = saved_init


@pytest.fixture(autouse=True)
def _reset_freeecho2_alert_state():
    """Modulglobalen Alert-Queue-State vor/nach jedem Test leeren.

    _alert_queues/_alert_workers/_playback_done halten asyncio.Queue- und
    Event-Objekte, die an den Loop gebunden sind, in dem sie zuerst benutzt
    wurden. Ohne Reset lebt ein Event aus Test A weiter und wird in Test Bs
    eigenem asyncio.run-Loop wiederverwendet → 'bound to a different event
    loop'. In Produktion ist das kein Problem (alles läuft im einen
    ws-Loop), aber zwischen isolierten Tests muss der State frisch sein."""
    try:
        import aifred.plugins.channels.freeecho2_channel as fe
    except ImportError:
        yield
        return
    fe._alert_queues.clear()
    fe._alert_workers.clear()
    fe._playback_done.clear()
    yield
    fe._alert_queues.clear()
    fe._alert_workers.clear()
    fe._playback_done.clear()


@pytest.fixture
def channels_on(monkeypatch):
    """Die Hauptschalter der Kanäle (``monitor``) setzt der Test selbst, statt den Stand der echten
    data/settings.json zu erben: ``channels_on("freeecho2", "email")`` schaltet genau diese an, alle anderen aus.
    Keine autouse-Fixture: Tests, die das Aus selbst prüfen, schreiben ihre eigene Settings-Datei."""
    from aifred.lib import plugin_registry

    def switch_on(*names: str) -> None:
        monkeypatch.setattr(plugin_registry, "channel_switch", lambda name, switch: switch == "monitor" and name in names)

    return switch_on


@pytest.fixture(autouse=True)
def _portal_settings_from_defaults(monkeypatch):
    """Die Einstellungen des Portal-Formulars sind, was der Test sagt, sonst ihre Vorgabe: nie, was die .env oder die
    settings.json des Entwicklers in die Umgebung legte (der Test setzt sie mit ``use_setting``)."""
    from aifred.plugins.channels.portal_channel import config

    for definition in config.SETTINGS:
        monkeypatch.delenv(definition.env_key, raising=False)


@pytest.fixture
def portal_doors(monkeypatch, tmp_path):
    """Die Türen des Portal-Kanals in einem eigenen Ort: ihre Datei im Temp-Ordner, die .env, in die der Credential-Broker
    ein Passwort schreibt, ebenfalls (nie die des Checkouts), und was die Passwörter in die Umgebung des Prozesses legten,
    räumt der Test am Ende wieder weg. Liefert die Datei der Türen."""
    from aifred.lib import config
    from aifred.plugins.channels.portal_channel import doors

    def forget_passwords() -> None:
        for key in [key for key in os.environ if key.startswith("PORTAL_DOOR_")]:
            del os.environ[key]

    forget_passwords()
    path = tmp_path / "doors.json"
    monkeypatch.setattr(doors, "DOORS_FILE", path)
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    (tmp_path / ".env").write_text("")
    yield path
    forget_passwords()
