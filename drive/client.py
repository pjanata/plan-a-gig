from django.core.exceptions import ImproperlyConfigured
from google.auth.exceptions import GoogleAuthError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from httplib2 import HttpLib2Error

from config.google_credentials import load_drive_credentials
from drive.discovery import DiscoveryError, discover


def discover_from_drive(folder_id, progress=None):
    try:
        credentials = load_drive_credentials()
        service = build("drive", "v3", credentials=credentials, cache_discovery=False)
        return discover(service, folder_id, progress=progress)
    except ImproperlyConfigured as exc:
        raise DiscoveryError(str(exc)) from None
    except HttpError as exc:
        raise DiscoveryError(
            f"Google Drive request failed (HTTP {exc.resp.status}). "
            "Check the folder ID, sharing permissions, and Drive API configuration."
        ) from None
    except (GoogleAuthError, HttpLib2Error, OSError):
        raise DiscoveryError("Google Drive authentication or connection failed.") from None
