import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path

from generation.agentic import agentic_answer, AGENTIC_MODEL, AGENTIC_PROMPT
from generation.ask import generate_answer, GENERATION_PROMPT
from retrieval.search import hybrid_search
from core.client import chat, CLAUDE_MODEL
from eval.question_cache import get_question_vectors
from eval.retrieval_eval import load_questions
from core.logger import Logger

logger = Logger()
TOP_K = 10   # chunks passed to the model, same as the retrieval eval
SECONDS_BETWEEN_SEARCHES = 21   # Voyage allows 3 requests a minute, and each extra search is one request

# Checks the key facts, then looks for claims the retrieved chunks don't support.
JUDGE_PROMPT = """You are grading an answer about the game Don't Starve Together.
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
UNSUPPORTED: "<quote from the answer>" | <why the excerpts don't support it>"""

def parse_verdict(raw: str) -> tuple[dict[int, bool], list[str] | None]:
    """({fact number: found?} for every FACT line, unsupported claims). Unsupported is None if there is no
    UNSUPPORTED line, i.e. the judge skipped the claim check. Only the lines after the <check> block count."""
    verdicts, unsupported = {}, None
    final = re.sub(r"<check>.*?</check>", "", raw, flags=re.DOTALL)   # the judge's working notes, not verdicts
    for line in final.splitlines():
        m = re.match(r"\s*FACT\s+(\d+)\s*:\s*(FOUND|MISSING)", line, re.IGNORECASE) # each pair of parentheses ( ) in the pattern is a capture group
        if m:
            verdicts[int(m.group(1))] = m.group(2).upper() == "FOUND"
            continue
        m = re.match(r"\s*UNSUPPORTED\s*:\s*(.*)", line, re.IGNORECASE)
        if m:
            unsupported = unsupported if unsupported is not None else []
            if m.group(1).strip().upper() != "NONE":
                unsupported.append(m.group(1).strip())
    return verdicts, unsupported


def judge_answer(question: str, key_facts: list[str], answer: str, chunks: list[dict]) -> tuple[list[bool], list[str], str, bool]:
    """Returns (found per fact, unsupported claims, raw judge reply, judge_error).
    judge_error is True if the judge skipped a fact (it counts as missing) or the claim check."""
    docs = "\n".join(f'  <document source="{Path(c["source"]).name}">\n    {c["text"]}\n  </document>' for c in chunks)
    facts_list = "\n".join(f"{i}. {fact}" for i, fact in enumerate(key_facts, start=1))
    user_message = (f"Question: {question}\n\n<retrieved_documents>\n{docs}\n</retrieved_documents>\n\n"
                    f"Key facts:\n{facts_list}\n\nAnswer:\n{answer}")
    expected = set(range(1, len(key_facts) + 1))

    raw = chat([{"role": "user", "content": user_message}], system=JUDGE_PROMPT, max_tokens=4000)   # the <check> notes need room
    verdicts, unsupported = parse_verdict(raw)
    skipped = sorted(expected - verdicts.keys())
    judge_error = bool(skipped) or unsupported is None
    if judge_error:
        logger.error(f"judge skipped fact(s) {skipped}{' and the claim check' if unsupported is None else ''}: {question}")
    return [verdicts.get(i, False) for i in sorted(expected)], unsupported or [], raw, judge_error


def check_questions(questions: list[dict], question_to_vector: dict, agentic: bool = False, model: str = CLAUDE_MODEL) -> list[dict]:
    """Retrieve, answer and judge every question. Each q is one entry from dst_questions.json.
    agentic=True lets Claude search again before answering (always with AGENTIC_MODEL); model is for the normal path."""
    results = []
    last_search_time = None   # when Claude last searched again, to stay under Voyage's limit of 3 calls/min
    for q in questions:
        question, key_facts = q["question"], q["key_facts"]

        # 1 retrieve
        rows = hybrid_search(question, question_to_vector[question], top_k=TOP_K) # list[(text, source, distance)]

        # 2 generate
        agentic_details = {}
        if agentic:
            if last_search_time is not None:
                time.sleep(max(0, SECONDS_BETWEEN_SEARCHES - (time.time() - last_search_time))) # we make sure at least 21 seconds have passed since the previous query
            start = time.perf_counter()
            result = agentic_answer(question, rows)
            seconds = time.perf_counter() - start
            if result["searches"]:
                last_search_time = time.time()
            answer, rows = result["answer"], result["rows"]   # rows now also holds the chunks from the extra searches
            agentic_details = {
                "searches": [
                    {"queries": search["queries"], "failed": search["failed"],
                     "new_chunks": [{"file": Path(source).name, "section": text.split("\n")[0]}
                                    for text, source, distance in search["new_rows"]]}
                    for search in result["searches"]
                ],
                "input_tokens": result["input_tokens"],
                "output_tokens": result["output_tokens"],
            }
        else:
            start = time.perf_counter()
            answer = generate_answer(question, [{"text": text, "source": source} for text, source, distance in rows], model=model)
            seconds = time.perf_counter() - start

        # 3 judge, with every chunk Claude saw
        chunks = [{"text": text, "source": source} for text, source, distance in rows]
        if answer.strip():
            found, unsupported, raw_verdict, judge_error = judge_answer(question, key_facts, answer, chunks)
        else:   # nothing to grade: the judge can write its own answer and pass it
            logger.error(f"empty answer, scored 0: {question}")
            found, unsupported, raw_verdict, judge_error = [False] * len(key_facts), [], "", False
        logger.log(f"{q['id']:<4} {sum(found)}/{len(found)} facts, {len(unsupported)} unsupported  {question}"
                   + ("  [JUDGE ERROR]" if judge_error else ""))
        for search in agentic_details.get("searches", []):
            logger.log(f"     searched for {search['queries']}" + ("  [SEARCH FAILED]" if search["failed"] else ""))

        # 4 keep everything we'll want to look at later
        results.append({
            "id": q["id"],
            "question": question,
            "type": q["type"],
            "group": q["group"],
            "is_decline": not q["expected_files"],
            "key_facts": key_facts,
            "found": found,
            "facts_found": sum(found),
            "all_found": all(found),
            "unsupported": unsupported,
            "has_unsupported": bool(unsupported),
            "answer": answer,
            "judge_raw": raw_verdict,
            "judge_error": judge_error,
            "answer_seconds": round(seconds, 1), # counts the seconds for calls to Claude and the extra agentic voyage search or just the normal search
            **agentic_details,
            "retrieved": [
                {"rank": rank, "file": Path(source).name, "section": text.split("\n")[0]}
                for rank, (text, source, distance) in enumerate(rows, start=1)
            ],
        })
    return results


