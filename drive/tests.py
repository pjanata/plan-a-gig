import io
import json
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone
from googleapiclient.errors import HttpError

from drive.discovery import FOLDER_MIME_TYPE, DiscoveryError, discover, infer_session_date
from drive.jobs import claim_job, process_job
from drive.models import DiscoveryJob
from drive.worker_launch import STARTUP_ERROR, ensure_worker_started, monitor_worker


def folder(item_id, name):
    return {"id": item_id, "name": name, "mimeType": FOLDER_MIME_TYPE}


def page(items, **kwargs):
    return Mock(execute=Mock(return_value={"files": items, **kwargs}))


class SessionDateTests(SimpleTestCase):
    def test_infers_known_conventions_and_reports_uncertainty(self):
        examples = (
            ("2023-02-03", "2023", "2023-02-03", None),
            ("02-21-19 + guest", "2019", "2019-02-21", None),
            ("01-11-2014", "2014", "2014-01-11", None),
            ("03202014thurs", "2014", "2014-03-20", None),
            ("3022017", "2017", "2017-03-02", None),
            ("1122017", "2017", None, "ambiguous date"),
            ("062x2015", "2015", None, "unrecognized date"),
            ("02-30-19", "2019", None, "invalid date"),
            ("02-03-23", "2022", "2023-02-03", "date year differs from parent folder"),
        )
        for name, year, expected, issue in examples:
            with self.subTest(name=name):
                self.assertEqual(infer_session_date(name, year), (expected, issue))


class DiscoveryTests(SimpleTestCase):
    def test_discovers_only_year_folders_and_preserves_uncertain_sessions(self):
        service = Mock()
        files = service.files.return_value
        files.get.return_value.execute.return_value = folder("root", "Rehearsals")
        files.list.side_effect = [
            page([folder("year", "2022"), folder("ignored", "2022 misc")], nextPageToken="p2"),
            page([{"id": "not-folder", "name": "2021", "mimeType": "audio/mpeg"}]),
            page([folder("session", "02-03-23"), folder("unknown", "unknown")]),
            page([
                {"id": "track", "name": "01 Song.mp3", "mimeType": "audio/mpeg"},
                folder("nested", "Nested"),
            ]),
            page([]),
        ]

        result = discover(service, "root")
        self.assertEqual([year["name"] for year in result["years"]], ["2022"])
        sessions = result["years"][0]["sessions"]
        self.assertEqual(sessions[0]["date"], "2023-02-03")
        self.assertEqual(sessions[0]["date_issue"], "date year differs from parent folder")
        self.assertEqual(sessions[0]["files"][0]["name"], "01 Song.mp3")
        self.assertEqual(sessions[0]["subfolders"][0]["id"], "nested")
        self.assertEqual(sessions[1]["date_issue"], "unrecognized date")
        self.assertIsNone(sessions[1]["date"])
        self.assertEqual(files.list.call_count, 5)
        self.assertIsNone(files.list.call_args_list[0].kwargs["pageToken"])
        self.assertEqual(files.list.call_args_list[1].kwargs["pageToken"], "p2")
        self.assertTrue(all(c.kwargs["supportsAllDrives"] for c in files.list.call_args_list))

    def test_invalid_root_and_incomplete_search_fail(self):
        service = Mock()
        with self.assertRaisesMessage(DiscoveryError, "root folder ID is invalid"):
            discover(service, "root' or trashed = false")
        service.files.assert_not_called()

        files = service.files.return_value
        files.get.return_value.execute.return_value = folder("root", "Rehearsals")
        files.list.return_value = page([], incompleteSearch=True)
        with self.assertRaisesMessage(DiscoveryError, "incomplete search"):
            discover(service, "root")

    @patch("drive.management.commands.discover_drive.discover_from_drive")
    def test_command_outputs_json(self, run_discovery):
        run_discovery.return_value = {"root": {"id": "root", "name": "Test"}, "years": []}
        output = io.StringIO()
        call_command("discover_drive", "root", stdout=output)
        self.assertEqual(json.loads(output.getvalue()), run_discovery.return_value)
        run_discovery.assert_called_once_with("root")

    @patch("drive.client.discover")
    @patch("drive.client.build")
    @patch("drive.client.load_drive_credentials")
    def test_command_reports_http_failure_without_partial_output_or_response_body(
        self, load_credentials, build, run_discovery
    ):
        run_discovery.side_effect = HttpError(
            SimpleNamespace(status=403, reason="Forbidden"), b"synthetic-sensitive-response"
        )
        output = io.StringIO()
        with self.assertRaisesMessage(CommandError, "HTTP 403") as error:
            call_command("discover_drive", "root", stdout=output)
        self.assertNotIn("synthetic-sensitive-response", str(error.exception))
        self.assertEqual(output.getvalue(), "")
        self.assertTrue(error.exception.__suppress_context__)


