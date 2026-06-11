"""
Migration: add is_provisioning to projects table.
Safe to re-run.
"""
import sqlite3
import os

DB_PATH = os.getenv("DATABASE_URL", "sqlite:///./isodms.db").replace("sqlite:///", "")

def run():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    try:
        cur.execute("ALTER TABLE projects ADD COLUMN is_provisioning INTEGER NOT NULL DEFAULT 0")
        print("OK: ALTER TABLE projects ADD COLUMN is_provisioning")
    except sqlite3.OperationalError as e:
        print(f"Skip (already exists?): {e}")
    conn.commit()
    conn.close()
    print("Migration complete.")

if __name__ == "__main__":
    run()
