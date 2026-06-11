"""
Migration: add is_recurring_folder and folder_name to document_instances table.
Safe to re-run.
"""
import sqlite3
import os

DB_PATH = os.getenv("DATABASE_URL", "sqlite:///./isodms.db").replace("sqlite:///", "")

def run():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    migrations = [
        "ALTER TABLE document_instances ADD COLUMN is_recurring_folder INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE document_instances ADD COLUMN folder_name TEXT",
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
