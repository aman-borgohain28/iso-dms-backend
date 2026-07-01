import os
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

    def delete_file(self, file_id: str) -> None:
        """Deletes a single file from storage by its file ID."""
        ...

    def delete_folder(self, folder_id: str) -> None:
        """Deletes a folder and all its contents from storage by its folder ID."""
        ...

    def rename_file(self, file_id: str, new_name: str) -> None:
        """Renames a file in storage. No-op on mock; calls Graph PATCH on the real service."""
        ...

    def rename_folder(self, folder_id: str, new_name: str) -> None:
        """Renames a folder in storage. No-op on mock; calls Graph PATCH on the real service."""
        ...

    def list_folder_items(self, folder_id: str) -> list[dict]:
        """Lists items inside a remote folder. Returns a list of dicts (id, name, is_folder, web_view_url)."""
        ...

    def copy_recurring_template(self, project_folder_id: str, subfolder_name: str, template_set: str, original_filename: str, new_filename: str) -> dict:
        """Copies a recurring template from the master _Templates folder into the project subfolder with a new filename. Returns file details dict."""
        ...

    def convert_to_recurring_folder(self, project_folder_id: str, file_id: str, file_name: str) -> dict:
        """Creates a subfolder named after the file (without extension) inside the project folder,
        moves the existing file into it, and returns updated file details dict with the new file_id and web_view_url."""
        ...

    def create_file_version(self, source_file_id: str, subfolder_name: str, new_filename: str, project_folder_id: str) -> dict:
        """Copies an existing file within the same subfolder with a new version filename. Returns dict with onedrive_file_id and web_view_url."""
        ...

    def add_user_to_access_group(self, email: str) -> None:
        """Adds a user to the Entra security group to grant SharePoint access."""
        ...

    def remove_user_from_access_group(self, email: str) -> None:
        """Removes a user from the Entra security group to revoke SharePoint access."""
        ...

class MockStorageService:
    def create_project_folder(self, project_name: str) -> str:
        # Generates a realistic OneDrive mock folder ID
        safe_name = "".join([c if c.isalnum() else "-" for c in project_name.lower()])
        return f"mock-folder-{safe_name}-{uuid.uuid4()}"

    def copy_templates(self, folder_id: str, template_set: str) -> List[Dict[str, str]]:
        RECURRING_TEMPLATES = {
            "06. Project_Weekly_Progress_Report.pptx",
            "08. MOM.docx",
        }

        templates = []
        if "27001" in template_set:
            templates = [
                {"name": "ISMS-01 Information Security Policy.docx"},
                {"name": "ISMS-02 Information Security Risk Register.xlsx"},
                {"name": "ISMS-03 Access Control SOP.docx"},
                {"name": "ISMS-04 Incident Response Protocol.docx"},
                {"name": "ISMS-05 Statement of Applicability.xlsx"},
            ]
        else:
            templates = [
                {"name": "01. Project Initiation.xlsx"},
                {"name": "02. Scope_of_Work.docx"},
                {"name": "03. Project_Execution_Methodology_Template.docx"},
                {"name": "04. Design_Document_ISO_Template.docx"},
                {"name": "05. Project WBS Template.xlsx"},
                {"name": "06. Project_Weekly_Progress_Report.pptx"},
                {"name": "07. SLA_Template.docx"},
                {"name": "08. MOM.docx"},
            ]

        results = []
        for temp in templates:
            file_id = f"mock-file-{uuid.uuid4()}"
            is_recurring = temp["name"] in RECURRING_TEMPLATES
            results.append({
                "onedrive_file_id": file_id,
                "name": temp["name"],
                "status": "pending",
                "web_view_url": self.get_web_view_url(file_id),
                "is_recurring_folder": is_recurring,
                "folder_name": temp["name"].rsplit(".", 1)[0] if is_recurring else None,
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

    def delete_file(self, file_id: str) -> None:
        print(f"[MOCK STORAGE] Deleted file {file_id}")

    def delete_folder(self, folder_id: str) -> None:
        print(f"[MOCK STORAGE] Deleted folder {folder_id}")

    def rename_file(self, file_id: str, new_name: str) -> None:
        print(f"[MOCK STORAGE] Renamed file {file_id} to '{new_name}'")

    def rename_folder(self, folder_id: str, new_name: str) -> None:
        print(f"[MOCK STORAGE] Renamed folder {folder_id} to '{new_name}'")

    def list_folder_items(self, folder_id: str) -> list[dict]:
        print(f"[MOCK STORAGE] Listed folder items for {folder_id}")
        return []

    def copy_recurring_template(self, project_folder_id: str, subfolder_name: str, template_set: str, original_filename: str, new_filename: str) -> dict:
        file_id = f"mock-file-{uuid.uuid4()}"
        return {
            "onedrive_file_id": file_id,
            "name": new_filename,
            "status": "pending",
            "web_view_url": self.get_web_view_url(file_id),
        }

    def convert_to_recurring_folder(self, project_folder_id: str, file_id: str, file_name: str) -> dict:
        # Mock: no real I/O — the DB update is all that matters in dev.
        # Return the same file_id so the DocumentInstance row remains valid.
        print(f"[MOCK STORAGE] Converting '{file_name}' (id={file_id}) to a recurring folder inside project folder {project_folder_id}")
        return {
            "onedrive_file_id": file_id,
            "web_view_url": self.get_web_view_url(file_id),
        }

    def create_file_version(self, source_file_id: str, subfolder_name: str, new_filename: str, project_folder_id: str) -> dict:
        file_id = f"mock-file-{uuid.uuid4()}"
        print(f"[MOCK STORAGE] Created version '{new_filename}' from file {source_file_id} in subfolder '{subfolder_name}'")
        return {
            "onedrive_file_id": file_id,
            "web_view_url": self.get_web_view_url(file_id),
        }

    def add_user_to_access_group(self, email: str) -> None:
        print(f"[MOCK STORAGE] Adding user '{email}' to security group")

    def remove_user_from_access_group(self, email: str) -> None:
        print(f"[MOCK STORAGE] Removing user '{email}' from security group")

# Dependency injection provider helper
def get_storage_service() -> StorageService:
    if os.getenv("USE_REAL_GRAPH", "false").lower() == "true":
        from app.services.graph_storage import GraphStorageService
        return GraphStorageService()
    return MockStorageService()
