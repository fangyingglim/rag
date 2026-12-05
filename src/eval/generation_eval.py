from embeddings import embed_question
from ask import retrieve_top_k, generate_answer
from client import chat
from eval.retrieval_eval import load_questions

GENERATION_PROMPT_V1_DST = """You are a helpful assistant answering questions about the game Don't Starve Together,
using the wiki excerpts provided. Answer using ONLY the context provided. Be concise and direct.
Always end your answer by citing the source document name in parentheses, e.g. (Source: Wigfrid.txt).
If the context does not contain the answer, say clearly that the information is not available in the provided wiki excerpts.
Do not make up an answer."""


def check_questions(questions: list[dict]) -> list[dict]:
    """Retrieve, answer and judge every question. Each q is one entry from dst_questions.json."""
    results = []
    for q in questions:
        question = q["question"]
        key_facts = q["key_facts"]

        # 1 retrieve
        top_k_chunks_question = retrieve_top_k(embed_question(question), top_k=10) # list[(text, source, distance)]
        chunks_formatted = [{"text": text, "source": source} for text, source, distance in top_k_chunks_question]

        # 2 generate
        answer = generate_answer(question, chunks_formatted, system_prompt=GENERATION_PROMPT_V1_DST)

        # 3 judge
        facts_list = "\n".join(f"{i}. {fact}" for i, fact in enumerate(key_facts, start=1))
        judge_prompt = f"""Question: {question}
        Key facts the answer must state:
        {facts_list}
        Answer: {answer}

        For each numbered fact, decide whether the answer states it (wording can differ, substance must match).
        Reply one line per fact: "FACT 1: FOUND" or "FACT 1: MISSING", then one sentence overall summary."""
        verdict = chat([{"role": "user", "content": judge_prompt}], max_tokens=400)

        print(f"--- {q['id']}: {question}\nanswer: {answer}\nverdict: {verdict}\n")

        # 4 keep everything we'll want to look at later
        results.append({
            "id": q["id"],
            "question": question,
            "key_facts": key_facts,
            "answer": answer,
            "verdict": verdict,
        })
    return results


def main():
    # only questions we've written key facts for; skip declines (empty key_facts) until we have a decline check
    questions = [q for q in load_questions() if q.get("key_facts")]
    print(f"{len(questions)} questions: {[q['id'] for q in questions]}")

    results = check_questions(questions)


if __name__ == "__main__":
    main()
