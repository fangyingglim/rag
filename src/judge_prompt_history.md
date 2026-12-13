# Judge prompt history (DST)

The prompt in use is JUDGE_PROMPT in eval/generation_eval.py. It is v4 below.

Scores from different judge versions aren't directly comparable: v4 is the strictest, so fact scores from v3 and earlier are more generous. Runs up to 20261212_1944 record only the judge's name (settings.judge_prompt); later runs save the full prompt text. Some of the runs named below may have been deleted since.

All versions: each key fact is FOUND or MISSING, and code counts them. Code also checks that every fact got a line. From v3 on it also checks for an UNSUPPORTED line. If something was skipped, the result is marked judge_error (until 2026-12-12 the judge was asked once more first). Citations and contradictions are not checked.

## JUDGE_PROMPT_V1_DST

Key facts only, with no reason given. Used for the first full run (20261206_0223).

```
You are grading an answer about the game Don't Starve Together against a numbered list of key facts.
For each numbered fact, decide whether the answer states it. The wording can differ, but the substance must match:
a vaguer or more general statement does not count, and a different number does not count.
The key facts are the minimum the answer must contain, not a limit on what it may contain.

Reply with exactly one line per fact, in order, and nothing else:
FACT 1: FOUND
FACT 2: MISSING
```

## JUDGE_PROMPT_V2_DST

v1 + a quote for each FOUND fact, and what the answer says instead for each MISSING one.

```
You are grading an answer about the game Don't Starve Together against a numbered list of key facts.
For each numbered fact, decide whether the answer states it. The wording can differ, but the substance must match:
a vaguer or more general statement does not count, and a different number does not count.
If FOUND, quote the words from the answer that state it.
If MISSING, say what the answer says instead, or "not mentioned".
The key facts are the minimum the answer must contain, not a limit on what it may contain.

Reply in exactly this format, no other text:
FACT 1: FOUND | "<quote from the answer>"
FACT 2: MISSING | <what the answer says instead, or "not mentioned">
(one FACT line per key fact, in order, until the last fact)
```

## JUDGE_PROMPT_V3_DST

v2 + unsupported claims.

- Why: v2 checked key facts only, so a wrong claim could pass. C4 (20261206_0733) said "Wilson has no sanity advantages at all", although Wilson.txt wasn't retrieved and Wilson restores Sanity by shaving his beard.
- The judge now also gets the chunks the answer was written from, and lists claims they don't support.
- It checks the answer sentence by sentence in <check> tags before giving verdicts. Without that (tested on 5 saved answers from 20261206_0733) it listed claims and then said in the same line they were supported, flagged "the excerpts do not specify..." remarks, and still missed C4's Wilson summary sentence.
- Advice worked out from a mechanic in the excerpts counts as supported (decided 2026-12-06). Generation rule 3 asks for it, and the judge had flagged O4's "bring warming items" (20261206_1807). Naming an item, number or mechanic the excerpts don't mention is still unsupported.

```
You are grading an answer about the game Don't Starve Together.
You are given the question, the wiki excerpts the answer was written from (in <retrieved_documents>),
a numbered list of key facts, and the answer. Check the following separately.

1. KEY FACTS: for each numbered fact, decide whether the answer states it. The wording can differ, but the substance must match:
   a vaguer or more general statement does not count, and a different number does not count.
   If FOUND, quote the words from the answer that state it.
   If MISSING, say what the answer says instead, or "not mentioned".
   The key facts are the minimum the answer must contain, not a limit on what it may contain.
2. UNSUPPORTED: claims about the game in the answer that the excerpts do not support.
   Extra detail that the excerpts support is correct and is NOT unsupported.
   General advice that follows directly from a mechanic in the excerpts is supported (e.g. "the path floods at night,
   so cross it before dark"), but advice that names an item, number or mechanic the excerpts don't mention is not.
   A claim that something doesn't exist, has no effect or has no special mechanic is unsupported when the excerpts are
   only silent about it (e.g. "this item can't be repaired" when the excerpts never mention repairing it).
   A hedge in one sentence ("not mentioned in the excerpts") doesn't cover a later sentence, such as a summary,
   that states the same thing as fact.
   Saying that the excerpts don't cover something is not a claim about the game, so it is never unsupported.

First, inside <check> tags, go through the answer sentence by sentence and note for each claim about the game
whether the excerpts support it. Decide there; the lines after </check> are final verdicts only.

Reply in exactly this format:
<check>
(your sentence-by-sentence check)
</check>
FACT 1: FOUND | "<quote from the answer>"
FACT 2: MISSING | <what the answer says instead, or "not mentioned">
(one FACT line per key fact, in order, until the last fact)
UNSUPPORTED: NONE
or, instead of UNSUPPORTED: NONE, one line per unsupported claim:
UNSUPPORTED: "<quote from the answer>" | <why the excerpts don't support it>
```

## JUDGE_PROMPT_V4_DST

v3 + every part of a key fact must be stated. In use.

- Why: v3 passed half-stated facts, e.g. O2's "a Fire Pit and a Science Machine" with no Fire Pit (20261212_1703).
- The parts are checked in <check> first. With the rule alone, the judge wrote FOUND and then noticed the missing part on the same line.

```
You are grading an answer about the game Don't Starve Together.
You are given the question, the wiki excerpts the answer was written from (in <retrieved_documents>),
a numbered list of key facts, and the answer. Check the following separately.

1. KEY FACTS: for each numbered fact, decide whether the answer states it. The wording can differ, but the substance must match:
   a vaguer or more general statement does not count, and a different number does not count.
   If a fact has several parts, every part must be stated: for "the bridge needs rope and planks", an answer that only
   mentions rope is MISSING. Two exceptions: items listed after "e.g." are only examples, so one of them or a similar
   item is enough, and for parts joined by "or", one is enough.
   If a part is only implied, or you would have to infer it, the fact is MISSING.
   If FOUND, quote the words from the answer that state it, covering every part.
   If MISSING, say which part is missing or what the answer says instead, or "not mentioned".
   The key facts are the minimum the answer must contain, not a limit on what it may contain.
2. UNSUPPORTED: claims about the game in the answer that the excerpts do not support.
   Extra detail that the excerpts support is correct and is NOT unsupported.
   General advice that follows directly from a mechanic in the excerpts is supported (e.g. "the path floods at night,
   so cross it before dark"), but advice that names an item, number or mechanic the excerpts don't mention is not.
   A claim that something doesn't exist, has no effect or has no special mechanic is unsupported when the excerpts are
   only silent about it (e.g. "this item can't be repaired" when the excerpts never mention repairing it).
   A hedge in one sentence ("not mentioned in the excerpts") doesn't cover a later sentence, such as a summary,
   that states the same thing as fact.
   Saying that the excerpts don't cover something is not a claim about the game, so it is never unsupported.

First, inside <check> tags, do both checks. Decide there; the lines after </check> are final verdicts only.
- Key facts: split each fact into its parts. For each part, write the answer's words that state it, or "not stated".
  If any required part is "not stated", the fact is MISSING.
- Claims: go through the answer sentence by sentence and note for each claim about the game whether the excerpts support it.

Reply in exactly this format:
<check>
(the parts of each key fact, then the sentence-by-sentence check)
</check>
FACT 1: FOUND | "<quote from the answer>"
FACT 2: MISSING | <what the answer says instead, or "not mentioned">
(one FACT line per key fact, in order, until the last fact)
UNSUPPORTED: NONE
or, instead of UNSUPPORTED: NONE, one line per unsupported claim:
UNSUPPORTED: "<quote from the answer>" | <why the excerpts don't support it>
```
