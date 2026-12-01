# llama.cpp + llama-swap Setup Guide

> **Deutsche Version:** [llamacpp-setup.md](../../de/guides/llamacpp-setup.md)

Reference document for the llama.cpp integration in AIfred via llama-swap.
Updated when hardware changes or new llama.cpp releases introduce relevant changes.

**Last updated:** 2026-09-25

> ⚠️ **Hardware note:** All sections marked **(historical, P40 era)** were
> measured in February 2026 on the previous GPU setup (Tesla P40 / Quadro
> RTX 8000 / RTX 3090 Ti). The current machine runs 2× Quadro RTX 8000
> (Turing, compute capability 7.5) + 3× Tesla V100 32 GB (Volta, compute
> capability 7.0), 192 GB VRAM total — there is no Pascal card any more.
> The workflow, configuration steps and autoscan/calibration behaviour
> described in the other sections apply to the current setup; the absolute
> numbers in the historical sections do not.

---

## Hardware Overview

### GPU Comparison (historical, P40 era)

| Spec | Tesla P40 | Quadro RTX 8000 | RTX 3090 Ti |
|------|-----------|-----------------|-------------|
| Architecture | Pascal (GP102) | Turing (TU102) | Ampere (GA102) |
| Compute Capability | 6.1 | 7.5 | 8.6 |
| VRAM | 24 GB GDDR5X | 48 GB GDDR6 | 24 GB GDDR6X |
| Bandwidth | 346 GB/s | 672 GB/s | 1008 GB/s |
| Tensor Cores | None | 576 (2nd gen) | 336 (3rd gen) |
| FP16 | 1/64 of FP32 (!) | Full (via TC) | Full (via TC) |
| NVLink | No | Yes (100 GB/s) | Yes (112.5 GB/s) |
| TDP | 250W | 295W | 450W |

### NVIDIA llama.cpp Optimizations (CES 2026, historical, P40 era)

| Optimization | Effect | P40 | RTX 8000 | 3090 Ti |
|---|---|---|---|---|
| CUDA Graphs | up to 35% faster token gen | Yes | Yes | Yes |
| MMVQ Kernel | Better quantized inference | Yes | Yes | Yes |
| MMQ (INT8 TC) | INT8 Tensor Core kernels | No | Yes | Yes |
| Flash Attention | Less VRAM, faster PP | Yes (model-dependent!) | Yes | Yes |
| GPU Token Sampling | Eliminates CPU-GPU transfers | Yes | Yes | Yes |
| Model Loading | up to 65% faster | Yes | Yes | Yes |
| FP8 W8A16 | Weight-only FP8 | No | Yes (vLLM) | Yes (Marlin) |
| NVFP4 | New quantization format | No | No | No |
| vLLM compatible | Requires CC >= 7.0 | No | Yes | Yes |

---

## Performance Parameters

### All Relevant llama-server Flags

| Parameter | Syntax | Default | Description |
|---|---|---|---|
| `-ngl` | `-ngl 99` / `-ngl auto` | `auto` | GPU layer offload count |
| `-c` | `-c 8192` | from model | Context size (KV cache scales linearly) |
| `-fa` | `-fa on` / `--flash-attn off` | `auto` | Flash Attention (global, not per GPU) |
| `-ctk` | `-ctk q8_0` | `f16` | KV cache key type (q8_0, q4_0, f16, f32) |
| `-ctv` | `-ctv q8_0` | `f16` | KV cache value type |
| `-b` | `-b 2048` | `2048` | Logical batch size (prompt processing) |
| `-ub` | `-ub 512` | `512` | Physical batch size (GPU batch) |
| `-sm` | `-sm layer` | | Split mode: layer, row, none |
| `-ts` | `-ts 1,2.5` | | Tensor split ratio between GPUs |
| `-mg` | `-mg 1` | `0` | Main GPU (output layer, scratch buffers) |
| `--mlock` | `--mlock` | off | Pin RAM pages, prevent swapping |
| `--no-mmap` | `--no-mmap` | mmap on | Load model fully instead of lazy mmap |
| `-t` | `-t 8` | auto | CPU threads (generation) |
| `-tb` | `-tb 16` | same as `-t` | CPU threads (batch/prompt) |
| `-np` | `-np 1` | `auto` (=4!) | Parallel slots (multi-user) |
| `-fit` | `-fit off` | `on` | Auto-fit parameters to VRAM (the autoscan sets `-fit off` in multi-GPU profiles; on the P40 `-fit on` crashed) |
| `-dev` | `-dev CUDA0,CUDA1` | | Explicit GPU selection |
| `-ot` | `-ot "regex=DEVICE"` | | Override tensor placement (ik_llama.cpp) |

### Environment Variables

```bash
export CUDA_DEVICE_ORDER=FASTEST_FIRST # Fastest GPU becomes CUDA0 (see tensor-split section)
export GGML_CUDA_GRAPH_OPT=1           # 10-15% faster token generation
```

### KV Cache Quantization

