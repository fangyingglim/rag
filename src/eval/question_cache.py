import json
from pathlib import Path
import numpy as np
from core.embeddings import embed_questions, DEFAULT_VOYAGE_MODEL
from core.logger import Logger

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

def get_question_vectors(texts: list[str]) -> dict: # dict{text: vector}
    cache = load_cache()

    not_cached = [text for text in texts if text not in cache]
    if not_cached:
        # embed_questions expects dicts with an id; the cache is keyed by text, so the text doubles as the id
        fake_dicts = [{"id": text, "question": text} for text in not_cached]
        id_to_vector_dict = embed_questions(fake_dicts)
        for text in not_cached:
            cache[text] = id_to_vector_dict[text].tolist()
        save_cache(cache)
    logger.log(f"{len(texts) - len(not_cached)} questions from cache, {len(not_cached)} newly embedded")
    return {text: np.array(cache[text]) for text in texts}