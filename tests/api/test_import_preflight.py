import unittest
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.auth import Identity, authenticate
from app.main import app

HEADER = "question,option_a,option_b,option_c,option_d,answer\n"
URL = "/api/v1/admin/imports/preflight"


class ImportPreflightTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    def identity(self, is_admin, aal):
        app.dependency_overrides[authenticate] = lambda: Identity(uuid4(), "test", is_admin, aal)

    def test_requires_mfa_admin(self):
        self.assertEqual(self.client.post(URL, json={}).status_code, 401)
        for role, assurance in [(False, "aal2"), (True, "aal1")]:
            self.identity(role, assurance)
            self.assertEqual(self.client.post(URL, json={}).status_code, 403)

    def test_checks_structure_without_echoing_material(self):
        self.identity(True, "aal2")
        csv = "\ufeff" + HEADER + '"Synthetic, test?",one,two,three,four,A\n' + (
            '"synthetic,  test?",one,two,three,four,B\nBad key?,one,two,three,four,E\n'
        )
        response = self.client.post(URL, json={"csv_text": csv, "rights_confirmed": True})
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual((result["rows"], result["valid_rows"]), (3, 1))
        self.assertEqual([issue["line"] for issue in result["issues"]], [3, 4])
        self.assertNotIn("Synthetic", response.text)

    def test_rejects_missing_rights_oversize_and_invalid_csv(self):
        self.identity(True, "aal2")
        self.assertEqual(self.client.post(URL, json={"csv_text": HEADER, "rights_confirmed": False}).status_code, 422)
        self.assertEqual(self.client.post(URL, json={"csv_text": "अ" * 50000, "rights_confirmed": True}).status_code, 413)
        for csv in (HEADER, "wrong,header\n", HEADER + '"Unterminated'):
            response = self.client.post(URL, json={"csv_text": csv, "rights_confirmed": True})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["issues"])
