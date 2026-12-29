import unittest
from datetime import date
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.auth import Identity, authenticate
from app.main import app
from app.modules.study_planner.routes import make_plan, pick_topic

DAY = date(2027, 1, 1)
PATH = "/api/v1/study-plans/today"
TOPICS = [
    {"title": "History", "position": 1, "attempts": 0, "answered": 0, "correct": 0},
    {"title": "Arithmetic", "position": 2, "attempts": 2, "answered": 5, "correct": 2},
    {"title": "Geography", "position": 3, "attempts": 1, "answered": 5, "correct": 3},
]


class StudyPlanTest(unittest.TestCase):
    def setUp(self):
        self.identity = Identity(uuid4(), "test", False, "aal1")
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    def snapshot(self, target_date="2027-06-01"):
        return {
            "profile": {"exam": "mpsc-group-c-prelims", "target_date": target_date, "daily_minutes": 75},
            "topics": TOPICS,
        }

    def test_weak_topic_and_approved_practice_within_budget(self):
        with patch("app.modules.study_planner.routes.catalog_request", side_effect=[
            [], [{"id": str(uuid4()), "title": "Verified Arithmetic", "question_count": 8}],
        ]) as db:
            plan = make_plan(self.identity, self.snapshot(), DAY)
            self.assertEqual(plan["focus"]["title"], "Arithmetic")
            self.assertEqual(plan["focus_reason"], "weak_topic")
            self.assertEqual(plan["activities"][1]["kind"], "practice")
            self.assertEqual(sum(item["minutes"] for item in plan["activities"]), 75)
            self.assertEqual(db.call_args.kwargs["params"]["topic"], "eq.Arithmetic")
            self.assertEqual(db.call_args.kwargs["params"]["submitted_at"], "is.null")
            self.assertEqual(db.call_args.kwargs["params"]["question_count"], "lte.30")

    def test_override_and_near_target_affect_plan(self):
        with patch("app.modules.study_planner.routes.catalog_request", side_effect=[
            [{"daily_minutes": 30, "focus_topic": "History"}], [],
        ]):
            plan = make_plan(self.identity, self.snapshot("2027-01-06"), DAY)
        self.assertEqual((plan["days_to_target"], plan["phase"], plan["focus_reason"]), (5, "final_review", "chosen"))
        self.assertEqual(plan["focus"]["title"], "History")
        self.assertEqual([item["minutes"] for item in plan["activities"]], [9, 12, 9])
        self.assertEqual(plan["activities"][1]["kind"], "self_check")

    def test_small_sample_does_not_displace_an_untried_topic(self):
        small_sample = {**TOPICS[1], "answered": 4, "correct": 0}
        topic, reason = pick_topic([TOPICS[0], small_sample], None, DAY)
        self.assertEqual((topic["title"], reason), ("History", "syllabus_rotation"))

    def test_past_target_and_no_attempts(self):
        with patch("app.modules.study_planner.routes.catalog_request", side_effect=[[], []]):
            result = make_plan(self.identity, self.snapshot("2026-12-31"), DAY)
        self.assertEqual(result["phase"], "past_target")
        chosen, reason = pick_topic(TOPICS[:1], "Removed topic", DAY)
        self.assertEqual((chosen["title"], reason), ("History", "syllabus_rotation"))

    def test_adjustment_is_owned_validated_and_day_scoped(self):
        payload = {"study_day": DAY.isoformat(), "daily_minutes": 30, "focus_topic": "History"}
        self.assertEqual(self.client.put(PATH, json=payload).status_code, 401)
        app.dependency_overrides[authenticate] = lambda: Identity(uuid4(), "test", True, "aal2")
        self.assertEqual(self.client.put(PATH, json=payload).status_code, 403)
        app.dependency_overrides[authenticate] = lambda: self.identity
        with patch("app.modules.study_planner.routes.study_day", return_value=DAY):
            with patch("app.modules.study_planner.routes.today_snapshot", return_value=self.snapshot()):
                with patch("app.modules.study_planner.routes.write_adjustment") as write:
                    self.assertEqual(self.client.put(PATH, json={**payload, "study_day": "2026-12-31"}).status_code, 409)
                    self.assertEqual(self.client.put(PATH, json={**payload, "focus_topic": "Unknown"}).status_code, 422)
                    write.assert_not_called()
                    self.assertEqual(self.client.put(PATH, json=payload).status_code, 200)
                    self.assertEqual(write.call_args.args[1]["student_id"], str(self.identity.user_id))
                    self.assertEqual(write.call_args.args[1]["daily_minutes"], 30)
                    self.assertEqual(self.client.put(PATH, json={"study_day": DAY.isoformat()}).status_code, 200)
                    self.assertIsNone(write.call_args.args[1]["focus_topic"])
                    self.assertIsNone(write.call_args.args[1]["daily_minutes"])
