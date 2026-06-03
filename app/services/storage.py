import uuid
from typing import Protocol, List, Dict

class StorageService(Protocol):
    def create_project_folder(self, project_name: str) -> str:
        """Creates a remote corporate directory and returns a folder_id."""
        ...

    def copy_templates(self, folder_id: str, template_set: str) -> List[Dict[str, str]]:
        """Copies an ISO standard template pack to the project folder and returns a list of file details."""
        ...

    def grant_permissions(self, folder_id: str, user_emails: List[str]) -> None:
        """Grants directory permissions to project members in Microsoft storage."""
        ...

    def get_web_view_url(self, file_id: str) -> str:
        """Returns a placeholder office-online view URL."""
        ...

    def delete_project_folder(self, folder_id: str) -> None:
        """Permanently deletes the remote project directory."""
        ...

class MockStorageService:
    def create_project_folder(self, project_name: str) -> str:
        # Generates a realistic OneDrive mock folder ID
        safe_name = "".join([c if c.isalnum() else "-" for c in project_name.lower()])
        return f"mock-folder-{safe_name}-{uuid.uuid4()}"

    def copy_templates(self, folder_id: str, template_set: str) -> List[Dict[str, str]]:
        # Seed templates based on selected standard set
        templates = []
        if "27001" in template_set:
            templates = [
                {"name": "ISMS-01 Information Security Policy.docx", "status": "completed"},
                {"name": "ISMS-02 Information Security Risk Register.xlsx", "status": "in_progress"},
                {"name": "ISMS-03 Access Control SOP.docx", "status": "pending"},
                {"name": "ISMS-04 Incident Response Protocol.docx", "status": "in_progress"},
                {"name": "ISMS-05 Statement of Applicability.xlsx", "status": "pending"}
            ]
        else:
            # Default to ISO 9001
            templates = [
                {"name": "QMS-01 Quality Manual.docx", "status": "completed"},
                {"name": "QMS-02 Quality Risk & Opportunity Register.xlsx", "status": "in_progress"},
                {"name": "QMS-03 SOP – Calibration Procedure.docx", "status": "pending"},
                {"name": "QMS-04 Internal Quality Audit Checklist.xlsx", "status": "completed"},
                {"name": "QMS-05 Non-Conformance & Corrective Action Log.xlsx", "status": "pending"}
            ]

        results = []
        for temp in templates:
            file_id = f"mock-file-{uuid.uuid4()}"
            results.append({
                "onedrive_file_id": file_id,
                "name": temp["name"],
                "status": temp["status"],
                "web_view_url": self.get_web_view_url(file_id)
            })
        return results

    def grant_permissions(self, folder_id: str, user_emails: List[str]) -> None:
        # Mock permission granting - in production, this calls MS Graph API POST permissions
        pass

    def get_web_view_url(self, file_id: str) -> str:
        return f"https://example.com/office-online/{file_id}"

    def delete_project_folder(self, folder_id: str) -> None:
        # Mock folder deletion - in production, this calls DELETE /drives/{drive}/items/{folder_id}
        print(f"[MOCK STORAGE] Deleted folder {folder_id}")

# Dependency injection provider helper
def get_storage_service() -> StorageService:
    return MockStorageService()
