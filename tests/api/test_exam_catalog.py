import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.auth import Identity, authenticate
from app.main import app


DRAFT = {"name": "Test Exam", "description": "", "topics": [{"title": "A topic", "description": ""}]}
ROW = {"slug": "test-exam", "draft": DRAFT, "draft_revision": 2,
       "published": None, "published_version": 0}


class ExamCatalogTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    def sign_in(self, *, is_admin=False, aal="aal1"):
        app.dependency_overrides[authenticate] = lambda: Identity(uuid4(), "test-token", is_admin, aal)

    def test_student_reads_only_published_view(self):
        self.sign_in()
        with patch("app.modules.exams.routes.catalog_request", return_value=[
            {"slug": "test-exam", "name": "Test Exam", "version": 1},
        ]) as store:
            self.assertEqual(self.client.get("/api/v1/exams").json(), [
                {"slug": "test-exam", "name": "Test Exam", "version": 1},
            ])
            self.assertEqual(store.call_args.args[1], "published_exams")
            self.assertEqual(self.client.get("/api/v1/admin/exams").status_code, 403)
            self.assertEqual(store.call_count, 1)
        with patch("app.modules.exams.routes.catalog_request", return_value=[]):
            self.assertEqual(self.client.get("/api/v1/exams/test-exam/syllabus").status_code, 404)

    def test_write_requires_admin_mfa(self):
        for role, aal in ((False, "aal2"), (True, "aal1")):
            self.sign_in(is_admin=role, aal=aal)
            with patch("app.modules.exams.routes.catalog_request") as store:
                self.assertEqual(self.client.post("/api/v1/admin/exams", json={
                    "slug": "test-exam", "draft": DRAFT,
                }).status_code, 403)
                store.assert_not_called()

    def test_publish_copies_saved_snapshot_with_compare_and_swap(self):
        self.sign_in(is_admin=True, aal="aal2")
        published = {**ROW, "published": DRAFT, "published_version": 1, "draft_revision": 3}
        with patch("app.modules.exams.routes.catalog_request", side_effect=[[ROW], [published]]) as store:
            response = self.client.post("/api/v1/admin/exams/test-exam/publish", json={"revision": 2})
            self.assertEqual(response.json(), published)
            self.assertEqual(store.call_args.kwargs["params"]["draft_revision"], "eq.2")
            self.assertEqual(store.call_args.kwargs["body"]["published"], DRAFT)

    def test_stale_or_empty_draft_is_not_published(self):
        self.sign_in(is_admin=True, aal="aal2")
        empty = {**ROW, "draft": {**DRAFT, "topics": []}}
        with patch("app.modules.exams.routes.catalog_request", return_value=[empty]) as store:
            endpoint = "/api/v1/admin/exams/test-exam/publish"
            self.assertEqual(self.client.post(endpoint, json={"revision": 1}).status_code, 409)
            self.assertEqual(self.client.post(endpoint, json={"revision": 2}).status_code, 422)
            self.assertEqual(store.call_count, 2)

    def test_edit_never_overwrites_published_snapshot(self):
        self.sign_in(is_admin=True, aal="aal2")
        with patch("app.modules.exams.routes.catalog_request", return_value=[{**ROW, "draft_revision": 3}]) as store:
            response = self.client.put("/api/v1/admin/exams/test-exam", json={"revision": 2, "draft": DRAFT})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(store.call_args.kwargs["body"], {"draft": DRAFT, "draft_revision": 3})
