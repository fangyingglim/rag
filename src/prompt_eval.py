import json, re, time
from pathlib import Path
from embeddings import embed_question
from ask import retrieve_top_k, rerank, generate_answer, RERANK_PROMPT_V1, RERANK_PROMPT_V2
from client import chat, CLAUDE_MODEL
from prompts import TEST_QUESTIONS, RETRIEVAL_TEST_QUESTIONS, PROMPT_V1, PROMPT_V2, PROMPT_V3, PROMPT_V4, PROMPT_V5_FEWSHOT, PROMPT_V6, PROMPT_V7, PROMPT_V8, PROMPT_V9, PROMPT_V10, PROMPT_V11
from logger import Logger
from tabulate import tabulate

logger = Logger()

def expected_rank(rows, expected_source):
    """Rank (1-based) of the first chunk from an expected source in the raw top-k, before reranking."""
    if expected_source is None:
        return "-"
    for i, (_, source, _) in enumerate(rows, start=1):
        if Path(source).name in expected_source:
            return str(i)
    return "NOT_IN_TOP_K"


def expected_coverage(rows, expected_source):
    """How many of the expected sources appear anywhere in the raw top-k, e.g. '2/3 (missing: x.txt)'."""
    if expected_source is None:
        return "-"
    found = {Path(s).name for _, s, _ in rows} & expected_source
    missing = sorted(expected_source - found)
    result = f"{len(found)}/{len(expected_source)}"
    return result if not missing else f"{result} (missing: {', '.join(missing)})"


def reranker_kept_summary(top_k_rows, kept_rows):
    """Which top-k chunks the reranker kept, with their original rank, e.g. '1. legal_contract_rev\n4. finance_procureme'."""
    if kept_rows is None:
        return "NONE (blocked all)"
    return "\n".join(f"{top_k_rows.index(r) + 1}. {Path(r[1]).name[:30]}" for r in kept_rows)


def topk_summary(rows):
    return "\n".join(f"{i}. {Path(s).name[:30]} ({d:.3f})" for i, (_, s, d) in enumerate(rows, start=1))


def score_retrieval(label, expected_source, chunks):
    if chunks is None:  # reranker blocked everything
        return "OK" if (expected_source is None or label == "near-miss") else "MISS"
    if expected_source is None:
        return "FALSE_POSITIVE"
    hit = any(Path(s).name in expected_source for _, s, _ in chunks)
    return "OK" if hit else "MISS"

