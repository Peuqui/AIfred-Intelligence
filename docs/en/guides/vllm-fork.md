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

### Model level: GLM-5.3-Flash with the tensor-core route (2026-11-06)

There is no measurement of "stock Triton → this build" on a whole model: with stock Triton the fork's tensor-core
routes do not run at all. The one clean model-level comparison is of a single part, on an older state of the fork than
the tag above: GLM-5.3-Flash (NVFP4, DFlash2), pipeline over five cards (three Tesla V100, two Quadro RTX 8000), A/B/A/B
with two runs per arm, the first run not counted. A = production state without the tensor-core path, B = the same state
with `kernel_config` `triton_sm7x_tensor_cores=true` on the Triton build. It shows the effect of one part only: GLM's
mHC layer runs on tensor cores.

| Measurement | A (runs 1 / 2) | B (runs 1 / 2) | Change |
|-------------|---------------:|---------------:|-------:|
| Prefill, 8,687 tokens (s, lower is better) | 4.18 / 4.21 | 3.87 / 3.85 | −7.8 % |
| Time to first token, 169,693 tokens (s, lower is better) | 77.5 / 77.6 | 72.4 / 72.3 | −6.8 % |
| Time to first token, 283,230 tokens (s) | 131.2 / 131.3 | 122.9 / 122.3 | −6.6 % |
| Time to first token, 516,196 tokens (s) | 244.7 / 244.8 | 228.7 (second run disturbed by a disk fault, left out) | −6.5 % |

Decode speed is the same, and the eight quality questions pass with both. Source: the author's A/B log of that day.

## What it brought on the author's machine

The machine: two Quadro RTX 8000 (Turing) and three Tesla V100 (Volta), no new hardware. The campaign of August 2026 —
kernel and configuration work on the stack of that time, 1Cat-vLLM 1.3.0 with v100-skinny kernels — is documented with
its method in [vLLM Auto-Calibration](../benchmarks/vllm-autocalibration.md). Qwen3.8-27B, grid TP2×PP2, 262k context,
measured by AIfred's own auto-calibration (status 2026-08-30):

| Metric | Before the campaign (Triton era) | Then |
|--------|---------------------------------:|-----:|
| Long decode at 31k context (tok/s, higher is better) | ~16 | 36.9 |
| Long prefill (tok/s, higher is better) | 194 | 864 |
| Time to first token at 31k (s, lower is better) | ~160 | ~36 |

This predates the Triton build above and the tag; it is what the kernel and configuration work did, not an effect of
the Triton build alone.

## In the AIfred installer

`scripts/install-all.sh` checks the compute capability of the installed cards and, when it finds a Volta or Turing
card, points to this page in its closing notes.
