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

### Modellebene: GLM-5.3-Flash mit dem Tensorkern-Weg (2026-11-06)

Eine Messung „Standard-Triton → dieser Bau“ an einem ganzen Modell gibt es nicht: Mit Standard-Triton laufen die
Tensorkern-Wege des Forks gar nicht. Der eine saubere Vergleich auf Modellebene betrifft einen einzelnen Teil und einen
älteren Stand des Forks als den Tag oben: GLM-5.3-Flash (NVFP4, DFlash2), Pipeline über fünf Karten (drei Tesla V100,
zwei Quadro RTX 8000), A/B/A/B mit je zwei Läufen, der erste Lauf zählt nicht. A = Produktionsstand ohne
Tensorkern-Weg, B = derselbe Stand mit `kernel_config` `triton_sm7x_tensor_cores=true` auf dem Triton-Bau. Gezeigt wird
die Wirkung nur eines Teils: Die mHC-Schicht des GLM läuft auf Tensorkernen.

| Messung | A (Lauf 1 / 2) | B (Lauf 1 / 2) | Änderung |
|---------|---------------:|---------------:|---------:|
| Prefill, 8.687 Token (s, weniger ist besser) | 4,18 / 4,21 | 3,87 / 3,85 | −7,8 % |
| Zeit bis zum ersten Token, 169.693 Token (s, weniger ist besser) | 77,5 / 77,6 | 72,4 / 72,3 | −6,8 % |
| Zeit bis zum ersten Token, 283.230 Token (s) | 131,2 / 131,3 | 122,9 / 122,3 | −6,6 % |
| Zeit bis zum ersten Token, 516.196 Token (s) | 244,7 / 244,8 | 228,7 (zweiter Lauf durch einen Plattenfehler gestört, ausgelassen) | −6,5 % |

Die Decode-Geschwindigkeit ist gleich, und die acht Qualitätsfragen bestehen beide. Quelle: das A/B-Log des Autors von diesem Tag.

## Was es auf dem Rechner des Autors gebracht hat

Der Rechner: zwei Quadro RTX 8000 (Turing) und drei Tesla V100 (Volta), keine neue Hardware. Die Kampagne vom August 2026
— Kernel- und Konfigurationsarbeit am damaligen Stack, 1Cat-vLLM 1.3.0 mit v100-skinny-Kerneln — ist samt Methode in der
[vLLM-Autokalibrierung](../benchmarks/vllm-autocalibration.md) dokumentiert. Qwen3.8-27B, Gitter TP2×PP2, 262k Kontext,
gemessen von AIfreds eigener Autokalibrierung (Stand 2026-08-30):

| Messpunkt | Vor der Kampagne (Triton-Ära) | Danach |
|-----------|------------------------------:|-------:|
| Lang-Decode bei 31k Kontext (tok/s, mehr ist besser) | ~16 | 36,9 |
| Lang-Prefill (tok/s, mehr ist besser) | 194 | 864 |
| Zeit bis zum ersten Token bei 31k (s, weniger ist besser) | ~160 | ~36 |

Das liegt vor dem Triton-Bau oben und vor dem Tag; es ist, was die Kernel- und Konfigurationsarbeit gebracht hat, nicht
allein die Wirkung des Triton-Baus.

## Im AIfred-Installer

`scripts/install-all.sh` prüft die Compute Capability der eingebauten Karten und verweist am Ende auf diese Seite,
wenn es eine Volta- oder Turing-Karte findet.
