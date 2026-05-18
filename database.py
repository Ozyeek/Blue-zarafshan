import psycopg2
from psycopg2.extras import RealDictCursor
from contextlib import contextmanager
from typing import Optional

from config import DATABASE_URL


# ───────────────────────── connection helper ─────────────────────────

@contextmanager
def _conn():
    con = psycopg2.connect(DATABASE_URL)
    con.autocommit = False
    try:
        with con.cursor(cursor_factory=RealDictCursor) as cur:
            yield cur, con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


# ───────────────────────── bootstrap ─────────────────────────

def init_db() -> None:
    with _conn() as (cur, con):
        cur.execute("""
            CREATE TABLE IF NOT EXISTS state (
                id INTEGER PRIMARY KEY,
                current_day INTEGER NOT NULL DEFAULT 0,
                today_question TEXT NOT NULL DEFAULT ''
            );
        """)

        cur.execute("""
            INSERT INTO state (id, current_day, today_question)
            VALUES (1, 0, '')
            ON CONFLICT (id) DO NOTHING;
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                score INTEGER NOT NULL DEFAULT 0
            );
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS answers (
                id SERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                day INTEGER NOT NULL,
                question TEXT NOT NULL,
                answer_text TEXT NOT NULL,
                evaluated INTEGER,
                notified INTEGER NOT NULL DEFAULT 0,
                UNIQUE (user_id, day)
            );
        """)


# ───────────────────────── state helpers ─────────────────────────

def get_state() -> dict:
    with _conn() as (cur, _):
        cur.execute("SELECT current_day, today_question FROM state WHERE id=1")
        row = cur.fetchone()
        return dict(row)


def advance_day(new_question: str) -> int:
    with _conn() as (cur, _):
        cur.execute("""
            UPDATE state
               SET current_day = current_day + 1,
                   today_question = %s
             WHERE id = 1
        """, (new_question,))

        cur.execute("SELECT current_day FROM state WHERE id=1")
        return cur.fetchone()["current_day"]


# ───────────────────────── user helpers ─────────────────────────

def upsert_user(user_id: int, username: Optional[str], first_name: str) -> None:
    with _conn() as (cur, _):
        cur.execute("""
            INSERT INTO users (user_id, username, first_name, score)
            VALUES (%s, %s, %s, 0)
            ON CONFLICT (user_id)
            DO UPDATE SET
                username = EXCLUDED.username,
                first_name = EXCLUDED.first_name;
        """, (user_id, username, first_name))


def get_user(user_id: int):
    with _conn() as (cur, _):
        cur.execute("SELECT * FROM users WHERE user_id=%s", (user_id,))
        return cur.fetchone()


def add_score(user_id: int, points: int = 1) -> int:
    with _conn() as (cur, _):
        cur.execute("""
            UPDATE users SET score = score + %s
            WHERE user_id = %s
        """, (points, user_id))

        cur.execute("SELECT score FROM users WHERE user_id=%s", (user_id,))
        return cur.fetchone()["score"]


def get_leaderboard(limit: int = 10) -> list:
    with _conn() as (cur, _):
        cur.execute("""
            SELECT first_name, username, score
              FROM users
             ORDER BY score DESC
             LIMIT %s
        """, (limit,))
        return cur.fetchall()


# ───────────────────────── answer helpers ─────────────────────────

def already_answered(user_id: int, day: int) -> bool:
    with _conn() as (cur, _):
        cur.execute("""
            SELECT 1 FROM answers
            WHERE user_id=%s AND day=%s
        """, (user_id, day))
        return cur.fetchone() is not None


def save_answer(user_id: int, day: int, question: str, answer_text: str) -> int:
    with _conn() as (cur, _):
        cur.execute("""
            INSERT INTO answers (user_id, day, question, answer_text)
            VALUES (%s, %s, %s, %s)
            RETURNING id;
        """, (user_id, day, question, answer_text))

        return cur.fetchone()["id"]


def get_answer(answer_id: int):
    with _conn() as (cur, _):
        cur.execute("SELECT * FROM answers WHERE id=%s", (answer_id,))
        return cur.fetchone()


def evaluate_answer(answer_id: int, is_correct: bool):
    with _conn() as (cur, con):
        cur.execute("SELECT * FROM answers WHERE id=%s", (answer_id,))
        row = cur.fetchone()

        if not row or row["evaluated"] is not None:
            return None

        verdict = 1 if is_correct else 0

        cur.execute("""
            UPDATE answers
               SET evaluated = %s
             WHERE id = %s
        """, (verdict, answer_id))

        new_score = None

        if is_correct:
            cur.execute("""
                UPDATE users
                   SET score = score + 1
                 WHERE user_id = %s
            """, (row["user_id"],))

            cur.execute("""
                SELECT score FROM users WHERE user_id=%s
            """, (row["user_id"],))

            new_score = cur.fetchone()["score"]

        return {
            "user_id": row["user_id"],
            "new_score": new_score,
            "is_correct": is_correct
        }


def get_pending_answers() -> list:
    with _conn() as (cur, _):
        cur.execute("""
            SELECT a.*, u.first_name, u.username
              FROM answers a
              JOIN users u ON a.user_id = u.user_id
             WHERE a.evaluated IS NULL
             ORDER BY a.id ASC
        """)
        return cur.fetchall()


def get_day_stats(day: int) -> dict:
    with _conn() as (cur, _):
        cur.execute("SELECT COUNT(*) AS c FROM answers WHERE day=%s", (day,))
        total = cur.fetchone()["c"]

        cur.execute("""
            SELECT COUNT(*) AS c
              FROM answers
             WHERE day=%s AND evaluated=1
        """, (day,))
        correct = cur.fetchone()["c"]

        return {"total": total, "correct": correct}