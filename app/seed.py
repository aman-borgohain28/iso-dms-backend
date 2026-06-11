from app.database import engine, Base, SessionLocal
from app.models import User, TemplateMetadata
from app.auth.security import get_password_hash

def seed_db():
    # 1. Create all tables if they do not exist
    print("Initializing database tables...")
    Base.metadata.create_all(bind=engine)
    
    db = SessionLocal()
    try:
        # 2. Seed Admin User if SEED_LOCAL_ADMIN=true
        import os as _os
        if _os.getenv("SEED_LOCAL_ADMIN", "false").lower() == "true":
            admin_email = "admin@demo.com"
            admin_pwd = "Admin123!"
            admin_user = db.query(User).filter(User.email == admin_email).first()
            if not admin_user:
                print(f"Seeding master Admin user ({admin_email})...")
                admin_user = User(
                    name="System Administrator",
                    email=admin_email,
                    hashed_password=get_password_hash(admin_pwd),
                    role="Admin",
                    is_approved=True
                )
                db.add(admin_user)
                db.commit()
                print("==================================================")
                print(" MASTER ADMIN ACCOUNT SEEDED SUCCESSFULLY!")
                print(f" EMAIL:    {admin_email}")
                print(f" PASSWORD: {admin_pwd}")
                print("==================================================")
            else:
                print("Master Admin user already exists. Skipping.")
            
        # 3. Seed Template Metadata
        templates_to_seed = [
            # ISO 9001 (Quality Management System)
            {"set": "ISO 9001", "name": "Quality Manual", "desc": "Defines scope, processes, and high-level requirements for QMS conformity."},
            {"set": "ISO 9001", "name": "Quality Risk & Opportunity Register", "desc": "Evaluates risks, impacts, mitigations, and potential ISO process enhancements."},
            {"set": "ISO 9001", "name": "SOP – Calibration Procedure", "desc": "Standard Operating Procedure detailing technical steps to calibrate inspection tools."},
            {"set": "ISO 9001", "name": "Internal Quality Audit Checklist", "desc": "Questions and verification criteria used for evaluating internal compliance."},
            {"set": "ISO 9001", "name": "Non-Conformance & Corrective Action Log", "desc": "Incident tracer for tracking deviations, root cause analyses, and fixes."},
            
            # ISO 27001 (Information Security Management System)
            {"set": "ISO 27001", "name": "Information Security Policy", "desc": "Primary high-level security standard detailing access, infrastructure, and encryption rules."},
            {"set": "ISO 27001", "name": "ISMS Risk Assessment & Treatment", "desc": "Asset identification, security vulnerabilities mapping, and risk response strategies."},
            {"set": "ISO 27001", "name": "Access Control SOP", "desc": "Process instructions mapping user provisioning, deprovisioning, and permission reviews."},
            {"set": "ISO 27001", "name": "Incident Response Protocol", "desc": "Reporting channels, priority matrices, and mitigation instructions for security breaches."},
            {"set": "ISO 27001", "name": "Statement of Applicability (SoA)", "desc": "Control checklist tracking which Annex A security actions are applied and why."}
        ]
        
        print("Checking template metadata seeds...")
        for item in templates_to_seed:
            existing = db.query(TemplateMetadata).filter(
                TemplateMetadata.template_set == item["set"],
                TemplateMetadata.name == item["name"]
            ).first()
            if not existing:
                temp = TemplateMetadata(
                    template_set=item["set"],
                    name=item["name"],
                    description=item["desc"]
                )
                db.add(temp)
        db.commit()
        print("Template metadata verified and seeded successfully.")
        
    finally:
        db.close()

if __name__ == "__main__":
    seed_db()
