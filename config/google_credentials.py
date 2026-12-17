from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.views.decorators.debug import sensitive_variables
from google.oauth2 import service_account

DRIVE_METADATA_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.metadata.readonly"


@sensitive_variables()
def load_drive_credentials():
    try:
        return service_account.Credentials.from_service_account_file(
            str(settings.GOOGLE_SERVICE_ACCOUNT_KEY_FILE),
            scopes=[DRIVE_METADATA_READONLY_SCOPE],
        )
    except OSError:
        raise ImproperlyConfigured(
            "Cannot read the configured Google service-account key file."
        ) from None
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ImproperlyConfigured(
            "The configured Google service-account key file is invalid."
        ) from None
