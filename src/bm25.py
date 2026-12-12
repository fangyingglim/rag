"""
BM25 keyword search over the chunk texts, using the bm25s library with the PyStemmer English stemmer.
The index is kept in memory (the corpus is small: ~500 chunks).

BM25 scores a chunk by the question words it contains:
  - rare words count more (IDF): "Pierogi" is in few chunks, so matching it is worth a lot; "food" is everywhere
  - repeating a word helps, with diminishing returns (k1)
  - long chunks are marked down a little so they don't win just by having more words (b)
Postgres full-text search (ts_rank_cd) has no IDF, which is why it ranked worse than BM25 in the experiments.
"""
import bm25s
import Stemmer

STEMMER = Stemmer.Stemmer("english")   # "stones"/"stone" -> "stone", "berries" -> "berri"


def tokenize(texts: list[str]) -> list[list[str]]:
    # lowercase, split into words of 2+ letters/digits, drop English stop words, stem
    return bm25s.tokenize(texts, stopwords="en", stemmer=STEMMER, return_ids=False, show_progress=False)


class BM25Index:
    def __init__(self, ids: list[int], texts: list[str], k1: float = 1.2, b: float = 0.75):
        self.ids = ids
        self.retriever = bm25s.BM25(k1=k1, b=b)   # default method "lucene": same IDF formula Lucene/Elasticsearch use
        self.retriever.index(tokenize(texts), show_progress=False)

    def top_ids(self, query: str, n: int) -> list[int]:
        """Chunk ids of the n best-scoring chunks, best first. Chunks sharing no word with the query are left out."""
        query_tokens = tokenize([query])
        if not query_tokens[0]:   # the question was only stop words
            return []
        positions, scores = self.retriever.retrieve(query_tokens, k=min(n, len(self.ids)), show_progress=False)
        return [self.ids[p] for p, s in zip(positions[0], scores[0]) if s > 0]
