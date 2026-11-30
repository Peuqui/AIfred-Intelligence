"""Narrator-Konfiguration (plugin-lokal)."""

# narrate_file: characters per TTS synthesis call.
# Qwen3-TTS is LLM-based — page-length inputs risk omissions, prosody
# drift and KV growth toward the VRAM reserve, so text is chunked at
# paragraph boundaries and the audio is ffmpeg-concatenated afterwards.
# Raise cautiously after empirical testing with long inputs.
NARRATE_CHUNK_LIMIT_CHARS = 800
# The narrator chunks its text itself (NARRATE_CHUNK_LIMIT_CHARS), so the service gets each
# chunk whole: one audio per chunk, as the engine takes it.
NARRATE_SPEECH_UNIT = "whole"
# No pause markers for the narrator: it concatenates the audio of the chunks itself.
NARRATE_PARAGRAPH_PAUSE_MS = 0

# narrate_file: fallback voice when the caller does not pass one.
# Must match a reference voice of the TTS service (its shared voices folder).
NARRATE_DEFAULT_VOICE = "AIfred"
