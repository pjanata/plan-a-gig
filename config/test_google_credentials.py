import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from config.google_credentials import DRIVE_METADATA_READONLY_SCOPE, load_drive_credentials


class GoogleCredentialsTests(SimpleTestCase):
    def test_loads_service_account_fields_with_read_only_scope(self):
        info = {
            "type": "service_account",
            "client_email": "synthetic@example.invalid",
            "token_uri": "https://example.invalid/token",
            "private_key": "synthetic-private-key",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            path.write_text(json.dumps(info), encoding="utf-8")
            with override_settings(GOOGLE_SERVICE_ACCOUNT_KEY_FILE=path):
                with patch(
                    "google.auth.crypt.RSASigner.from_service_account_info"
                ) as signer:
                    credentials = load_drive_credentials()

        signer.assert_called_once_with(info)
        self.assertEqual(credentials.service_account_email, info["client_email"])
        self.assertEqual(credentials.scopes, [DRIVE_METADATA_READONLY_SCOPE])

    def test_missing_file_is_reported_without_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.json"
            with override_settings(GOOGLE_SERVICE_ACCOUNT_KEY_FILE=path):
                with self.assertRaisesMessage(
                    ImproperlyConfigured, "Cannot read the configured"
                ) as error:
                    load_drive_credentials()
        self.assertIsNone(error.exception.__cause__)
        self.assertTrue(error.exception.__suppress_context__)

    def test_invalid_files_are_reported_without_contents(self):
        for contents in (
            '{"private_key": "synthetic-secret"',
            "[]",
            "{}",
            json.dumps(
                {
                    "client_email": "synthetic@example.invalid",
                    "token_uri": "https://example.invalid/token",
                    "private_key": "synthetic-secret",
                }
            ),
        ):
            with self.subTest(contents_type=contents[:1]):
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "credentials.json"
                    path.write_text(contents, encoding="utf-8")
                    with override_settings(GOOGLE_SERVICE_ACCOUNT_KEY_FILE=path):
                        with self.assertRaisesMessage(
                            ImproperlyConfigured, "key file is invalid"
                        ) as error:
                            load_drive_credentials()
                self.assertNotIn("synthetic-secret", str(error.exception))
                self.assertTrue(error.exception.__suppress_context__)
