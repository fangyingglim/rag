# About

Trying to build a e2e production-grade RAG project

# Installation

```bash
cd rag/src
python3 -m venv venv
source venv/bin/activate
pip install -r ../requirements.txt
```

# Docker to run pgvector

```bash
cd rag/src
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
cd rag/src
streamlit run eval/app.py
```

# How to run retrieval eval

Run these and all the commands below with the venv active and the pgvector container up.

```bash
cd rag/src
python -m eval.retrieval_eval   # all questions, no Claude calls; saved in results/retrieval/
```

# How to run generation eval

```bash
cd rag/src
python -m eval.generation_eval                             # all questions, normal search
python -m eval.generation_eval S6 C4                       # only these questions
python -m eval.generation_eval S6 C4 --agentic             # Claude can search again before answering
python -m eval.generation_eval --model claude-sonnet-5-5   # normal search with another answer model
python -m eval.generation_eval --help                      # list the options
```

Every question calls Claude for the answer and again for the judge, so running all of them costs money. Results are saved in `results/generation/`; agentic runs end in `_agentic`.

# How to run normal search (without tool-use)

```bash
cd rag/src
python -m generation.ask   # chat, type quit to exit
```

# How to run agentic search (with tool-use)

```bash
cd rag/src
python -m generation.agentic                   # chat, type quit to exit
python -m generation.agentic "your question"   # one question
```

# How to run the API

```bash
cd rag/src
fastapi dev api.py
```

Open http://127.0.0.1:8000/docs to try it. `POST /ask` takes a question and returns the agentic answer, its sources and the searches Claude made. `GET /health` checks the API is running.

# How to run the web page

Needs Node. Install the packages once, and build the page again after you change it:

```bash
cd rag/frontend
npm install
npm run build # makes the files in dist/, which FastAPI serves on the same port as the API (8000)
```

Then run the API as above and open http://127.0.0.1:8000.

## While editing the page (two servers)
To see changes as you save them, keep the API running and start the page in a second terminal, then open http://localhost:5173:

```bash
cd rag/frontend
npm run dev # Vite serves the page on 5173 and passes /ask to the API on 8000
```

