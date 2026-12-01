import voyageai
import re
import time
from pathlib import Path
import numpy as np
from numpy.typing import NDArray
from dotenv import load_dotenv
from logger import Logger

load_dotenv()
DEFAULT_VOYAGE_MODEL = "voyage-3-large"
MAX_TOKENS_PER_BATCH = 2500  # safety margin under Voyage's 10K TPM cap (no payment method on file)
BATCH_INTERVAL_SECONDS = 45  # free tier caps at 3 requests/min; wide margin so each rolling 60s window never exceeds 2 requests
vo = voyageai.Client(max_retries=0)  # no auto-retry: on a 3 RPM cap, a retry is itself another request and digs the hole deeper
logger = Logger()

def readFile(path: str) -> str :
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    return content

# chunks by paragraph (there's separate, drop, prepend mode)
def chunk(folder_path: Path, title_mode: str = "separate") -> list[dict]:
    logger.log(f"chunking using `${title_mode}` mode")

    assert title_mode in ("separate", "drop", "prepend"), f"unknown title_mode: {title_mode}"
    chunks = []
    for file_path in folder_path.glob("*.txt"):
        text = readFile(file_path)
        
        # split on double newlines = paragraphs
        # what `if p.strip()` does it if it strips and its "", it will return false and p.strip() wont run
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        
        if title_mode == "separate":
            body = paragraphs
            title = None
        else:
            title, body = paragraphs[0], paragraphs[1:]

        for index, paragraph in enumerate(body):
            text = f"{title}\n\n{paragraph}" if title_mode == "prepend" else paragraph
            chunks.append({
                "text": text,
                "source": str(file_path),
                "chunk_id": f"{file_path}_{index}"
            })
    return chunks


HEADING_RE = re.compile(r"^(#{2,6}) (.+)$")
TITLE_SUFFIX = " (Don't Starve Together)"
def chunk_by_section(folder_path: Path, max_chars: int = 1600) -> list[dict]:
    logger.log(f"chunking by section, max_chars={max_chars}")
    chunks = []
    for file_path in sorted(folder_path.glob("*.txt")):
        # 1. we split the document into paragraphs (at blank lines)
        paragraphs = [p.strip() for p in readFile(file_path).split("\n\n") if p.strip()]
        if not paragraphs:
            continue
        # 2. we need to get the 'page' name without the `(Don't Starve Together)`
        page = paragraphs[0].removesuffix(TITLE_SUFFIX)
        # 3. we need to keep track which part we are at in the document
        path: list[tuple[int, str]] = []  # e.g. [(2, "Perks"), (3, "Inspiration")]
        # 4. buffer holds the paragraphs for the chunk we're building; flushed when the next paragraph won't fit, a new heading starts, or the document ends
        buffer: list[str] = []
        index = 0

        def flush():
            nonlocal buffer, index
            if not buffer:
                return
            label = " > ".join([page] + [title for _, title in path]) # ["Wigfrid", "Perks", "Inspiration"] -> "Wigfrid > Perks > Inspiration"
            chunks.append({
                "text": label + "\n" + "\n\n".join(buffer),
                "source": str(file_path),
                "chunk_id": f"{file_path}_{index}",
                "section": label,
            })
            index += 1
            buffer = []

        for p in paragraphs[1:]:
            m = HEADING_RE.match(p) # checks if this paragraph is a heading e.g. ## Perks
            if m and "\n" not in p: # if its a heading we save the the buffer we currently have as a chunk by calling flush()
                flush()
                current_section_level = len(m.group(1)) # the number of "#" to count the level
                # path keeps only headings above it (fewer #), then adds itself
                path = [(level, topic) for level, topic in path if level < current_section_level] + [(current_section_level, m.group(2))]
                continue
            # a paragraph that's too big (long lists, tables) goes in line by line to avoid hitting the voyage limit
            pieces = p.split("\n") if len(p) > max_chars else [p]
            for piece in pieces:
                if buffer and sum(len(b) for b in buffer) + len(piece) > max_chars:
                    flush()  # section is too long for one chunk: continue it in the next one
                buffer.append(piece)
        flush()
    return chunks

# @retry(wait=wait_random_exponential(multiplier=1, max=60), stop=stop_after_attempt(6))
def embed_chunks(chunks: list[dict], model=DEFAULT_VOYAGE_MODEL, input_type="document") -> list[dict]:
    # Voyage's free/no-card tier caps requests at 10K tokens/min and 3 requests/min,
    # so we split chunks into token-budgeted batches and pace calls between them.
    batches = []
    current_batch = []
    current_tokens = 0

    # batching up chunks so it doesnt hit the embedding limit, or we try to send more chunks in a batch
    # if it doesnt hit the limit
    for c in chunks:
        estimated_tokens = vo.count_tokens([c["text"]], model=DEFAULT_VOYAGE_MODEL)
        if current_tokens + estimated_tokens > MAX_TOKENS_PER_BATCH and current_batch:
            batches.append(current_batch)
            current_batch = []
            current_tokens = 0
        current_batch.append(c)
        current_tokens += estimated_tokens

    if current_batch:
        batches.append(current_batch)
    
    logger.log(f"total number of batches:: len(batches)")
    for i, batch in enumerate(batches):
        texts = [c["text"] for c in batch]
        estimated_tokens = vo.count_tokens(texts, model=DEFAULT_VOYAGE_MODEL)
        logger.log(f"index: {i}, estimated_tokens: {estimated_tokens}")

        result = vo.embed(texts, model=model, input_type=input_type) # result is an embedding object

        # add embedding generated to each chunk back into the chunk object
        for c, embedding in zip(batch, result.embeddings):
            c["embedding"] = embedding

        if i < len(batches) - 1:
            time.sleep(BATCH_INTERVAL_SECONDS)  # stay under 3 requests/minute, only the last batch doesnt need to sleep

    return chunks

def embed_question(question: str, model=DEFAULT_VOYAGE_MODEL) -> NDArray:
    result = vo.embed([question], model=model, input_type="query")
    return np.array(result.embeddings[0])

def embed_questions(questions: list[dict]) -> dict[str, NDArray]:
    texts = [q["question"] for q in questions]

    tokens = vo.count_tokens(texts, model=DEFAULT_VOYAGE_MODEL)
    logger.log(f"Embedding {len(texts)} questions ({tokens} tokens) in one request...")

    result = vo.embed(texts, model=DEFAULT_VOYAGE_MODEL, input_type="query")

    # result.embeddings is a list of vectors in the same order as texts
    vectors = {}
    for q, vector in zip(questions, result.embeddings):
        vectors[q["id"]] = np.array(vector)
    return vectors # question id -> numpy vector