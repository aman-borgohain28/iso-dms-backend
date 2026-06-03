import sys
import os
from sqlalchemy import text, inspect

# Ensure app package is in path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import engine

def migrate():
    print("Initiating one-off active-user management schema migration...")
    
    # Check if is_active already exists to avoid errors on multiple runs
    with engine.connect() as conn:
        inspector = inspect(engine)
        columns = [col['name'] for col in inspector.get_columns('users')]
        
        if 'is_active' in columns:
            print("Migration redundant: 'is_active' column already exists in 'users' table. Skipping.")
            return

        try:
            # Query standard syntax based on engine dialect
            if engine.dialect.name == 'sqlite':
                alter_query = "ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT 1"
            else:
                # Default to postgres/standard
                alter_query = "ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE"
                
            print(f"Applying migration SQL: {alter_query}")
            conn.execute(text(alter_query))
            conn.commit()
            print("Migration completed successfully! 'is_active' soft-delete column added.")
        except Exception as e:
            print(f"Migration error occurred: {e}", file=sys.stderr)
            sys.exit(1)

if __name__ == "__main__":
    migrate()