class DiscoveryInterfaceTests(TestCase):
    def setUp(self):
        self.organizer = get_user_model().objects.create_user("organizer")
        self.organizer.groups.add(Group.objects.get(name="Organizers"))
        self.other = get_user_model().objects.create_user("other")
        self.other.groups.add(Group.objects.get(name="Organizers"))
        self.member = get_user_model().objects.create_user("member")
        self.index_url = reverse("discovery_index")

    def test_only_organizers_can_submit_and_view_their_own_jobs(self):
        job = DiscoveryJob.objects.create(owner=self.organizer, folder_id="root")
        detail = reverse("discovery_detail", args=[job.pk])
        self.assertRedirects(
            self.client.get(self.index_url), f"{reverse('login')}?next={self.index_url}"
        )
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.index_url).status_code, 403)
        self.assertEqual(self.client.post(self.index_url, {}).status_code, 403)
        self.assertEqual(self.client.get(detail).status_code, 403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.client.force_login(self.organizer)
        self.assertContains(self.client.get(detail), "Waiting for a discovery worker")

    def test_submit_valid_drive_url_creates_background_job_and_redirects(self):
        self.client.force_login(self.organizer)
        response = self.client.post(
            self.index_url,
            {"folder_url": "https://drive.google.com/drive/u/0/folders/test_ID-1?usp=sharing"},
        )
        job = DiscoveryJob.objects.get()
        self.assertEqual(job.folder_id, "test_ID-1")
        self.assertEqual(job.status, DiscoveryJob.Status.PENDING)
        self.assertEqual(job.owner, self.organizer)
        self.assertRedirects(response, reverse("discovery_detail", args=[job.pk]))
        self.assertIn("no-store", self.client.get(self.index_url)["Cache-Control"])

    @patch("drive.views.ensure_worker_started")
    def test_submit_starts_worker_only_after_commit(self, start_worker):
        self.client.force_login(self.organizer)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                self.index_url, {"folder_url": "https://drive.google.com/drive/folders/abc"}
            )
            self.assertEqual(response.status_code, 302)
            start_worker.assert_not_called()
        start_worker.assert_called_once_with(DiscoveryJob.objects.get().pk)

    @patch("drive.views.ensure_worker_started")
    def test_status_page_retries_pending_work_after_commit(self, start_worker):
        job = DiscoveryJob.objects.create(owner=self.organizer, folder_id="root")
        self.client.force_login(self.organizer)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.get(reverse("discovery_detail", args=[job.pk]))
            start_worker.assert_not_called()
        start_worker.assert_called_once_with(job.pk)

    def test_rejects_non_drive_or_invalid_folder_urls(self):
        self.client.force_login(self.organizer)
        urls = (
            "",
            "http://drive.google.com/drive/folders/abc",
            "https://drive.google.com.evil.example/drive/folders/abc",
            "https://drive.google.com@evil.example/drive/folders/abc",
            "https://drive.google.com/file/d/abc",
            "https://drive.google.com/drive/folders/abc/extra",
        )
        for url in urls:
            with self.subTest(url=url):
                response = self.client.post(self.index_url, {"folder_url": url})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
        self.assertFalse(DiscoveryJob.objects.exists())

    def test_submission_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.organizer)
        response = client.post(
            self.index_url, {"folder_url": "https://drive.google.com/drive/folders/abc"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(DiscoveryJob.objects.exists())

    def test_completed_results_show_files_and_issues_safely(self):
        result = {
            "root": {"name": "Rehearsals", "id": "root"},
            "years": [{
                "name": "2022",
                "sessions": [{
                    "name": "unknown",
                    "date": None,
                    "date_issue": "unrecognized date",
                    "files": [{"name": "<script>alert(1)</script>"}],
                    "subfolders": [{"name": "videos"}],
                }],
            }],
        }
        job = DiscoveryJob.objects.create(
            owner=self.organizer, folder_id="root", status=DiscoveryJob.Status.SUCCEEDED, result=result
        )
        self.client.force_login(self.organizer)
        response = self.client.get(reverse("discovery_detail", args=[job.pk]))
        self.assertContains(response, "1 year folders, 1 session folders")
        self.assertContains(response, "unrecognized date")
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertContains(response, "videos")
        self.assertIn("no-store", response["Cache-Control"])


class DiscoveryJobTests(TestCase):
    def setUp(self):
        worker_connections = patch("drive.management.commands.run_drive_worker.close_old_connections")
        worker_connections.start()
        self.addCleanup(worker_connections.stop)
        self.user = get_user_model().objects.create_user("organizer")
        self.user.groups.add(Group.objects.get(name="Organizers"))

    @patch("drive.jobs.discover_from_drive")
    def test_worker_claims_job_and_saves_results(self, discover_from_drive):
        result = {"root": {"id": "root", "name": "Test"}, "years": []}
        discover_from_drive.return_value = result
        job = DiscoveryJob.objects.create(owner=self.user, folder_id="root")
        call_command("run_drive_worker", once=True)
        job.refresh_from_db()
        self.assertEqual(job.status, DiscoveryJob.Status.SUCCEEDED)
        self.assertEqual(job.result, result)
        self.assertIsNotNone(job.finished_at)
        self.assertIsNone(job.lease_token)
        self.assertIsNone(claim_job())
        discover_from_drive.assert_called_once()

    @patch("drive.jobs.discover_from_drive")
    def test_worker_records_safe_discovery_failure(self, discover_from_drive):
        discover_from_drive.side_effect = DiscoveryError("Google Drive request failed (HTTP 403).")
        job = DiscoveryJob.objects.create(owner=self.user, folder_id="root")
        call_command("run_drive_worker", once=True)
        job.refresh_from_db()
        self.assertEqual(job.status, DiscoveryJob.Status.FAILED)
        self.assertIn("HTTP 403", job.error)
        self.assertIsNone(job.result)

    def test_expired_jobs_can_be_reclaimed_but_live_jobs_cannot(self):
        job = DiscoveryJob.objects.create(owner=self.user, folder_id="root")
        first_id, first_token = claim_job()
        self.assertEqual(first_id, job.pk)
        self.assertIsNone(claim_job())
        DiscoveryJob.objects.filter(pk=job.pk).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        second_id, second_token = claim_job()
        self.assertEqual(second_id, job.pk)
        self.assertNotEqual(first_token, second_token)
        with patch("drive.jobs.discover_from_drive") as discover_from_drive:
            process_job(job.pk, first_token)
            discover_from_drive.assert_not_called()

    @patch("drive.jobs.discover_from_drive")
    def test_old_worker_cannot_overwrite_reclaimed_job(self, discover_from_drive):
        job = DiscoveryJob.objects.create(owner=self.user, folder_id="root")
        job_id, first_token = claim_job()
        new_token = uuid.uuid4()

        def finish_after_reclaim(*args, **kwargs):
            DiscoveryJob.objects.filter(pk=job_id).update(lease_token=new_token)
            return {"root": {"id": "root", "name": "Test"}, "years": []}

        discover_from_drive.side_effect = finish_after_reclaim
        process_job(job_id, first_token)
        job.refresh_from_db()
        self.assertEqual(job.status, DiscoveryJob.Status.RUNNING)
        self.assertEqual(job.lease_token, new_token)
        self.assertIsNone(job.result)

    @patch("drive.jobs.discover_from_drive")
    def test_worker_does_not_run_for_revoked_organizer(self, discover_from_drive):
        job = DiscoveryJob.objects.create(owner=self.user, folder_id="root")
        self.user.groups.clear()
        call_command("run_drive_worker", once=True)
        job.refresh_from_db()
        self.assertEqual(job.status, DiscoveryJob.Status.FAILED)
        self.assertIn("access was revoked", job.error)
        discover_from_drive.assert_not_called()

    @patch("drive.jobs.discover_from_drive")
    def test_worker_does_not_save_results_after_access_is_revoked(self, discover_from_drive):
        job = DiscoveryJob.objects.create(owner=self.user, folder_id="root")

        def revoke_access(*args, **kwargs):
            self.user.groups.clear()
            return {"root": {"id": "root", "name": "Test"}, "years": []}

        discover_from_drive.side_effect = revoke_access
        call_command("run_drive_worker", once=True)
        job.refresh_from_db()
        self.assertEqual(job.status, DiscoveryJob.Status.FAILED)
        self.assertIsNone(job.result)

    @patch("drive.jobs.time.monotonic", side_effect=[0, 31])
    @patch("drive.jobs.discover_from_drive")
    def test_worker_stops_at_heartbeat_if_lease_was_reclaimed(
        self, discover_from_drive, monotonic
    ):
        job = DiscoveryJob.objects.create(owner=self.user, folder_id="root")
        job_id, first_token = claim_job()
        new_token = uuid.uuid4()

        def reclaim_and_continue(folder_id, progress):
            DiscoveryJob.objects.filter(pk=job_id).update(lease_token=new_token)
            progress()
            self.fail("A worker that lost its lease should not continue.")

        discover_from_drive.side_effect = reclaim_and_continue
        process_job(job_id, first_token)
        job.refresh_from_db()
        self.assertEqual(job.status, DiscoveryJob.Status.RUNNING)
        self.assertEqual(job.lease_token, new_token)


class AutomaticWorkerTests(TestCase):
    def setUp(self):
        worker_connections = patch("drive.management.commands.run_drive_worker.close_old_connections")
        worker_connections.start()
        self.addCleanup(worker_connections.stop)
        self.user = get_user_model().objects.create_user("organizer")
        self.user.groups.add(Group.objects.get(name="Organizers"))
        self.job = DiscoveryJob.objects.create(owner=self.user, folder_id="root")

    @patch("drive.worker_launch.threading.Thread")
    @patch("drive.worker_launch.subprocess.Popen")
    def test_launch_is_deduplicated_and_targets_the_job(self, popen, thread):
        ensure_worker_started(self.job.pk)
        ensure_worker_started(self.job.pk)
        self.job.refresh_from_db()
        popen.assert_called_once()
        args = popen.call_args.args[0]
        self.assertIn(str(self.job.pk), args)
        self.assertIn(str(self.job.launch_token), args)
        self.assertIn("--job", args)
        thread.return_value.start.assert_called_once()

    @patch("drive.worker_launch.subprocess.Popen", side_effect=OSError("sensitive detail"))
    def test_launch_failure_is_recorded_without_exception_details(self, popen):
        with self.assertLogs("drive.worker_launch", level="ERROR") as logs:
            ensure_worker_started(self.job.pk)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, DiscoveryJob.Status.FAILED)
        self.assertEqual(self.job.error, STARTUP_ERROR)
        self.assertNotIn("sensitive detail", " ".join(logs.output))

    @patch("drive.worker_launch.close_old_connections")
    def test_unexpected_worker_exit_fails_only_the_job_it_owns(self, close_connections):
        token = uuid.uuid4()
        self.job.status = DiscoveryJob.Status.RUNNING
        self.job.lease_token = token
        self.job.launch_token = token
        self.job.save()
        process = Mock()
        process.wait.return_value = 1
        with self.assertLogs("drive.worker_launch", level="ERROR"):
            monitor_worker(process, self.job.pk, token)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, DiscoveryJob.Status.FAILED)

        self.job.status = DiscoveryJob.Status.RUNNING
        self.job.lease_token = uuid.uuid4()
        self.job.launch_token = token
        self.job.save()
        with self.assertLogs("drive.worker_launch", level="ERROR"):
            monitor_worker(process, self.job.pk, token)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, DiscoveryJob.Status.RUNNING)

    @patch("drive.jobs.discover_from_drive")
    def test_targeted_worker_claims_only_its_launch_token(self, discover_from_drive):
        token = uuid.uuid4()
        self.job.launch_token = token
        self.job.save()
        discover_from_drive.return_value = {"root": {"name": "Test"}, "years": []}
        call_command("run_drive_worker", job=self.job.pk, launch_token=uuid.uuid4())
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, DiscoveryJob.Status.PENDING)
        call_command("run_drive_worker", job=self.job.pk, launch_token=token)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, DiscoveryJob.Status.SUCCEEDED)
        discover_from_drive.assert_called_once()

    def test_targeted_claim_requires_a_launch_token(self):
        with self.assertRaisesMessage(ValueError, "must be provided together"):
            claim_job(self.job.pk)

    @patch("drive.worker_launch.threading.Thread")
    @patch("drive.worker_launch.subprocess.Popen")
    def test_expired_launch_can_be_retried(self, popen, thread):
        self.job.launch_expires_at = timezone.now() - timedelta(seconds=1)
        self.job.launch_token = uuid.uuid4()
        old_token = self.job.launch_token
        self.job.save()
        ensure_worker_started(self.job.pk)
        self.job.refresh_from_db()
        self.assertNotEqual(self.job.launch_token, old_token)
        popen.assert_called_once()
