# vLLM-Fork für ältere NVIDIA-Karten (Volta, Turing)

> **English version:** [vllm-fork.md](../../en/guides/vllm-fork.md)

AIfred betreibt vLLM-Modelle als Einträge desselben llama-swap-Katalogs wie die llama.cpp-Modelle (siehe
[llama.cpp + llama-swap](llamacpp-setup.md)). Für Rechner mit Volta- (SM70, Compute Capability 7.0, z. B. Tesla V100)
oder Turing-Karten (SM75, Compute Capability 7.5, z. B. Quadro RTX 8000) pflegt der Autor einen vLLM-Fork und einen
Triton-Bau.

**Zuletzt aktualisiert:** 2026-12-16

---

## Der Fork

- Repository: [Peuqui/1Cat-vLLM](https://github.com/Peuqui/1Cat-vLLM)
- Tag: `verified-2026-12-16-prod-v18-triton-release` — der Stand, der in der eigenen Einrichtung des Autors läuft
  (DeepSeek-V4, GLM-5.3, Qwen3.8-27B-FP8, Qwen4-35B auf seinen zwei Quadro RTX 8000 und drei Tesla V100). Den Tag benutzen,
  nicht den Branch.

## Installationsskript

Der Fork bringt ein Skript mit, das diesen Stand auf einem anderen Rechner nachbaut (venv, PyTorch, der Fork, der
Triton-Bau unten, die Turing-Flash-Attention, ein Selbsttest): [`scripts/install_sm70_sm75.sh`](https://github.com/Peuqui/1Cat-vLLM/blob/verified-2026-12-16-prod-v18-triton-release/scripts/install_sm70_sm75.sh),
Schritt für Schritt erklärt, mit den Startbefehlen der Modelle und den Voraussetzungen (CUDA-12.8-Toolkit, Python 3.12,
rund 30 GB frei), in [`docs/install-sm70-sm75.md`](https://github.com/Peuqui/1Cat-vLLM/blob/verified-2026-12-16-prod-v18-triton-release/docs/install-sm70-sm75.md). Der Quick Start dort klont den
Tag von oben. Vom Autor getestet: ein vollständiger Lauf in einem leeren Verzeichnis, am Ende der Selbsttest und ein
sauberes `pip check`. Nicht getestet: ein Modell aus einer solchen frischen Installation zu booten. Der Abschnitt zu
Triton unten ist der Weg von Hand für ein vorhandenes venv.

## Triton mit Tensorkern-Pfad

Nach seinem Release-Text übersetzt Standard-Triton 3.6.0 `tl.dot` auf jeder NVIDIA-GPU vor sm_80 in FMA-Befehle.
Der Bau unten übersetzt es auf Volta (`mma.m8n8k4`) und Turing (`mma.m16n8k8`) in Tensorkern-MMA-Befehle; auf anderen
Architekturen kompiliert er wie Triton 3.6.0. Die Tensorkern-Wege des Forks (`kernel_config.triton_sm7x_tensor_cores`)
bauen darauf auf.

- Release: [v3.6.0-sm7x.2adbae8bc2](https://github.com/Peuqui/triton/releases/tag/v3.6.0-sm7x.2adbae8bc2) — der Release-Text
  nennt die Änderungen, alle Messungen und ein Prüfskript (`mma_check.py`)
- Datei: `triton-3.6.0+sm7x.2adbae8bc2-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl`
  (CPython 3.12, Linux x86_64)
- SHA-256: `7b11b73c51d9cd8c7f494c001785ab0c1d78edb0db994dbfb82224b86d909bf1`

Anstelle von Triton 3.6.0 installieren (die Version, die PyTorch 2.10 unter Linux x86_64 verlangt), im venv des vLLM-Forks:

```bash
uv pip install "https://github.com/Peuqui/triton/releases/download/v3.6.0-sm7x.2adbae8bc2/triton-3.6.0+sm7x.2adbae8bc2-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl"
```

`triton.__version__` bleibt `3.6.0`; der Bau steht in den Paket-Metadaten:

```bash
python -c "import importlib.metadata as m; print(m.version('triton'))"   # 3.6.0+sm7x.2adbae8bc2
```

Zurück zum Standard-Triton: `uv pip install --reinstall triton==3.6.0` (ohne `--reinstall` zählt der installierte Bau schon als 3.6.0).

### Gemessen

fp16-GEMM 4096 × 4096 × 4096, derselbe Triton-Matmul-Kernel unter Standard-Triton 3.6.0 und unter diesem Bau, TFLOPS
(mehr ist besser), wie im Release-Text angegeben:

| Karte | Standard-Triton 3.6.0 (TFLOPS) | Dieser Bau (TFLOPS) |
|-------|-------------------------------:|--------------------:|
| Tesla V100-PCIE-32GB | 8,6 | 82,5 |
| Quadro RTX 8000 | 7,5 | 80,7 |

Weitere Formen, die cuBLAS-Referenz und die Modellmessungen stehen im [Release-Text](https://github.com/Peuqui/triton/releases/tag/v3.6.0-sm7x.2adbae8bc2).

## Was man erwarten kann

Grobe Orientierung vom Rechner des Autors (zwei Quadro RTX 8000, drei Tesla V100), kein Versprechen: Die Zahlen
schwanken von Lauf zu Lauf und hängen vom Modell, von der Konfiguration und von den Flags ab (zum Beispiel
`kernel_config` `triton_sm7x_tensor_cores`). Woher sie kommen: der Release-Text, die Kampagne vom August 2026 in der
[vLLM-Autokalibrierung](../benchmarks/vllm-autocalibration.md) und die Leistungshistorie des Autors (A/B-Logs von Oktober und November 2026).

| Was | Grober Effekt | Besser ist |
|-----|---------------|------------|
| fp16-Matrixprodukt in Triton (der Matmul-Kernel allein), V100 und RTX 8000 | etwa 10× (8,6 → 82,5 und 7,5 → 80,7 TFLOPS) | mehr |
| Qwen3.8-27B, langer Kontext (31k): Decode | etwa 2×, ~16 → 36,9 tok/s | mehr |
| Qwen3.8-27B, langer Kontext (31k): Prefill und Zeit bis zum ersten Token | etwa 4× (194 → 864 tok/s; ~160 → ~36 s) | mehr / weniger |
| Qwen3.8-27B NVFP4 auf zwei RTX 8000, kurzer Decode: ohne → mit dem MTP-Kopf (08.09.2026), später ~78 tok/s (04.11.2026) | etwa 1,7×, ~43 → ~74 tok/s | mehr |
| DeepSeek-V4-Flash über fünf Karten, kurzer Decode, 04.09. → 04.11.2026 | etwa 2×, ~28 → ~56 tok/s (~65 bis 25.11.2026) | mehr |
| GLM-5.3-Flash über fünf Karten, Decode: kurzer Text / Rechenaufgabe (GSM8K-30), 25.10. → 25.11.2026 | etwa 2×, ~24 → ~51 tok/s / ~23 → ~70 tok/s | mehr |
| GLM-5.3-Flash über fünf Karten mit dem Tensorkern-Flag: Prefill und Zeit bis zum ersten Token bei langen Prompts | etwa 7 % (z. B. 8.687 Token 4,2 → 3,9 s) | weniger |
| GLM-5.3-Flash mit demselben Flag: Decode | unverändert | – |

Jeder einzelne Schritt (ein Kernel, ein Flag, eine Einstellung) brachte grob zwei bis sieben Prozent; die Gesamtwirkung ist
die Summe vieler solcher Schritte, nicht eines einzelnen und nicht des Triton-Baus allein. Bei manchen Modellen kam
zusätzlich ein Entwurfskopf dazu (MTP, DSpark, DFlash2: spekulatives Dekodieren), der den Decode deutlich beschleunigt hat:
24 tok/s bei GLM ist der Stand ohne Entwurfsmodell. Alle Werte sind grob.

## Im AIfred-Installer

`scripts/install-all.sh` prüft die Compute Capability der eingebauten Karten und verweist am Ende auf diese Seite,
wenn es eine Volta- oder Turing-Karte findet.