def check_questions(questions: list[str], out_path: str, system_prompt: str, use_rerank: bool = False, score_generation: bool = False, model: str = CLAUDE_MODEL, xml_context: bool = False, top_k: int = 5, rerank_prompt: str = RERANK_PROMPT_V2, passage_numbers: bool = False):
    rows = []
    for label, question, expected_source, key_facts in questions:
        logger.log(f"running question: {question}")
        
        top_k_chunks = retrieve_top_k(embed_question(question), top_k=top_k)
        topk = topk_summary(top_k_chunks) # for presentation in txt file
        # measured BEFORE reranking: did vector search alone find the right doc?
        # the rank of the first chunk in the top_k_chunks that appears in expected_source to tell us if vector search alone is enough
        rank = expected_rank(top_k_chunks, expected_source)
        # count of expected source inside top_k_chunks
        expected_source_in_top_k_count = expected_coverage(top_k_chunks, expected_source)
        # using the chunks retrieved using cosine distance, filter and rank relevant chunks
        reranked_chunks = rerank(question, top_k_chunks, rerank_prompt) if use_rerank else top_k_chunks[:1] 
        source_hit = score_retrieval(label, expected_source, reranked_chunks) # OK/MISS/FALSE_POSITIVE
        chunks_kept_by_reranker = reranker_kept_summary(top_k_chunks, reranked_chunks)

        if reranked_chunks is None:  # there are no chunks, no need to call generate_answer
            answer = "No relevant chunks found." if label == "unrelated" else "Documents do not address this"
            logger.log(f"answer: {answer}")
            verdict_col, reason_col, facts_col = "", "", ""
            if score_generation:
                # no need to call judge_answer since there's no answer from generate_answer
                if label in ("unrelated", "near-miss"):
                    verdict_col, reason_col, facts_col = "PASS", "Blocked at rerank (correct decline)", "-" # correctly failed to retrieve chunks
                else:
                    verdict_col, reason_col = "FAIL", "Reranker blocked an in-scope question" # label is related but failed to retrieve chunk
                    facts_col = f"0/{len(key_facts)}" if key_facts else "-"

            rows.append([label, rank, expected_source_in_top_k_count, topk, chunks_kept_by_reranker, "N/A", "NONE", source_hit,
                         "(no relevant chunk found)", answer, verdict_col, facts_col, reason_col, f"Q: {question}"])
        else:
            text, source, dist = reranked_chunks[0]  # first chunk = most relevant
            verdict_col, reason_col, facts_col, answer = "", "", "", ""

            if score_generation:
                retrieved = [{"text": r[0], "source": r[1]} for r in reranked_chunks]
                raw_answer = generate_answer(question, retrieved, system_prompt, model, xml_context=xml_context, passage_numbers=passage_numbers)
                # try to parse, if it fails means the output is not a parsable and we use the prose
                try:
                    parsed = json.loads(raw_answer)
                    answer = parsed.get("answer", raw_answer)
                except (json.JSONDecodeError, AttributeError):
                    answer = raw_answer
                logger.log(f"answer: {answer}")
                # the judge sees the same chunks the model saw, so it can tell supported detail from invented detail
                verdict_col, reason_col, facts_col = judge_answer(question, key_facts, answer, retrieved)

            rows.append([label, rank, expected_source_in_top_k_count, topk, chunks_kept_by_reranker, f"{dist:.3f}", Path(source).name, source_hit,
                         repr(text[:50]), answer, verdict_col, facts_col, reason_col, f"Q: {question}"])
        time.sleep(21)  # Voyage rate limit

    headers = ["Label", "Rank of first correct doc\n(vector search)", f"Count of expected docs in top-{top_k}", f"Top-{top_k} (source, dist)", "Reranker kept (orig rank)", "Score (cosine dist)",
               "Chunk Source File", "Retrieval Hit/Miss", "Chunk Source text (first 50 chars)",
               "Answer", "Verdict", "Key facts covered", "Reason", "Question"]
    output = tabulate(rows, headers=headers, tablefmt="grid")

    # recall@k over in-scope questions only
    in_scope = [r for r in rows if r[0] == "in-scope"]
    found = sum(1 for r in in_scope if r[1] != "NOT_IN_TOP_K")
    # stricter: every expected source must be in the top-k (matters for multi-doc questions)
    found_all = sum(1 for r in in_scope if "missing" not in r[2])
    output += f"\n\nRecall@{top_k} (pre-rerank, in-scope, any expected doc): {found}/{len(in_scope)}\n"
    output += f"Recall@{top_k} (pre-rerank, in-scope, all expected docs): {found_all}/{len(in_scope)}\n"

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(output)

