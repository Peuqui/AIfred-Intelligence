"""Narrator-Konfiguration (plugin-lokal)."""

# narrate_file: characters per TTS synthesis call.
# Qwen3-TTS is LLM-based — page-length inputs risk omissions, prosody
# drift and KV growth toward the VRAM reserve, so text is chunked at
# paragraph boundaries and the audio is ffmpeg-concatenated afterwards.
# Raise cautiously after empirical testing with long inputs.
NARRATE_CHUNK_LIMIT_CHARS = 800
