"""
Two limits, so a public API can't run up a bill:
1. per visitor: one person can't use up everyone's questions
2. per day, everyone together: caps how many questions can reach Claude
"""
import threading
import time

from fastapi import HTTPException

from retrieval.search import get_conn

VISITOR_LIMIT = 10   # questions per visitor each hour
HOUR = 60 * 60       # in seconds
DAILY_LIMIT = 100    # questions per day, everyone together; about 3 cents each, so about $3 a day

_visitor_counts = {}             # a map of {IP address : questions} asked this hour; in memory, so a restart clears it
_hour_started = time.monotonic()
_lock = threading.Lock()         # requests run in threads, so only one may change the counts at a time


def check_visitor(ip: str):
    """Count this question for the visitor, or stop with a 429 if they have used up their hour."""
    global _hour_started
    with _lock:
        if time.monotonic() - _hour_started >= HOUR:   # a new hour: everyone starts from 0 again
            _visitor_counts.clear()
            _hour_started = time.monotonic()

        if _visitor_counts.get(ip, 0) >= VISITOR_LIMIT:
            raise HTTPException(status_code=429, detail="You've reached the limit of questions for now. Try again in an hour.")
        _visitor_counts[ip] = _visitor_counts.get(ip, 0) + 1


def check_daily_limit():
    """Count this question for today, or stop with a 429 if today's questions are used up."""
    conn = get_conn()
    # in the database, so a restart doesn't clear it
    conn.execute("CREATE TABLE IF NOT EXISTS daily_questions (day DATE PRIMARY KEY, questions INT NOT NULL)")
    # One statement checks and counts, so two questions at the same moment can't both take the last place.
    # First question today: adds a row with 1. After that: adds 1, but only below the limit. No row back = limit reached.
    row = conn.execute(
        """
        INSERT INTO daily_questions (day, questions) VALUES (CURRENT_DATE, 1)
        ON CONFLICT (day) DO UPDATE SET questions = daily_questions.questions + 1
        WHERE daily_questions.questions < %s
        RETURNING questions
        """,
        (DAILY_LIMIT,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=429, detail="Today's questions are all used up. Try again tomorrow.")
