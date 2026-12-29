import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.core.auth import Identity, authenticate
from app.main import app

PAPERS = "/api/v1/admin/practice/papers"
PRACTICE = "/api/v1/practice/papers"


class PracticeFlowTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.paper_id = str(uuid4())
        self.user = uuid4()
        self.addCleanup(app.dependency_overrides.clear)

    def sign_in(self, admin=False, assurance="aal1"):
        app.dependency_overrides[authenticate] = lambda: Identity(self.user, "fixture-token", admin, assurance)

    def test_import_review_publish_and_student_submission(self):
        self.sign_in(admin=True, assurance="aal2")
        imported = {
            "id": self.paper_id, "title": "Synthetic fixture", "questions": [
                {"prompt": "What is 2 + 2?", "options": ["3", "4", "5", "6"], "answer": "B"},
            ],
        }
        with patch("app.modules.assessments.routes.catalog_request", side_effect=[
            [{"slug": "mpsc-group-c-prelims"}], [imported], [imported],
        ]) as store:
            response = self.client.post(PAPERS, json={
                "exam": "mpsc-group-c-prelims", "title": imported["title"],
                "source_reference": "Original synthetic exercise", "key_reference": "Verified by arithmetic",
                "reuse_basis": "Project-authored fixture", "rights_confirmed": True,
                "csv_text": "question,option_a,option_b,option_c,option_d,answer\nWhat is 2 + 2?,3,4,5,6,B\n",
            })
            self.assertEqual(response.status_code, 201)
            self.assertEqual(store.call_args.kwargs["body"]["questions"], imported["questions"])
            review = self.client.get(f"{PAPERS}/{self.paper_id}")
            self.assertEqual(review.json()["questions"][0]["answer"], "B")
        with patch("app.modules.assessments.routes.practice_rpc", return_value=True) as publish:
            endpoint = f"{PAPERS}/{self.paper_id}/publish"
            self.assertEqual(self.client.post(endpoint, json={"key_verified": False}).status_code, 422)
            publish.assert_not_called()
            self.assertTrue(self.client.post(endpoint, json={"key_verified": True}).json()["published"])

        self.sign_in()
        safe_paper = {"id": self.paper_id, "questions": [
            {"prompt": "What is 2 + 2?", "options": ["3", "4", "5", "6"]},
        ]}
        score = {"correct": 0, "incorrect": 1, "skipped": 0,
                 "breakdown": [{"selected": "A", "correct_answer": "B"}]}
        with patch("app.modules.assessments.routes.profile_request", return_value={"exam": "mpsc-group-c-prelims"}):
            with patch("app.modules.assessments.routes.catalog_request", side_effect=[[safe_paper], []]):
                opened = self.client.get(f"{PRACTICE}/{self.paper_id}").json()
                self.assertIsNone(opened["result"])
                self.assertNotIn("answer", opened["questions"][0])
        with patch("app.modules.assessments.routes.practice_rpc", return_value=True):
            with patch("app.modules.assessments.routes.catalog_request", return_value=[score]):
                submitted = self.client.post(f"{PRACTICE}/{self.paper_id}/submit", json={"answers": ["A"]})
                self.assertEqual(submitted.json(), {**score, "score": -0.25})

    def test_access_and_rpc_parameter_errors(self):
        self.sign_in()
        self.assertEqual(self.client.get(PAPERS).status_code, 403)
        self.sign_in(admin=True)
        self.assertEqual(self.client.get(PAPERS).status_code, 403)
        self.sign_in()
        with patch.dict("os.environ", {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "fixture",
        }):
            with patch("app.modules.assessments.routes.httpx.post", return_value=httpx.Response(
                400, json={"code": "22023"}, request=httpx.Request("POST", "https://example.supabase.co"),
            )):
                response = self.client.post(f"{PRACTICE}/{self.paper_id}/submit", json={"answers": [None]})
                self.assertEqual(response.status_code, 422)
