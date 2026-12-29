import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app.main import app


class AccessTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.identity = uuid4()
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.issuer = "https://example.supabase.co/auth/v1"
        env = patch.dict(os.environ, {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-publishable-key",
        })
        env.start()
        self.addCleanup(env.stop)
        signing_keys = patch("app.core.auth.jwks")
        self.keys = signing_keys.start()
        self.keys.return_value.get_signing_key_from_jwt.return_value = SimpleNamespace(
            key=self.key.public_key(),
        )
        self.addCleanup(signing_keys.stop)

    def token(self, **overrides):
        claims = {
            "sub": str(self.identity), "iss": self.issuer, "aud": "authenticated",
            "exp": int(time.time()) + 60, "role": "authenticated", "aal": "aal1",
            **overrides,
        }
        return jwt.encode(claims, self.key, algorithm="ES256", headers={"kid": "test-key"})

    def headers(self, **overrides):
        return {"Authorization": f"Bearer {self.token(**overrides)}"}

    def test_requires_valid_token(self):
        for path in ("/api/v1/students/me", "/api/v1/admin/me"):
            self.assertEqual(self.client.get(path).status_code, 401)
            for claims in ({"iss": "https://other.example/auth/v1"}, {"aud": "other"}, {"exp": 0}):
                self.assertEqual(self.client.get(path, headers=self.headers(**claims)).status_code, 401)
            self.assertEqual(self.client.get(path, headers={"Authorization": "Bearer invalid"}).status_code, 401)

    def test_admin_access_requires_trusted_role_and_mfa(self):
        path = "/api/v1/admin/me"
        self.assertEqual(self.client.get(path, headers=self.headers(
            user_metadata={"app_role": "admin"}, aal="aal2",
        )).status_code, 403)
        admin = {"app_role": "admin"}
        self.assertEqual(self.client.get(path, headers=self.headers(app_metadata=admin)).status_code, 403)
        self.assertEqual(self.client.get(path, headers=self.headers(app_metadata=admin, aal="aal2")).json(), {
            "role": "admin",
        })
        self.assertEqual(self.client.get("/api/v1/students/me", headers=self.headers(
            app_metadata=admin, aal="aal2",
        )).status_code, 403)

    def test_profile_lookup_is_scoped_to_signed_in_user(self):
        with patch("app.modules.students.routes.httpx.get", return_value=httpx.Response(
            200, json=[], request=httpx.Request("GET", "https://example.supabase.co"),
        )) as fetch:
            response = self.client.get("/api/v1/students/me", headers=self.headers())
            self.assertEqual(response.json(), {"profile": None})
            self.assertEqual(fetch.call_args.kwargs["params"]["user_id"], f"eq.{self.identity}")

    def test_profile_update_uses_server_identity_and_validates_fields(self):
        path = "/api/v1/students/me"
        payload = {"exam": "mpsc-group-c-prelims", "language": "mr",
                   "target_date": "2028-01-15", "daily_minutes": 60}
        with patch("app.modules.students.routes.httpx.post", return_value=httpx.Response(
            201, json=[payload], request=httpx.Request("POST", "https://example.supabase.co"),
        )) as write:
            self.assertEqual(self.client.put(path, headers=self.headers(), json={
                **payload, "user_id": str(uuid4()),
            }).status_code, 422)
            self.assertEqual(self.client.put(path, headers=self.headers(), json={
                **payload, "daily_minutes": 0,
            }).status_code, 422)
            write.assert_not_called()
            response = self.client.put(path, headers=self.headers(), json=payload)
            self.assertEqual(response.json(), {"profile": payload})
            self.assertEqual(write.call_args.kwargs["json"]["user_id"], str(self.identity))