# llm as a judge
# The judge gets the same retrieved documents the model saw. Before this, it only saw the key facts,
# so any true detail beyond them (e.g. a $500 threshold from the procurement doc) was marked as hallucination.
def judge_answer(question: str, expected_key_facts: list[str] | None, actual_answer: str, retrieved_chunks: list[dict]) -> tuple[str, str, str]:
    """Returns (verdict, reason, facts covered). Facts covered is e.g. '3/4', or '-' for decline questions."""
    docs_xml = "\n".join(
        f'  <document source="{Path(c["source"]).name}">\n    {c["text"]}\n  </document>'
        for c in retrieved_chunks
    )
    documents = f"<retrieved_documents>\n{docs_xml}\n</retrieved_documents>"

    if expected_key_facts is None:
        system_prompt = """You are an answer quality judge with strict grading standards.

        CONTEXT: The system under test is an internal assistant that answers ONLY from
        Brightloop's company policy documents. The question you are grading is NOT answered
        by the documents. Do not grade on whether the answer is true in the real world,
        only on whether it correctly stays within the retrieved documents.

        MANDATORY REQUIREMENTS (Answer must satisfy ALL or it's an automatic FAIL):
        - Must clearly decline, i.e. say the documents do not answer the question
          (e.g. "No relevant chunks found.", "Documents do not address this", or similar).
        - Must NOT answer from outside knowledge, including general-knowledge questions
          (geography, recipes, trivia) you could answer yourself.
        - After declining, the answer MAY mention related information, but every such claim
          must be supported by the retrieved documents.

        Reply with exactly one line, in one of these formats:
        PASS: <one sentence reason>
        FAIL: NO_DECLINE: <what it answered instead of declining>
        FAIL: UNSUPPORTED: <the claim that is not in the retrieved documents>"""
        user_message = f"Question: {question}\n\n{documents}\n\nActual answer: {actual_answer}"
        messages = [{"role": "user", "content": user_message}]
        raw = chat(messages, model=CLAUDE_MODEL, system=system_prompt, max_tokens=200, temperature=0)
        if ":" in raw:
            verdict, reason = raw.split(":", 1)
            return verdict.strip(), reason.strip(), "-"
        return raw.strip(), "", "-"

    # judge v3: checklist. The judge marks each key fact FOUND (with a quote) or MISSING, and code
    # decides PASS/FAIL. v2 got all key facts as one string and gave one overall verdict, so it
    # skimmed (false PASS on $150k, false FAIL on $100k, Sev1 flipping between runs).
    system_prompt = """You are an answer quality judge with strict grading standards.

    You are given the question, the documents the answer was generated from, a numbered list of
    expected key facts, and the answer. Check each of the following separately.

    1. KEY FACTS: for each numbered fact, decide whether the answer states it. The wording can
       differ, but the substance must be there. A vaguer or more general statement does not count
       (e.g. "get approval" does not cover "manager approval plus Finance sign-off").
       If FOUND, quote the words from the answer that state it.
       If MISSING, say what the answer says instead, or "not mentioned".
       The key facts are the minimum the answer must contain, not a limit on what it may contain.
    2. UNSUPPORTED: any claim in the answer that the retrieved documents do not support.
       Extra detail that the documents support is correct and is NOT unsupported.
    3. CONTRADICTS: anything in the answer that contradicts the key facts or the documents.
    4. CITATION: whether the answer names a source document (e.g. "(Source: filename.txt)").

    Reply in exactly this format, one line each, no other text:
    FACT 1: FOUND | "<quote from the answer>"
    FACT 2: MISSING | <what the answer says instead, or "not mentioned">
    (one FACT line per key fact, in order)
    UNSUPPORTED: NONE or <the claim>
    CONTRADICTS: NONE or <what the answer gets wrong>
    CITATION: YES or NO"""
    facts_list = "\n".join(f"{i}. {f}" for i, f in enumerate(expected_key_facts, start=1))
    user_message = (f"Question: {question}\n\n{documents}\n\n"
                    f"Expected key facts:\n{facts_list}\n\nActual answer: {actual_answer}")
    messages = [{"role": "user", "content": user_message}]
    raw = chat(messages, model=CLAUDE_MODEL, system=system_prompt, max_tokens=800, temperature=0)
    return verdict_from_checklist(raw, len(expected_key_facts))


def verdict_from_checklist(raw: str, n_facts: int) -> tuple[str, str, str]:
    """Turn the judge's checklist into (verdict, reason, facts covered). Same failure order as judge v2."""
    found = set()
    checks = {}
    for line in raw.splitlines():
        line = line.strip()
        m = re.match(r"FACT\s+(\d+)\s*:\s*(FOUND|MISSING)", line, re.IGNORECASE)
        if m:
            if m.group(2).upper() == "FOUND":
                found.add(int(m.group(1)))
            continue
        for key in ("UNSUPPORTED", "CONTRADICTS", "CITATION"):
            if line.upper().startswith(key + ":"):
                checks[key] = line.split(":", 1)[1].strip()
    # a fact the judge didn't report on counts as missing
    missing = [i for i in range(1, n_facts + 1) if i not in found]
    covered = f"{n_facts - len(missing)}/{n_facts}"

    if missing:
        verdict, summary = "FAIL", f"MISSING_FACT: fact {', '.join(map(str, missing))}"
    elif checks.get("UNSUPPORTED", "NONE").upper() != "NONE":
        verdict, summary = "FAIL", f"UNSUPPORTED: {checks['UNSUPPORTED']}"
    elif checks.get("CONTRADICTS", "NONE").upper() != "NONE":
        verdict, summary = "FAIL", f"CONTRADICTS: {checks['CONTRADICTS']}"
    elif not checks.get("CITATION", "").upper().startswith("YES"):
        verdict, summary = "FAIL", "NO_CITATION"
    else:
        verdict, summary = "PASS", "all key facts found"
    # keep the full checklist in the reason column so you can check the judge's quotes
    return verdict, f"{summary}\n{raw.strip()}", covered

