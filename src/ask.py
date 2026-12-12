import os
from pathlib import Path
import psycopg
from pgvector.psycopg import register_vector
from dotenv import load_dotenv
from embeddings import embed_question
from bm25 import BM25Index
from client import chat, CLAUDE_MODEL
from logger import Logger

load_dotenv()
conn = psycopg.connect(os.getenv("DATABASE_URL"))
register_vector(conn)
logger = Logger()

# Hybrid search: vector search + BM25 keyword search, fused with weighted RRF (reciprocal rank fusion).
# score = 1/(60 + vector rank) + 0.2 * 1/(60 + BM25 rank). RRF scores barely change from rank to rank
# (rank 1 = 0.0164, rank 10 = 0.0143), so a BM25 #1 at weight 0.2 (+0.0033) can still lift a chunk ~15 vector places.
# Weight 0.2 from the 2026-12-05 sweep (bm25s, vs vector-only by MRR): 0.1 = 5 better / 0 worse, 0.2 = 5 / 1,
# 0.3 = 6 / 2 (best average, more losses), 0.5 = 6 / 6. Higher weights let keyword noise in.
KEYWORD_WEIGHT = 0.2
RRF_K = 60
CANDIDATES = 50   # how deep each ranking goes before fusing
_bm25_index = None


def get_bm25_index() -> BM25Index | None:
    # built once per process from the chunks table; re-run the script after a re-ingest
    global _bm25_index
    if _bm25_index is None:
        rows = conn.execute("SELECT id, text FROM chunks ORDER BY id").fetchall()
        if not rows:
            return None
        _bm25_index = BM25Index([chunk_id for chunk_id, _ in rows], [text for _, text in rows]) # builds the bm25 index to use in hybrid_search
    return _bm25_index

""" 
Vector search gives 50 chunk ids, ranked by meaning.
Keyword search (BM25) gives 50 chunk ids, ranked by shared words.
Combine: each id gets a score from its rank in each list, and the top 10 by combined score are kept (best_ids).
Fetch by id: one query loads the text, source and distance for those 10 ids.
Reorder: the rows are put back in best_ids order, because the database returns them in any order.
"""
def hybrid_search(question: str, query_vector, top_k: int = 10, keyword_weight: float = KEYWORD_WEIGHT) -> list[tuple]:
    bm25 = get_bm25_index()
    if bm25 is None:
        logger.error("No chunks found in the database.")
        return []

    vector_ids = [row[0] for row in conn.execute(
        "SELECT id FROM chunks ORDER BY embedding <=> %s LIMIT %s", (query_vector, CANDIDATES) # gets the first 50 chunk ids closest in distance to the question
    ).fetchall()]
    keyword_ids = bm25.top_ids(question, CANDIDATES) # splits the question into words (dropping stop words like "the", "and", "of"; common words like "how" stay but count for little) and scores every chunk on the words it shares with the question.
    
    # combines the rankings, scores them by rrf
    scores = {}
    for rank, chunk_id in enumerate(vector_ids, start=1):
        scores[chunk_id] = 1 / (RRF_K + rank)
    for rank, chunk_id in enumerate(keyword_ids, start=1):
        scores[chunk_id] = scores.get(chunk_id, 0) + keyword_weight / (RRF_K + rank)
    best_ids = sorted(scores, key=scores.get, reverse=True)[:top_k] # sorts the 100 chunks and only keeps the top k

    rows = conn.execute(
        "SELECT id, text, source, embedding <=> %s FROM chunks WHERE id = ANY(%s)", (query_vector, best_ids)
    ).fetchall()
    by_id = {chunk_id: (text, source, distance) for chunk_id, text, source, distance in rows}
    return [by_id[chunk_id] for chunk_id in best_ids]


GENERATION_PROMPT = """You are a helpful assistant answering questions about the game Don't Starve Together,
using the wiki excerpts in <retrieved_documents>. Answer using ONLY those excerpts. Be concise and direct.

<instructions>
1. For multi-part questions (several items, characters or seasons), cover every part using any relevant facts,
  hazards or mechanics in the excerpts, even if an excerpt doesn't frame them as direct advice.
  Only say a part is not covered if the excerpts contain no information about that topic.
2. If the excerpts don't mention something, say they don't cover it. Never conclude that something doesn't exist,
  has no effect, or has a typical value just because the excerpts don't mention it. This applies to summaries and comparisons too.
3. For advice, strategy or preparation questions, for each part, first name the relevant hazards, bosses and mechanics from the excerpts,
  even when the excerpts also give preparation steps, then state what practical preparation follows from them.
4. Always end your answer by citing the source document name in parentheses, e.g. (Source: Wigfrid.txt).
5. If the excerpts do not contain the answer at all, say clearly that the information is not available in the provided wiki excerpts.
6. Do not make up an answer. Don't add reasons, items or details from your own knowledge of the game, even if you're sure they're true. 
  If the excerpts give no reason, state the point without one.
7. For advice, strategy or preparation questions, write each part as two short lists:
  "Dangers:" (the hazards, bosses and mechanics from the excerpts) and "Prepare:" (what to do about them).
8. Being concise means no repetition, not leaving things out. When an excerpt lists several relevant hazards, items or steps,
  include all of them. When it says what something is for or why it works, include that too.
</instructions>"""


def generate_answer(question: str, chunks: list[dict], system_prompt: str = GENERATION_PROMPT, model: str = CLAUDE_MODEL) -> str:
    # the prompt refers to <retrieved_documents> and asks for the bare file name as the citation
    docs = "\n".join(
        f'  <document source="{Path(c["source"]).name}">\n    {c["text"]}\n  </document>' for c in chunks
    )
    user_message = f"<retrieved_documents>\n{docs}\n</retrieved_documents>\n\nQuestion: {question}"
    return chat([{"role": "user", "content": user_message}], model=model, system=system_prompt, max_tokens=1500)


"""
examples of question to ask:
 - What are Wigfrid's perks and downsides? (in-scope)
 - Who won the World Cup in 2022? (unrelated)
 - How do you summon Toadstool, and what does it drop? (near-miss, a DST boss without a page in the corpus)
"""
def main():
    while True:
        question = input("Ask a question (or 'quit' to exit): ").strip()
        if question.lower() == "quit":
            break

        rows = hybrid_search(question, embed_question(question))
        if not rows:
            logger.log("No documents found in the database.\n")
            continue

        chunks = [{"text": text, "source": source} for text, source, distance in rows]
        logger.log(f"\nA: {generate_answer(question, chunks)}\n")


if __name__ == "__main__":
    main()
