# Decision log

Each entry records a choice, the alternatives considered, the evidence, and the tradeoff.
Newest at the bottom.

---

## D1 — Local model: Qwen3.5-9B (main) + Qwen2.5-Coder-7B (check)
- **Context:** MacBook Pro M3 Pro, 18 GB unified memory. About 12 GB is usable by the GPU, and that must also hold the KV cache for 8–16K-token prompts.
- **Options:** qwen2.5-coder 7B (4.7 GB), qwen3.5 9B (6.6 GB Q4), 14B models (~9 GB), nemotron-3-nano 4B, nemotron-3.5-bolt e4b (7.9 GB, multimodal).
- **Choice:** `qwen3.5:9b` with thinking disabled as the main model, and `qwen2.5-coder:7b` reruns the headline configs.
- **Tradeoff:** The 9B model is newer and likely stronger but slower. Running two models lets us ask whether the paper's gains depend on model strength. 14B would squeeze the context budget. Thinking mode is off because it multiplies latency, and the paper's pipeline uses a non-reasoning model (GPT-4o).
- **As actually pulled (corrected 2026-11-17):** the "6.6 GB Q4" above was the pre-pull estimate. Ollama 0.40.16 serves `qwen3.5:9b` as 9.7B parameters, **nvfp4** quantization, on the **MLX** runner (7.6 GB), digest `d63f830f28d5`, pulled 2026-11-16 08:56. All 7,530 cached LLM calls behind experiments 01–05 were made after that pull with that tag, so every result comes from this one build. The runner didn't record this per run until Phase 5; it now writes a provenance footer (Ollama, promptfoo and Node versions, model digest) into each `results/*.md`.

## D2 — Eval set: stratified 150 per config + all unique questions for headline configs
- **Tradeoff:** A 95% CI on one accuracy at n=150 is about ±8 pp. Comparisons use paired McNemar tests on the same questions, which detect smaller differences. The full set costs about 3× more compute per config.

## D3 — Dedupe MiniDev to 498 unique questions
- **Evidence:** `mini_dev_sqlite.json` has 500 entries, but qid 137 and qid 138 each appear twice, identical. Found by the gold-cache completeness test.
- **Choice:** Key everything by `question_id` and evaluate 498 unique questions.
- **Tradeoff:** Our "full set" numbers are over 498, not 500, so they differ trivially from the paper's denominator. Keeping the duplicates would double-weight two questions.

