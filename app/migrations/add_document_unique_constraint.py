"""
Migration: add unique index uq_project_document on (project_id, onedrive_file_id) to document_instances.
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
    
    # 1. Clean up any existing duplicate document instances (keeping the lowest ID)
    cleanup_sql = """
    DELETE FROM document_instances
    WHERE id NOT IN (
        SELECT MIN(id)
        FROM document_instances
        GROUP BY project_id, onedrive_file_id
    );
    """
    try:
        cur.execute(cleanup_sql)
        print("OK: Cleaned up duplicate document instances.")
    except Exception as e:
        print(f"Failed to clean up duplicates: {e}")

    # 2. Create unique index
    create_index_sql = "CREATE UNIQUE INDEX IF NOT EXISTS uq_project_document ON document_instances(project_id, onedrive_file_id);"
    try:
        cur.execute(create_index_sql)
        print(f"OK: {create_index_sql}")
    except sqlite3.OperationalError as e:
        print(f"Skip (already exists?): {e}")
        
    conn.commit()
    conn.close()
    print("Migration complete.")

if __name__ == "__main__":
    run()