> The speed figures in this table were measured in the P40 era (see the
> benchmark below). The calibration today prefers `f16` KV and only drops
> to `q8_0` when needed — see [What Calibration Does on Top](#what-calibration-aifred-ui-does-on-top).

| Type | VRAM savings vs f16 | Speed impact (PP) | Quality impact | Notes |
|---|---|---|---|---|
| `q8_0` | ~50% | **+30-134% faster** | Negligible | **Recommended** |
| `q4_0` | ~72% | +20-30% faster | Noticeable at keys | Only if VRAM is extremely tight |
| `f16` | Baseline | Baseline | None | Default |

**Important:**
- KV cache quantization requires Flash Attention (`--flash-attn on`)
- Q8_0 is faster than Q4_0 at PP (less dequantization overhead)
- Generation speed is identical across all variants (~46-63 tok/s depending on model)
- KV quant ≠ model quant: KV quant saves attention bandwidth, model quant saves matmul compute

### P40-Specific Notes (historical, P40 era)

| Parameter | Recommendation | Reason |
|---|---|---|
| `-fit` | `off` | `-fit on` crashes on Pascal with CUDA OOM at `cudaMemGetInfo` |
| `-np` | `1` | Default `auto` sets 4 slots = 4× compute buffer VRAM |
| `--flash-attn` | `on` | Less VRAM (compute buffer -86%), faster PP for Qwen3 |
| `-ctk`/`-ctv` | `q8_0` | Halve KV cache, negligible quality loss |

---

## Benchmark: Tesla P40 (2x 24 GB, llama.cpp v8076) — historical, P40 era

Date: 2026-02-17. Hardware: 2x Tesla P40 (24 GB GDDR5X, PCIe 3.0 x4 via OCuLink eGPU).
llama.cpp version: 8076 (d61290111), compiled with `GGML_CUDA=ON`.

**Test prompt:** `"Write a short poem about the sun in exactly 4 lines."` (21 tokens, max_tokens=100)
**Base parameters:** `-ngl 99 -np 1 -fit off -t 4 -b 2048 -ub 512`

### Qwen3-4B-Instruct-2507 (Q4_K_M, Single GPU CUDA0)

| Config | Context | Prompt (tok/s) | Gen (tok/s) | VRAM total (MiB) | KV buffer (MiB) | Compute buffer (MiB) |
|---|---|---|---|---|---|---|
| FA off, FP16 KV | 32K | 205.8 | 61.7 | 9,283 | 4,608 | 2,142 |
| **FA on, FP16 KV** | 32K | **352.9** | 63.9 | 7,441 | 4,608 | 302 |
| **FA on, Q8 KV** | 32K | **481.3** | 62.5 | **5,293** | **2,448** | 302 |
| FA on, Q8 KV | 131K | 490.2 | 62.7 | 12,747 | 9,792 | 410 |
| FA on, **Q4 KV** | 32K | 391.4 | 60.8 | 4,141 | **1,296** | 302 |

**Result:** FA + Q8 KV on P40 is the clear winner:
- **PP: +134% faster** than baseline (481 vs 206 tok/s)
- **Gen: unchanged** (~62 tok/s)
- **VRAM: -43%** (5,293 vs 9,283 MiB)
- **Max context: 131K** (native 128K) on a single P40 with 4B Q4_K_M

### Qwen3-30B-A3B-Instruct-2507 (Q8_0, Dual GPU, `-sm layer --tensor-split 1,1`)

| Config | Context | Prompt (tok/s) | Gen (tok/s) | GPU0 VRAM (MiB) | GPU1 VRAM (MiB) | Free total (MiB) |
|---|---|---|---|---|---|---|
| FA off, FP16 KV | 32K | 95.8 | 46.8 | 19,913 | 18,837 | 7,064 |
| FA on, FP16 KV | 32K | 91.7 | 47.4 | 17,953 | 16,929 | 10,932 |
| **FA on, Q8 KV** | 32K | **124.6** | 45.8 | 17,215 | 16,251 | **12,348** |
| FA on, Q8 KV | 65K | 114.6 | 46.5 | 18,353 | 17,161 | 10,300 |
| FA on, Q8 KV | 98K | 117.7 | 46.4 | 19,491 | 18,071 | 8,252 |
| FA on, Q8 KV | 131K | 122.4 | 47.2 | 20,631 | 18,983 | 6,200 |
| FA on, Q8 KV | 200K | 108.0 | 46.3 | 21,777 | 20,103 | 3,934 |
| FA on, Q8 KV | 220K | 115.1 | 46.9 | 22,353 | 20,581 | 2,880 |
| FA on, **Q4 KV** | 32K | 123.2 | 46.1 | 16,815 | 15,883 | 13,116 |

**Result:** FA + Q8 KV is optimal for 30B as well:
- **PP: +30% faster** (124.6 vs 95.8 tok/s at 32K)
- **Gen: stable ~46-47 tok/s** regardless of context window
- **VRAM: -5,284 MiB freed** vs baseline
- **Max context: 220K** (native 262K) on 2x P40 with 30B Q8_0
- 262K crashes: "failed to allocate compute buffers" (793 MiB missing)

### Qwen3-Next-80B-A3B-Instruct (Q4_K_M, 48 layers, 512 experts/10 active)

Model: 46.6 GB (Q4_K_M), ~0.97 GB/layer. 2x P40 = 48 GB VRAM.
Base parameters: `-np 1 -fit off --flash-attn on -ctk q8_0 -ctv q8_0 -sm layer --tensor-split 1,1 -t 4 -b 512 -ub 256`

#### Layer Offloading (`-ngl`): Speed vs Context Trade-off

| -ngl | CPU layers (GB) | Context | Prompt (tok/s) | Gen (tok/s) | GPU0 free (MiB) |
|---|---|---|---|---|---|
| 44 | 4 (~3.9 GB) | 4K | 75.7 | **24.1** | 452 |
| 44 | 4 | 32K | 91.8 | **24.3** | 232 |
| 44 | 4 | 57K | 81.5 | **22.9** | 42 |
| 44 | 4 | 65K | CRASH | - | - |
| 42 | 6 (~5.8 GB) | 4K | 65.2 | **21.9** | 1,344 |
| 42 | 6 | 131K | 75.3 | **21.7** | 236 |
| 42 | 6 | 144K | 75.3 | **21.5** | 92 |
| 42 | 6 | 160K | CRASH | - | - |
| **40** | **8 (~7.7 GB)** | **262K** | 63.7 | **20.5** | 380 |

#### MoE Offloading (`-cmoe`): Experts on CPU, attention on GPU

| Mode | Context | Prompt (tok/s) | Gen (tok/s) | GPU0 used (MiB) |
|---|---|---|---|---|
| `-ngl 99 -cmoe` | 4K | 3.2 | **6.8** | 1,539 |
| `-ngl 99 -cmoe` | 262K | 3.4 | **6.4** | 3,143 |
| `-ngl 99 -ncmoe 40` | 4K | 4.4 | **9.0** | 1,539/8,797 |

**Results and recommendation:**

- **`-ngl 40` is the sweet spot:** Full native context (262K) with only 15% gen speed loss (20.5 vs 24.1 tok/s). ~7.7 GB on CPU fits easily in 30 GB RAM.
- **`-ngl 44`**: Maximum speed (24 tok/s), but only 57K context — insufficient for long reasoning.
- **`-cmoe`**: 262K context, but **3.5× slower** (6.4 tok/s). Every token must load 10 experts over PCIe 3.0. Only useful when speed does not matter.
- **Gen speed is context-independent**: ~20-24 tok/s whether at 4K or 262K.
- `-ngl 99` crashes (47 GB model does not fit in 48 GB VRAM)
- MoE weights are loaded via mmap — appear as "buffer/cache" in RAM, not "used"
- KV cache lives primarily in VRAM (proportional to GPU layers), not CPU RAM

### Key Findings

1. **Flash Attention on Pascal (P40) is NOT slower across the board.** For Qwen3 models PP is up to 134% faster. The known FA penalty affects mainly GLM-4.7-FLASH (Issue #19020). Root cause: head dimension (see below).

2. **Compute buffer is the largest VRAM consumer, not the KV cache.** FA reduces the compute buffer by 86% (2,142 → 302 MiB for the 4B model).

3. **Q8 KV quantization additionally accelerates PP** by reducing memory bandwidth in the attention computation.

4. **Gen speed is context-independent.** Whether at 32K or 262K: ~46-47 tok/s for 30B, ~62-63 tok/s for 4B, ~20-24 tok/s for 80B.

5. **Mandatory parameters for P40:** `-fit off -np 1 --flash-attn on -ctk q8_0 -ctv q8_0`
   - `-fit on` crashes with CUDA OOM on Pascal
   - `-np auto` sets 4 slots = unnecessary VRAM usage
   - FA + Q8 KV saves VRAM and is faster

6. **Layer offloading vs MoE offloading for oversized models:**
   - `-ngl <N>`: Whole layers on CPU. Speed drops moderately (~1 tok/s per 2 layers).
   - `-cmoe`: Only MoE experts on CPU. Speed drops to ~30% (PCIe bottleneck).
   - **Recommendation:** Prefer layer offloading unless maximum context matters more than speed.

7. **`-ub` (micro-batch) reduces compute buffer without gen speed loss.**
   `-ub 256` instead of `512` halves the compute buffer (196 vs 392 MiB for 30B).
   PP speed drops minimally (117 vs 120 tok/s). Gen speed identical.

### Why FA on P40 is model-dependent (technical, historical, P40 era)

Source: `ggml/src/ggml-cuda/fattn.cu` and `fattn-tile.cuh` in llama.cpp.

The P40 (CC 6.1) has **no Tensor Cores** and **no fast FP16** (`FAST_FP16_AVAILABLE` is
explicitly excluded for CC 6.1 in `common.cuh:230`). Therefore:

1. **Kernel selection:** P40 uses the generic `tile` kernel in FP32 mode. Turing+ GPUs use MMA kernels (Tensor Cores).

2. **Vec kernel (for token generation):** Only available when `dkq <= 256 && dkq % 64 == 0`. Qwen3 (dkq=128) qualifies, GLM (dkq=576) does not.

3. **FP32 compute scales with head dimension:**
   - Qwen3 (dkq=128): 128 FP32-MADs per dot product, tile config: `nbatch_fa=64, occupancy=3`
   - GLM (dkq=576): 576 FP32-MADs (4.5× more), tile config: `nbatch_fa=32, occupancy=2`

4. **Standard attention (no FA) uses cuBLAS GEMM**, which is highly optimized for FP32 on P40. For large dimensions (576) cuBLAS has better throughput than the fused FA kernel.

**Rule of thumb:** Models with `attention.key_length <= 256` benefit from FA on P40. Models with larger head dimensions (DeepSeek/MLA architecture) may be slower.

---

## Heterogeneous Multi-GPU (P40 + RTX 8000) — historical, P40 era

The findings below come from the P40 + RTX 8000 setup. The llama.cpp
behaviour in "What works" / "What does NOT work" is not P40-specific; the
measurements and split ratios are.

### What works

- **Layer split (`-sm layer`)** over PCIe x4 eGPU: Only ~8 KB per layer boundary, no bandwidth issue
- **Unequal distribution (`-ts`)**: More layers on the faster GPU
- **`-mg` on RTX 8000**: Output layer and scratch buffers on the faster GPU

### What does NOT work

- **Row split (`-sm row`)**: Constant All-Reduce synchronization, impractical over PCIe x4
- **Graph split (`-sm graph`, ik_llama.cpp)**: Assumes equally powerful GPUs, no auto-balancing
- **KV cache separation**: KV cache is architecturally bound to its layer GPU
- **Flash Attention per GPU**: Global switch, not controllable per GPU

### Flash Attention on P40

Older assumption: FA is universally slower on Pascal. **Refuted by benchmarks (2026-02-17):**
FA is **faster** for Qwen3 models on P40 (PP: +134% for 4B, +30% for 30B).
The known FA penalty mainly affects GLM-4.7-FLASH (see benchmark section).

**Recommendation:** Always enable FA (`--flash-attn on`).
KV cache quantization (`-ctk q8_0 -ctv q8_0`) saves an additional ~50% KV VRAM.

### Benchmark: Tensor Split Optimization (2026-02-18)

> **Real-world benchmark:** See [tensor-split.md](../benchmarks/tensor-split.md) for a
> full AIfred multi-agent tribunal comparison between aggressive (11:1) and balanced (2:1) split
> on Qwen3-Next-80B-A3B-Instruct.

**Hardware:** RTX 8000 (CUDA0, 46 GB) + Tesla P40 (CUDA1, 24 GB), `CUDA_DEVICE_ORDER=FASTEST_FIRST`
**Model:** Qwen3-32B Q4_K_M (18.8 GB)
**Tool:** `llama-bench` (llama.cpp v8076)
**Parameters:** `-ngl 99 -np 1 -fit off --flash-attn on -ctk q8_0 -ctv q8_0 -sm layer -t 4 -b 2048 -ub 512`

| Config | Tensor split (RTX8000:P40) | PP (tok/s) | TG (tok/s) | Notes |
|--------|---------------------------|-----------|-----------|-------|
| A | RTX 8000 alone | 631 | **22.19** | Baseline (single GPU) |
| B | P40 alone | 214 | **9.87** | For comparison |
| C | 1:1 | 326 | **13.42** | Equal split |
| D | 2:1 (previous default) | 394 | **15.59** | Was standard in llama-swap |
| E | 5:1 | 497 | **18.15** | Noticeably faster |
| F | 10:1 | 565 | **19.68** | Optimum for 32B |

**Findings:**

- **10:1 split** is **26% faster** than 2:1 at TG (19.68 vs 15.59 tok/s)
- Every layer on the P40 is a bottleneck due to lower bandwidth (346 GB/s vs 672 GB/s RTX 8000)
- PP optimum also approaches the single-GPU value (565 vs 631)
- **Rule of thumb:** Use as little P40 as possible (VRAM overflow only), maximize RTX 8000

**Recommendations by model size and context:**

| Model | Model VRAM | Context | KV type | Recommended split (RTX:P40) | Total VRAM needed |
|--------|------------|---------|---------|----------------------------|-------------------|
| 4B–14B Q4_K_M | < 10 GB | 131K | q8_0 | `-dev CUDA0` | < 20 GB |
| 32B Q4_K_M | 18.8 GB | 16K | q8_0 | `-dev CUDA0` | ~22 GB |
| 30B A3B Q8_0 | ~31 GB | 238K | q8_0 | `-ts 2,1` | ~50–55 GB |
| 80B Q4_K_M | 46.6 GB | 262K | q4_0 | `-ts 2,1` | ~65 GB |
| 120B Q8_0 | ~59 GB | 131K | q4_0 | `-ts 2,1` | ~65–70 GB |

**Why context determines the split:**

The KV cache is distributed across GPUs in the same ratio as the model (`-sm layer`).
With a 10:1 split, 91% of the KV cache sits on the RTX 8000. If the model already
occupies most of the RTX VRAM, there is not enough room for the KV cache of large contexts.

- **Model fits on RTX alone (< 46 GB):** High split is possible → minimize P40 as a speed bottleneck
- **Model does NOT fit on RTX alone (≥ 46 GB):** Split ≈ VRAM ratio (46:24 ≈ 2:1) is optimal,
  so the KV cache is distributed evenly across the free VRAM of both GPUs
- **2:1 as a rule of thumb:** For large models (80B+) and large contexts, stay close to the VRAM ratio

**Note on CUDA_DEVICE_ORDER:** The llama-swap service runs with `CUDA_DEVICE_ORDER=FASTEST_FIRST`,
so in this setup CUDA0 = RTX 8000 and CUDA1 = P40. Tensor split values refer to CUDA0:CUDA1.

### Tensor Split Recommendations (historical, P40 era)

For the current setup the autoscan computes the split itself (see
[Tensor Split Calculation](#tensor-split-calculation)) and the calibration
refines it.

```bash
# Note: With CUDA_DEVICE_ORDER=FASTEST_FIRST: CUDA0=RTX 8000, CUDA1=P40

# 2x P40 (equal): distribute evenly
-sm layer --tensor-split 1,1

# RTX 8000 (CUDA0) + P40 (CUDA1): minimize P40 share (VRAM extension only)
# For models that need BOTH GPUs (> 46 GB)
-sm layer -ts 10,1   # 30B A3B Q8_0: good
-sm layer -ts 24,1   # 80B Q4_K_M: VRAM-limited

# Single GPU (model fits on RTX 8000)
-dev CUDA0           # Up to 32B Q4_K_M: no split, full RTX 8000 speed

# 2x RTX 8000 (equal): distribute evenly
-sm layer -ts 1,1
```

---

## GPU Management: What Is Automatic, What Must Be Manual

### Overview

| Scenario | Autoscan | Calibration | Manual? |
|----------|----------|--------------|----------|
| Add a new GGUF file | Detected automatically, creates a profile with VRAM-proportional tensor split and a first context/KV/NGL fit via `llama-fit-params` | Context + speed split via calibration | No |
| Plug in a new local GPU | **All profiles** are adjusted automatically (fingerprint detection) | Calibration recommended for context optimization | No |
| Remove a GPU | **All profiles** are adjusted automatically (fingerprint detection) | Calibration recommended for context optimization | No |
| Add/remove an RPC worker | Not detected (RPC profiles are left untouched) | Not supported | **Yes** — `--rpc` must be set manually |

### GPU Hardware Fingerprint (automatic detection)

The autoscan stores a hardware fingerprint in the first line of the llama-swap config:

```yaml
# gpu_hardware: RTX_8000:49152,RTX_8000:49152,Tesla_V100-PCIE-32GB:32768,Tesla_V100-PCIE-32GB:32768,Tesla_V100-PCIE-32GB:32768
healthCheckTimeout: 900
models:
  ...
```

Format: `<name>:<VRAM MiB>` per GPU, sorted by VRAM descending (the same
order as `CUDA_DEVICE_ORDER=FASTEST_FIRST`); the prefixes `NVIDIA `,
`GeForce ` and `Quadro ` are stripped from the name.

On every llama-swap restart the autoscan compares the current hardware with the
stored fingerprint (±512 MB tolerance per GPU for driver variance; a different
GPU count always counts as a change). On a change:

1. **All local profiles** (manual AND `[autoscan]`) get a new tensor split
2. RPC profiles (`--rpc` in the cmd) are left untouched
3. Context (`-c`) and NGL (`-ngl`) are **not** changed — that is what calibration is for
4. Notice: "Run 'Context kalibrieren' in AIfred to optimize context sizes"

**Example output on a GPU change** (format as printed by the autoscan; here one
V100 was removed, the model count is illustrative):
```
⚠️  GPU HARDWARE CHANGED!
   Stored:  RTX_8000:49152,RTX_8000:49152,Tesla_V100-PCIE-32GB:32768,Tesla_V100-PCIE-32GB:32768,Tesla_V100-PCIE-32GB:32768
   Current: RTX_8000:49152,RTX_8000:49152,Tesla_V100-PCIE-32GB:32768,Tesla_V100-PCIE-32GB:32768
   Updated tensor-split in 8 model(s)
   → Run 'Context kalibrieren' in AIfred to optimize context sizes
```

### Tensor Split Calculation

The autoscan calculates the tensor split proportionally to VRAM
(`max(1, round(vram / min_vram))` per GPU):

```python
# Example: current machine, 5 GPUs (sorted by VRAM descending)
per_gpu_vram = [49152, 49152, 32768, 32768, 32768]  # 2x RTX 8000, 3x V100
min_vram = 32768
split_parts = [2, 2, 1, 1, 1]                        # round(49152 / 32768) = 2
# → "--tensor-split 2,2,1,1,1"
```

**Rules:**
- The largest GPU keeps at least 9,680 MiB next to the model file for the KV cache
  (`SINGLE_GPU_KV_ROOM_MIB`) → no GPU flags at all (no tensor split)
- Larger model → new entries get `-sm layer --tensor-split X,Y[,Z...] -fit off -b 512 -ub 512`
- On a hardware change existing entries get their `--tensor-split` value
  replaced, `-sm layer --tensor-split … -fit off` inserted (a single-GPU
  `-dev …` is removed) or the split flags removed when the model now fits on
  one GPU

### What Calibration (AIfred UI) Does on Top

"Calibrate context" in the AIfred UI runs the following for the selected model
(algorithm mode, `aifred/lib/calibration/flow.py`):

1. **Phase A: metadata + budget** — reads the GGUF metadata, waits for stable
   VRAM and builds the VRAM budget per GPU (headroom, extra margin for
   draft-sidecar profiles, reserves for a TTS engine or the VLM on the
   side-channel GPU)
2. **Phase 1: base configuration** — walks the cells (KV quality × GPU set),
   fewest GPUs first, highest KV quality first. For each cell a math
   projection runs first; only if it reaches the native context does a real
   probe run (with layer shifts on OOM). The first cell verified at native
   context becomes the base.
   - If no cell reaches native context: the verified results below native
     plus a best-effort probe of the best unverified cell are compared —
     highest KV quality first, then largest context, at least
     `MIN_USEFUL_CONTEXT_TOKENS` (32K)
3. **Hybrid mode** — only when no GPU-only configuration can be verified
   **and** the "Hybrid" toggle next to the calibration mode is enabled:
   reduces `-ngl` and offloads layers to the CPU. With the toggle off the
   calibration ends with an error.
4. **Phase E: speed variant** — for multi-GPU bases: a configuration with
   fewer GPUs than the base and the same KV quality, starting with the
   fastest GPU class and extending to the next class only if nothing there
   reaches `MIN_USEFUL_CONTEXT_TOKENS`. Written as a separate
   `<model>-speed` entry. If it reaches native context with the same KV
   quality it replaces the base instead; if its split equals the base split
   it is dropped.
5. **Phase D: write** — base (and speed) entry into the llama-swap YAML,
   results into `data/model_vram_cache.json`

Alternatively the calibration mode "🤖 AI" hands the whole search to an
LLM-driven calibrator (`aifred/lib/calibration/ai_agent.py`); the two modes
are exclusive, there is no fallback from one to the other.

Calibration refines the autoscan's rough VRAM-proportional split
with actual measurements. Strategy reference (SSOT):
[calibration-strategy.md](../architecture/calibration-strategy.md).

#### KV Quantization: Decision Logic

| Step | KV levels | Threshold | Comment |
|------|-----------|-----------|---------|
| Phase 1 (base) | f16 → q8_0 (q4_0 only when explicitly allowed, `min_kv="q4_0"`) | `MIN_USEFUL_CONTEXT_TOKENS` (32K) | The default flow prefers adding a GPU over dropping to q4_0 |
| Phase E (speed) | Same KV as the base | `MIN_USEFUL_CONTEXT_TOKENS` (32K) | Replaces the base if it reaches native context |

**Note:** Per the code comment in `flow.py`, full-precision KV is faster on
the GPUs used here (P40/V100/RTX 8000 have no fast quantized-KV attention
path) and has higher quality. That is why the search always starts with f16.

### How-to: Add a New Local GPU

1. **Install physically**, check drivers: `nvidia-smi` must show all GPUs
2. **Restart llama-swap**: `llama-swap-restart` (or `sudo systemctl restart llama-swap`)
   - The autoscan detects the new GPU via fingerprint comparison
   - **All profiles** (manual + autoscan) automatically get the new tensor split
3. **Run calibration**: in the AIfred UI, "Calibrate context" for important models
   (context and speed split are adapted to the new hardware configuration)
4. **Check performance**: verify tok/s, fine-tune split ratios if needed

### How-to: Add/Remove an RPC Worker (Remote GPU)

RPC is **not** supported by the autoscan — fully manual.

1. **Set up the worker**: `rpc-server -H 0.0.0.0 -p 50052` on the remote machine
2. **Test connectivity**: `bash -c 'echo > /dev/tcp/<IP>:<PORT>' && echo OK`
3. **New profile in the llama-swap config** (or adapt an existing one):
   ```yaml
   Modell-rpc:
     cmd: 'llama-server --model <path> -ngl 99 --rpc <IP>:<PORT> ...'
     ttl: 3600
     healthCheckTimeout: 900  # RPC models take longer to load
   ```
4. **AIfred RPC quick check**: before every inference, checks via TCP connect (3 s timeout)
   whether the worker is reachable. Immediate error message instead of waiting 15 min.
5. **No automatic tensor split**: llama.cpp distributes by VRAM automatically with RPC,
   but for optimal performance you may want to set `--tensor-split` manually
6. **Separate profiles**: local profile (CPU offload, fast loading) AND RPC profile
   (all GPU, slow loading) as separate entries — the user picks one in AIfred

### Why RPC Cannot Be Automated

- RPC endpoints are network resources — there is no local discovery mechanism
- A worker can be switched on or off → dynamic, not statically configurable
- The optimal distribution depends on network latency (not only VRAM)
- `healthCheckTimeout` and `ttl` must be adapted to the loading time

---

## llama-swap Configuration

### Installation

```bash
# llama-swap binary (Go, single file)
# Download from: https://github.com/mostlygeek/llama-swap/releases

# llama-server (part of llama.cpp)
# Build with CUDA support:
cd llama.cpp && cmake -B build -DGGML_CUDA=ON && cmake --build build -j
```

### Example Config (structure as written by the autoscan)

You normally do not write the config by hand — the autoscan creates it (see
[Automatic Model Discovery](#automatic-model-discovery-autoscan)). This
example shows the structure it produces; model names, paths and context
values are placeholders (`<…>`):

```yaml
# gpu_hardware: <fingerprint, see GPU Hardware Fingerprint>
models:
  # [autoscan]
  <Small-Model-Q8_0>:
    # Fits on the largest GPU (≤ 80 % of its VRAM) → no GPU flags;
    # f16 KV → no -ctk/-ctv
    cmd: /home/YOUR_USER/llama.cpp/build/bin/llama-server --port ${PORT} --model /home/YOUR_USER/models/<Small-Model-Q8_0>.gguf -ngl 99 -c <ctx> --flash-attn on -np 1 -t 4 --mlock --direct-io --jinja --no-context-shift --temp 0.8 --top-k 40 --top-p 0.95 --min-p 0.05 --repeat-penalty 1.0
    ttl: 1800   # model < 20 GB

  # [autoscan]
  <Large-Model-Q4_K_M>:
    # Multi-GPU (current machine: 2x RTX 8000 + 3x V100 → 2,2,1,1,1);
    # calibration chose q8_0 KV → -ctk/-ctv prepended to the default flags
    cmd: /home/YOUR_USER/llama.cpp/build/bin/llama-server --port ${PORT} --model /home/YOUR_USER/models/<Large-Model-Q4_K_M>.gguf -ngl 99 -c <ctx> -sm layer --tensor-split 2,2,1,1,1 -fit off -b 512 -ub 512 -ctk q8_0 -ctv q8_0 --flash-attn on -np 1 -t 4 --mlock --direct-io --jinja --no-context-shift --temp 0.8 --top-k 40 --top-p 0.95 --min-p 0.05 --repeat-penalty 1.0
    ttl: 7200   # model ≥ 20 GB

  # Hand-maintained CPU-only embedding profile (-ngl 0) → group "embed"
  bge-m3-567M-Q8_0-embed:
    cmd: /home/YOUR_USER/llama.cpp/build/bin/llama-server --port ${PORT} --model /home/YOUR_USER/models/bge-m3-567M-Q8_0.gguf --embedding --pooling cls -b 8192 -ub 8192 -c 8192 -ngl 0 …
    ttl: 1800
    env:
    - CUDA_VISIBLE_DEVICES=

groups:
  main:            # everything that occupies VRAM — one model at a time
    exclusive: true
    swap: true
    members:
      - <Large-Model-Q4_K_M>
      - <Small-Model-Q8_0>
  embed:           # CPU-only servers, stay loaded, never swap out "main"
    exclusive: false
    swap: true
    persistent: true
    members:
      - bge-m3-567M-Q8_0-embed
```

Notes:
- The sampling flags come from the GGUF metadata (`general.sampling.*`);
  the values above are the llama.cpp defaults the autoscan uses when the
  GGUF carries none.
- `llama-swap-restart` additionally runs `scripts/llama-swap-build-config`,
  which adds speculative-decoding flags (`--spec-type …`) and
  `--cache-reuse 256` (models without `--mmproj`) to the entries.
- The embedding profile needs both `-b` and `-ub` at 8192: an embedding
  model processes each input in one physical batch, and llama.cpp caps `-ub`
  at `-b` (default 2048). Without `-b 8192` every input over 2048 tokens fails
  with "input is too large to process" (2026-10-26: the memory recall of a
  scheduled job).
- A third group `vision` (persistent) holds the `-visiond` describer
  profiles when there are any.
- vLLM checkpoints also run under llama-swap as `-vllm` entries (seeded by
  the autoscan from `data/vllm_runtime.yaml`, calibrated separately).

### Starting llama-swap

```bash
# llama-swap on port 11435 (next to Ollama's 11434)
CUDA_DEVICE_ORDER=FASTEST_FIRST GGML_CUDA_GRAPH_OPT=1 \
  ~/bin/llama-swap --config ~/.config/llama-swap/config.yaml --listen :11435 --watch-config
```

### Systemd Service

System-level unit, identical to the one in
[deployment.md, section 5](deployment.md#5-set-up-systemd-services) (the
reference). `$USER`/`$HOME` are filled in by the shell when the heredoc is
written; adjust the two `$HOME/Projekte/AIfred-Intelligence` paths if you
cloned the repo elsewhere:

```bash
sudo tee /etc/systemd/system/llama-swap.service > /dev/null << EOF
[Unit]
Description=llama-swap - LLM Model Proxy
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
Group=$USER
ExecStartPre=$HOME/Projekte/AIfred-Intelligence/venv/bin/python \
    $HOME/Projekte/AIfred-Intelligence/scripts/llama-swap-autoscan.py
ExecStart=$HOME/bin/llama-swap \
    --config $HOME/.config/llama-swap/config.yaml \
    --listen :11435 --watch-config
Restart=on-failure
RestartSec=5
TimeoutStartSec=300
Environment=PATH=/usr/local/cuda/bin:/usr/local/bin:/usr/bin:/bin
Environment=LD_LIBRARY_PATH=/usr/local/cuda/lib64
Environment=CUDA_DEVICE_ORDER=FASTEST_FIRST
Environment=GGML_CUDA_GRAPH_OPT=1

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable llama-swap
```

```bash
# Service management (system-level → sudo, unless a PolKit rule allows it)
sudo systemctl start llama-swap
sudo systemctl status llama-swap
sudo journalctl -u llama-swap -f

# Maintenance restart after downloading a model or editing the YAML
llama-swap-restart
```

`llama-swap-restart` (`scripts/llama-swap-restart`, linked to
`~/bin/llama-swap-restart` by `install-services.sh`) stops the service, kills
leftover `llama-server` processes, waits for the VRAM to be released, deletes
orphaned lookup caches (`~/.cache/llama_lookup_*.bin`), runs
`llama-swap-build-config` and starts llama-swap again (autoscan runs as
`ExecStartPre`); after start it runs `llama-swap-build-config` a second time
for entries the autoscan just added.

### API Endpoints

| Endpoint | Description |
|---|---|
| `GET /v1/models` | All configured models |
| `POST /v1/chat/completions` | Chat (OpenAI-compatible) |
| `GET /running` | Currently loaded models |
| `POST /models/unload` | Unload a model manually |
| `GET /health` | Health check |
| `GET /ui` | Web UI for monitoring |

---

## Automatic Model Discovery (Autoscan)

The script `scripts/llama-swap-autoscan.py` automatically detects new GGUF models
and configures them for llama-swap. It runs as `ExecStartPre` before every llama-swap start.

### What the script does

0. **GPU hardware fingerprint** — compares current GPUs against stored fingerprint in config. If hardware changed (GPU added/removed), updates tensor-split in ALL local profiles automatically (see [GPU Management](#gpu-management-what-is-automatic-what-must-be-manual))
1. **Scan Ollama manifests** — reads Ollama manifests from system and user paths, finds GGUF blobs, creates symlinks with descriptive filenames in `~/models/`
   - Example: `sha256-6335adf...` → `Qwen3-14B-Q8_0.gguf`
   - Deduplication: multiple tags pointing to the same blob → longest/most descriptive name wins
   - Embedding models (BERT, nomic, etc.) are skipped
2. **Scan HuggingFace cache** — finds GGUFs in `~/.cache/huggingface/hub/` (active snapshot only), creates symlinks in `~/models/`
3. **Clean up** — removes dead symlinks, config entries whose model file is gone, stale skip-list entries and operating-point profiles (`data/operating_points/*.yaml`) whose model file is gone; maintains the `-visiond` describer profiles for models with an `mmproj-*.gguf` (creates them, sets `-c` to `VLM_NUM_CTX` from `aifred/lib/config.py`, removes variants of vanished VLMs)
4. **Detect new GGUFs** — scans `~/models/` recursively (subdirectories from `hf download --local-dir` included) and compares against existing entries in the llama-swap config (and the skip list). Skipped: `mmproj-*` files, speculative-decoding sidecars (`mtp-`, `eagle3-`, `dflash-`, `dspark-`), incomplete split GGUFs and embedding architectures
5. **Compatibility test** — each new model is briefly started with llama-server (max 6 seconds):
   - Process exits within 6s with an error → incompatible architecture detected (e.g. `deepseekocr`) → model is **not** added to the config
   - Process still running after 6s → server is up, architecture OK → model is added normally
   - Incompatible models are saved to `autoscan-skip.json` and **not re-tested** on subsequent starts
6. **First fit with `llama-fit-params`** — per new model and KV level (f16 → q8_0 → q4_0): binary search for the largest context at `-ngl 99`; if not even the lower bound (32768 or the native context, whichever is smaller) fits, a binary search for the best `-ngl` (hybrid). The first KV level that fits wins. Every GPU must keep `AUTOSCAN_HEADROOM_MIB` (1024 MiB) free. Without `llama-fit-params` next to `llama-server` the safe defaults apply (context ≤ 32768, q4_0 KV)
7. **Extend llama-swap config** — for each fitted model a YAML block marked `# [autoscan]` is appended: `-ngl`, `-c`, GPU flags, `-ctk/-ctv` (only for quantized KV), `DEFAULT_FLAGS_BASE` and the sampling parameters from the GGUF metadata; `ttl` by model size (see constants)
   - VL models (with a matching `mmproj-*.gguf`) automatically get a `--mmproj` argument
   - The config file is created from scratch if it does not exist yet
8. **Prepare VRAM cache** — entries in `data/model_vram_cache.json` (the full calibration is done later via the AIfred UI)
9. **Seed vLLM entries** — checkpoint directories (`config.json` + `*.safetensors`) under `~/models/` or in the HF cache get generic `-vllm` entries, if `data/vllm_runtime.yaml` exists
10. **Update groups** (when the config changed) — rewrites the whole `groups:` section: `main` (all VRAM-using models including `-speed` variants, `exclusive` + `swap`), `embed` (CPU-only profiles, `persistent`) and `vision` (`-visiond` profiles, `persistent`). This lets llama-swap enforce VRAM exclusivity between models.
11. **Normalize indentation** of the model sub-keys (fixes hand-edited entries)

### Run manually

```bash
venv/bin/python scripts/llama-swap-autoscan.py

# Remove all [autoscan] entries (with a timestamped YAML/cache backup)
# and re-scan + re-fit everything
venv/bin/python scripts/llama-swap-autoscan.py --recalibrate
```

### Typical output

Excerpt; `…` stands for machine-specific values:

```
=== llama-swap Autoscan ===

GPU hardware: RTX_8000:49152,RTX_8000:49152,Tesla_V100-PCIE-32GB:32768,…

Scanning Ollama models...
  + Symlink: Qwen3-14B-Q8_0.gguf → sha256-6335adf...
  = Exists:  Qwen3-8B-Q4_K_M.gguf
  ~ Skip:    nomic-embed-text-v2-moe:latest (embedding model)
  3 Ollama models found, 1 new symlinks created

Scanning HuggingFace cache...
  No HuggingFace cache found or empty.

Cleaning up...
Maintaining -visiond describer profiles...
  visiond profiles up to date

Scanning ~/models/ for GGUFs...
  1 model(s) skipped (known incompatible, remove from autoscan-skip.json to re-test):
    ~ Deepseek-OCR-3B-F16: unsupported architecture 'deepseekocr'
  Found 7 GGUFs, 1 new

Testing new models for llama-server compatibility...
  ✓ Qwen3-14B-Q8_0 (OK)

Calibrating new models (llama-fit-params)...
    GPU: single (model … MB = …% of largest GPU … MB)
  Qwen3-14B-Q8_0 (… MB, native context: 40,960):
    ✓ KV=f16, context=40,960 (min free: … MB)

Updating llama-swap-config.yaml...
  + Added: Qwen3-14B-Q8_0 (context: 40,960)
Updating VRAM cache...
  + Added: Qwen3-14B-Q8_0

Scanning for vLLM checkpoint directories...
  no vLLM checkpoint dirs found

Groups updated: main → [Qwen3-14B-Q8_0, Qwen3-8B-Q4_K_M]

Done. 1 added, 1 VRAM cache entries added.
```

### Configuration constants

| Constant | Default | Description |
|---|---|---|
| `MODELS_DIR` | `~/models/` | Directory for GGUF files and symlinks. Override: env var `AIFRED_MODELS_DIR` (the same variable `aifred/lib/config.py` reads) |
| `OLLAMA_PATHS` | `/usr/share/ollama/.ollama/models`, `~/.ollama/models` | Ollama model directories (system service, user installation) |
| `HF_CACHE_DIR` | `~/.cache/huggingface/hub` | HuggingFace cache root |
| `LLAMASWAP_CONFIG` | `~/.config/llama-swap/config.yaml` | llama-swap config file. Override: env var `LLAMASWAP_CONFIG` (also read by `aifred/lib/config.py`, `llama-swap-restart` and `llama-swap-build-config`) |
| `LLAMA_SERVER_BIN` | `~/llama.cpp/build/bin/llama-server` | Path to the llama-server binary — only used when no existing config entry contains a `llama-server` path |
| `LLAMASWAP_SMALL_MODEL_TTL_S` (config.py) | 1800 | Inactivity timeout in seconds for models < `LLAMASWAP_LARGE_MODEL_GB` |
| `LLAMASWAP_MAIN_MODEL_TTL_S` (config.py) | 7200 | Inactivity timeout in seconds for models ≥ `LLAMASWAP_LARGE_MODEL_GB` and every calibrated vLLM model (reloading takes minutes) |
| `LLAMASWAP_LARGE_MODEL_GB` (config.py) | 20 | Size threshold (GB, all split parts summed) between the two TTLs |
| `DEFAULT_NGL` | 99 | GPU layers for new entries |
| `DEFAULT_FLAGS_BASE` | `--flash-attn on -np 1 -t 4 --mlock --direct-io --jinja --no-context-shift` | Default llama-server flags; `-ctk <q> -ctv <q>` is prepended only when the fit picked a quantized KV cache |
| `DEFAULT_CONTEXT` / `FALLBACK_CONTEXT` | 32768 | Context when the GGUF metadata is unreadable / lower bound of the context search |
| `SINGLE_GPU_KV_ROOM_MIB` | 9680 | Less than this left next to the model file on the largest GPU → tensor split |
| `AUTOSCAN_HEADROOM_MIB` | 1024 | Minimum free VRAM per GPU in the `llama-fit-params` projection |
| `AUTOSCAN_SKIP_FILE` | `autoscan-skip.json` next to `LLAMASWAP_CONFIG` | Persistent list of incompatible models |
| `COMPAT_TEST_TIMEOUT` | 6 | Seconds to wait during compatibility test |

### Managing the skip list

Incompatible models are stored in `autoscan-skip.json` next to the config
(default `~/.config/llama-swap/autoscan-skip.json`):

```json
{
  "Deepseek-OCR-3B-F16": "unsupported architecture 'deepseekocr'",
  "Qwen3-VL-8B-Q4_K_M": "missing GGUF metadata key 'qwen3vl.rope.dimension_sections' — Ollama blob missing llama.cpp metadata; download official GGUF from HuggingFace"
}
```

After a llama.cpp update that adds the missing architecture: delete the entry from the file.
On the next llama-swap start, the model will be tested again and automatically added if compatible.

---

## AIfred Integration

llama-swap is OpenAI-compatible. In AIfred it is registered as a dedicated backend:

- Backend type: `llamacpp`
- URL: `LLAMACPP_URL` env var or `http://localhost:11435/v1`
- API key: dummy (local service)
- Model name in AIfred = model key in the llama-swap config
- Config path: `~/.config/llama-swap/config.yaml` (XDG standard), override via env var `LLAMASWAP_CONFIG`
- vLLM entries (`-vllm`) live in the same llama-swap catalogue and are reached through the same URL

---

## Sources

- [llama.cpp GitHub](https://github.com/ggml-org/llama.cpp)
- [llama-swap GitHub](https://github.com/mostlygeek/llama-swap)
- [ik_llama.cpp (Graph Parallel)](https://github.com/ikawrakow/ik_llama.cpp)
- [NVIDIA CUDA Graphs Blog](https://developer.nvidia.com/blog/optimizing-llama-cpp-ai-inference-with-cuda-graphs/)
- [NVIDIA RTX LLM Acceleration](https://developer.nvidia.com/blog/open-source-ai-tool-upgrades-speed-up-llm-and-diffusion-models-on-nvidia-rtx-pcs)
- [LocalScore.ai Benchmarks](https://www.localscore.ai)
- [llama.cpp Multi-GPU Discussion](https://github.com/ggml-org/llama.cpp/discussions/15013)
- [eGPU LLM Performance Impact](https://egpu.io/forums/pro-applications/impact-of-egpu-connection-speed-on-local-llm-inference-in-multi-egpu-setups/)
- [FA on Pascal: Issue #19020](https://github.com/ggml-org/llama.cpp/issues/19020) — FA is model-dependent, faster for Qwen3
- [FA Pascal Implementation: PR #7188](https://github.com/ggerganov/llama.cpp/pull/7188) — FA without Tensor Cores
- [Ollama KV Quant](https://smcleod.net/2024/12/bringing-k/v-context-quantisation-to-ollama/) — Q8/Q4 KV in Ollama
- [FA + P40 Gibberish Fix: Issue #7400](https://github.com/ggml-org/llama.cpp/issues/7400) — MoE+FA bug, fixed
