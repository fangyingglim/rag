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

# How to run retrieval eval

Run these and all the commands below from `src/`, with the venv active and the pgvector container up.

```bash
python -m eval.retrieval_eval   # all questions, no Claude calls; saved in results/retrieval/
```

# How to run generation eval

```bash
python -m eval.generation_eval                             # all questions, normal search
python -m eval.generation_eval S6 C4                       # only these questions
python -m eval.generation_eval S6 C4 --agentic             # Claude can search again before answering
python -m eval.generation_eval --model claude-sonnet-5-5   # normal search with another answer model
python -m eval.generation_eval --help                      # list the options
```

Every question calls Claude for the answer and again for the judge, so running all of them costs money. Results are saved in `results/generation/`; agentic runs end in `_agentic`.

# How to run normal search (without tool-use)

```bash
python ask.py   # chat, type quit to exit
```

# How to run agentic search (with tool-use)

```bash
python agentic.py                   # chat, type quit to exit
python agentic.py "your question"   # one question
```