## D4 — Cache gold results; per-question timeout = max(30 s, 2 × gold runtime)
- **Evidence:** Two gold queries are slow on SQLite: qid 701 (`codebase_community`) takes 183 s, and qid 518 (`card_games`) takes 37 s. The other 496 take 9 s combined.
- **Problem:** BIRD's official evaluator uses a fixed 30 s timeout. Here, the gold query itself would time out, so those questions would score wrong for every config, which is silent noise.
- **Choice:** Run all gold queries once (`scripts/cache_gold.py`, ~4 min) and store the rows in a pickle. Predictions get max(30 s, 2× that question's gold time).
- **Tradeoff:** A slight departure from the official harness, documented here. It also halves eval time, because gold never re-runs.

## D5 — Keep SQLite as the execution engine (DuckDB evaluated and rejected for scoring)
- **Question:** Would DuckDB be faster? (User question, 2026-11-16.)
- **Experiment:** All 500 gold queries run on DuckDB 1.x, attached to the same `.sqlite` files through the `sqlite` extension, then compared against SQLite results.

  | | SQLite | DuckDB |
  |---|---|---|
  | Total time, 500 gold queries | 230 s | 5 s |
  | qid 701 / qid 518 | 183 s / 37 s | 0.04 s / 0.06 s |
  | Median per query | 0.9 ms | 2.7 ms |
  | Same result as SQLite | — | **365 / 500 (73%)** |
  | Errors | — | 73 (`IIF` missing, VARCHAR vs INT comparisons, parser and conversion errors) |
  | Different result | — | 62 (float rounding, REAL as float32, division semantics, `inf` vs NULL) |

- **Choice:** Keep SQLite for executing and scoring SQL.
  1. **Correctness:** The benchmark's ground truth *is* SQLite semantics (dynamic typing, `IIF`, `strftime`, integer division). On DuckDB, 27% of the gold queries fail or change answer, so the metric itself would be wrong.
  2. **Comparability:** The paper and the leaderboard both use SQLite EX.
  3. **Speed is not the bottleneck:** After gold caching, a prediction executes in about 1 ms (median). An LLM call takes about 5–15 s. Execution is under 0.1% of runtime.
- **Where DuckDB *does* fit:** Phase 2 profiling (full-column scans for distinct counts, top-k, min/max over the 600 MB football DB) is pure statistics, not SQL semantics. DuckDB's columnar engine should speed it up a lot. We'll measure when building it, and watch for SQLite mixed-type columns (the `sqlite_all_varchar` option).
- **Lesson for evals:** A faster engine that changes the answers changes the metric. Validate the evaluator against ground truth before optimizing it.

## D6 — Three frozen splits: dev (30) / eval (150) / test (468)
- **Choice:** Stratify by (db_id × difficulty) with seed 42 and largest-remainder allocation (`scripts/make_subset.py`, committed as `data/subset_ids.json`).
  - `dev`: the only questions we look at while iterating on prompts.
  - `eval`: every ablation config runs here. Disjoint from `dev`.
  - `test`: all 468 non-dev questions, for the headline configs.
- **Why:** Any question used to tune prompts inflates its own score. Keeping `dev` out of `eval` and `test` makes every reported number held-out.
- **Tradeoff:** The headline set is 468, not the paper's 500. The difficulty mix stays proportional (eval: 43 simple / 74 moderate / 33 challenging).

## D7 — promptfoo harness: one Python provider whose config *is* the ablation
- **Choice:** One custom provider (`promptfoo/providers/pipeline.py`). Its YAML `config:` maps 1:1 onto a frozen `PipelineConfig` dataclass. Unknown keys raise, after stripping promptfoo's own injected keys such as `basePath`, so a typo can't silently run the wrong ablation.
- **Alternative:** promptfoo's built-in `ollama:chat` provider with prompt templates. That's simpler for single-call configs, but it can't express multi-step pipelines (schema linking, voting, correction). It would also give us two code paths to keep consistent.
- **Tradeoff:** Prompts are built in Python (`src/birdeval/prompts.py`) instead of in promptfoo's prompt files, so the promptfoo UI shows the question rather than the full prompt. Mitigation: the provider returns the raw model reply in its metadata, and the prompts live in one small module.
- **Scoring:** A Python assertion computes BIRD EX against cached gold rows looked up by `question_id`. Gold SQL is never a test variable, so it can't leak into a prompt. It emits `namedScores` for `ex` and `valid_sql`.

## D8 — Two-pass runner to keep Ollama's prefix cache warm
- **Evidence:** promptfoo's evaluator iterates `for test: for provider:`, as read from `dist/src/evaluator-*.js`. Ollama keeps one KV-cache slot, so several configs in one eval would alternate prompts and miss the cache on every call. The smoke test showed a cache hit cuts prefill from ~4–6 s to ~0.3 s.
- **Choice:** `scripts/run_ablation.py` warms up each config alone (`--filter-providers`, tests sorted by DB, concurrency 1), filling birdeval's disk cache. It then runs one combined eval where every call is a cache hit, giving promptfoo's side-by-side comparison view.
- **Tradeoff:** Each eval is executed twice, but the second pass costs only SQL execution time. Latency is reported from the original call timings stored in the cache, not promptfoo's `latencyMs`, which shows ~0 on cache hits.

## D9 — Evaluator verified against BIRD's official code
- **Check:** The official `evaluation/evaluation_ex.py` (`calculate_ex`) is `set(predicted_res) == set(ground_truth_res)` on raw `fetchall()` tuples. It has no rounding or normalization, and errors and timeouts score 0. Ours is identical, apart from the per-question timeout in D4.
- **Minor difference:** We decode invalid UTF-8 bytes with replacement characters instead of raising. Both gold and prediction go through the same path, so comparisons stay consistent.

## D10 — Canonical schema rendering for every metadata variant
- **Choice:** Schemas are rendered from SQLite PRAGMAs (columns, primary keys including composite ones, and foreign keys) into one canonical `CREATE TABLE` format. Metadata is attached as an end-of-line `-- comment` per column. A test asserts that C1 minus its comments is byte-identical to C0.
- **Details:**
  - BIRD descriptions that merely repeat the column name are dropped. For example, frpm's `CDSCode` is described as just "CDSCode". Dropping these saves tokens without losing information.
  - BIRD's "commonsense evidence:" label is stripped, but the text after it is kept.
  - SQL keywords used as identifiers are quoted, e.g. financial's table `order`.
- **Tests caught:** Composite primary keys rendered as invalid DDL, and the `order` table being unquoted. Both are fixed, and every rendered schema is now executed in an in-memory SQLite and compared with the real DB.
- **Size:** BIRD value descriptions roughly double some schemas (`california_schools`: 5.5K → 13K chars). That makes them a prime candidate for trimming experiment T3.

## D11 — Profiling: SQLite stats → English profile → LLM short/long summaries
- **Engine:** SQLite (resolves D5's open question). All 798 columns profile in 65 s, so speed is a non-issue. SQLite's `typeof()` also exposes *how values are stored*: numbers stored as TEXT, mixed storage classes. The paper's Q1260 (`RF < 20` on a TEXT column) is exactly this trap, and DuckDB's SQLite scanner would hide it by coercing types.
- **Profile contents:** The paper's §2.1 English format (NULLs, distinct count, min/max, top-10 values), plus:
  - the storage class,
  - value-length range,
  - "looks numeric" and "looks like JSON" flags,
  - dominant format patterns (`9999-99-99` vs `999999`). Patterns are only reported when one format covers ≥30% of the sample and the top-10 list doesn't already show every value.
- **Summarizer inputs:** table name, sibling column names, column name, declared type, and the English profile. **The BIRD SME descriptions are deliberately excluded.**
  - *Tradeoff:* The paper's summarizer also saw "the provided metadata for this field". Excluding it makes C2 a clean test of *fully automatic* metadata vs SME metadata (C1). It may understate profiling's gain relative to the paper's Table 1.
- **Same model** (`qwen3.5:9b`, thinking off) writes the summaries, using JSON-schema-constrained output. The summaries are an artifact generated once. The `qwen2.5-coder:7b` check reuses them, so the model-size comparison isolates SQL generation.
- **Prompt fixes from an 8-column trial** (before any eval questions were involved):
  1. The model claimed an INTEGER column was "stored as text". *Root cause:* the profile quotes every value (`'14872'`) and never stated the storage class. *Fix:* the profile now always states it.
  2. Long summaries were about 100 tokens and padded with generic advice ("preserve leading zeros" on columns with none). *Fix:* "at most 60 words; state only facts supported by the profile; no generic advice". Average length dropped about 45%, and the call time went from 7.5 s to 5.3 s.
- **Ops lesson:** CPU-heavy jobs running beside the LLM batch tripled per-call latency (JSON-constrained decoding uses CPU), from 5 s to ~17 s.

## D12 — Value index: MinHash-LSH on character 3-shingles (paper §3)
- **What's indexed:** Up to 10,000 distinct values per column (paper: N=10000), for non-numeric, non-JSON columns whose values are ≤100 chars. That's 302 columns and 531K values; it builds in 38 s and takes ~245 MB of pickles (gitignored, rebuildable).
- **Lookup:** Candidate keys come from LSH (64 perms, threshold 0.5) and are re-scored by exact shingle Jaccard (≥0.6). The best match per column is returned.
- **Validation:** Reproduces the paper's §3.1 example exactly: `'Fresno County Office of Education'` maps to `frpm.District Name`, `satscores.dname`, and `schools.District`. It also resolves three dev-slice failures (`Coldsnap` → `sets.name`, `banned` → `'Banned'`, `csgillespie` → `users.DisplayName`). Both are locked in as tests.
- **Alternative:** Exact `LIKE` lookups against the live DB, the CHESS-style approach. That's simpler at this scale, but the paper argues it doesn't scale to industrial DBs, and it misses near matches.

## D13 — One global context size (24,576) plus a truncation guard
- **Measured prompt sizes** (tokens, calibrated on 120 real prompts at 3.67 chars/token):

  | DB | C0 DDL | C1 BIRD | C2 profile (long) | C3 fused (long) | C3 fused (short) |
  |---|---|---|---|---|---|
  | european_football_2 | 1,951 | 3,942 | 17,003 | 18,995 | 12,112 |
  | card_games | 840 | 3,417 | 9,880 | 12,456 | 7,977 |
  | california_schools | 707 | 3,696 | 7,692 | 10,681 | 7,244 |
  | toxicology (smallest) | 304 | 551 | 1,215 | 1,462 | 1,000 |

  Profiling metadata multiplies prompt size **5–10×** over DDL. This quantifies the paper's motivation for schema linking.
- **Finding:** Ollama's **MLX runner** (used by `qwen3.5:9b`) ignores `num_ctx`. A 19,696-token prompt is processed in full even with `num_ctx=4096`, and `ollama ps` keeps showing 8192. The llama.cpp runner (likely used by `qwen2.5-coder:7b`) *does* enforce it and would silently truncate the schema.
- **Choice:** `DEFAULT_NUM_CTX = 24576` for every config and model, so configs stay identical. `chat()` raises if `prompt_tokens >= num_ctx`, so truncation can never silently masquerade as a "metadata doesn't help" result.
- **Cost:** A cold 19.7K-token prefill takes 77 s (257 tok/s). The next question on the same DB reuses the prefix and takes 14 s. Grouping tests by DB (D8) is what makes the C2/C3 configs affordable.
- **Memory:** Ollama reports 16 GB for the loaded model, and swap rose from 5.9 to 8.5 GB during the 19.7K test. It runs, but this is the ceiling. 14B models were the right call to skip (D1).

## D14 — Audit the generated metadata before using it
- **Choice:** Grade a seeded random sample of 20 long summaries against their source profiles (`scripts/audit_summaries.py` → `docs/summary_audit.md`).
- **Result:** 60% OK, 20% MINOR, 20% WRONG.
  - 1 of the WRONG cases is a copied-number error: 836 NULLs became 83,600.
  - 3 are wrong *meanings* of cryptic codes: the X/Y formation-coordinate columns were read as "player identifiers", and `UG` was expanded as "undergraduate" instead of "ungraded".
- **Interpretation:** Profiles are strong on formats and literals and weak on semantics. This predicts that C2 should help most where failures are literal or format errors, and that C3 (fused) should beat both C1 and C2. Those are testable hypotheses for the ladder.
- **Why it matters for evals:** Generated metadata is an *input* to every downstream config. If it isn't measured, a bad C2 result can't be told apart from bad metadata or a bad technique.

## D15 — Schema linking implementation (paper §3), and oracle linking
- **Algorithm:** Five schema variants (focused/full × short/long/fused metadata). Each generates draft SQL, and we collect its fields and string literals.
  - If a literal is found by the value index (Jaccard ≥ 0.85) only in fields the draft doesn't use, those fields are added and the model gets **one** revision prompt (`max_retry=1`).
  - The union of fields across variants is the linked schema.
  - The final SQL is generated on that schema with fused metadata.
  - If no draft parses, we fall back to the full schema (recall over precision).
- **Focused schema:** top-15 columns by embedding similarity to the question (plus the hint when hints are on), plus columns whose sampled values match 1–6-word n-grams or quoted strings of the question.
  - The renderer adds the PKs of kept tables and FKs (both ends) between them, so joins stay writable.
  - *Bug caught by a test:* with a 4-word n-gram cap, "Fresno County Office of Education" (5 words) only matched *county* columns. That's exactly the confusion in the paper's example, so the cap was raised to 6.
- **Shared prompt builder** (`promptbuild.py`): the `full_maximal` draft is byte-identical to the C2 prompt, so it's served from the LLM cache, and the two pipelines can't drift. Verified: all 240 dev prompts from experiment 01 still hit the cache after the refactor.
- **Field extraction:** sqlglot's `qualify` resolves aliases and unqualified columns to base tables. On all 498 gold queries, every query yields fields and none are fake columns. A regex cross-check's 61 "misses" were all false alarms: table names, `COUNT()`/`date()`, words inside multi-word column names.
- **Diagnostic `link_recall`:** the share of the gold SQL's fields that survive linking. It's computed from gold SQL *after* generation and only reported in metadata, never shown to the model. It separates "linking dropped a needed column" from "the model wrote bad SQL with the right columns".
- **Oracle (C4-oracle):** fields come from the gold SQL. This is the paper's "perfect schema linking" upper bound and is labelled as oracle everywhere.
- **Tests (LLM stubbed, no Ollama):**
  - The paper's §3.1 walkthrough, end to end: a draft using `frpm.County Name` triggers a revision listing `schools.District`, and the revised fields are linked.
  - No revision happens when the literal is in a used field.
  - Prompt identity with C2.
  - The oracle restricts the schema to gold tables.
- **Cost (expected):** 5 drafts (1 cached) + revisions + 1 final, about 6–8 LLM calls per question vs 1. Measured on dev after the eval run, because LLM calls during the run would thrash Ollama's prefix cache and distort its timings.

## D16 — Few-shot pools: train (paper) *and* a same-DB query log
- **User decision (2026-11-16):** run both. The first choice was train only, then the user changed it to train + query log.
- **C5-train** uses `birdsql/bird23-train-filtered`: 6,601 question/SQL pairs over 69 databases, **none** of them MiniDev DBs. This is the paper's setup.
- **C5-querylog** uses `birdsql/bird_sql_dev_20251106` (the revised BIRD dev): 1,534 questions on the same 11 DBs, minus all 498 MiniDev question IDs, minus 1 entry whose SQL is identical to an eval gold query (dev 863 ≡ eval 875). That leaves **1,035**. Retrieval is restricted to the question's own database, which is what a per-database query log means. This mirrors the paper's §5–6 argument that query logs are the realistic source of few-shot examples.
  - **Kept, on purpose:** 11 near-duplicate siblings (question similarity > 0.85, e.g. "tallest" vs "dumbest superhero"). A real query log contains exactly these. Each test records the IDs of the examples it retrieved, so the analysis can measure whether C5-querylog's gain comes from near-duplicates.
- **Retrieval** (paper §4 / [LPKP24]): the LLM masks names, values, numbers and dates in every question. Masked questions are embedded (nomic) and the top-k=8 retrieved (paper: 8). Eval questions are masked from their text only.
  - *Tradeoff:* LLM masking costs ~1.5 h of GPU time, batched 25 per call with a per-item fallback if the item count is wrong. Heuristic masking would be free but asymmetric: train questions could use their gold SQL literals, eval questions could not.
- **Placement:** examples go in the **final** call only, after the schema and before the question. C5's linking drafts stay byte-identical to C4's (cache hits), and the schema-first prefix caching still works. With no examples the prompt is unchanged byte for byte (verified: 240/240 cache hits).
- **Hints in examples** are shown only when the run itself uses hints, so a no-hints config never sees evidence-style text.
- **Download sizes:** 2.65 MB + 0.79 MB (train) + 0.95 MB (dev), instead of the 8.9 GB `train.zip`. Few-shot needs only question/SQL text, not databases.

## D17 — Few-shot framing iterated on dev; value-index ties made deterministic
- **Why (2026-11-16):** on the 30-question dev slice, C5 *hurt* with hints on (C4+h 53.3 → C5-querylog+h 30.0; 3 fixed, 10 broke). Rebuilding the prompts from the cache showed no harness bug. The model copied from the examples: a literal from a near-duplicate (`= 5` for "7"), dropped filters, example-shaped extra columns, T1/T2 alias mix-ups.
- **Two candidate fixes, each one change away from its parent** (`promptfoo/configs/03b_fewshot_framing.yaml`, dev only):
  - `fewshot_framing: separated` ends the example block with a hand-off line (`prompts.FEWSHOT_HANDOFF`), so the real question isn't read as a ninth example.
  - `fewshot_example_hints: false` hides the examples' own BIRD hints. They are noisy (one says `= 16` while its SQL says `= 10`) and can teach the model that SQL may ignore the hint.
- **Defaults keep the original prompt byte for byte**, so the original C5 stays a valid, cached config and is reported alongside the fix.
- *Tradeoff:* choosing a prompt after looking at results is tuning. This is allowed on dev and only on dev (project rule). The chosen framing is frozen *before* any eval-split run, and the dev numbers are labelled as iteration, not results. With n=30 this pick is noisy; the eval split is the real test.
- **Determinism bug found along the way:** `valueindex.lookup` iterated `lsh.query()` (a set), so among equal-similarity matches the example value and the order of the matched columns depended on `PYTHONHASHSEED`. That text goes into the literal-revision prompt, so one dev prompt changed between processes (found as a cache miss that recurred under every hash seed). Fix: iterate keys in index order. A regression test runs `lookup` under 3 hash seeds and fails on the old code. Experiment 01 is unaffected (no linking). The 02/03 dev runs were redone after the fix.

## D18 — Which promptfoo features we use, and which we skip
A review of promptfoo 0.125.1 against this setup (2026-11-16). Each claim below was checked in the installed code, not just the docs.
- **Adopted:**
  - The provider returns top-level `prompt` (the final call's messages) and `latencyMs` (the original summed latency). The viewer shows them as "Actual Prompt Sent" and real latency, instead of the YAML placeholder `{{question}}` and ~0 ms replay time. Verified in the viewer.
  - `derivedMetrics` `EX_pct` and `valid_sql_pct` (`100 * ex / __count`). On dev they match the pandas numbers exactly.
  - `--tag split=… --tag experiment=…` on every combined eval.
  - `REQUEST_TIMEOUT_MS` = 30 min in the runner's environment. The Python provider's default limit is 300 s *per test*, which is a whole pipeline here. The slowest dev question took 181 s, and voting (C6) triples the calls.
  - **Cache-only combined pass:** the runner sets `BIRDEVAL_CACHE_ONLY=1`, so `llm.chat` raises `CacheMiss` instead of calling Ollama at `-j 4`. The runner fails if any row has a provider error. Without a warm-up (`--no-warmup`), the combined pass runs at `-j 1` with live calls.
- **Skipped, with reasons:**
  - *promptfoo's cache:* its key hashes the provider script but not the modules it imports (`src/birdeval/*`), so a pipeline edit would replay stale answers. Our cache keys on the exact Ollama request instead.
  - *`--resume` / `retry`:* they refuse `--no-write`, which the warm-ups use. A restart is already cheap: finished calls come back from our disk cache.
  - *`--repeat`:* with temperature 0, a fixed seed and our cache, repeats are identical. Run-to-run instability needs different seeds, which is a `PipelineConfig` field.
  - *Native `ollama:chat` provider for the single-call configs:* it reports no prefill/decode timings. It would also bypass our cache and the shared prompt builder, which keeps linking's `full_maximal` draft byte-identical to C2. One code path for all configs matters more than less code for a few.
  - *Python test generators:* frozen, committed YAML fits "freeze the eval set" better.
  - *`extensions` hooks:* the `afterAll` return value isn't saved, so `analysis/analyze.py` stays separate.
  - *OTLP tracing:* per-call timelines for linking would be nice in the viewer, but they need OpenTelemetry packages. Possible for Phase 5.
- **Revisited in D23** (experiment 08): the native provider, promptfoo's cache, built-in assertions and an LLM judge, for the single-call C1 config.

## D19 — Voting (C6): parent config, diversity, and the vote rule
Paper §4: three candidates, diversified by "changing the LLM randomization seed" and by "randomizing the order of the (schema linking-reduced) schema fields". Each is executed, results become sets, two agreeing candidates win, else one is picked at random. Implementation: `src/birdeval/voting.py`, `PipelineConfig.votes` / `vote_temperature`, config `04_voting.yaml` (2026-11-17).
- **Parent is C4, not C5.** The original ladder stacked voting on few-shot. On eval, few-shot gave no gain (querylog-sep = C4 exactly; train-sep −8 pp with hints), so C6 = C4 + voting. That keeps C6 one change from the best non-oracle config.
- **Candidate 0 is exactly C4's final call** (same messages, seed, T = 0), so it is a cache hit and the parent's answer is always on the ballot. Candidates 1..k−1 shuffle column order within each table (`shuffle_seed = i`) and use seed 42 + i.
- **Temperature 0.7 for candidates 1..k−1, fixed a priori.** At T = 0 decoding is greedy and a seed change does nothing, so the paper's "seed" diversity needs sampling. 0.7 is Qwen's recommended non-thinking setting. Not tuned on dev or eval. The sub-ablation `C6-shuffle` (T = 0) measures how much diversity the order shuffle alone gives.
  - *Tradeoff:* this breaks "temperature 0 everywhere", which the project rule limits to single-candidate runs. Results stay reproducible because the seed is fixed and every reply is cached.
- **Vote rule:** execute read-only with a fixed 30 s timeout. A gold-derived timeout (as the EX scorer uses) would let the gold query's runtime influence selection. Failed candidates don't vote. Group by `frozenset(rows)`, BIRD's EX equality. The largest group wins; ties go to the group with the lowest index; if nothing executes, candidate 0.
  - *Deviation:* the paper breaks ties at random. Ours falls back to the C4 answer, so every C6-vs-C4 difference comes from an actual majority, and runs are deterministic.
- **Diagnostics** (metadata only, never in a prompt): candidate SQLs, group sizes, winner, unanimity, distinct-SQL count. Analysis adds **pass@k**: any candidate correct, scored against gold. It is the ceiling for a perfect selector, the selection analogue of oracle linking.
- **Cost:** k − 1 extra final calls, short because they run on the linked schema. Candidate execution time is added to `latencyMs`.

## D20 — SQL sanity checks (C7): detectors, calibration, correction loop
Paper §4: candidates are checked for "SQL constructions that are likely to indicate an incorrect response". On a hit, "the LLM is asked for a correction with up to three retries". Then the vote. Implementation: `src/birdeval/sqlchecks.py`, `pipeline.correct`, `PipelineConfig.checks` / `check_retries`, config `05_checks.yaml` (2026-11-17).
- **The paper's four checks, as sqlglot detectors.** Aliases and unqualified columns resolve to base tables through the linking qualifier. Each check is scoped to its own SELECT, so a subquery's filter doesn't cover the outer query (a test caught that bug).
  - `null_order`: `ORDER BY f` ascending.
  - `null_min`: `MIN(f)` in the select list.
  - Both fire only when no predicate in that SELECT's WHERE/ON/HAVING already rules out NULL for f (`IS NOT NULL`, or a comparison like `f > x`).
  - `minmax_subquery`: `= / IN (SELECT MAX|MIN(...))`.
  - `concat`: `||` or CONCAT over fields in the output.
- **NULL guard (deviation):** the two NULL checks fire only if f actually holds NULLs in the database. Otherwise a correction can't change the result and only costs a call.
  - Note: SQLite's `MIN()` already ignores NULLs, so `null_min` can change a result only in edge cases. It's kept because the paper names it, and its effect is reported separately.
- **Calibrated on the query-log pool, never on eval:** the detectors were run over the gold SQL of the 1,035 BIRD dev questions outside MiniDev (same 11 DBs). A check firing on more than 10% of gold queries would encode a style BIRD's authors don't share; that threshold was fixed before looking. Firing rates: `null_order` 0.7%, `null_min` 0.2%, `minmax_subquery` 2.6%, `concat` 1.1%, so all four are kept.
- **Correction loop**, per candidate and before the vote:
  - Each retry sends the candidate's own messages, the current SQL as an assistant turn, and a user turn listing every check that fired. T = 0, same seed as the candidate.
  - After a revision, the checks run again, up to 3 retries.
  - A revision that fails to execute is rejected while the current SQL runs, because a correction must not create an error.
  - The loop stops when a revision is rejected or unchanged, since a T = 0 retry would only repeat it.
  - The original SQL, the checks that fired, the retries and the final SQL go to metadata.
- **Configs**, both one change from their parent: C7 = C6-vote + checks (C6-vote was the pre-registered C6; picking C6-shuffle after its eval result would be selection on eval), and C4-checked = C4 + checks, which isolates the checks from voting.
- *Tradeoff:* checks only see what they're written for. On this model they may fire rarely, in which case C7 ≈ C6 by construction. The firing rate is reported first so that "no effect" can be told apart from "rarely triggered".

## D21 — Prompt trimming (T1–T4): base config, the four trims, and how they're read
Research question 4: which prompt sections can be removed without a real accuracy loss, and what each one saves. Implementation: `PipelineConfig.profile_detail` / `profile_values` / `bird_values` / `system`, `profiling.mask_literals`, `prompts.SYSTEM_MINIMAL`, config `06_trimming.yaml` (2026-11-17).
- **Base is C3, not C7 (deviation from the plan's "best non-oracle config").** About 90% of C7's 20.5K prompt tokens are schema-linking calls, which no trim touches (the paper's algorithm fixes their five schema views). Its final prompt is ~930 tokens per candidate, so trimming it could save only a few % of C7's cost. On C3 (fused metadata, full schema, one call, 8.1K tokens) the metadata block *is* the cost. Estimated savings on the eval questions' schemas before any run: T1 ~3,000 tok/q, T3 ~660, T2 ~450, T4 ~60. The user chose C3 at check-in. Whether the trims survive linking is left open.
- **Star design.** Each trim is one flag away from C3, not stacked on the previous trim, so each Δ is attributable. A combined "all safe trims" config would be chosen on eval results, so it isn't run.
- **T2 masks values instead of deleting them.** The profile summaries are free LLM text, so there is no "sample values" field to drop. Re-generating them without values would change their wording too (two variables). Instead every quoted literal becomes `'…'`; counts, lengths and formats stay. 795 of 798 long summaries quote at least one value, and masking removes 7% of their characters.
  - *Limit:* 4 summaries quote values that contain quotes themselves (Python dicts, JSON, HTML; e.g. `sets.booster`, `posts.Body`). The regex can't split those unambiguously, so parts of those values stay visible.
- **T4 keeps the output-format instruction** ("reply with only the SQL query in a ```sql code block") so that SQL extraction isn't what gets tested. It drops the persona and both rules (existing columns only; exactly the columns asked, in order). The minimal system prompt is used in the final call and its correction calls only; linking prompts are untouched (tested).
- **Pre-registered reading** (written in `tasks/todo.md` before the eval run): Δ = trim − C3 with a paired bootstrap CI; exact McNemar, Holm over the 8 tests. **Safe to trim** = CI lower bound above −5 pp with and without hints (−5 pp ≈ the smallest difference n = 150 detects). **Hurts** = Holm p < 0.05 with Δ < 0. Anything else is **inconclusive**, not "no loss".
- **Outcome (eval, 2026-11-17):** T2 hurts (−10.7 pp with hints, Holm p = 0.012). T1, T3 and T4 are inconclusive. T1's point estimate is ~0 at −44% tokens, but the CIs (±4.7 to ±6.7 pp) are wider than the −5 pp margin, so no trim could have been certified safe at n = 150 unless it scored above C3. *Correction to the reasoning above:* a non-inferiority margin has to exceed the expected CI half-width; the smallest detectable effect is the wrong yardstick. The verdicts are reported as pre-registered. Details in `docs/results.md` §06.
- **Outcome (test split, 2026-11-17):** C3 and T1 re-run on all 468 non-dev questions (spec and expected power in `tasks/todo.md` before the run; same rule, Holm over 2 tests). **T1 hurts:** −4.5 pp without hints (−7.7 to −1.1, Holm p = 0.025); −1.3 pp with hints (−4.1 to +1.5). Eval's +0.7 didn't hold: on the 318 questions outside eval the Δ is −6.9. Of 12 sampled broken questions, 4 fail on a literal the long summary quotes and the short one drops, the T2 mechanism at a smaller dose. Short summaries are therefore not recommended; this supersedes the eval-only "best candidate" reading.

## D22 — qwen2.5-coder:7b rerun: what's held fixed, and how it's read
Answers D1's open question: do the gains depend on the model? Config `promptfoo/configs/07_coder.yaml`, `make run-07`, labels suffixed `@coder` (2026-11-17/18).
- **One change:** `model: qwen2.5-coder:7b` (digest `dae161e27b0e`, 7.6B, Q4_K_M) on the seven headline configs, ± hints. Prompts, seeds, temperatures and the vote and check rules are frozen, and nothing is tuned for the coder.
- **What stays qwen3.5's:** the profile summaries and their embeddings (D11). They are a generated artifact, and regenerating them would change two things at once. The coder also does the linking calls, because those are part of the pipeline under test.
- **Runner:** the coder runs on Ollama's llama.cpp runner, which enforces `num_ctx` (24,576 here; D13). `chat()` refuses any prompt that reaches it, so a truncated schema can't pass silently. The largest prompt was 19,505 tokens.
- **Dev as a harness check only:** extraction, linking parse, the vote and check paths, 0 provider errors. Dev accuracy wasn't used for any decision.
- **Pre-registered reading** (in `tasks/todo.md` before any coder run):
  1. model gap per config (primary), Holm over 14;
  2. the coder's ladder and Holm-adjusted pairwise matrices, with replication judged by each step's sign and significance;
  3. Δstep(coder) − Δstep(qwen3.5) as exploratory, with the expected CI width (±9–11 pp) stated up front.
- **Outcome (eval, 2026-11-18):** no model gap survives Holm (all adjusted p ≥ 0.57). The ladder's shape replicates: C0 → C1 +8.7 pp without hints (raw p = 0.015), oracle vs C4 +12.7 / +9.3 (p < 0.001), voting and checks ~0. Linking adds +0.7 / −1.3 against qwen3.5's +4.7 / +3.3; the difference is unknown (CIs ±8–9 pp). **Post hoc:** hints help the coder 7.9 pp less, pooled over the configs (−14.1 to −2.0). It's not pre-registered, so it's a lead; it would need its own test-split run. Details in `docs/results.md` §07.
- **Run note:** the Mac idle-slept during the eval run, which stretched the wall clock to 8.2 h for 291 min of model time. Results and recorded timings are unaffected, because `time.perf_counter` stops during sleep. Long runs now start under `caffeinate` (`tasks/lessons.md`).

## D23 — promptfoo-native evaluation: what's used, and how each feature is checked
Experiment 08 revisits D18's "skipped" list for single-call configs. Config `promptfoo/configs/08_native.yaml`, runner `scripts/run_native.py`, `make run-08`, gate `promptfoo/configs/08_gate.yaml` / `make gate` (2026-11-18/19).
- **Native provider:** `ollama:chat`, with exactly the options `birdeval.llm.chat` sends (temperature 0, seed 42, `num_ctx` 24,576, `num_predict` 1,024, thinking off). It's fed by Python prompt functions (`promptfoo/prompts/c1.py`) that call the pipeline's own `build_messages`, so the prompt text can't drift from C1's (tested).
- **promptfoo's cache, used on purpose.** D18 skipped it because its key misses the custom provider's imported modules. The native provider imports none of our code, so its key covers the whole request. The runner generates one model at a time with `--grader echo` (no judge calls), then runs the full config, where generation must be 100% cache hits (the runner fails otherwise) and only the judge calls Ollama. That keeps one model loaded at a time on 18 GB.
- **Assertions,** each a named metric: EX (unchanged, the only one that sees gold), `is-sql` in both dialects, a `javascript` single-statement check, and `llm-rubric`. Every assertion sees the SQL through an `options.transform` that applies the pipeline's own extraction rule.
- **Judge:**
  - pinned to `ollama:chat:qwen3.5:9b`, because without a provider `llm-rubric` grades remotely and questions would leave the machine;
  - `format: json` and `num_predict` 4,096. At 1,024, the strict rubric's deliberation truncated 12 of 120 dev verdicts;
  - its metric is the pass verdict, not the score, because `llm-rubric` scores can be fractional;
  - grader errors are counted as fails, as promptfoo does, and reported separately.
- **Rubric wording iterated on dev only:** a lenient v1 (κ 0.14 vs EX on dev) and a strict 5-point checklist v2 (κ 0.25). v2 was frozen before eval.
- **Deviation:** the spec said the judge sees the hint "when the prompt has one". The rubric template renders `{{evidence}}` in every cell, so it saw the hint in the no-hints cells too. Grading every cell against the same task statement is defensible, but it wasn't the plan, and it may be why the judge overstates the hint effect (results §08).
- **Gate on the coder, not qwen3.5:** its runner reproduces replies, so the exit code moves only when the prompt does.
- **Latency isn't compared.** promptfoo times calls by wall clock, which includes sleep (the dev run spent 9 h with the lid closed), so 08 reports tokens. The eval run had no sleep events, and its wall clock is given only as a run note.
- **Determinism finding:** at temperature 0 and seed 42, qwen3.5:9b on Ollama's MLX runner didn't reproduce 43 of 300 cached replies; 17 differed even from a fresh call. The coder (llama.cpp) reproduced 300 of 300. So 01–07's "identical reruns" holds through the disk cache, not through the seed (D8).
- **Outcome (eval, 2026-11-19):**
  - the native provider reproduced the custom one exactly on the coder;
  - the MySQL default of `is-sql` falsely rejected 6.4% of executable SQLite (32 of 35 on `CAST(… AS REAL)`);
  - the judge's κ against EX was 0.43, it overstated the coder's hint gain about twofold (+18.0 vs +9.3 pp), and 33 of its 600 verdicts were unreadable;
  - no self-preference was detected.
- *Tradeoff kept from D18:* multi-call configs (linking, voting, checks) stay on the custom provider. Their logic is Python, not a single request.

## D24 — Test-split replication on a second machine: what's held fixed, and how it's read
Experiment 09 tests the four leads that 01–08 left open on eval, on all 468 test questions, on a Windows desktop: RTX 5070 with 12 GB, Ollama 0.40.17, promptfoo 0.125.1, Node 22.23, Python 3.12. Config `promptfoo/configs/09_replication.yaml`, judge cells `scripts/run_native.py --experiment 09_judge`, spec `tasks/todo.md` (2026-11-22 to 24).
- **Its own run, not a continuation.**
  - `qwen3.5:9b` here is a different build: digest `56671c2ab938`, Q4_K_M, llama.cpp runner, against the Mac's `d63f830f28d5`, nvfp4, MLX. `qwen2.5-coder:7b` is the same digest, `dae161e27b0e`. `nomic-embed-text` is `0a109f422b47`.
  - The disk cache doesn't transfer, so every call is new. Labels carry `@5070`, and the export refuses a label without it, so no row can join the Mac's tables.
- **Modelfile defaults, recorded, not changed.** This qwen3.5 build ships `temperature 1`, `top_k 20`, `top_p 0.95` and `presence_penalty 1.5`. The requests override temperature (0), seed, `num_ctx` and `num_predict`, so the presence penalty stays in effect: it can change greedy output and the T 0.7 vote candidates. Setting it to 0 would have been one more difference from the Mac's pipeline, so the user kept the defaults. The coder's Modelfile sets none of these.
- **Confirmatory set: the 318 test questions outside eval.** Every lead was chosen on the 150 eval questions, and H3 and H4 were post hoc. So the verdicts use the fresh questions, with all 468 reported beside them (the user's choice at spec approval). This costs about 1 pp of CI width and removes the selection effect. It's a deviation from D21's test-split convention (468 primary, 318 secondary), made for that reason.
- **Family and rule, pre-registered:**
  - Six tests, Holm over them: H1a/b C7 > C1, H2a/b C4 > C3, H3 the hint × model interaction pooled over the 7 configs, H4 judge-vs-EX hint gain on C1@coder.
  - H3 and H4 have no McNemar, so they use a two-sided paired bootstrap p.
  - Supported = Holm p < 0.05 with the predicted sign; contradicted = the CI excludes 0 on the other side; else unknown.
  - Expected CI half-widths (from eval's paired SDs) were written down first; the observed ones match them within about 1 pp.
- **Windows adaptations** (harness only; the Mac's behaviour is unchanged):
  - `encoding="utf-8"` on every text read and write (46 sites), because the default code page is cp1252. Checked: prompt-token counts match the Mac's on 40 of 40 requests.
  - Ollama at `127.0.0.1`, not `localhost`. Windows tries IPv6 first, which cost about 2 s per call.
  - promptfoo started with `node …/entrypoint.js`, because `npx.cmd` runs through `cmd.exe`, which read the `|` and `^` in the provider regex.
  - `PROMPTFOO_PYTHON_WORKERS=1`. 112 numpy workers exhausted the memory-commit limit.
  - `SetThreadExecutionState`, the equivalent of `caffeinate`.
  - A cache-only `--replay` with `--jobs`.
- **Ollama's repeat-limit abort is cached as a failed reply.** Ollama stops a generation that keeps repeating a token, with HTTP 500 and no reply. An uncached error would fail the whole cache-only pass, so `llm.chat` caches this one error as `ABORTED_REPLY`. That's a SQL block that doesn't execute: EX 0, no linked fields, no vote, which is what a runtime without the guard would score. Not an empty string, because SQLite runs "" as a valid query. Every other HTTP error still raises. 0 aborts were cached in the final run.
- **Version pin.** Ollama's updater replaced 0.40.16 with 0.40.17 a minute into the first start. The user chose 0.40.17 for all of 09, and determinism was re-checked on it (10/10 for both models). Auto-update is off, and the runner stops if `/api/version` doesn't match `BIRDEVAL_OLLAMA_VERSION`.
- **Hardware incidents, and why the results stand.** All 28 warm-ups finished on the GPU with 0 errors. Then two things failed during the cache-only combined pass:
  - **The GPU dropped off the bus** (`nvlddmkm` event 153). Ollama fell back to the CPU. Schema linking's query embeddings aren't disk-cached, so they were recomputed on the CPU, which changed near-tied columns. That gave 30 cache misses on 5 questions and 1 embed HTTP 400. After a reboot, those 31 rows were cache hits on the GPU (31/31), so the cause was the CPU fallback, not the cached replies.
  - **The next replay ended in a fatal CPU machine-check exception** (WHEA 18, cache hierarchy error, core 0). It happened under the -j 4 replay's load. No hardware error had been logged in the 30 days before.

  All 23,383 cache entries still parsed. The replay was rerun at -j 1, as the user chose: 13,104 rows, 0 errors, pass counts equal to the warm-ups'. A cache-only pass can't change a reply, only fail. The hardware cause is the user's to diagnose.
- **Lesson kept:** the replay assumes live embeddings reproduce the warm-up's bit for bit. Caching query embeddings would remove that dependency. It wasn't changed mid-experiment, because it doesn't affect any cached reply.
- **Outcome (2026-11-24),** fresh 318:
  - **H1 supported:** C7 − C1 +14.8 / +11.0 pp, both Holm p < 0.001;
  - **H2b supported:** linking with hints, +6.0, Holm p = 0.017;
  - **H2a unknown:** +1.9 without hints;
  - **H3 unknown and didn't replicate:** +0.6. On the same machine's eval questions it was −5.8, so the lead was the eval questions;
  - **H4 unknown:** +6.6, CI +0.6 to +12.6, Holm p = 0.106, the same direction as 08.

  Secondary: the coder reproduces the Mac within ±2.0 pp on eval, and the new qwen3.5 build is 0.7–4.7 pp lower in 13 of 14 cells, without a test. Details in `docs/results.md` §09.
- **Determinism finding.** On 0.40.17's llama.cpp runner, a reply depends on server state, not only on the request. Evidence:
  - one request aborted when sent alone and got a normal reply inside the pipeline;
  - the native-vs-custom check matched 853 of 936 coder replies (08 on the Mac: 300 of 300), and 1,628 of 1,872 overall.

  So 09's numbers are reproducible through the disk cache, not from the request. A shuffled-order check that would size this wasn't run.

## D25 — Comparing local deployments

Keep experiment 10 separate from the metadata ladder. The question is whether a different local deployment improves execution accuracy at C0 with hints on the same 18 GB M3 Pro. Use the recorded experiment 01 baseline and match by question ID, database and difficulty. Count all 150 questions once, including the 30 seen in the pilot.

The Qwen 4 run used the IsValorum NanoPlus V3 Abliterated GGUF via LM Studio's llama.cpp 2.89.0 libraries. Metal handled 20 of 41 layers. The runner used six CPU threads, a 4,096-token context, greedy decoding with thinking off and a 512-token output cap. It cleared the KV cache between questions. Promptfoo scored the saved generations using the existing SQLite execution assertion. Latency comes from generation, excluding model loading, warmup and scoring.

Report one exploratory, unadjusted exact McNemar test and a paired bootstrap interval using the existing summary code. Keep the difficulty breakdown descriptive. The model, quantization, runtime and chat formatting changed together. Neither the no-hints case nor the other pipeline steps were evaluated on Qwen 4.

[Model identifiers, hashes and run details](../results/qwen4_nanoplus_eval.md) · [Analysis inputs](../results/qwen4_nanoplus_eval.csv)
