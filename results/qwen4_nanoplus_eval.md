# Qwen 4 NanoPlus on BIRD MiniDev

Full eval split, C0-ddl+hints, 150 paired questions. Execution accuracy uses SQLite result-set equality. Parentheses show Wilson 95% intervals in percent.

| Metric | Qwen 3.5 9B | Qwen 4 NanoPlus |
|---|---:|---:|
| Execution accuracy | 76/150 · 50.7% (42.7–58.6) | 91/150 · 60.7% (52.7–68.1) |
| Simple | 24/43 · 55.8% (41.1–69.6) | 29/43 · 67.4% (52.5–79.5) |
| Moderate | 38/74 · 51.4% (40.2–62.4) | 41/74 · 55.4% (44.1–66.2) |
| Challenging | 14/33 · 42.4% (27.2–59.2) | 21/33 · 63.6% (46.6–77.8) |
| Valid SQL count | 135 | 144 |
| Input tokens | 129185 | 130843 |
| Output tokens | 10073 | 11493 |
| Total tokens | 139258 | 142336 |
| Total inference (s) | 410.51 | 2801.32 |
| Mean (s) | 2.74 | 18.68 |
| Median (s) | 2.27 | 16.61 |
| P95 (s) | 5.26 | 36.84 |

Qwen 4 minus Qwen 3.5 was +10.00 percentage points. Only Qwen 4 answered 25 correctly and only Qwen 3.5 answered 10 correctly. The two-sided exact paired McNemar test gave p = 0.0166738.

Qwen 4 mean time to first token was 14.33 s. 0 generations reached the 512-token limit. The baseline CSV does not record time to first token.

## Method

* Baseline from [per_question.csv](per_question.csv), experiment 01_metadata, C0-ddl+hints. Recorded qwen3.5:9b NVFP4, digest d63f830f28d5, Ollama 0.40.16 MLX, Promptfoo 0.125.1.
* IsValorum/Qwen4-35B-A3B-VAL-APEX-NanoPlus-V3-Abliterated-GGUF, LM Studio llama.cpp 2.89.0 on Apple M3 Pro, 18 GB, 20/41 layers on Metal, six CPU threads, BF16 enabled. No Ollama for Qwen 4. Promptfoo 0.125.1 replayed locally generated SQL for scoring.
* Frozen eval prompts from commit 6bec77e, DDL and evidence, greedy decoding, thinking off, 4096 context, cache cleared per question. Prompt manifest SHA-256 2c055226cc91790bfd16e0fff7d065e5b2590af70c2776c09ced0acb44496014.
* GGUF shard SHA-256 values in order are 61f382d06d10af5359183cfb0a7209571cd553785430e3535822a392bc58a8ec, ba7b81e4ee53e260f81c2d85a48acc4ee0c27c92d7cdd7df4e256eca2598f691.
* Qwen 4 timing covers prompt processing through generation, excluding load, warmup and SQL scoring. Baseline timings are recorded LLM calls. Runtime, quantization, chat templates and tokenizers differ, so this compares deployments. The earlier 30-question pilot overlaps this split and is not independent evidence.

[Qwen 4 per-question metrics](qwen4_nanoplus_eval.csv)
