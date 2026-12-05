import json
from datetime import datetime
from pathlib import Path

from ask import retrieve_top_k
from eval.question_cache import get_subquery_vectors
from eval.metrics import precision_at_k, recall_at_k, reciprocal_rank, average_precision, mean
from logger import Logger
from eval.decompose import decompose

logger = Logger()
QUESTIONS_FILE = Path("eval/dst_questions.json")
HIT_KS = [1, 3, 5, 10]

def load_questions() -> list[dict]:
    data = json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))
    return data["questions"]

def fact_found(phrases: list[str], texts: list[str]) -> bool:
    """
    Return True if ANY phrase of this fact appears (exact, case-sensitive substring) in ANY of the texts.

    phrases: one fact, e.g. ["Dish: Pierogi;", "Hunger: 37.5; Health: 40; Sanity Restored: 5"]
    texts:   chunk texts to search (score_question passes one chunk at a time: [text])

    Only one phrase needs to match — the others can be missing and the fact still counts as found.
    """
    for text in texts:
        for phrase in phrases:
            if phrase in text:
                return True   # one matching phrase is enough
    return False

# FIXME: make it more readable 
def round_robin_merge(lists_of_rows: list[list], top_k: int) -> list:
    seen_texts = set()
    merged = []
    for slot in range(top_k):
        for rows in lists_of_rows:
            if slot < len(rows):
                text, source, distance = rows[slot]
                if text not in seen_texts:
                    seen_texts.add(text)
                    merged.append((text, source, distance))
                    if len(merged) == top_k:
                        return merged
    return merged

## FIXME: is the scoring valid?
def score_question(rows: list[tuple], expected_files: set[str], evidence: list[list[str]]) -> dict:
    """
    Example (illustrative values, K4 - 5 expected files, 4 evidence facts):
    {
        "file_first_hit_rank": 1,
        "file_precision_at":   {1: 1.0, 3: 0.67, 5: 0.6, 10: 0.5},
        "file_recall_at":      {1: 0.2, 3: 0.4,  5: 0.6, 10: 0.6},
        "file_mrr":            1.0,
        "file_average_precision": 0.76,
        "evidence_first_hit_rank": 1,
        "evidence_precision_at":   {1: 1.0, 3: 0.67, 5: 0.6, 10: 0.4},
        "evidence_recall_at":      {1: 0.25, 3: 0.5, 5: 0.75, 10: 0.75},
        "evidence_mrr":            1.0,
        "evidence_average_precision": 0.65,
    }
    -> #1 chunk is from an expected file and has a fact,
        but only 3 of 4 dishes' facts appear even in the top 10.

    Example (decline - no expected files, no evidence):
    {
        "file_first_hit_rank": None,
        "file_precision_at": {1: 0.0, 3: 0.0, 5: 0.0, 10: 0.0},
        "file_recall_at": {1: 0.0, 3: 0.0, 5: 0.0, 10: 0.0},
        "file_mrr": 0.0,
        "file_average_precision": 0.0,
        "evidence_first_hit_rank": None,
        "evidence_precision_at": {1: 0.0, 3: 0.0, 5: 0.0, 10: 0.0},
        "evidence_recall_at": {1: 0.0, 3: 0.0, 5: 0.0, 10: 0.0},
        "evidence_mrr": 0.0,
        "evidence_average_precision": 0.0,
    }
    """
    retrieved_files = [Path(source).name for _, source, _ in rows]
    retrieved_texts = [text for text, _, _ in rows]
    
    # for each retrieved rank, record which expected file (if any) it matched, as a set — empty set means no match at that rank
    file_matched_per_rank = [
        {file_name} if file_name in expected_files else set()
        for file_name in retrieved_files
    ]
    # same for evidence: for each retrieved chunk (in rank order), record which facts it contains.
    # evidence is a list of facts; each fact is a list of phrases, e.g.
    #   evidence = [["Dish: Pierogi;", "Hunger: 37.5; ..."],   # fact 0
    #               ["Dish: Meatballs;", "Hunger: 62.5; ..."]]  # fact 1
    # a fact is identified by its index i, so a chunk containing fact 0 and fact 1 gives {0, 1}.
    evidence_matched_per_rank = []
    for text in retrieved_texts:                   # one chunk per rank
        matched = set()
        for i, fact in enumerate(evidence):        # i = fact index; fact = one inner list of phrases
            if fact_found(fact, [text]):           # is ANY phrase of this fact in this chunk?
                matched.add(i)
        evidence_matched_per_rank.append(matched)  # e.g. {0, 1}, or set() if the chunk has no facts
    
    # --- file level ---
    file_precision_at = {k: precision_at_k(file_matched_per_rank, k) for k in HIT_KS}
    file_recall_at = {k: recall_at_k(file_matched_per_rank, k, len(expected_files)) for k in HIT_KS}
    file_mrr = reciprocal_rank(file_matched_per_rank)
    file_map = average_precision(file_matched_per_rank, len(expected_files))

    # --- evidence level ---
    evidence_precision_at = {k: precision_at_k(evidence_matched_per_rank, k) for k in HIT_KS}
    evidence_recall_at = {k: recall_at_k(evidence_matched_per_rank, k, len(evidence)) for k in HIT_KS}
    evidence_mrr = reciprocal_rank(evidence_matched_per_rank)
    evidence_map = average_precision(evidence_matched_per_rank, len(evidence))
        
    file_first_hit_rank = next(
        (rank for rank, matched_files in enumerate(file_matched_per_rank, start=1) if matched_files)
        , None
    )
    evidence_first_hit_rank = next(
        (rank for rank, matched_facts in enumerate(evidence_matched_per_rank, start=1) if matched_facts)
        , None
    )
           
    return {
        "file_first_hit_rank": file_first_hit_rank,
        "file_precision_at": file_precision_at,
        "file_recall_at": file_recall_at,
        "file_mrr": file_mrr,
        "file_average_precision": file_map,
        "evidence_first_hit_rank": evidence_first_hit_rank,
        "evidence_precision_at": evidence_precision_at,
        "evidence_recall_at": evidence_recall_at,
        "evidence_mrr": evidence_mrr,
        "evidence_average_precision": evidence_map,
    }

