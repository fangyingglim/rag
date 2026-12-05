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