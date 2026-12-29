import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.auth import Identity, authenticate
from app.main import app


class TodayTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    def login(self, admin=False):
        app.dependency_overrides[authenticate] = lambda: Identity(uuid4(), "test", admin, "aal2")

    def test_dashboard_requires_student_and_profile(self):
        path = "/api/v1/practice/today"
        self.assertEqual(self.client.get(path).status_code, 401)
        self.login(admin=True)
        self.assertEqual(self.client.get(path).status_code, 403)
        self.login()
        with patch("app.modules.study_planner.routes.catalog_request", return_value=[]):
            self.assertEqual(self.client.get(path).status_code, 409)

    def test_dashboard_uses_owned_database_summary(self):
        self.login()
        dashboard = {"progress": {"attempts": 1, "answered": 2, "correct": 1}, "topics": []}
        with patch("app.modules.study_planner.routes.catalog_request", return_value=[dashboard]) as store:
            with patch("app.modules.assessments.routes.make_plan", return_value={"daily_minutes": 75}):
                self.assertEqual(self.client.get("/api/v1/practice/today").json(), {
                    **dashboard, "plan": {"daily_minutes": 75},
                })
            self.assertEqual(store.call_args.args[1:], ("rpc/student_today", "POST"))

    def test_topic_filter_scopes_to_selected_exam(self):
        self.login()
        topic = "Arithmetic · अंकगणित"
        with patch("app.modules.assessments.routes.profile_request", return_value={"exam": "mpsc-group-c-prelims"}):
            with patch("app.modules.assessments.routes.catalog_request", return_value=[]) as store:
                response = self.client.get("/api/v1/practice/papers", params={"topic": topic})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(store.call_args.args[1], "student_practice_papers")
                self.assertEqual(store.call_args.kwargs["params"]["exam"], "eq.mpsc-group-c-prelims")
                self.assertEqual(store.call_args.kwargs["params"]["topic"], f"eq.{topic}")
