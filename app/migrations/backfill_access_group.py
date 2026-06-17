import logging
from app.database import SessionLocal
from app.models import User
from app.services.storage import get_storage_service

# Setup logger using the project's standard app namespace
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("app.migrations.backfill_access_group")

def run_backfill():
    logger.info("Starting backfill for SharePoint access group members...")
    db = SessionLocal()
    try:
        storage = get_storage_service()
        # Query active and approved users
        users = db.query(User).filter(User.is_active == True, User.is_approved == True).all()
        logger.info(f"Found {len(users)} active, approved users in the database.")
        
        success_count = 0
        fail_count = 0
        skipped_count = 0
        
        for user in users:
            # Skip demo accounts (we mirror the check here to count them as skipped)
            if user.email.endswith("@demo.com") or user.email.endswith("@demo.local"):
                logger.info(f"Skipping backfill for demo user: {user.email}")
                skipped_count += 1
                continue
                
            logger.info(f"Processing user: {user.email}...")
            try:
                storage.add_user_to_access_group(user.email)
                success_count += 1
                logger.info(f"Successfully processed user: {user.email}")
            except Exception as e:
                fail_count += 1
                logger.error(f"Failed to add user {user.email} to group: {e}")
                
        logger.info("Backfill process completed.")
        logger.info(f"Summary: Total: {len(users)}, Success: {success_count}, Skipped: {skipped_count}, Failed: {fail_count}")
        
    finally:
        db.close()

if __name__ == "__main__":
    run_backfill()
