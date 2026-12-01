import json
from pathlib import Path
from client import chat
from logger import Logger

DECOMPOSE_MODEL = "claude-haiku-5-5"
CACHE_FILE = Path(__file__).parent / "cached_decompositions.json"
logger = Logger()

SYSTEM_PROMPT = """You turn a question about the game Don't Starve Together into search queries for its wiki.
- Write one query per distinct item, character, boss or topic the question names. Put all the attributes asked about for that item into its one query; never write a separate query per attribute.
- If the question names only ONE item or topic, return a JSON list with the question unchanged as the only element, even if it asks several things about it. Never rephrase the same topic into two queries.
- Keep each query short and keep the item's name in it.
Reply with only a JSON list of strings, no explanation.
Example for one topic: ["How much health does the Bee Queen have, and what does she drop?"]
Example for several items: ["Wilson health hunger sanity", "Willow health hunger sanity"]"""

def _load_cache() -> dict:
    if CACHE_FILE.exists():
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    return {}

def _save_cache(cache: dict):
    CACHE_FILE.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")

def decompose(question: str) -> list[str]:
    sub_queries = _decompose_cached(question)
    # Haiku sometimes rewrites a single-topic question despite the prompt (S5, K6 lost their
    # evidence that way), so a one-query reply is replaced by the original question.
    if len(sub_queries) == 1:
        return [question]
    return sub_queries

def _decompose_cached(question: str) -> list[str]:
    cache = _load_cache()
    if question in cache:
        logger.log(f"retrieving question: `{question}` from cache")
        return cache[question]
    messages = [{"role": "user", "content": question}]
    reply = chat(messages, model=DECOMPOSE_MODEL, system=SYSTEM_PROMPT, max_tokens=500)
    sub_queries = json.loads(reply)
    cache[question] = sub_queries
    _save_cache(cache)
    return sub_queries