def retrieve_k_chunks_and_score(questions: list[dict], sub_queries_per_question: list[list[str]], subquery_to_vector: dict) -> list[dict]:
    """
    Example (illustrative values):
        [
            {
                "id": "K4",
                "question": "Of Meatballs, Meaty Stew, Pierogi and Taffy, which restores ...",
                "type": "multi-page",
                "group": "Cooking",
                "is_decline": False,
                "score": {...},   # see score_question
                "retrieved": [
                    {"rank": 1, "file": "Dishes.txt", "section": "Dishes > All Dishes", "distance": 0.412},
                    {"rank": 2, "file": "Meatballs.txt", "section": "Meatballs", "distance": 0.431},
                    ...           # ranks 3-10
                ],
            },
            {
                "id": "D1",
                "type": "decline",
                "is_decline": True,
                "score": {...},   # see the decline example in score_question
                "retrieved": [...],
                ...
            },
            ...                   # 57 items total
        ]
    """ 
    results = []
    for q, sub_queries in zip(questions, sub_queries_per_question): # we get the subqueries for each question like that
        per_query_k = max(3, 10 // len(sub_queries) + 1)
        lists_of_rows = [retrieve_top_k(subquery_to_vector[sq], top_k=per_query_k) for sq in sub_queries] # list of list[tuple(text, source, distance)]
        
        if len(sub_queries) > 1: # if there's 1 sub-query, it is the question itself
            original_rows = retrieve_top_k(subquery_to_vector[q["question"]], top_k=per_query_k)
            # original question goes last: its #1 is often a broad chunk. Putting it first took rank 1 from the
            # sub-queries' closer matches (evidence hit@1 0.778 -> 0.689); last keeps it as a fallback.
            lists_of_rows.append(original_rows)

        # Round-robin not sorted by distance, a distance score only ranks results within one sub-query.
        # Round-robin keeps each sub-query's own ranking and gives every item a fair share of the 10 slots.
        rows = round_robin_merge(lists_of_rows, top_k=10) # flattens the list

        score = score_question(rows, set(q["expected_files"]), q["evidence"])
        results.append({
            "id": q["id"],
            "question": q["question"],
            "type": q["type"],
            "group": q["group"],
            "is_decline": not q["expected_files"],
            "score": score,
            "expected_files": q["expected_files"],
            "evidence": q["evidence"],  
            "retrieved": [
                {
                    "rank": rank,
                    "file": Path(source).name,
                    "section": text.split("\n")[0], 
                    "distance": float(distance),
                    "text": text,
                }
                for rank, (text, source, distance) in enumerate(rows, start=1)
            ],
        })
    return results

def summarise(results: list[dict]) -> dict:
    answerable = [r for r in results if not r["is_decline"]]
    with_evidence = [r for r in answerable if r["evidence"]]
    return {
        "n_questions": len(results),
        "n_answerable": len(answerable),
        "n_with_evidence": len(with_evidence),        
        "file_hit_at": {k: mean([r["score"]["file_recall_at"][k] > 0 for r in answerable]) for k in HIT_KS},
        "file_mrr": mean([r["score"]["file_mrr"] for r in answerable]),
        "evidence_hit_at": {k: mean([r["score"]["evidence_recall_at"][k] > 0 for r in with_evidence]) for k in HIT_KS},
        "evidence_coverage_at": {k: mean([r["score"]["evidence_recall_at"][k] for r in with_evidence]) for k in HIT_KS},
        "evidence_mrr": mean([r["score"]["evidence_mrr"] for r in with_evidence]),
        
        "file_precision_at": {k: mean([r["score"]["file_precision_at"][k] for r in answerable]) for k in HIT_KS},
        "file_map": mean([r["score"]["file_average_precision"] for r in answerable]),
        "evidence_precision_at": {k: mean([r["score"]["evidence_precision_at"][k] for r in with_evidence]) for k in HIT_KS},
        "evidence_map": mean([r["score"]["evidence_average_precision"] for r in with_evidence]),
    }

def save_results(summary: dict, results: list[dict], suffix: str = "") -> None:
    name = datetime.now().strftime("%Y%m%d_%H%M")
    if suffix:
        name += f"_{suffix}"
    folder = Path("results/retrieval") / name
    folder.mkdir(parents=True, exist_ok=True)

    data = {"summary": summary, "results": results}
    (folder / "results.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    logger.log(f"Saved {folder}/results.json")

def main():
    # 1 Load questions 
    questions = load_questions() # list of question dicts
    logger.log(f"Loaded {len(questions)} questions")
   
    # 1.1 sometimes, a single question is multiple questions in disguise. we break down the question that can be answered independently
    # this ensures that:
    # - we are able to retrieve the relevant context for each sub question
    # - there is reasoning for the final answer, for each answer based on the contexts retrieved for each sub question
    sub_queries_per_question = [decompose(q["question"]) for q in questions] # list of list of sub-questions
    all_texts = list({text for q, sqs in zip(questions, sub_queries_per_question) for text in [q["question"], *sqs]})
    # Cached ones are read from file; only new or reworded questions are sent to Voyage (in one request).
    subquery_to_vector = get_subquery_vectors(all_texts) # we get back a dict of {text: vector} where query text is the key

    # 3 loop over all questions, retrieve the chunks, score their retrieval, and return the results
    results = retrieve_k_chunks_and_score(questions, sub_queries_per_question, subquery_to_vector)
    
    # just a helper to summarise the entire results
    summary = summarise(results)
    logger.log(json.dumps(summary, indent=2))

    # 4 which questions missed the answer chunk at rank 1?
    logger.log("--- evidence miss at rank 1 ---")
    for r in results:
        s = r["score"]
        if r["evidence"] and s["evidence_recall_at"][1] == 0: # question has evidence (not decline / hand-graded) AND hit@1 is False (#1 chunk had no answer phrase)
            logger.log(f"{r['id']:<4} file rank {s['file_first_hit_rank']}  " # what questions where the first chunk containing the answer is not at rank 1
                       f"evidence rank {s['evidence_first_hit_rank']}  "
                       f"cov@10 {s['evidence_recall_at'][10]:.2f}  {r['question']}")

    # 5 compare best-chunk distance: answerable vs declines (could a distance cutoff catch declines?)
    answerable = sorted(r["retrieved"][0]["distance"] for r in results if not r["is_decline"])
    declines   = sorted(r["retrieved"][0]["distance"] for r in results if r["is_decline"])

    logger.log(f"answerable best distance: min {answerable[0]:.3f}  median {answerable[len(answerable)//2]:.3f}  max {answerable[-1]:.3f}")
    logger.log(f"decline    best distance: min {declines[0]:.3f}  median {declines[len(declines)//2]:.3f}  max {declines[-1]:.3f}")
    
    # 6 save result to render on localhost
    save_results(summary, results, "decompose")
    
    
if __name__ == "__main__":
    main()