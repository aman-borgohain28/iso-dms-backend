import os
import time
import threading
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
import httpx
import msal
from app.services.storage import StorageService

logger = logging.getLogger("app.graph_storage")

TENANT_ID        = os.getenv("AZURE_TENANT_ID")
CLIENT_ID        = os.getenv("AZURE_CLIENT_ID")
CLIENT_SECRET    = os.getenv("AZURE_CLIENT_SECRET")
SITE_ID          = os.getenv("SHAREPOINT_SITE_ID")
DRIVE_ID         = os.getenv("SHAREPOINT_DRIVE_ID")
TEMPLATES_FOLDER = os.getenv("SHAREPOINT_TEMPLATES_FOLDER", "_Templates")
ISO_DMS_GROUP_ID = os.getenv("ISO_DMS_GROUP_ID")

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
SCOPES     = ["https://graph.microsoft.com/.default"]


class GraphStorageService(StorageService):
    _token: str | None = None
    _token_expiry: float = 0.0
    _token_lock: threading.Lock = threading.Lock()

    _template_id_cache: dict[str, str] = {}
    _subfolder_id_cache: dict[str, str] = {}
    _template_cache_lock: threading.Lock = threading.Lock()

    _http_client: httpx.Client = httpx.Client(
        timeout=30.0,
        limits=httpx.Limits(max_keepalive_connections=20, max_connections=40),
    )

    RECURRING_TEMPLATES = {
        "06. Project_Weekly_Progress_Report.pptx",
        "08. MOM.docx",
    }

    def _get_token(self) -> str:
        import time as _time
        with self._token_lock:
            if self._token and _time.time() < self._token_expiry - 60:
                return self._token
            app = msal.ConfidentialClientApplication(
                CLIENT_ID,
                authority=f"https://login.microsoftonline.com/{TENANT_ID}",
                client_credential=CLIENT_SECRET,
            )
            result = app.acquire_token_for_client(scopes=SCOPES)
            if "access_token" not in result:
                raise RuntimeError(f"MSAL token error: {result.get('error_description')}")
            self._token = result["access_token"]
            # Azure AD tokens are valid for 3600s; cache for 3500s to be safe
            self._token_expiry = _time.time() + result.get("expires_in", 3600)
            return self._token

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._get_token()}"}

    def create_project_folder(self, project_name: str) -> str:
        url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/root/children"
        payload = {
            "name": project_name,
            "folder": {},
            "@microsoft.graph.conflictBehavior": "rename"
        }
        res = self._http_client.post(url, json=payload, headers=self._headers())
        res.raise_for_status()
        return res.json()["id"]

    def copy_templates(self, folder_id: str, template_set: str) -> list[dict]:
        template_path = f"{TEMPLATES_FOLDER}/{template_set}"
        list_url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/root:/{template_path}:/children"

        res = self._http_client.get(list_url, headers=self._headers())
        res.raise_for_status()
        items = res.json().get("value", [])

        file_items = [item for item in items if "file" in item]

        def _process_item(item: dict) -> dict:
            is_recurring = item["name"] in self.RECURRING_TEMPLATES

            if is_recurring:
                folder_name = item["name"].rsplit(".", 1)[0]
                subfolder_item_id = self._create_subfolder(folder_id, folder_name)
                
                cache_key = f"{folder_id}/{folder_name}"
                with self._template_cache_lock:
                    self._subfolder_id_cache[cache_key] = subfolder_item_id

                copy_url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{item['id']}/copy"
                payload = {
                    "parentReference": {"driveId": DRIVE_ID, "id": subfolder_item_id},
                    "name": item["name"],
                }
                res = self._http_client.post(copy_url, json=payload, headers=self._headers())
                res.raise_for_status()
                monitor_url = res.headers.get("Location")
                if not monitor_url:
                    raise RuntimeError("Location header missing in copy response")
                resource_id = self._poll_monitor(monitor_url)
                return {
                    "name": item["name"],
                    "onedrive_file_id": resource_id,
                    "status": "pending",
                    "web_view_url": "",
                    "is_recurring_folder": True,
                    "folder_name": folder_name,
                }
            else:
                copy_url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{item['id']}/copy"
                payload = {
                    "parentReference": {"driveId": DRIVE_ID, "id": folder_id},
                    "name": item["name"],
                }
                res = self._http_client.post(copy_url, json=payload, headers=self._headers())
                res.raise_for_status()
                monitor_url = res.headers.get("Location")
                if not monitor_url:
                    raise RuntimeError("Location header missing in copy response")
                resource_id = self._poll_monitor(monitor_url)
                return {
                    "name": item["name"],
                    "onedrive_file_id": resource_id,
                    "status": "pending",
                    "web_view_url": "",
                    "is_recurring_folder": False,
                    "folder_name": None,
                }

        results = []
        with ThreadPoolExecutor(max_workers=min(len(file_items), 10)) as executor:
            futures = {executor.submit(_process_item, item): item for item in file_items}
            for future in as_completed(futures):
                results.append(future.result())  # re-raises any exception from the thread

        def _fetch_url(file_id: str) -> str:
            return self.get_web_view_url(file_id)

        with ThreadPoolExecutor(max_workers=min(len(results), 10)) as url_executor:
            url_futures = {url_executor.submit(_fetch_url, r["onedrive_file_id"]): i for i, r in enumerate(results)}
            for future in as_completed(url_futures):
                idx = url_futures[future]
                results[idx]["web_view_url"] = future.result()

        return results


    def _create_subfolder(self, parent_folder_id: str, folder_name: str) -> str:
        """Creates a subfolder inside the project folder and returns its ID."""
        url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{parent_folder_id}/children"
        payload = {
            "name": folder_name,
            "folder": {},
            "@microsoft.graph.conflictBehavior": "rename",
        }
        res = self._http_client.post(url, json=payload, headers=self._headers())
        res.raise_for_status()
        return res.json()["id"]

    def rename_file(self, file_id: str, new_name: str) -> None:
        """Renames a file in SharePoint by patching its name via Microsoft Graph."""
        url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{file_id}"
        res = self._http_client.patch(url, json={"name": new_name}, headers=self._headers())
        res.raise_for_status()

    def rename_folder(self, folder_id: str, new_name: str) -> None:
        """
        Renames a folder in SharePoint by patching its name via Microsoft Graph.
        Since MS Graph treats files and folders both as item types, we call self.rename_file.
        """
        self.rename_file(folder_id, new_name)

    def list_folder_items(self, folder_id: str) -> list[dict]:
        """Lists direct children inside the given SharePoint folder ID."""
        url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{folder_id}/children"
        res = self._http_client.get(url, headers=self._headers())
        res.raise_for_status()
        items = res.json().get("value", [])
        return [
            {
                "id": item["id"],
                "name": item["name"],
                "is_folder": "folder" in item,
                "web_view_url": item.get("webUrl", ""),
            }
            for item in items
        ]

    def convert_to_recurring_folder(self, project_folder_id: str, file_id: str, file_name: str) -> dict:
        """
        Converts a flat file into a recurring folder pattern:
        1. Creates a subfolder named after the file (without extension) inside the project folder.
        2. Moves the file into the subfolder via PATCH parentReference (synchronous, same drive).
        No copy+poll+delete needed — Graph move returns the updated item immediately.
        """
        folder_name = file_name.rsplit(".", 1)[0] if "." in file_name else file_name

        # 1. Create subfolder
        subfolder_id = self._create_subfolder(project_folder_id, folder_name)

        # 2. Move file into subfolder — PATCH with new parentReference is synchronous
        move_url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{file_id}"
        payload = {
            "parentReference": {"driveId": DRIVE_ID, "id": subfolder_id},
            "name": file_name,
        }
        res = self._http_client.patch(move_url, json=payload, headers=self._headers())
        res.raise_for_status()
        moved = res.json()

        return {
            "onedrive_file_id": moved["id"],
            "web_view_url": moved.get("webUrl", ""),
        }


    def copy_recurring_template(self, project_folder_id: str, subfolder_name: str, template_set: str, original_filename: str, new_filename: str) -> dict:
        """
        Copies the original template file from _Templates/{template_set}/{original_filename}
        into the existing project subfolder (looked up by name) with the given new_filename.
        """
        # 1. Resolve subfolder ID (check cache first)
        subfolder_cache_key = f"{project_folder_id}/{subfolder_name}"
        with self._template_cache_lock:
            subfolder_item_id = self._subfolder_id_cache.get(subfolder_cache_key)

        if not subfolder_item_id:
            subfolder_url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{project_folder_id}:/{subfolder_name}"
            res = self._http_client.get(subfolder_url, headers=self._headers())
            res.raise_for_status()
            subfolder_item_id = res.json()["id"]
            with self._template_cache_lock:
                self._subfolder_id_cache[subfolder_cache_key] = subfolder_item_id

        # 2. Find the source template item ID (check cache first)
        template_cache_key = f"{template_set}/{original_filename}"
        with self._template_cache_lock:
            source_id = self._template_id_cache.get(template_cache_key)

        if not source_id:
            source_path = f"{TEMPLATES_FOLDER}/{template_set}/{original_filename}"
            source_url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/root:/{source_path}"
            res = self._http_client.get(source_url, headers=self._headers())
            res.raise_for_status()
            source_id = res.json()["id"]
            with self._template_cache_lock:
                self._template_id_cache[template_cache_key] = source_id

        # 3. Copy into the subfolder with new name
        copy_url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{source_id}/copy"
        payload = {
            "parentReference": {"driveId": DRIVE_ID, "id": subfolder_item_id},
            "name": new_filename,
        }
        res = self._http_client.post(copy_url, json=payload, headers=self._headers())
        res.raise_for_status()

        # 4. Use the monitor URL to poll for completion
        monitor_url = res.headers.get("Location")
        if not monitor_url:
            raise RuntimeError("Location header missing in copy response")
        resource_id = self._poll_monitor(monitor_url)
        web_url = self.get_web_view_url(resource_id)

        return {
            "onedrive_file_id": resource_id,
            "name": new_filename,
            "status": "pending",
            "web_view_url": web_url,
        }

    def _poll_for_file(self, url: str, retries: int = 10, initial_delay: float = 0.5) -> dict:
        delay = initial_delay
        for _ in range(retries):
            res = self._http_client.get(url, headers=self._headers())
            if res.status_code == 200:
                return res.json()
            time.sleep(delay)
            delay = min(delay * 1.5, 3.0)  # cap at 3s
        raise RuntimeError(f"Copied file not found after polling: {url}")

    def _poll_monitor(self, monitor_url: str, retries: int = 20, initial_delay: float = 0.8) -> str:
        """
        Polls a Graph async copy monitor URL until status == 'completed'.
        Returns the new item's resourceId.
        Raises RuntimeError on failure or timeout.
        """
        delay = initial_delay
        for _ in range(retries):
            res = self._http_client.get(monitor_url)  # monitor URLs are pre-authenticated, no auth header needed
            data = res.json()
            status = data.get("status", "")
            if status == "completed":
                return data["resourceId"]
            if status == "failed":
                raise RuntimeError(f"Graph copy operation failed: {data}")
            time.sleep(delay)
            delay = min(delay * 1.5, 3.0)
        raise RuntimeError(f"Graph copy did not complete after polling: {monitor_url}")

    def grant_permissions(self, folder_id: str, emails: list[str]) -> None:
        real_emails = [e for e in emails if not (e.endswith("@demo.com") or e.endswith("@demo.local"))]
        if not real_emails:
            return

        def _grant_one(email: str) -> None:
            url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{folder_id}/invite"
            payload = {
                "recipients": [{"email": email}],
                "roles": ["write"],
                "sendInvitation": False,
                "requireSignIn": True,
            }
            try:
                res = self._http_client.post(url, json=payload, headers=self._headers())
                res.raise_for_status()
            except Exception as e:
                logger.error(f"[GraphStorageService] Failed to grant permissions for {email}: {e}")

        with ThreadPoolExecutor(max_workers=min(len(real_emails), 5)) as executor:
            futures = [executor.submit(_grant_one, email) for email in real_emails]
            for f in as_completed(futures):
                f.result()

    def add_user_to_access_group(self, email: str) -> None:
        if not ISO_DMS_GROUP_ID:
            logger.warning("[GraphStorageService] ISO_DMS_GROUP_ID is not set. Skipping add_user_to_access_group.")
            return

        if email.endswith("@demo.com") or email.endswith("@demo.local"):
            logger.info(f"[GraphStorageService] Skipping add_user_to_access_group for demo email: {email}")
            return

        try:
            # 1. Resolve user ID from email
            user_url = f"{GRAPH_BASE}/users/{email}"
            res = self._http_client.get(user_url, headers=self._headers())
            if res.status_code == 404:
                logger.error(f"[GraphStorageService] User {email} not found in Entra ID.")
                return
            res.raise_for_status()
            user_id = res.json()["id"]

            # 2. Add member to group
            group_url = f"{GRAPH_BASE}/groups/{ISO_DMS_GROUP_ID}/members/$ref"
            payload = {"@odata.id": f"https://graph.microsoft.com/v1.0/directoryObjects/{user_id}"}
            res = self._http_client.post(group_url, json=payload, headers=self._headers())
            
            if res.status_code == 400:
                err_data = res.json()
                err_code = err_data.get("error", {}).get("code", "")
                err_msg = err_data.get("error", {}).get("message", "")
                if err_code == "Request_BadRequest" and "already exist" in err_msg.lower():
                    logger.info(f"[GraphStorageService] User {email} is already a member of group {ISO_DMS_GROUP_ID}.")
                    return
                
            res.raise_for_status()
            logger.info(f"[GraphStorageService] Successfully added user {email} to group {ISO_DMS_GROUP_ID}.")
        except Exception as e:
            logger.error(f"[GraphStorageService] Failed to add user {email} to access group: {e}")

    def remove_user_from_access_group(self, email: str) -> None:
        if not ISO_DMS_GROUP_ID:
            logger.warning("[GraphStorageService] ISO_DMS_GROUP_ID is not set. Skipping remove_user_from_access_group.")
            return

        if email.endswith("@demo.com") or email.endswith("@demo.local"):
            logger.info(f"[GraphStorageService] Skipping remove_user_from_access_group for demo email: {email}")
            return

        try:
            # 1. Resolve user ID from email
            user_url = f"{GRAPH_BASE}/users/{email}"
            res = self._http_client.get(user_url, headers=self._headers())
            if res.status_code == 404:
                logger.info(f"[GraphStorageService] User {email} not found in Entra ID (treating remove as success).")
                return
            res.raise_for_status()
            user_id = res.json()["id"]

            # 2. Delete member reference
            member_url = f"{GRAPH_BASE}/groups/{ISO_DMS_GROUP_ID}/members/{user_id}/$ref"
            res = self._http_client.delete(member_url, headers=self._headers())
            
            if res.status_code == 404:
                logger.info(f"[GraphStorageService] User {email} was not a member of group {ISO_DMS_GROUP_ID} or already removed.")
                return

            res.raise_for_status()
            logger.info(f"[GraphStorageService] Successfully removed user {email} from group {ISO_DMS_GROUP_ID}.")
        except Exception as e:
            logger.error(f"[GraphStorageService] Failed to remove user {email} from access group: {e}")

    def get_web_view_url(self, file_id: str) -> str:
        url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{file_id}?$select=webUrl"
        res = self._http_client.get(url, headers=self._headers())
        res.raise_for_status()
        return res.json().get("webUrl", "")

    def delete_project_folder(self, folder_id: str) -> None:
        url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{folder_id}"
        res = self._http_client.delete(url, headers=self._headers())
        res.raise_for_status()

    def delete_file(self, file_id: str) -> None:
        url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{file_id}"
        res = self._http_client.delete(url, headers=self._headers())
        if res.status_code not in (200, 204, 404):
            res.raise_for_status()

    def delete_folder(self, folder_id: str) -> None:
        url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{folder_id}"
        res = self._http_client.delete(url, headers=self._headers())
        if res.status_code not in (200, 204, 404):
            res.raise_for_status()

    def create_file_version(self, source_file_id: str, subfolder_name: str, new_filename: str, project_folder_id: str) -> dict:
        """Copies an existing file (by its item ID) into the same subfolder with a new name."""
        # Resolve the subfolder ID (reuse cache)
        subfolder_cache_key = f"{project_folder_id}/{subfolder_name}"
        with self._template_cache_lock:
            subfolder_item_id = self._subfolder_id_cache.get(subfolder_cache_key)
        if not subfolder_item_id:
            subfolder_url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{project_folder_id}:/{subfolder_name}"
            res = self._http_client.get(subfolder_url, headers=self._headers())
            res.raise_for_status()
            subfolder_item_id = res.json()["id"]
            with self._template_cache_lock:
                self._subfolder_id_cache[subfolder_cache_key] = subfolder_item_id

        # Copy the source file into the same subfolder with new name
        copy_url = f"{GRAPH_BASE}/drives/{DRIVE_ID}/items/{source_file_id}/copy"
        payload = {
            "parentReference": {"driveId": DRIVE_ID, "id": subfolder_item_id},
            "name": new_filename,
        }
        res = self._http_client.post(copy_url, json=payload, headers=self._headers())
        res.raise_for_status()
        monitor_url = res.headers.get("Location")
        if not monitor_url:
            raise RuntimeError("Location header missing in copy response")
        resource_id = self._poll_monitor(monitor_url)
        web_url = self.get_web_view_url(resource_id)
        return {"onedrive_file_id": resource_id, "web_view_url": web_url}

