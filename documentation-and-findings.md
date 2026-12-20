# Documentation and findings — Don't Starve Together wiki RAG

# How the corpus is retrieved

The corpus is 56 pages from [dontstarve.wiki.gg](https://dontstarve.wiki.gg) (CC BY-SA 4.0), fetched with `src/dst_corpus/fetch_dst_wiki.py`.

1. **Fetch:** get each page from the wiki's API. If a page has a Don't Starve Together (DST) version, we use that one.
2. **Clean:** turn it into plain text. Quotes, galleries, trivia and bugs are dropped. Each table row becomes one line, so every number keeps its label, e.g. `Hunger: 37.5; Health: 40`.
3. **Correct:** fix wrong, unclear or single-player-only text by hand, page by page.

The raw pages are saved, so we can change the cleaning without calling the wiki again.

# How we chunk the corpus and why

Each section of a page becomes one chunk, which gives 488 chunks. Every chunk starts with its page and section:

```
Meat > Cooked Meat
Restores: 25 Hunger, 3 Health, 0 Sanity
```

- **Why by section:** a section is usually about one thing, so the chunk is too.
- **Why the label:** "0 Sanity" means nothing unless you know it's about Cooked Meat. The label helps both the search and Claude.
- **Long sections** are split at about 1,600 characters, between paragraphs or table rows, so a row is never cut in half.

# How is retrieval done and why we settled on hybrid search (vector search + bm25)

1. **Vector search** finds the 50 chunks closest in meaning to the question (`voyage-3-large` embeddings, stored in pgvector).
2. **BM25** finds the 50 chunks that best match the question's words.
3. **Reciprocal rank fusion (RRF)** combines the two lists. A chunk scores more the higher it ranks: `1/(60 + vector rank) + 0.2 × 1/(60 + BM25 rank)`.
4. The **top 10** chunks go to Claude.

Vector search leads, and BM25 only nudges the order, which helps with exact names and numbers. 
We chose the weight 0.2 because higher weights hurt more questions without clearly helping more.

What we compared, on 45 questions:

| Method | hit@1 | coverage@5 | MRR |
|---|---|---|---|
| BM25 only | 0.644 | 0.731 | 0.740 |
| Vector only | 0.778 | 0.867 | 0.865 |
| Vector + reranker (bge) | 0.778 | 0.842 | 0.859 |
| Claude splits the question, one vector search per part | 0.800 | 0.898 | 0.888 |
| **Hybrid (in use)** | **0.844** | 0.887 | **0.903** |

- **Hybrid beat vector search alone** on all three scores.
- **It roughly tied with splitting the question**, but it's simpler and needs no extra Claude call.
- **The reranker didn't help.** It picked chunks on the right topic, not the ones with the exact fact.

## what does bm25 do

BM25 is keyword search. It scores a chunk by the words it shares with the question:

- **Rare words count more.** "Pierogi" is in few chunks, so a match means a lot. "Food" is everywhere, so it means little.
- **Repeats count less each time.** The tenth "Pierogi" adds much less than the first.
- **Long chunks are marked down a little**, so they don't win just by having more words.

Words are cut to their stem first, so "stones" matches "stone". BM25 can't match different words with the same meaning, which is what vector search is for.

# How we do retrieval evaluation and the metrics used

This checks whether the search found the right chunks. It doesn't call Claude.

There are 56 questions in `src/eval/dst_questions.json`. For 45 of them, we list the facts the answer needs, with exact phrases from the corpus. A fact counts as found if a retrieved chunk contains one of its phrases.

The other 11 aren't scored here, because there's no exact text to look for:

- **4 can't be answered from the corpus**, e.g. "How do you summon Toadstool?". They test whether Claude says so instead of making something up.
- **7 are broad**, e.g. "How do we survive our first 100 days?". Many different chunks could help, so there isn't one right chunk.

The generation eval covers all 56.

| Metric | What it tells us | Latest |
|---|---|---|
| **hit@1** | How often the top chunk has a needed fact | 84% |
| **coverage@5** | How many of the needed facts are in the top 5 | 89% |
| **coverage@10** | Same, for the 10 chunks Claude gets | 97% |
| **MRR** | How high the first useful chunk ranks (1.0 = always first) | 0.90 |

# How is generation done

Claude (Sonnet 4.6) gets the question and the 10 chunks, each with its file name. The prompt tells it to answer only from those chunks, cite its sources, and say when something isn't covered.

We changed the prompt whenever the eval showed a problem:

| Version | What changed | Why |
|---|---|---|
| v1 | Use only the context, and cite the source | Starting point |
| v2 | Rules for multi-part questions, missing information and advice | v1 had no rules for these, and scored 48/56 |
| v5 | Numbered rules, and use any relevant fact for each part | It said Spring and Summer weren't covered when they were |
| v9 | Advice is written as "Dangers" and "Prepare" | It gave Winter preparation but skipped Winter's dangers |
| v10 | No details from Claude's own knowledge of the game | It added a reason that wasn't in any chunk |
| **v11 (in use)** | Being concise doesn't mean leaving things out | It dropped small details, like needing an Axe |
| v12–v14 | Taking notes first, and other wordings | No clear improvement, so we dropped them |

The full history is in `src/generation_prompt_history.md`.

# How we do generation evaluation and the metrics used

This checks whether the answer is right. Each question has a list of key facts, and a second Claude call (the judge) checks the answer against them.

| Metric | What it tells us | Baseline |
|---|---|---|
| **Questions passed** | Answers with every key fact | 49 of 56 |
| **Facts found** | Key facts stated, across all answers | 149 of 159 |
| **Unsupported claims** | Claims the chunks don't back up | 1 |

The judge needed fixing too:

| Version | What changed | Why |
|---|---|---|
| v1 | Marks each key fact as found or missing | Starting point |
| v2 | Has to quote the answer | So we can check its decisions |
| v3 | Also looks for unsupported claims | "Wilson has no sanity advantages at all" was wrong, but passed |
| **v4 (in use)** | Every part of a fact must be there | "A Fire Pit and a Science Machine" passed without the Fire Pit |

- **Scores from different judge versions can't be compared.** v4 is the strictest.
- **Answers change a little between runs**, so a difference of one or two facts may be chance.

Every version is in `src/judge_prompt_history.md`.

# How it evolved to agentic RAG

**The problem:** five questions kept failing because the one search missed a chunk they needed. For example, to say where Beefalo Treats ingredients come from, you first have to read the recipe to know what they are. One search can't do that.

**The change:** Claude can now search again before it answers. This is in `src/generation/agentic.py`:

1. The normal hybrid search runs first, and Claude gets the 10 chunks.
2. If a fact is missing, Claude calls our `search_wiki` tool with up to 3 searches. If nothing is missing, it answers straight away.
3. We run the searches and send back the new chunks, up to 5 per search.
4. Claude writes the final answer. It only gets one extra round, to limit cost and time.

**What we learned building it:**

- **Claude has to be told to search.** When we added the search rule after the normal prompt, it ignored it and answered "not covered". Building the rule into the main instructions, and moving to Sonnet 5.5, fixed that in our tests.
- **Claude has to know the limit.** It tried to search a second time, couldn't, and gave an empty answer. Telling it that it only gets one search fixed that.
- **The judge can't be trusted with an empty answer.** It once wrote its own answer and passed it, so empty answers now score 0 automatically.

**Results:** we tested 9 questions: the five failing ones, three that already passed, and one the corpus can't answer.

| | Normal search, Sonnet 4.6 | Normal search, Sonnet 5.5 | Agentic search, Sonnet 5.5 |
|---|---|---|---|
| Questions passed | 4 of 9 | 4 of 9 | **7 of 9** |
| Facts found | 26 of 34 | 23 of 34 | **29 of 34** |
| Cost per answer | about 1.5 cents | about 1.5 cents | about 3 cents |
| Average time | not recorded | 6.7 seconds | 7.9 seconds |

- **Fixed three of the five:** S6 (Cooked Meat's sanity), C4 (Wilson's beard) and BF2 (Beefalo Treats ingredients).
- **The extra search made the difference, not the newer model.** Sonnet 5.5 with the normal search still failed all three.
- **Still failing:** O2 (first 100 days) and O4 (Deerclops). These are broad questions, and Claude searches again but not for the missing facts.
- **The questions that already passed still pass.**

**Full test:** all 56 questions.

| | Normal search, Sonnet 4.6 | Agentic search, Sonnet 5.5 |
|---|---|---|
| Questions passed | 49 of 56 | **54 of 56** |
| Facts found | 149 of 159 | **155 of 159** |
| Unsupported claims | 1 | 2 |
| Cost per answer | about 1.6 cents | about 2.1 cents |
| Average time | not recorded | 5.1 seconds |

- **Nothing got worse:** every question that passed before still passes.
- **Claude searched again on 14 of the 56 questions**, so most answers cost no extra search.
- **S6, C4 and BF2 were fixed by the extra search.** F1 and O1 now pass too, but Claude didn't search on those, so that's the newer model or chance.
- **O2 and O4 still fail.**

This is one run, and answers change a little each time.


## Known problems with retrieval and/or generation
o4: What's a good combat setup for fighting Deerclops?
- fact 1 retrieval miss: "Recommends armour and a weapon, e.g. a Log Suit and Spear", it retrieved only from deerclops.txt
- fact 3 generation miss: "strong insanity aura (about -400 sanity per minute in combat), so you need a way to restore sanity". The answer gives the -400 but doesn't say to restore sanity.
- fact 5 generation miss: "targets and destroys structures, so fight it away from your base". The answer says it destroys structures but not to move the fight.
- for facts 3 and 5, Deerclops.txt doesn't give this advice, so the model has to work it out. Each was missed in 1 of 2 v11 runs.

o3: What should we do in each season to prepare for the next one?
- prompt v11 update: 4/4 in the full run. Fact 2 (Winter's dangers) is fixed.
- still flaky: fact 3 generation miss in 2 of 3 v11 runs, the answer leaves out Spring's freezing risk
- agentic update: 4/4 in the full run and in the 9-question run before it, Spring's freezing risk is included

o2: How do we survive our first 100 days?
- fact 3 retrieval miss: "Mentions setting up a base with a Fire Pit and a Science Machine". The Fire Pit part is missing because the chunk that says it ranks 11th and we only send the top 10.
- still flaky: fact 1 generation miss in 1 of 3 v11 runs, the answer leaves out the Axe

b7: 
- prompt v11 update: 3/3 in the full run. Fact 3 (pick off Spiders that are spread apart) is fixed.
- still flaky: fact 1 generation miss in 1 of 2 v11 runs, the answer says Spiders are stunlocked but not that you can keep hitting one
- agentic update: 3/3 in all 3 runs, without searching again

o1: Where should we set up our base?
- fact 3 generation miss: "Mentions exploring before settling and avoiding dangers like the Marsh"
- two facts in one key fact; only the Marsh part is mentioned, "explore first" was missed in all 3 v11 runs
- still flaky: fact 1 generation miss in 2 of 3 v11 runs, the answer leaves out that Beefalo/Pigs give Manure
- agentic update: 3/3 in the full run, "explore first" and Manure are both included. Claude didn't search again, so it's the newer model or chance. Only one agentic run so far.

f1: What are reliable early-game food sources?
- fact 2 generation miss: "Mentions cooking food, e.g. over a Campfire". The evidence was retrieved (chunk 10), but the answer only mentions the Crock Pot. Only one v11 run so far.
- agentic update: 4/4 in the full run, the answer mentions cooking over the Campfire. Claude didn't search again, so it's the newer model or chance. Only one agentic run so far.

S6, C4 and BF2 are fixed by agentic search, but normal search still misses them.
