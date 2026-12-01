import os
import re
from pathlib import Path
import psycopg
from pgvector.psycopg import register_vector
from dotenv import load_dotenv
from embeddings import embed_question
from client import chat, CLAUDE_MODEL
from prompts import PROMPT_V1
from logger import Logger

load_dotenv()
conn = psycopg.connect(os.getenv("DATABASE_URL"))
register_vector(conn)
logger = Logger()

def retrieve_top_k(query_vector, top_k=5) -> list[tuple]:
    # <=> means the cosine distance between two vectors,
    # so embedding <=> %s means cosine distance between embedding and query_vector
    cur = conn.execute(
        """
        SELECT text, source, embedding <=> %s AS cosine_distance 
        FROM chunks 
        ORDER BY embedding <=> %s
        LIMIT %s
        """, 
        (query_vector, query_vector, top_k)
    )
    rows = cur.fetchall() # read the data
    if not rows:
        logger.error("No chunks found in the database.")
        return []
    return rows

# v1: original reranker. Acts as a precision filter: keeps chunks that clearly answer the main question,
# drops chunks that answer only part of it or conflict with another (e.g. the buddy-program chunk for
# "new engineer's first week", the procurement rule for "exactly $100,000": both kept 0/5 times).
# {n} is filled in with the number of candidates.
RERANK_PROMPT_V1 = """You are a relevance judge. Your response must be ONLY numbers and commas, nothing else.
    TASK: Given a question and candidate passages, return the numbers of relevant passages.
    VALID RESPONSES: "1" or "1,3" or "0"
    INVALID RESPONSES: Any text, any explanation, any sentence

    CRITICAL: If you return anything except numbers 1-{n} and commas, the system will crash.
    - Do NOT write sentences
    - Do NOT write "passage 1" - write "1"
    - Do NOT add periods, explanations, or any text
    - If no passages match, return: 0
    - Return ONLY the number(s) of relevant passages."""

# v2: recall-oriented. Keeps anything that helps with any part of the question, including conflicts.
# Reranker-only test (5 repeats each): buddy and procurement chunks kept 5/5, unrelated questions still
# blocked 5/5, but near-miss questions now pass their closest chunk instead of being blocked, so
# declining those relies on the generation prompt.
RERANK_PROMPT_V2 = """You are a relevance judge for a company-policy search system. Your response must be ONLY numbers and commas, nothing else.
TASK: Given a question and candidate passages, return the numbers of EVERY passage that helps answer the question.

A passage helps if it does any of these:
- answers the question or any part of it
- adds a condition, exception, threshold or step that affects the answer
- states a rule that conflicts with another passage on the same point (conflicts matter; keep both)

If you are unsure whether a passage helps, include it.
Return 0 only if no passage helps answer the question at all, for example when the question is about a topic the passages do not cover.

VALID RESPONSES: "1" or "1,3,7" or "0". No words, no explanation."""


def rerank(question: str, rows: list[tuple], system_prompt: str = RERANK_PROMPT_V2) -> list[tuple] | None:
    candidates = "\n\n".join(
        f"[{i+1}] (source: {Path(source).name})\n{text}"
        for i, (text, source, dist) in enumerate(rows)
    )
    system_prompt = system_prompt.format(n=len(rows))
    messages = [{"role": "user", "content": f"Question: {question}\n\nCandidates:\n{candidates}"}]
    # TODO: change to a cheaper model as it only needs to rerank the chunks, it doesnt require much effort
    # 100 not 20: with 15 candidates a reply like "1,4,7,9,10,11,12" can exceed 20 tokens and get cut mid-number
    raw_response = chat(messages, model=CLAUDE_MODEL, system=system_prompt, max_tokens=100, temperature=0)
    # use regex to strip away spaces and non numbers
    raw = re.sub(r'[^\d,]', '', raw_response.strip())
    if raw == "0" or raw == "":
        return None
    str_array = raw.split(",")
    selected = [rows[int(x) - 1] for x in str_array if x and int(x) > 0 and int(x) <= len(rows)]
    return selected or None

def generate_answer(question, chunks, system_prompt=PROMPT_V1, model=CLAUDE_MODEL, xml_context=False, passage_numbers=False):
    # xml_context=True is for prompts that reference <retrieved_documents> (V7+).
    # passage_numbers=True adds passage="N" to each document, for prompts that refer to passages by number (V10).
    # Both formats use the bare filename so citations look the same either way.
    if xml_context:
        docs = []
        for i, c in enumerate(chunks, start=1):
            passage = f' passage="{i}"' if passage_numbers else ""
            docs.append(f'  <document source="{Path(c["source"]).name}"{passage}>\n    {c["text"]}\n  </document>')
        context_xml = "\n".join(docs)
        context = f"<retrieved_documents>\n{context_xml}\n</retrieved_documents>"
        user_message = f"{context}\n\nQuestion: {question}"
    else:
        context = "\n\n---\n\n".join(f"[Source: {Path(c['source']).name}]\n{c['text']}" for c in chunks)
        user_message = f"Context:\n{context}\n\nQuestion: {question}"

    messages = [{"role": "user", "content": user_message}]
    
    # chat() handles thinking blocks and extracts text content safely.
    # 1500 not 1000: V10 writes a <used> list before the answer (about +75 to +165 tokens)
    raw = chat(messages, model=model, system=system_prompt, max_tokens=1500)

    # prompts that ask for <answer> tags (V10) put working text before the answer; return only the answer
    match = re.search(r"<answer>(.*?)</answer>", raw, re.DOTALL)
    if match:
        return match.group(1).strip()
    if "<answer>" in system_prompt:
        # the model sometimes writes its <used> list and then the answer without <answer> tags (1 in 36 V11
        # replies in testing); drop the working list so the user and the judge only see the answer
        logger.error("prompt asks for <answer> tags but the reply has none; returning the reply without its <used> list")
        return re.sub(r"<used>.*?</used>", "", raw, flags=re.DOTALL).strip()
    return raw


"""
examples of question to ask:
 - How are new features safely deployed? (in-scope)
 - Who won the World Cup in 2022? (unrelated)
 - What is the penalty for submitting expenses late? (near-miss, there is a finance reimbursement policy but there's no mention of penalty)
 - How many sick days do employees get? (near-miss, HR docs exist but does not cover sick days specifically)
"""
def main():
    while True:
        question = input("Ask a question (or 'quit' to exit): ").strip()
        if question.lower() == "quit":
            break

        query_vector = embed_question(question)
        rows = retrieve_top_k(query_vector)

        if not rows:
            logger.log("No documents found in the database.\n")
            continue

        best_chunks = rerank(question, rows)

        if best_chunks is None:
            logger.log("I couldn't find anything relevant in the company documents.\n")
            continue

        retrieved = [{"text": r[0], "source": r[1]} for r in best_chunks]
        answer = generate_answer(question, retrieved)
        logger.log(f"\nA: {answer}\n")
   
if __name__ == "__main__":
    main()