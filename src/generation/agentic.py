"""
Agentic RAG: Claude gets the first search results plus a search tool, and decides whether to answer or search again.
Our code runs the searches, sends the new chunks back, and Claude writes the final answer.

    python -m generation.agentic                    # chat, from src/
    python -m generation.agentic "your question"    # one question
"""
import sys
from pathlib import Path

from voyageai.error import VoyageError
from anthropic.types import Message

from retrieval.search import hybrid_search
from core.client import send
from core.embeddings import embed_question, embed_questions
from core.logger import Logger

logger = Logger()

AGENTIC_MODEL = "claude-sonnet-5-5"   # only for this file; the normal chat, eval and judge use CLAUDE_MODEL from .env
MAX_QUERIES = 3        # per search request, in case Claude asks for more
CHUNKS_PER_QUERY = 5

# we provide the tool schema to claude, then claude will tell us what it wants and our code will do the search
search_tool_schema = {
    "name": "search_wiki",
    "strict": True,   # Claude's input must match the schema; without it, queries sometimes came back as plain text
    "description": "Search the Don't Starve Together wiki for additional excerpts. You MUST call this tool whenever "
                   "<retrieved_documents> are missing a fact the question asks for, including when only one part of a "
                   "multi-part question is missing. Do not tell the user information is unavailable until you have "
                   "searched for it with this tool.",
    "input_schema": {
        "type": "object",
        "properties": {
            "queries": {
                "type": "array",
                "items": {"type": "string"},
                "description": "1 to 3 short search queries, one for each missing item or topic",
            }
        },
        "required": ["queries"],
        "additionalProperties": False,   # strict needs this
    },
}

def add_user_message(messages, message): #something sent to Claude from outside
    user_message = {
        "role": "user", 
        "content": message.content if isinstance(message, Message) else message
    }
    messages.append(user_message)


def add_assistant_message(messages, message): #something Claude generated
    assistant_message = {
        "role": "assistant", 
        "content": message.content if isinstance(message, Message) else message
    }
    messages.append(assistant_message)


# GENERATION_PROMPT from generation/ask.py, with its "say it isn't covered" rules changed to "search for it first".
# Written out in full: when a search rule was only added after the normal prompt, Claude answered without searching.
AGENTIC_PROMPT = """You are a helpful assistant answering questions about the game Don't Starve Together,
using the wiki excerpts in <retrieved_documents> and any you find with search_wiki. Answer using ONLY those excerpts. Be concise and direct.

<instructions>
1. Before answering, check whether the excerpts state every fact the question asks for.
  If one is missing, call search_wiki first, even if you can already answer the rest.
  You can only search once, so ask for everything you need in that one search.
  After you get the results, write your final answer, even if something is still missing.
2. For multi-part questions (several items, characters or seasons), cover every part using any relevant facts,
  hazards or mechanics in the excerpts, even if an excerpt doesn't frame them as direct advice.
  Only say a part is not covered if you have searched and still found nothing about it.
3. If the excerpts don't mention something, search for it before saying they don't cover it. Never conclude that something doesn't exist,
  has no effect, or has a typical value just because the excerpts don't mention it. This applies to summaries and comparisons too.
4. For advice, strategy or preparation questions, for each part, first name the relevant hazards, bosses and mechanics from the excerpts,
  even when the excerpts also give preparation steps, then state what practical preparation follows from them.
5. Always end your answer by citing the source document name in parentheses, e.g. (Source: Wigfrid.txt).
  If you found nothing that answers the question, leave the source out.
6. If you have searched and the excerpts still do not contain the answer, say clearly that you couldn't find it in the saved wiki pages.
7. Do not make up an answer. Don't add reasons, items or details from your own knowledge of the game, even if you're sure they're true. 
  If the excerpts give no reason, state the point without one.
8. For advice, strategy or preparation questions, write each part as two short lists:
  "Dangers:" (the hazards, bosses and mechanics from the excerpts) and "Prepare:" (what to do about them).
9. Being concise means no repetition, not leaving things out. When an excerpt lists several relevant hazards, items or steps,
  include all of them. When it says what something is for or why it works, include that too.
10. Write for a reader who sees only your answer. Start with the answer itself, not with whether the excerpts
  covered it or whether you searched. Never write "excerpts" or mention searching.
  If something is missing, say you couldn't find it in the saved wiki pages.
</instructions>"""


def format_chunks(rows: list[tuple]) -> str:
    return "\n".join(
        f'  <document source="{Path(source).name}">\n    {text}\n  </document>' for text, source, distance in rows
    )

