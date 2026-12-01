# Documentation and findings — Don't Starve Together wiki RAG

Earlier work on the synthetic Brightloop policy corpus is in `documentation-and-findings-brightloop.md`.

## Setup

- **Corpus:** 58 Don't Starve Together pages from dontstarve.wiki.gg (CC BY-SA 4.0), fetched and cleaned by `src/fetch_dst_wiki.py`.
  - Removed: quotes, galleries, trivia, skins and "hits to kill" tables.
  - Kept: infoboxes and tables, flattened into `Label: value; Label: value` lines. Merged table cells are carried down so every row is complete.
- **Chunking:** `chunk_by_section` in `src/embeddings.py`. One chunk per section, up to 1600 characters. Each chunk starts with a `Page > Section` label, and oversized paragraphs are split by line. Result: **522 chunks**, median about 200 tokens, largest 713.
- **Embeddings and search:** `voyage-3-large` (1024 numbers per vector). Chunks are embedded as `document` and questions as `query`. They're stored in pgvector and ranked by cosine distance.
- **Eval set:** 57 questions in `src/eval/dst_questions.json`, exported from the eval Sheet.

  | Type | Count |
  |---|---|
  | exact | 27 |
  | multi-page | 16 |
  | DS vs DST | 2 |
  | how-to | 3 |
  | open-ended | 5 |
  | decline (the wiki slice can't answer) | 4 |

## Retrieval eval (Tier 0): design

Each question retrieves its top 10 chunks, which are scored at two levels.

**File level (lenient): "did a chunk from the right page come back?"**
- `first_hit_rank`: the rank of the first chunk from an expected file.
- `hit@k`: was any expected file in the top k?
- `coverage@k`: the share of expected files in the top k.

**Evidence level (strict): "did the chunk with the actual answer come back?"**
- Each question lists the **facts** its answer needs.
- Each fact is a list of **exact phrases** copied from the corpus. A fact counts as found if *any* retrieved chunk contains *any* of its phrases.
- Several phrases for one fact are alternatives: the same fact written in different places, for example the Dishes table row *or* the dish's own page. Facts that must all be found are listed as separate facts.
- `evidence hit@k`: did any answer chunk appear in the top k?
- `evidence coverage@k`: facts found in the top k ÷ number of facts.
- `MRR`: the average of 1/rank of the first answer chunk (0 if none was found).

**Why two levels:** file labels are coarse. `Dishes.txt` alone is 17 chunks, so "the right file came back" doesn't mean "the right row came back". The gap between the two levels measures "right page, wrong chunk".

**Scope:**
- Evidence metrics cover the 45 questions that have evidence. Hand-graded questions have no single right sentence, and declines have no answer, so both are excluded.
- File metrics cover the 53 answerable questions.

**Reproducibility:**
- Question vectors are cached in `src/eval/cached_embedded_questions.json`, keyed by question text and model.
- Voyage returns very slightly different vectors for the same text on different calls (one decline's distance changed from 0.517 to 0.518 between runs), so the cache keeps runs comparable.

**Output:** each run saves to `src/results/retrieval/<timestamp>/results.json`. `src/eval/app.py` is a Streamlit viewer: run picker, metrics by k, a question table with a "missed at rank 1" filter, and a per-question drill-down showing each fact ✅/❌ and the 10 chunks.

## Baseline results (run `20261201_1724`)

| | @1 | @3 | @5 | @10 |
|---|---|---|---|---|
| File hit (53 answerable) | 91% | 100% | 100% | 100% |
| Evidence hit (45 with evidence) | 69% | 96% | 98% | 100% |
| Evidence coverage (45 with evidence) | 53% | 77% | 82% | 91% |

- File MRR is 0.95 and evidence MRR is 0.81.

| Type | n | Evidence hit@1 | Evidence coverage@5 |
|---|---|---|---|
| exact | 27 | 78% | 86% |
| multi-page | 16 | 50% | 73% |
| DS vs DST | 2 | 100% | 100% |

## Findings

**1. Right page isn't the same as right chunk.** File hit@1 is 91%, but evidence hit@1 is only 69%. About a fifth of the time, the #1 chunk comes from a correct page but isn't the part that holds the answer.

**2. Finding the answer is mostly solved, but ranking it first isn't.** An answer chunk reaches the top 5 for 98% of questions and the top 10 for 100%. The misses at rank 1 are mostly near misses: the answer is at rank 2–3 (S3, S4, S7, B11, K5).

**3. Coverage is the real gap, and it comes from crowding on multi-entity questions.**
- 18% of facts are missing from the top 5, which is what gets sent to Claude.
- Multi-page questions reach 73% coverage@5, against 86% for exact questions.
- One question becomes one vector, which blends every item the question names. The item or table that matches best takes most of the slots. For example, K4 got 6 of its 10 chunks from `Dishes.txt`.
- The worst cases at k=5:

  | Question | Coverage@5 |
  |---|---|
  | S6 (Wigfrid: Taffy, Jerky, Cooked Meat) | 25% |
  | BF2 (Beefalo Treats ingredients and sources) | 33% |
  | C4 (Wigfrid vs Wendy vs Wilson sanity) | 33% |
  | C3 (six characters' stats) | 33% |
  | K2 (Meatballs and Meaty Stew recipes) | 50% |
  | W4 (Thermal Stone vs vest vs hat) | 50% |

**4. "Which dishes restore the most sanity?" (S5) is a limit of vector search, not a bug.**
- Answering means sorting the Dishes table by its Sanity column. No chunk *says* which dishes are highest; the rows just hold numbers.
- The 7 top dishes are spread across 5 different chunks of `Dishes.txt`.
- Embeddings match meaning, not numeric order. Coverage is 1 of 7.
- Fixing this needs structured data (a queryable dishes table) or the whole table in context, not better embeddings.

**5. A distance cutoff can't cleanly detect "the wiki doesn't cover this".**
- The closest chunk's distance for answerable questions ranges from 0.23 to 0.60 (median 0.37).
- For the 4 declines it's 0.518–0.546.
- A cutoff around 0.51 catches all 4 declines, but it would also wrongly refuse 2 answerable questions (C2, O2).
- It's usable as a soft signal, not a hard gate. Declines still have to be handled by the answering prompt.

**6. Checking the checker: the viewer caught a false negative in the answer key.**
- F3's rank-1 chunk was the Pierogi page, which states its perish time. But its evidence only accepted the Dishes table row, so the scorer marked the fact missing.
- Adding the dish pages as alternative phrases moved F3's evidence rank from 7 to 1.
- **Lesson:** evidence phrases need an alternative for every place a fact is written. Reading individual failures, not just averages, is how these scorer bugs show up.

## Next

- **Query decomposition:** split multi-entity questions into one sub-query per item, retrieve for each, and merge round-robin. The target is coverage@5 on multi-page questions, compared against this baseline.
- **Generation eval (Tier 1):** measure whether Claude's answers are correct, given these retrieved chunks.
