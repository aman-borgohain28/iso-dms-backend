"""
Microsoft Entra ID (Azure AD) OAuth 2.0 auth-code flow helpers.

Required env vars:
  AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_CLIENT_SECRET, SSO_REDIRECT_URI

The same app registration used for Graph storage is reused here.
Scopes requested: openid, profile, email, User.Read
"""
import os
import httpx
import msal

TENANT_ID     = os.getenv("AZURE_TENANT_ID")
CLIENT_ID     = os.getenv("AZURE_CLIENT_ID")
CLIENT_SECRET = os.getenv("AZURE_CLIENT_SECRET")
REDIRECT_URI  = os.getenv("SSO_REDIRECT_URI", "http://localhost:8000/auth/microsoft/callback")

AUTHORITY = f"https://login.microsoftonline.com/{TENANT_ID}"
SCOPES    = ["User.Read"]


def _get_msal_app() -> msal.ConfidentialClientApplication:
    return msal.ConfidentialClientApplication(
        CLIENT_ID,
        authority=AUTHORITY,
        client_credential=CLIENT_SECRET,
    )


def get_auth_url(state: str) -> str:
    """Return the Microsoft login URL to redirect the browser to."""
    return _get_msal_app().get_authorization_request_url(
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
        state=state,
        prompt="select_account",
    )


def exchange_code(code: str) -> dict:
    """
    Exchange an auth code for tokens.
    Returns the full token response dict from MSAL.
    Raises RuntimeError on failure.
    """
    result = _get_msal_app().acquire_token_by_authorization_code(
        code,
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
    )
    if "error" in result:
        raise RuntimeError(f"MSAL token exchange failed: {result.get('error_description')}")
    return result


def get_entra_user(access_token: str) -> dict:
    """
    Call Microsoft Graph /me to get the user's profile.
    Returns dict with keys: id, displayName, mail, userPrincipalName
    Raises RuntimeError on failure.
    """
    with httpx.Client() as client:
        res = client.get(
            "https://graph.microsoft.com/v1.0/me",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        res.raise_for_status()
    data = res.json()
    email = data.get("mail") or data.get("userPrincipalName", "")
    return {
        "entra_id": data.get("id", ""),
        "name":     data.get("displayName", ""),
        "email":    email.lower().strip(),
    }
