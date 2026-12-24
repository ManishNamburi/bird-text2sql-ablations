# Text-to-SQL on local LLMs with promptfoo

**When is it worth making several model calls to write one SQL query?** I built a Python evaluation harness with [promptfoo](https://www.promptfoo.dev/) that runs generated SQL against SQLite and tracks correct answers, tokens and latency for each pipeline step.

On **318 held-out BIRD MiniDev questions**, the full pipeline answered **47 more questions correctly** than a single call with column descriptions. It took **11.2× as long** on average. Both runs used Qwen 3.5 9B on the same RTX 5070, without benchmark hints.

| Approach | Correct | Execution accuracy (95% CI) | Mean time | Mean input / output tokens |
|---|---:|---:|---:|---:|
| One call with column descriptions (C1) | 101/318 | 31.8% (26.9–37.1) | 0.84 s | 1,892 / 64 |
| Full pipeline (C7) | 148/318 | 46.5% (41.1–52.0) | 9.43 s | 20,167 / 599 |

The pipeline fixed 61 mistakes and introduced 14. Accuracy rose by **14.8 percentage points** (paired 95% CI +9.7 to +20.1, Holm-adjusted McNemar p < 0.001). [Pre-registered test](https://github.com/ManishNamburi/bird-text2sql-ablations/blob/main/results/summary.md#test-split-replication-on-the-rtx-5070-desktop-09-d24) · [Raw measurements](https://github.com/ManishNamburi/bird-text2sql-ablations/blob/main/results/per_question_5070.csv)

[Pipeline walkthrough](#how-the-pipeline-generates-sql) · [Experiment results](results/summary.md) · [Example trace](#a-unanimous-vote-that-failed) · [Evaluation design](#how-the-evaluation-works) · [Reproduce the results](#reproduce-the-results)

## How the pipeline generates SQL

![Question 1464 on the M3 Pro. Five SQL drafts identify six columns. Three candidate queries each receive one correction, then agree on the same two payments. The run took 11 model calls and 51.7 seconds.](docs/figures/question-to-sql.gif)

The animation follows [one student club question](#a-unanimous-vote-that-failed) through the full pipeline on an M3 Pro MacBook. All three queries found the right payments, but each needed a correction to return the names in the expected format.

I adapted AT&T’s [Automatic Metadata Extraction for Text-to-SQL](https://arxiv.org/abs/2505.19988) for local models. I started with table definitions, then added column descriptions, automatically generated profiles, column selection, voting and SQL checks one at a time. I tested few-shot examples separately.

The [Python pipeline](src/birdeval/pipeline.py) separates work that can run once per database from work that repeats for every question. Reported latency includes generation calls and, where applicable, candidate execution for voting. It excludes offline profiling, index construction, retrieval and final scoring.

### Offline preparation

The [profiler](src/birdeval/profiling.py) measures null counts, cardinality, common values and SQLite storage classes. It also samples up to 10,000 distinct values per column to detect formats. A date stored as `201306` calls for a different filter than one stored as `2013-06-01`. Qwen 3.5 turns these profiles into short and long column descriptions.

I built two indexes because a question can identify a column by its meaning or by a value it contains.

- **Semantic search.** I [embedded each column](src/birdeval/embed.py) with its long description using `nomic-embed-text`. The linker retrieves the 15 closest columns by cosine similarity. With at most a few hundred columns per database, an exact NumPy matrix-vector product keeps retrieval simple.
- **Value search.** [MinHash LSH](src/birdeval/valueindex.py) finds candidate matches for phrases in the question using character trigrams. The linker recomputes exact Jaccard similarity and keeps matches at or above 0.85. This can surface a field even when the question never mentions its name.

### Per-question execution

1. **Select columns.** The linker combines both retrieval results, then generates five draft queries using full and focused schemas with different metadata. The [SQLGlot parser](src/birdeval/sqlfields.py) resolves aliases and extracts the columns and literals from each draft. If a literal appears only in columns the draft missed, the linker can request one revision.
2. **Build the final prompt.** The linker takes the union of the referenced columns. The [schema renderer](src/birdeval/schema.py) restores primary keys and foreign keys between retained tables. If no draft yields usable columns, the pipeline falls back to the full schema.
3. **Generate and check candidates.** C7 generates one candidate at temperature 0 and two at 0.7 with different seeds and column orders. [SQL checks](src/birdeval/sqlchecks.py) inspect the syntax tree for issues such as nullable sort keys and concatenated output fields. Each flagged candidate can receive up to three correction attempts.
4. **Vote by execution result.** The [voter](src/birdeval/voting.py) executes each candidate with a 30-second timeout. Queries that return the same set of rows count as votes for the same answer, even if they use different joins or aliases. Ties go to the earliest candidate that executed successfully.

### A unanimous vote that failed

[Question 1464](promptfoo/tests/eval.yaml) asks which students received funds on September 9, 2019 and how much each received. All three candidates found the same two payments. Only the way they returned the names kept them from matching the reference. These are the two `SELECT` clauses from the Mac run without hints.

```sql
-- C6 returned two columns
SELECT m.first_name || ' ' || m.last_name AS full_name, i.amount

-- C7 returned the three columns expected by the reference
SELECT m.first_name, m.last_name, i.amount
```

The concatenation check triggered one correction per candidate. The vote was unanimous both times. The [recorded run](results/per_question.csv) went from 8 to 11 model calls and from 39.8 to 51.7 seconds. The score flipped from fail to pass even though the students and amounts stayed the same. For a user-facing application, I’d define the expected output columns before deciding whether to spend three extra calls on that rewrite.

## Where the time goes

The original **150-question evaluation** ran on an M3 Pro MacBook with 18 GB of memory. Each row below adds one step to the row above it. A correct answer means the generated SQL returned the same set of rows as the reference query.

![On the Mac without hints, Qwen 3.5 went from 36 correct answers in 2.9 seconds per question with schema alone to 62 in 50.9 seconds with the full pipeline.](docs/figures/pipeline-steps.gif)

**Schema linking took the most time.** To select relevant columns, the [linker](src/birdeval/linking.py) generated SQL against five versions of the schema. Mean time jumped from 5.4 to 40.8 seconds per question. The linker still omitted a column used by the reference query on 67 of 150 questions.

I measured how much room there was to improve by giving the model the columns used in the reference SQL. This **oracle** reached 53.3% execution accuracy (95% CI 45–61%) on the same questions without hints, 14.0 points above the five-pass linker (paired 95% CI +8.0 to +20.7, Holm-adjusted McNemar p < 0.001). Only the oracle gets that information during generation.

**For an interactive tool, I’d start with one call** and show the SQL for review. For batch work, I’d test the full pipeline. My next experiment would compare the five-pass linker with a single pass, measuring how often each keeps every column the query needs.

<details>
<summary>See all six steps with and without hints, token counts and paired tests</summary>

BIRD hints are extra clues supplied with each question, such as a formula or a stored value. The cost columns show means per question without hints. Tokens and timings include all model calls, and voting time includes candidate execution. Accuracy intervals are Wilson 95% intervals.

| Step | Without hints | With hints | Input / output tokens | Time |
|---|---:|---:|---:|---:|
| C0 · Table definitions | 24.0% (18–31) | 50.7% (43–59) | 824 / 70 | 2.9 s |
| C1 · Column descriptions | 32.7% (26–41) | 51.3% (43–59) | 1,910 / 62 | 3.1 s |
| C3 · Generated profiles | 34.7% (28–43) | 53.3% (45–61) | 8,112 / 63 | 5.4 s |
| C4 · Schema linking | 39.3% (32–47) | 56.7% (49–64) | 18,387 / 438 | 40.8 s |
| C6 · Vote on three query results | 40.0% (33–48) | 58.7% (51–66) | 20,252 / 563 | 49.7 s |
| C7 · Check and correct SQL before voting | 41.3% (34–49) | 59.3% (51–67) | 20,523 / 583 | 50.9 s |

On these 150 questions without hints, C7 gained 17.3 points over C0 (Holm-adjusted McNemar p = 0.001). Its 8.7-point gain over C1 was inconclusive (adjusted p = 0.351). That uncertainty motivated the larger test at the top of this page.

C2 tested generated profiles alone. C5 tested few-shot examples. Both branch off the main sequence. The [full results](docs/results.md) also cover prompt trimming and the Qwen 2.5 Coder 7B rerun.

[Static accuracy chart](docs/figures/ladder.png) · [Cost vs. accuracy](docs/figures/pareto.png) · [Per-question data](results/per_question.csv)

</details>

## What the score missed

**149 of 150 queries ran. Only 62 matched the reference results.** In the Mac run without hints, the full pipeline returned the right number of rows with the wrong values in 55 of its 88 failures.

Two cases from the [failure analysis](docs/error_analysis.md#the-cases) show why I kept the SQL and results available for inspection.

| Task | What happened |
|---|---|
| **Schools · Question 24** Filter schools by free meal eligibility and a test score threshold. | The model used `NumGE1500 IS NOT NULL`. That includes schools where zero students scored at least 1500. The filter needed `NumGE1500 > 0`. |
| **Formula 1 · Question 879** Find the nationality of the driver with the fastest lap speed. | The reference sorted speeds as text and chose `91.610` (Italian). The model sorted numerically and found `257.320` (Brazilian). The benchmark marked the model wrong. |

I kept the reference unchanged for every run and documented the discrepancy. I also [checked promptfoo’s graders against execution](results/summary.md#promptfoo-native-evaluation-08-d23) on 600 outputs. Its SQLite syntax check accepted 50 of 55 queries that failed to run. A local LLM judge agreed with execution at Cohen’s κ = 0.43 (95% CI 0.33–0.53).

## How the evaluation works

| Component | Implementation |
|---|---|
| [Experiment configs](promptfoo/configs/) | A [Python provider](promptfoo/providers/pipeline.py) maps each configuration to flags on one pipeline. Each ablation changes one technique. |
| [SQLite scoring](promptfoo/asserts/ex_match.py) | Run generated SQL read-only and compare result sets. Only the labelled oracle uses columns from the reference SQL to estimate an upper bound. |
| [Run orchestration](scripts/run_ablation.py) | Run one configuration at a time, then replay cached responses together in promptfoo. Preserve original timings and token counts. |
| [Statistical analysis](analysis/summary.py) | Pair answers by question ID, bootstrap the differences and apply Holm corrections to families of tests. |
| [GitHub Actions](.github/workflows/ci.yml) | Run data-free tests, validate promptfoo configs and rebuild the published summary from CSVs. Model inference stays local. |

I used [fixed splits](data/subset_ids.json) across 11 databases. Of 498 unique questions, 30 were for prompt development and 150 for evaluation. The 468-question test split includes those 150, so I used the other **318** to test the hypotheses chosen on evaluation. The Mac and RTX 5070 used different model builds. I kept their results separate.

### Isolating one change

[Experiment 05](promptfoo/configs/05_checks.yaml) uses the same provider for C6 and C7. Adding `checks: true` isolates the cost and effect of SQL correction while holding retrieval, sampling and voting fixed.

```yaml
- id: file://../providers/pipeline.py
  label: C6-vote
  config: { metadata: fused, hints: false, linking: llm, votes: 3, vote_temperature: 0.7 }
- id: file://../providers/pipeline.py
  label: C7
  config: { metadata: fused, hints: false, linking: llm, votes: 3, vote_temperature: 0.7, checks: true }
```

The [execution assertion](src/birdeval/sqlexec.py) compares `set(predicted_rows) == set(reference_rows)`. Row order and duplicate rows disappear, while column order and the number of fields still matter. I pair scores by `question_id` and use exact McNemar tests on the questions where only one configuration succeeded. For the headline result, those are the 61 fixes and 14 regressions. I resample question IDs 10,000 times to estimate the paired confidence interval.

### Keeping latency measurements comparable

The runner processes one configuration at a time, grouping questions by database so Ollama can reuse the shared schema prefix. The [client](src/birdeval/llm.py) hashes the full request and caches the response, token counts and original timing. A second pass brings all configurations into one promptfoo report. A cache miss during that pass raises an error.

This mattered even at temperature 0 and seed 42. In the [native provider check](results/summary.md#promptfoo-native-evaluation-08-d23), 43 of 300 Qwen 3.5 replies on the Mac differed from the cached outputs. The cache lets me reproduce the original scores and timings. Measuring run-to-run variation requires fresh generations.

### When a shorter prompt costs accuracy

Shortening the profile summaries cut mean input tokens by **44%** on the Mac. On 150 questions without hints, the estimated change was +0.7 points (paired 95% CI −6.0 to +7.3, Holm-adjusted McNemar p = 1.000). The interval still allowed a loss larger than the five-point limit I had set in advance.

On [all 468 test questions](results/summary.md#t1-on-the-468-question-test-split), the shorter prompt fixed 22 answers and broke 43. Mean latency fell from 4.3 to 3.6 seconds, but accuracy fell by **4.5 points** (paired 95% CI −7.7 to −1.1, Holm-adjusted McNemar p = 0.025). I’d keep the long summaries when using profiles.

[Evaluation design](docs/eval-design.md) · [Engineering decisions](docs/decisions.md) · [Test suite](tests/) · [Lessons learned](tasks/lessons.md)

## Qwen 4 NanoPlus on the same Mac

In a separate experiment I kept the prompt to table definitions and BIRD hints. I changed the model, runtime, quantization and chat template together. The result applies to these two deployments and this prompt.

![Of 150 questions, both deployments answered 66 correctly, only Qwen 4 answered 25 correctly, only Qwen 3.5 answered 10 correctly and both missed 49.](docs/figures/paired-answers.gif)

| Deployment | Execution accuracy (95% CI) | Mean time | P95 time |
|---|---:|---:|---:|
| Qwen 3.5 9B · Ollama MLX | 50.7% (42.7–58.6) | 2.74 s | 5.26 s |
| Qwen 4 35B-A3B NanoPlus · llama.cpp Metal | 60.7% (52.7–68.1) | 18.68 s | 36.84 s |

Qwen 4 solved 25 questions that Qwen 3.5 missed and missed 10 that Qwen 3.5 solved. That’s **+10.0 percentage points at 6.8× the mean latency** (paired 95% CI +2.7 to +17.3 points, exploratory McNemar p = 0.0167).

<details>
<summary>Watch how many responses arrived within five seconds</summary>

![Cumulative responses by time. At five seconds Qwen 3.5 had returned 141 responses and Qwen 4 had returned none.](docs/figures/query-latency.gif)

The curves include incorrect answers. Qwen 3.5 returned 141 of 150 responses within five seconds. The fastest Qwen 4 response took 5.07 seconds.

</details>

[Run settings, token counts and difficulty breakdown](results/qwen4_nanoplus_eval.md) · [Per-question data](results/qwen4_nanoplus_eval.csv)

## Reproduce the results

Run these commands from the repository root with [uv](https://docs.astral.sh/uv/) and Make. They rebuild the summary and four animations without downloading models or databases. The [animation script](analysis/readme_gifs.py) combines the recorded CSV metrics with a walkthrough of question 1464 from the original trace.

```bash
uv sync --frozen
make summary
uv run python analysis/readme_gifs.py
```

<details>
<summary>Run a small comparison locally, then inspect the generated SQL</summary>

On macOS or Linux, start [Ollama](https://ollama.com/) 0.40 or later and use Node.js 22.22 or later. Allow about 16 GB for the models and data. This example compares table definitions alone with column descriptions on the 30 development questions.

```bash
make setup
make data
uv run python scripts/run_ablation.py promptfoo/configs/01_metadata.yaml --split dev --providers '^(C0-ddl|C1-bird)$'
make view
```

</details>

<details>
<summary>Run the full experiments and regression gate</summary>

After setup and data download, generate profiles and indexes, build the example pools, then run the Mac experiments. These steps take many hours.

```bash
make metadata
make fewshot
make run-01 run-02 run-03 run-04 run-05 run-06 SPLIT=eval
uv run python scripts/run_ablation.py promptfoo/configs/06_trimming.yaml --split test --providers '^(C3-fused|T1-short-profile)(\+hints)?$'
make run-07 run-08 SPLIT=eval
make gate
```

`make gate` fails if the coder model’s C1 development accuracy falls below 20%. Running `make csv` after these experiments replaces the local Mac result CSVs with your exports. Fresh generations can differ even with temperature zero and seed 42.

For the [RTX 5070 replication](https://github.com/ManishNamburi/bird-text2sql-ablations/blob/main/promptfoo/configs/09_replication.yaml), reuse the Mac’s derived metadata and pin the Ollama version. The commands below use Bash syntax.

```bash
export BIRDEVAL_OLLAMA_VERSION=0.40.17
uv run python scripts/run_ablation.py promptfoo/configs/09_replication.yaml --split test
uv run python scripts/run_native.py --split test --experiment 09_judge
uv run python analysis/export_csv.py --only 09_replication
uv run python analysis/export_native.py --experiment 09_judge --split test
```

The Qwen 4 run used LM Studio’s llama.cpp libraries. [Experiment 10](results/qwen4_nanoplus_eval.md) documents the model shards, hardware settings and scoring procedure.

</details>

## License and data

[MIT](LICENSE) covers the project code and documentation. BIRD MiniDev and the questions and hints in [promptfoo/tests](promptfoo/tests/) remain under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). `make data` downloads MiniDev from BIRD’s mirror. This repository excludes the databases, paper PDF and raw model outputs.

<details>
<summary>Paper and benchmark citations</summary>

```bibtex
@article{shkapenyuk2025automatic,
  title   = {Automatic Metadata Extraction for Text-to-SQL},
  author  = {Shkapenyuk, Vladislav and Srivastava, Divesh and Johnson, Theodore and Ghane, Parisa},
  journal = {arXiv preprint arXiv:2505.19988},
  year    = {2025}
}

@article{li2024can,
  title   = {Can LLM Already Serve as a Database Interface? A Big Bench for Large-Scale Database Grounded Text-to-SQLs},
  author  = {Li, Jinyang and Hui, Binyuan and Qu, Ge and Yang, Jiaxi and Li, Binhua and Li, Bowen and Wang, Bailin and Qin, Bowen and Geng, Ruiying and Huo, Nan and others},
  journal = {Advances in Neural Information Processing Systems},
  volume  = {36},
  year    = {2024}
}
```

</details>
