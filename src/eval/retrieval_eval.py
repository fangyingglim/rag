import json
from datetime import datetime
from pathlib import Path

from ask import retrieve_top_k
from eval.question_cache import get_subquery_vectors
from logger import Logger
from eval.decompose import decompose

logger = Logger()
QUESTIONS_FILE = Path("eval/dst_questions.json")
HIT_KS = [1, 3, 5, 10]

def load_questions() -> list[dict]:
    data = json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))
    return data["questions"]

def fact_found(phrases: list[str], texts: list[str]) -> bool:
    return any(phrase in text for text in texts for phrase in phrases)

def score_question(rows: list[tuple], expected_files: set[str], evidence: list[list[str]]) -> dict:
    """
    Example (illustrative values, K4):
    {
        "first_hit_rank": 1,
        "hit_at":       {1: True, 3: True, 5: True, 10: True},
        "coverage_at":  {1: 0.2,  3: 0.4,  5: 0.4,  10: 0.6},
        "evidence_first_hit_rank": 1,
        "evidence_hit_at":      {1: True, 3: True, 5: True, 10: True},
        "evidence_coverage_at": {1: 0.25, 3: 0.5,  5: 0.5,  10: 0.75},
    }
    -> #1 chunk is from an expected file and has a fact,
        but only 3 of 4 dishes' facts appear even in the top 10.

    Example (decline):
    {
        "first_hit_rank": None,
        "hit_at": {1: False, 3: False, 5: False, 10: False},
        "coverage_at": {},
        "evidence_first_hit_rank": None,
        "evidence_hit_at": {},
        "evidence_coverage_at": {},
    }
    """
    retrieved_files = [Path(source).name for _, source, _ in rows]
    retrieved_texts = [text for text, _, _ in rows]

    # --- file level (lenient): did a chunk from an expected file come back? ---
    first_hit_rank = None
    for rank, file_name in enumerate(retrieved_files, start=1):
        if file_name in expected_files:
            first_hit_rank = rank
            break

    hit_at = {}       # was ANY expected file in the top k?
    coverage_at = {}  # what share of the expected files was in the top k?
    for k in HIT_KS:
        hit_at[k] = first_hit_rank is not None and first_hit_rank <= k
        if expected_files:  # declines have no expected files -> avoid dividing by 0
            found = set(retrieved_files[:k]) & expected_files
            coverage_at[k] = len(found) / len(expected_files)

    # --- evidence level (strict): did the chunk with the actual answer come back? ---
    evidence_first_hit_rank = None
    evidence_hit_at = {}
    evidence_coverage_at = {}
    if evidence:  # empty for declines and hand-graded questions
        for rank, text in enumerate(retrieved_texts, start=1):
            if any(fact_found(fact, [text]) for fact in evidence):
                evidence_first_hit_rank = rank
                break

        for k in HIT_KS:
            evidence_hit_at[k] = evidence_first_hit_rank is not None and evidence_first_hit_rank <= k
            facts_found = sum(fact_found(fact, retrieved_texts[:k]) for fact in evidence)
            evidence_coverage_at[k] = facts_found / len(evidence)

    return {
        "first_hit_rank": first_hit_rank,
        "hit_at": hit_at,
        "coverage_at": coverage_at,
        "evidence_first_hit_rank": evidence_first_hit_rank,
        "evidence_hit_at": evidence_hit_at,
        "evidence_coverage_at": evidence_coverage_at,
    }
    
def mean(values: list) -> float | None:
    return sum(values) / len(values) if values else None

def reciprocal_rank(rank: int | None) -> float:
    return 1 / rank if rank else 0.0

def summarise(results: list[dict]) -> dict:
    answerable = [r for r in results if not r["is_decline"]]
    with_evidence = [r for r in answerable if r["score"]["evidence_hit_at"]]
    return {
        "n_questions": len(results),
        "n_answerable": len(answerable),
        "n_with_evidence": len(with_evidence),
        "file_hit_at": {k: mean([r["score"]["hit_at"][k] for r in answerable]) for k in HIT_KS},
        "file_mrr": mean([reciprocal_rank(r["score"]["first_hit_rank"]) for r in answerable]),
        "evidence_hit_at": {k: mean([r["score"]["evidence_hit_at"][k] for r in with_evidence]) for k in HIT_KS},
        "evidence_coverage_at": {k: mean([r["score"]["evidence_coverage_at"][k] for r in with_evidence]) for k in HIT_KS},
        "evidence_mrr": mean([reciprocal_rank(r["score"]["evidence_first_hit_rank"]) for r in with_evidence]),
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
                    {"rank": 2, "file": "Meatballs__DST.txt", "section": "Meatballs", "distance": 0.431},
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
        lists_of_rows = [retrieve_top_k(subquery_to_vector[sq], top_k=per_query_k) for sq in sub_queries]
        
        if len(sub_queries) > 1: # if there's 1 sub-query, it is the question itself
            original_rows = retrieve_top_k(subquery_to_vector[q["question"]], top_k=per_query_k)
            # original question goes last: its #1 is often a broad chunk. Putting it first took rank 1 from the
            # sub-queries' closer matches (evidence hit@1 0.778 -> 0.689); last keeps it as a fallback.
            lists_of_rows.append(original_rows)

        # Round-robin not sorted by distance, a distance score only ranks results within one sub-query.
        # Round-robin keeps each sub-query's own ranking and gives every item a fair share of the 10 slots.
        rows = round_robin_merge(lists_of_rows, top_k=10)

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
    subquery_to_vector = get_subquery_vectors(all_texts) # we get back a dict of {text: vector} where sub-query text is the key

    # 3 loop over all questions, retrieve the chunks, score their retrieval, and return the results
    results = retrieve_k_chunks_and_score(questions, sub_queries_per_question, subquery_to_vector)
    
    # just a helper to summarise the entire results
    summary = summarise(results)
    logger.log(json.dumps(summary, indent=2))

    # 4 which questions missed the answer chunk at rank 1?
    logger.log("--- evidence miss at rank 1 ---")
    for r in results:
        s = r["score"]
        if s["evidence_hit_at"] and not s["evidence_hit_at"][1]: # question has evidence (not decline / hand-graded) AND hit@1 is False (#1 chunk had no answer phrase)
            logger.log(f"{r['id']:<4} file rank {s['first_hit_rank']}  " # what questions where the first chunk containing the answer is not at rank 1
                       f"evidence rank {s['evidence_first_hit_rank']}  "
                       f"cov@10 {s['evidence_coverage_at'][10]:.2f}  {r['question']}")

    # 5 compare best-chunk distance: answerable vs declines (could a distance cutoff catch declines?)
    answerable = sorted(r["retrieved"][0]["distance"] for r in results if not r["is_decline"])
    declines   = sorted(r["retrieved"][0]["distance"] for r in results if r["is_decline"])

    logger.log(f"answerable best distance: min {answerable[0]:.3f}  median {answerable[len(answerable)//2]:.3f}  max {answerable[-1]:.3f}")
    logger.log(f"decline    best distance: min {declines[0]:.3f}  median {declines[len(declines)//2]:.3f}  max {declines[-1]:.3f}")
    
    # 6 save result to render on localhost
    save_results(summary, results, "decompose")
    
    
if __name__ == "__main__":
    main()