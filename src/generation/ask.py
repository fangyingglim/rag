"""
Normal RAG: one hybrid search, then Claude answers from the top 10 chunks.

    python -m generation.ask    # chat, from src/
"""
from pathlib import Path
from core.embeddings import embed_question
from core.client import chat, CLAUDE_MODEL
from core.logger import Logger
from retrieval.search import hybrid_search

logger = Logger()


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
