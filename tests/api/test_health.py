import json
import os
import time
import unittest
from urllib.error import URLError
from urllib.request import urlopen


class HealthSmokeTest(unittest.TestCase):
    def test_live_health_contract(self):
        base_url = os.environ.get("SMOKE_API_URL", "http://127.0.0.1:8000")
        for attempt in range(30):
            try:
                with urlopen(f"{base_url}/api/v1/health", timeout=2) as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers.get_content_type(), "application/json")
                    self.assertEqual(json.load(response), {"status": "ok"})
                with urlopen(f"{base_url}/openapi.json", timeout=2) as response:
                    operation = json.load(response)["paths"]["/api/v1/health"]["get"]
                    self.assertIn("application/json", operation["responses"]["200"]["content"])
                return
            except URLError:
                if attempt == 29:
                    raise
                time.sleep(1)

