import json
from pathlib import Path
import numpy as np
from embeddings import embed_questions, DEFAULT_VOYAGE_MODEL
from logger import Logger

logger = Logger()
CACHE_EMBEDDED_QUESTIONS_FILE = Path("eval/cached_embedded_questions.json")

def load_cache() -> dict:
    if not CACHE_EMBEDDED_QUESTIONS_FILE.exists():             # first run: no file yet
        return {}
    data = json.loads(CACHE_EMBEDDED_QUESTIONS_FILE.read_text(encoding="utf-8"))
    if data.get("model") != DEFAULT_VOYAGE_MODEL:   # vectors from another model are useless
        return {}
    return data["vectors"]                   # {question text: list of floats}

def save_cache(vectors_by_text: dict) -> None:
    data = {"model": DEFAULT_VOYAGE_MODEL, "vectors": vectors_by_text}
    CACHE_EMBEDDED_QUESTIONS_FILE.write_text(json.dumps(data), encoding="utf-8")

def get_subquery_vectors(sub_queries: list[str]) -> dict: # dict{text: vector}
    cache = load_cache()
    
    not_cached = [text for text in sub_queries if text not in cache] # for the sub-queries, it doesnt have an id so we fake the dict format by using the sub-query text as both the id and the question
    if not_cached:
        fake_dicts = [{"id": text, "question": text} for text in not_cached]
        id_to_vector = embed_questions(fake_dicts)
        for text in not_cached:
            cache[text] = id_to_vector[text].tolist()
        save_cache(cache)
    logger.log(f"{len(sub_queries) - len(not_cached)} sub-queries from cache, {len(not_cached)} newly embedded")
    return {text: np.array(cache[text]) for text in sub_queries}