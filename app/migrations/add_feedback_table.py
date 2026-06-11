"""Migration: add feedback table"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from app.database import engine, Base
from app.models import Feedback  # noqa: F401

def run():
    Base.metadata.create_all(bind=engine, tables=[Feedback.__table__])
    print("Migration complete: 'feedback' table created (if it didn't exist).")

if __name__ == "__main__":
    run()
