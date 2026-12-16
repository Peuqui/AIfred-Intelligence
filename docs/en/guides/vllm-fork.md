# vLLM fork for older NVIDIA cards (Volta, Turing)

> **Deutsche Version:** [vllm-fork.md](../../de/guides/vllm-fork.md)

AIfred runs vLLM models as entries of the same llama-swap catalog as its llama.cpp models (see
[llama.cpp + llama-swap](llamacpp-setup.md)). For machines with Volta (SM70, compute capability 7.0, e.g. Tesla V100)
or Turing cards (SM75, compute capability 7.5, e.g. Quadro RTX 8000) the author maintains a vLLM fork and a Triton build.

**Last updated:** 2026-12-16

---

## The fork

- Repository: [Peuqui/1Cat-vLLM](https://github.com/Peuqui/1Cat-vLLM)
- Tag: `verified-2026-12-16-prod-v18-triton-release` — the state that runs in the author's own setup (DeepSeek-V4,
  GLM-5.3, Qwen3.8-27B-FP8, Qwen4-35B on its two Quadro RTX 8000 and three Tesla V100). Use the tag, not the branch.

## Installation script

The fork carries a script that rebuilds this state on another machine (venv, PyTorch, the fork, the Triton build below,
the Turing flash attention, a self-test): [`scripts/install_sm70_sm75.sh`](https://github.com/Peuqui/1Cat-vLLM/blob/verified-2026-12-16-prod-v18-triton-release/scripts/install_sm70_sm75.sh), explained
step by step, with the model start commands and the prerequisites (CUDA 12.8 toolkit, Python 3.12, about 30 GB free), in
[`docs/install-sm70-sm75.md`](https://github.com/Peuqui/1Cat-vLLM/blob/verified-2026-12-16-prod-v18-triton-release/docs/install-sm70-sm75.md). The Quick start in that document clones the tag above.
Tested by the author: a complete run in an empty directory, ending with the self-test and a clean `pip check`. Not tested:
booting a model from such a fresh installation. The Triton section below is the manual route for an existing venv.

## Triton with the tensor-core path

According to its release text, stock Triton 3.6.0 lowers `tl.dot` to FMA instructions on every NVIDIA GPU before sm_80.
The build below lowers it to tensor-core MMA instructions on Volta (`mma.m8n8k4`) and Turing (`mma.m16n8k8`); on other
architectures it compiles like Triton 3.6.0. The fork's tensor-core routes (`kernel_config.triton_sm7x_tensor_cores`)
build on it.

- Release: [v3.6.0-sm7x.2adbae8bc2](https://github.com/Peuqui/triton/releases/tag/v3.6.0-sm7x.2adbae8bc2) — the release text
  has the changes, all measurements and a check script (`mma_check.py`)
- File: `triton-3.6.0+sm7x.2adbae8bc2-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl`
  (CPython 3.12, Linux x86_64)
- SHA-256: `7b11b73c51d9cd8c7f494c001785ab0c1d78edb0db994dbfb82224b86d909bf1`

Install it in place of Triton 3.6.0 (the version PyTorch 2.10 requires on Linux x86_64), in the venv of the vLLM fork:

```bash
uv pip install "https://github.com/Peuqui/triton/releases/download/v3.6.0-sm7x.2adbae8bc2/triton-3.6.0+sm7x.2adbae8bc2-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl"
```

`triton.__version__` stays `3.6.0`; the build shows in the package metadata:

```bash
python -c "import importlib.metadata as m; print(m.version('triton'))"   # 3.6.0+sm7x.2adbae8bc2
```

Back to stock Triton: `uv pip install --reinstall triton==3.6.0` (without `--reinstall` the installed build already counts as 3.6.0).

### Measured

fp16 GEMM 4096 × 4096 × 4096, the same Triton matmul kernel under stock Triton 3.6.0 and under this build, TFLOPS
(higher is better), as stated in the release text:

| Card | Stock Triton 3.6.0 (TFLOPS) | This build (TFLOPS) |
|------|----------------------------:|--------------------:|
| Tesla V100-PCIE-32GB | 8.6 | 82.5 |
| Quadro RTX 8000 | 7.5 | 80.7 |

More shapes, the cuBLAS reference and the model measurements are in the [release text](https://github.com/Peuqui/triton/releases/tag/v3.6.0-sm7x.2adbae8bc2).

## What to expect

Rough orientation from the author's machine (two Quadro RTX 8000, three Tesla V100), not a promise: the numbers swing from
run to run and depend on the model, the configuration and the flags (for example `kernel_config`
`triton_sm7x_tensor_cores`). Where each comes from: the release text, the
[vLLM Auto-Calibration](../benchmarks/vllm-autocalibration.md) campaign of August 2026 and the author's performance
history (A/B logs of October and November 2026).

| What | Rough effect | Better is |
|------|-------------|-----------|
| fp16 matrix product in Triton (the matmul kernel alone), V100 and RTX 8000 | about 10× (8.6 → 82.5 and 7.5 → 80.7 TFLOPS) | higher |
| Qwen3.8-27B, long context (31k): decode | about 2×, ~16 → 36.9 tok/s | higher |
| Qwen3.8-27B, long context (31k): prefill and time to first token | about 4× (194 → 864 tok/s; ~160 → ~36 s) | higher / lower |
| Qwen3.8-27B NVFP4 on two RTX 8000, short decode: without → with the MTP head (2026-09-08), later ~78 tok/s (2026-11-04) | about 1.7×, ~43 → ~74 tok/s | higher |
| DeepSeek-V4-Flash over five cards, short decode, 2026-09-04 → 2026-11-04 | about 2×, ~28 → ~56 tok/s (~65 by 2026-11-25) | higher |
| GLM-5.3-Flash over five cards, decode: short text / maths task (GSM8K-30), 2026-10-25 → 2026-11-25 | about 2×, ~24 → ~51 tok/s / ~23 → ~70 tok/s | higher |
| GLM-5.3-Flash over five cards with the tensor-core flag: prefill and time to first token at long prompts | about 7 % (e.g. 8,687 tokens 4.2 → 3.9 s) | lower |
| GLM-5.3-Flash with the same flag: decode | unchanged | – |

Each single step (a kernel, a flag, a setting) brought roughly two to seven percent; the overall gain is the sum of many
such steps, not of one, and not of the Triton build alone. On some models a draft head was added on top (MTP, DSpark,
DFlash2: speculative decoding), which speeds up decode considerably: 24 tok/s for GLM is the state without a draft model.
All values are rough.

## In the AIfred installer

`scripts/install-all.sh` checks the compute capability of the installed cards and, when it finds a Volta or Turing
card, points to this page in its closing notes.
