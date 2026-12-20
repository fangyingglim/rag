"""
Hybrid search over the chunks in pgvector: vector search + BM25 keyword search, fused with weighted RRF.
"""
import os
import psycopg
from pgvector.psycopg import register_vector
from dotenv import load_dotenv
from retrieval.bm25 import BM25Index
from core.logger import Logger

load_dotenv()
logger = Logger()
_conn = None

# Hybrid search: vector search + BM25 keyword search, fused with weighted RRF (reciprocal rank fusion).
# score = 1/(60 + vector rank) + 0.2 * 1/(60 + BM25 rank). RRF scores barely change from rank to rank
# (rank 1 = 0.0164, rank 10 = 0.0143), so a BM25 #1 at weight 0.2 (+0.0033) can still lift a chunk ~15 vector places.
# Weight 0.2 from the 2026-12-05 sweep (bm25s, vs vector-only by MRR): 0.1 = 5 better / 0 worse, 0.2 = 5 / 1,
# 0.3 = 6 / 2 (best average, more losses), 0.5 = 6 / 6. Higher weights let keyword noise in.
KEYWORD_WEIGHT = 0.2
RRF_K = 60
CANDIDATES = 50   # how deep each ranking goes before fusing
_bm25_index = None


# checks the connection before every query, and make a new one if it's missing or broken.
def get_conn() -> psycopg.Connection:
    global _conn
    if _conn is None or _conn.closed or _conn.broken:
        # autocommit: each query stands alone, so a failed one doesn't block the ones after it
        _conn = psycopg.connect(os.getenv("DATABASE_URL"), autocommit=True)
        register_vector(_conn)
    return _conn


def get_bm25_index() -> BM25Index | None:
    # built once per process from the chunks table; re-run the script after a re-ingest
    global _bm25_index
    if _bm25_index is None:
        rows = get_conn().execute("SELECT id, text FROM chunks ORDER BY id").fetchall()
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

    vector_ids = [row[0] for row in get_conn().execute(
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

    rows = get_conn().execute(
        "SELECT id, text, source, embedding <=> %s FROM chunks WHERE id = ANY(%s)", (query_vector, best_ids)
    ).fetchall()
    by_id = {chunk_id: (text, source, distance) for chunk_id, text, source, distance in rows}
    return [by_id[chunk_id] for chunk_id in best_ids]
