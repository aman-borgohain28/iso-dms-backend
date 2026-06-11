"""
Migration: add project_number, start_date, project_type to projects table;
           add project_role to project_members table.
Run once against an existing database. Safe to re-run (uses IF NOT EXISTS / try-except).
"""
import sqlite3
import os

DB_PATH = os.getenv("DATABASE_URL", "sqlite:///./isodms.db").replace("sqlite:///", "")

def run():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    migrations = [
        "ALTER TABLE projects ADD COLUMN project_number TEXT",
        "ALTER TABLE projects ADD COLUMN start_date TEXT",
        "ALTER TABLE projects ADD COLUMN project_type TEXT",
        "ALTER TABLE project_members ADD COLUMN project_role TEXT",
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