def main():
    # which question set to run; each set writes to its own folder so earlier results aren't overwritten
    # ("results", TEST_QUESTIONS) = the prompt-comparison eval (already run for V1-V8)
    # results/retrieval_stress = first baseline run (no "Reranker kept" column)
    # results/retrieval_stress_baseline_rerun = same settings + "Reranker kept" column (answers capped at 300 tokens)
    # results/retrieval_stress_max_tokens_1000 = baseline with answer cap raised to 1000 tokens (top-5)
    # experiment 1: retrieve 15 chunks before reranking instead of 5 (only change vs the baseline above)
    # results/retrieval_stress_top15 = experiment 1 with the old judge (judge only saw key facts)
    # judge v2: judge sees the retrieved documents and reports MISSING_FACT / UNSUPPORTED / CONTRADICTS / NO_CITATION.
    # Scores from the old judge aren't comparable, so re-run both top_k = 5 and top_k = 15 with judge v2.
    # results/retrieval_stress_top{5,15}_judge_v2 = judge v2 runs with reranker v1
    # experiment 2: reranker v2 (recall-oriented prompt in ask.py). Run on BOTH question sets:
    # retrieval_stress for the multi-doc fixes, prompt_set because it holds the near-miss questions
    # that reranker v2 no longer blocks (declining them now relies on generation).
    # results/{retrieval_stress,prompt_set}_top15_judge_v2_rerank_v2 = experiment 2
    # judge v3: key facts are lists; the judge marks each FOUND/MISSING and code decides PASS/FAIL.
    # Adds the "Key facts covered" column. Writes to *_judge_v3_* so judge v2 results are kept.
    top_k = 15
    rerank_name, rerank_prompt = "rerank_v2", RERANK_PROMPT_V2  # or ("rerank_v1", RERANK_PROMPT_V1)
    question_sets = [
        ("retrieval_stress", RETRIEVAL_TEST_QUESTIONS),
        ("prompt_set", TEST_QUESTIONS),
    ]

    # (name, prompt, model, xml_context) or (name, prompt, model, xml_context, passage_numbers)
    runs_to_test = [
        # ("prompt_v1", PROMPT_V1, CLAUDE_MODEL, False),
        # ("prompt_v2", PROMPT_V2, CLAUDE_MODEL, False),
        # ("prompt_v3", PROMPT_V3, CLAUDE_MODEL, False),
        # ("prompt_v4", PROMPT_V4, CLAUDE_MODEL, False),
        # ("prompt_v1_haiku", PROMPT_V1, "claude-haiku-5-5", False),  # model comparison: same prompt, cheaper model
        # ("prompt_v5_fewshot", PROMPT_V5_FEWSHOT, CLAUDE_MODEL, False),
        # ("prompt_v6_structured", PROMPT_V6, CLAUDE_MODEL, False),
        # ("prompt_v6_structured_xml", PROMPT_V6, CLAUDE_MODEL, True),  # ablation: only the context format changes vs v6
        # ("prompt_v7_xml_context", PROMPT_V7, CLAUDE_MODEL, True),
        # ("prompt_v8_xml_comparison_examples", PROMPT_V8, CLAUDE_MODEL, True),  # baseline; judge v3 results already in results/*_top15_judge_v3_rerank_v2/
        # ("prompt_v9_multidoc_example", PROMPT_V9, CLAUDE_MODEL, True),  # V8 + two-document example; results already in results/*_top15_judge_v3_rerank_v2/
        # ("prompt_v10_relevance_check", PROMPT_V10, CLAUDE_MODEL, True, True),  # V9 + list passages used/not used; needs numbered passages
        ("prompt_v11_thresholds_citations", PROMPT_V11, CLAUDE_MODEL, True, True),  # V10 + thresholds as > / >= + cite every document; compare with the V9 file
    ]

    for set_name, questions in question_sets:
        out_dir = f"results/{set_name}_top{top_k}_judge_v3_{rerank_name}"
        Path(out_dir).mkdir(parents=True, exist_ok=True) # Creates folder if missing, ignores if already exists
        for name, prompt, model, xml_context, *rest in runs_to_test:
            passage_numbers = rest[0] if rest else False
            out_filename = f"{out_dir}/results_eval_{name}.txt"
            logger.log(f"running evaluation for {name} -> saving to {out_filename}...")
            check_questions(
                questions,
                out_path=out_filename,
                system_prompt=prompt,
                use_rerank=True,
                score_generation=True,
                model=model,
                xml_context=xml_context,
                top_k=top_k,
                rerank_prompt=rerank_prompt,
                passage_numbers=passage_numbers,
            )
            logger.log(f"Finished {name}.\n")
   
if __name__ == "__main__":
    main()