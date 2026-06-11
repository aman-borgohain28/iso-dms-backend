"""
Migration: add updated_by_user_id and updated_by_name to document_instances table.
Safe to re-run.
"""
import sqlite3
import os
from dotenv import load_dotenv

# Load .env relative to this file or cwd
load_dotenv()

DB_PATH = os.getenv("DATABASE_URL", "sqlite:///./app.db").replace("sqlite:///", "")

def run():
    print(f"Connecting to database at: {DB_PATH}")
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    migrations = [
        "ALTER TABLE document_instances ADD COLUMN updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL",
        "ALTER TABLE document_instances ADD COLUMN updated_by_name TEXT",
    ]
    for sql in migrations:
        try:
            cur.execute(sql)
            print(f"OK: {sql}")
        except sqlite3.OperationalError as e:
            print(f"Skip (already exists?): {e}")
    conn.commit()
    conn.close()
    print("Migration complete.")

if __name__ == "__main__":
    run()
