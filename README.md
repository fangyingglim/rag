# About

Trying to build a e2e production-grade RAG project

# Installation

```bash
cd rag
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

# Docker to run pgvector

```bash
docker-compose up -d
docker-compose down -v
docker ps  # to confirm container is up
docker exec -it rag-project-db-1 psql -U postgres -d postgres
CREATE EXTENSION IF NOT EXISTS vector;
\dx        # list extensions in db
\dt	       # list tables
\x         # to format tables
\c db_name # to connect to another db if u have it
\q         # exit psql
```

# Streamlit to view eval results

```bash
streamlit run eval/app.py
```


Python side: your embedding is a numpy array, e.g. array([0.012, -0.034, 0.981, ...]) with 1024 floats — that's the type Voyage's vo.embed() gives you (or really a Python list that you'd convert to a numpy array), and the type your Python code works with.
Postgres side: the column type is vector(1024) — Postgres's own internal representation for a fixed-length array of floats, understood by the pgvector extension.

# flow

Embed question → find similar chunks
Score chunks → cosine distance between question and chunk
Rerank → pick the best chunk
Generate answer → pass chunk to model with different prompts (DIFFERENT results)
Evaluate answer → judge if the answer is good (DIFFERENT verdicts)

# TODOS:

- improve reranker:
  Common Reranking Models & Approaches
  • Cross-Encoders: Score each query-document pair individually by processing them in the same transformer stack. High accuracy, slightly higher latency.
  • Listwise Rerankers: Process multiple candidate documents simultaneously (e.g., models like jina-reranker-v3 or open options like Qwen3-Reranker-4B) to evaluate relative ordering.
  • LLM-as-a-Judge / Prompt Reranking: Asking an LLM to rate or re-order chunks via prompting (flexible, though slower and more expensive).
- BERTScore?
- Query rewriting / HyDE
- bm25
# future type of chunking to consider:
# - semantic chunking
