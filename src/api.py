import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from voyageai.error import VoyageError

from limits import check_daily_limit, check_visitor
from generation.agentic import agentic_answer
from retrieval.search import hybrid_search
from core.embeddings import embed_question
from core.logger import Logger

logger = Logger()
app = FastAPI(title="Don't Starve Together wiki RAG")
FRONTEND = Path(__file__).parent.parent / "frontend" / "dist"   # the web page, made by `npm run build` in frontend/


class Question(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)   # trim first, so a question of only spaces is rejected
    question: str = Field(min_length=1, max_length=500)   # a limit on length also limits the cost of one request


class Chunk(BaseModel):
    file: str      # e.g. "Meat.txt"
    section: str   # e.g. "Meat > Cooked Meat"


class Search(BaseModel):
    queries: list[str]
    new_chunks: list[Chunk]
    failed: bool


class Answer(BaseModel):
    answer: str
    chunks: list[Chunk]       # every chunk Claude saw: the first 10, then any from its extra search
    searches: list[Search]    # empty when Claude answered from the first 10
    input_tokens: int
    output_tokens: int
    seconds: float


def to_chunk(row: tuple) -> Chunk:
    text, source, distance = row
    return Chunk(file=Path(source).name, section=text.split("\n")[0])   # the first line of a chunk is its section


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=Answer)
def ask(body: Question, request: Request):   # agentic search
    ip = request.client.host
    check_visitor(ip)   # first, so a blocked visitor uses nothing
    start = time.perf_counter()
    question = body.question

    try:
        question_vector = embed_question(question)
    except VoyageError as e:   # usually errors because of the rate limit by voyage since each request runs its own thread, multiple request can run at the same time
        logger.error(f"the first search failed: {e}")
        raise HTTPException(status_code=503, detail="The search is busy. Wait a minute and try again.")

    rows = hybrid_search(question, question_vector)
    if not rows:
        raise HTTPException(status_code=503, detail="No documents found in the database.")

    check_daily_limit()   # right before Claude, so a failed search doesn't use up one of today's questions
    result = agentic_answer(question, rows)
    if not result["answer"]:
        raise HTTPException(status_code=502, detail="Claude returned an empty answer. Try again.")

    return Answer(
        answer=result["answer"],
        chunks=[to_chunk(row) for row in result["rows"]],
        searches=[
            Search(queries=s["queries"], new_chunks=[to_chunk(row) for row in s["new_rows"]], failed=s["failed"])
            for s in result["searches"]
        ],
        input_tokens=result["input_tokens"],
        output_tokens=result["output_tokens"],
        seconds=round(time.perf_counter() - start, 1),
    )


# Last, because "/" matches every address: /ask, /health and /docs have to be checked first.
if FRONTEND.exists():   # the API still works on its own before the page is built
    app.mount("/", StaticFiles(directory=FRONTEND, html=True))
