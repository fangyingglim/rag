import os
from pathlib import Path
import psycopg # python to talk to postgres
from pgvector.psycopg import register_vector # translator
from dotenv import load_dotenv
from embeddings import chunk, chunk_by_section, embed_chunks
from logger import Logger

load_dotenv()
# CORPUS_FOLDER = Path("./synthetic_corpus/docs")
CORPUS_FOLDER = Path("./dst_corpus/docs")
conn = psycopg.connect(os.getenv("DATABASE_URL"))
conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
register_vector(conn)  # teach psycopg about pgvector: numpy arrays are sent as `vector`, and `vector` columns come back as numpy arrays
conn.commit()
logger = Logger()

def create_chunk_table():
    conn.execute("""
        CREATE TABLE IF NOT EXISTS chunks (
            id SERIAL PRIMARY KEY,
            text TEXT,
            source TEXT,
            chunk_id TEXT,
            embedding vector(1024),
            tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED  -- converts each chunk’s text into a bag of stemmed tokens that Postgres can search
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS chunks_tsv_idx ON chunks USING GIN(tsv)") # GIN (Generalized Inverted Index) index for fast keyword search on tsv
    conn.commit()

def insert_chunks(chunks):
    conn.execute("TRUNCATE TABLE chunks") # TRUNCATE TABLE chunks deletes every row in the chunks table, leaving it empty but still existing
    for c in chunks:
        conn.execute(
            "INSERT INTO chunks (text, source, chunk_id, embedding) VALUES (%s, %s, %s, %s)",
            (c["text"], c["source"], c["chunk_id"], c["embedding"])
        )
    conn.commit()
    
def main():
    create_chunk_table()
    chunks = chunk_by_section(CORPUS_FOLDER)
    chunks = embed_chunks(chunks)
    insert_chunks(chunks)
    logger.log(f"ingested {len(chunks)} chunks")

if __name__ == "__main__":
    main()