def ask_claude(messages: list[dict], can_search: bool):
    """Send the conversation so far. Returns Claude's whole reply, because it can hold a search request as well as text."""
    return send(
        messages,
        model=AGENTIC_MODEL,
        max_tokens=4000,   # a limit, not a cost; the model's thinking counts towards it
        system=AGENTIC_PROMPT,
        tools=[search_tool_schema],
        tool_choice={"type": "auto"} if can_search else {"type": "none"},   # none = Claude has to answer now
    )


def find_new_chunks(queries: list[str], seen_rows: list[tuple]) -> list[tuple]:
    """Run the queries Claude asked for. Returns only the chunks Claude doesn't have yet."""
    queries = queries[:MAX_QUERIES]
    # one Voyage request for all the queries; the result maps each query to its vector
    query_to_vector_dict = embed_questions([{"id": query, "question": query} for query in queries])

    seen = {text for text, source, distance in seen_rows}
    new_rows = []
    for query in queries:
        for row in hybrid_search(query, query_to_vector_dict[query], top_k=CHUNKS_PER_QUERY):
            text = row[0]
            if text not in seen:
                seen.add(text)
                new_rows.append(row)
    return new_rows


def run_tools(response, rows: list[tuple], searches: list[dict]) -> list[dict]:
    """Run every search in Claude's reply. Adds the new chunks to rows and returns the results to send back to Claude."""
    results = []
    
    for block in response.content:
        if block.type != "tool_use":
            continue # if tool not called, move to next iteration
        
        queries = block.input["queries"] # list of strings which are the questions claude wants to run to find the chunks e.g. ["Cooked Meat sanity restored", "Wigfrid can eat Meat food type"]
        
        try:
            new_rows = find_new_chunks(queries, rows)
            content = format_chunks(new_rows) or "No new excerpts found."
            failed = False
        except VoyageError as e:   # e.g. the rate limit: Claude can still answer from the chunks it has
            logger.error(f"search failed: {e}")
            new_rows, content, failed = [], "The search failed. Answer from the excerpts you already have.", True
        
        rows.extend(new_rows)
        searches.append({"queries": queries, "new_rows": new_rows, "failed": failed})
        
        # every search request needs its own result, matched by id
        results.append(
            {
                "type": "tool_result", 
                "tool_use_id": block.id, 
                "content": content, 
                "is_error": failed 
            }
        )
        
    return results


def agentic_answer(question: str, retrieved_rows: list[tuple]) -> dict:
    rows = list(retrieved_rows)   # chunks from first retrieval
    searches = []
    input_tokens = output_tokens = 0
    messages = []
    MAX_CLAUDE_CALLS = 2
    
    add_user_message(messages, f"<retrieved_documents>\n{format_chunks(rows)}\n</retrieved_documents>\n\nQuestion: {question}")

    for call in range(MAX_CLAUDE_CALLS):
        response = ask_claude(messages, can_search=call < MAX_CLAUDE_CALLS - 1)
        input_tokens += response.usage.input_tokens
        output_tokens += response.usage.output_tokens
        
        if response.stop_reason != "tool_use":   # Claude answered, no tool use
            break

        add_assistant_message(messages, response)
        tool_results = run_tools(response, rows, searches)
        add_user_message(messages, tool_results)

    answer = "".join(block.text for block in response.content if block.type == "text").strip() # uses the last reply from claude, usually it will just return 1 text block but we call join incase it returns more than 1 text block
    return {"answer": answer, "rows": rows, "searches": searches, "input_tokens": input_tokens, "output_tokens": output_tokens}


def answer_and_print(question: str):
    try:
        question_vector = embed_question(question)
    except VoyageError as e:   # without the first search there is nothing to answer from
        logger.error(f"the first search failed, wait a minute and try again: {e}")
        return

    rows = hybrid_search(question, question_vector)   # returns the topk chunks
    if not rows:
        logger.log("No documents found in the database.\n")
        return
    result = agentic_answer(question, rows)

    for search in result["searches"]:
        print(f"\nSEARCHED FOR: {search['queries']}")
        for text, source, distance in search["new_rows"]:
            print(f"  {Path(source).name}: {text.splitlines()[0]}")   # the first line is the section, e.g. "Meat > Tips"
    print(f"\nA: {result['answer']}")
    print(f"\ntokens: {result['input_tokens']} in, {result['output_tokens']} out\n")


def main():
    if len(sys.argv) > 1:   # if one specific question is asked from the command line
        answer_and_print(sys.argv[1])
        return

    while True: # else its a cli input chat
        question = input("Ask a question (or 'quit' to exit): ").strip()
        if question.lower() == "quit":
            break
        if question:
            answer_and_print(question)


if __name__ == "__main__":
    main()