def summarise(results: list[dict]) -> dict:
    def stats(rs):
        return {
            "questions": len(rs),
            "all_facts_found": sum(r["all_found"] for r in rs),
            "answers_with_unsupported": sum(r["has_unsupported"] for r in rs),
            "judge_errors": sum(r.get("judge_error", False) for r in rs),
            "fact_coverage": round(sum(r["facts_found"] for r in rs) / max(1, sum(len(r["key_facts"]) for r in rs)), 3),
        }
    by_type = {}
    for r in results:
        by_type.setdefault(r["type"], []).append(r)
    return {"overall": stats(results), "by_type": {t: stats(rs) for t, rs in sorted(by_type.items())}}


def save_results(summary: dict, results: list[dict], agentic: bool = False, model: str = CLAUDE_MODEL) -> None:
    now = datetime.now()
    suffix = "_agentic" if agentic else ""
    folder = Path("results/generation") / (now.strftime("%Y%m%d_%H%M") + suffix)
    if folder.exists():   # a run already saved this minute (quick tests): add seconds instead of overwriting it
        folder = Path("results/generation") / (now.strftime("%Y%m%d_%H%M%S") + suffix)
    folder.mkdir(parents=True, exist_ok=True)
    data = {
        "settings": {"retrieval": "hybrid_search", "top_k": TOP_K, "agentic": agentic,
                     "answer_model": AGENTIC_MODEL if agentic else model, "judge_model": CLAUDE_MODEL,
                     "generation_prompt": AGENTIC_PROMPT if agentic else GENERATION_PROMPT,
                     "context_format": "xml_documents",
                     "judge_prompt": JUDGE_PROMPT},
        "summary": summary,
        "results": results,
    }
    (folder / "results.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.log(f"Saved {folder}/results.json")


def main(ids: list[str] | None = None, agentic: bool = False, model: str = CLAUDE_MODEL):
    # every question with key facts written (declines too: their key fact is that the answer says the wiki doesn't cover it)
    all_questions = [q for q in load_questions() if ids is None or q["id"] in ids] # all questions, or only the ids given
    questions_to_run = [q for q in all_questions if q.get("key_facts")]
    skipped_qids = [q["id"] for q in all_questions if not q.get("key_facts")]
    if skipped_qids:
        logger.log(f"skipping {len(skipped_qids)} questions with no key_facts yet: {skipped_qids}")
    logger.log(f"running {len(questions_to_run)} questions")

    # cached question vectors, same as the retrieval eval (only new or reworded questions go to Voyage)
    question_to_vector = get_question_vectors([q["question"] for q in questions_to_run])

    results = check_questions(questions_to_run, question_to_vector, agentic, model)
    summary = summarise(results)
    logger.log(json.dumps(summary, indent=2))
    save_results(summary, results, agentic, model)


if __name__ == "__main__":
    # e.g. python -m eval.generation_eval                       all questions, one search each
    #      python -m eval.generation_eval S2 S6 --agentic       only these, and Claude may search again
    parser = argparse.ArgumentParser()
    parser.add_argument("ids", nargs="*", help="question ids; leave out to run every question")
    parser.add_argument("--agentic", action="store_true", help="let Claude search again before answering")
    parser.add_argument("--model", default=CLAUDE_MODEL, help="answer model for the normal path (the judge doesn't change)")
    args = parser.parse_args()
    main(args.ids or None, args.agentic, args.model)
