"""Unit tests for the EcoOsh Flask API, authentication, and admin moderation endpoints."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import app as eco_app
from services import live_data


class EcoOshApiTestCase(unittest.TestCase):
    """Verify public endpoints, user accounts, report submissions, and admin moderation."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_db_path = Path(self.temp_dir.name) / "test_eco_osh.db"
        self.db_patch = patch.object(eco_app, "DB_PATH", self.temp_db_path)
        self.env_patch = patch.dict(os.environ, {"ECO_OSH_DISABLE_LIVE_API": "1"})
        self.db_patch.start()
        self.env_patch.start()
        eco_app.init_db()
        self.client = eco_app.app.test_client()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def register_citizen(self, email: str = "citizen@example.com") -> None:
        response = self.client.post(
            "/api/auth/register",
            json={
                "full_name": "Айгерим Асанова",
                "email": email,
                "password": "password123",
            },
        )
        self.assertEqual(response.status_code, 201)

    def login_admin(self) -> None:
        response = self.client.post(
            "/api/auth/login",
            json={
                "email": eco_app.DEFAULT_ADMIN_EMAIL,
                "password": eco_app.DEFAULT_ADMIN_PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 200)

    def test_index_and_admin_pages_render(self) -> None:
        index_resp = self.client.get("/")
        self.assertEqual(index_resp.status_code, 200)
        self.assertIn("EcoOsh".encode("utf-8"), index_resp.data)

        admin_resp = self.client.get("/admin")
        self.assertEqual(admin_resp.status_code, 200)
        self.assertIn("Админ-панель".encode("utf-8"), admin_resp.data)

    def test_overview_and_station_filters(self) -> None:
        overview_resp = self.client.get("/api/overview")
        self.assertEqual(overview_resp.status_code, 200)
        payload = overview_resp.get_json()
        self.assertEqual(payload["city"]["name"], "Ош")
        self.assertGreater(payload["summary"]["total_stations"], 0)

        water_resp = self.client.get("/api/stations?category=water")
        self.assertEqual(water_resp.status_code, 200)
        water_payload = water_resp.get_json()
        self.assertTrue(all(s["category"] == "water" for s in water_payload["stations"]))

    def test_stations_and_errors_support_ru_ky_en(self) -> None:
        en_resp = self.client.get("/api/stations?lang=en")
        self.assertEqual(en_resp.status_code, 200)
        en_names = [s["name"] for s in en_resp.get_json()["stations"]]
        self.assertIn("Jayma Central Bazaar", en_names)

        ky_resp = self.client.get("/api/stations?lang=ky")
        self.assertEqual(ky_resp.status_code, 200)
        ky_names = [s["name"] for s in ky_resp.get_json()["stations"]]
        self.assertIn("«Жайма» борбордук базары", ky_names)

        err_en = self.client.post("/api/reports", json={}, headers={"X-Lang": "en"})
        self.assertEqual(err_en.status_code, 401)
        self.assertIn("Please sign in", err_en.get_json()["error"])

    def test_guest_cannot_submit_report(self) -> None:
        response = self.client.post(
            "/api/reports",
            json={
                "title": "Задымление на улице",
                "category": "air",
                "severity": "moderate",
                "lat": 40.514,
                "lng": 72.8161,
            },
        )
        self.assertEqual(response.status_code, 401)

    def test_registered_user_can_create_report_within_osh(self) -> None:
        self.register_citizen()
        response = self.client.post(
            "/api/reports",
            json={
                "title": "Пыль и дым у восточной дороги",
                "category": "air",
                "severity": "unhealthy",
                "lat": 40.514,
                "lng": 72.8161,
                "description": "Сжигают строительный мусор рядом с домами.",
            },
        )
        self.assertEqual(response.status_code, 201)
        created = response.get_json()["report"]
        self.assertEqual(created["author_name"], "Айгерим Асанова")
        self.assertEqual(created["status"], "open")

    def test_report_rejects_coordinates_outside_osh(self) -> None:
        self.register_citizen()
        response = self.client.post(
            "/api/reports",
            json={
                "title": "Точка за пределами Оша",
                "category": "air",
                "severity": "moderate",
                "lat": 42.8746,
                "lng": 74.5698,
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_regular_user_cannot_access_admin_endpoints(self) -> None:
        self.register_citizen()
        response = self.client.get("/api/admin/reports")
        self.assertEqual(response.status_code, 403)

    def test_admin_can_moderate_and_delete_reports(self) -> None:
        self.register_citizen()
        create_resp = self.client.post(
            "/api/reports",
            json={
                "title": "Стихийная свалка у канала",
                "category": "soil_waste",
                "severity": "moderate",
                "lat": 40.52,
                "lng": 72.81,
            },
        )
        report_id = create_resp.get_json()["report"]["id"]

        self.login_admin()
        list_resp = self.client.get("/api/admin/reports")
        self.assertEqual(list_resp.status_code, 200)
        self.assertGreaterEqual(list_resp.get_json()["stats"]["total"], 4)

        patch_resp = self.client.patch(
            f"/api/admin/reports/{report_id}",
            json={"status": "resolved", "admin_note": "Бригада убрала мусор."},
        )
        self.assertEqual(patch_resp.status_code, 200)
        self.assertEqual(patch_resp.get_json()["report"]["status"], "resolved")

        users_resp = self.client.get("/api/admin/users")
        self.assertEqual(users_resp.status_code, 200)
        self.assertGreaterEqual(users_resp.get_json()["count"], 2)

        delete_resp = self.client.delete(f"/api/admin/reports/{report_id}")
        self.assertEqual(delete_resp.status_code, 200)


class LiveDataServiceTestCase(unittest.TestCase):
    """Verify Open-Meteo live telemetry merging and offline fallback."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_db_path = Path(self.temp_dir.name) / "test_live.db"
        self.db_patch = patch.object(eco_app, "DB_PATH", self.temp_db_path)
        self.db_patch.start()
        eco_app.init_db()
        live_data._CACHE["fetched_at"] = 0.0
        live_data._CACHE["is_live"] = False
        self.client = eco_app.app.test_client()

    def tearDown(self) -> None:
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_live_air_and_weather_merge_into_endpoints(self) -> None:
        air_block = {
            "current": {
                "time": "2026-12-02T23:00",
                "us_aqi": 118,
                "pm2_5": 42.3,
                "pm10": 61.5,
                "nitrogen_dioxide": 25.1,
                "sulphur_dioxide": 19.4,
                "carbon_monoxide": 480.0,
            },
            "hourly": {
                "time": [
                    "2026-12-02T18:00",
                    "2026-12-02T19:00",
                    "2026-12-02T20:00",
                    "2026-12-02T21:00",
                    "2026-12-02T22:00",
                    "2026-12-02T23:00",
                ],
                "us_aqi": [95, 102, 108, 112, 115, 118],
            },
        }
        weather_block = {
            "current": {
                "time": "2026-12-02T23:15",
                "temperature_2m": 8.2,
                "relative_humidity_2m": 75,
                "wind_speed_10m": 3.7,
                "precipitation": 0.0,
                "surface_pressure": 903.0,
            }
        }

        def fake_fetch(url: str, params: dict) -> object:
            if "air-quality" in url:
                return [air_block for _ in range(5)]
            return weather_block

        with patch.object(live_data, "fetch_json_url", side_effect=fake_fetch):
            overview = self.client.get("/api/overview?refresh=1&lang=en")
            self.assertEqual(overview.status_code, 200)
            ov_data = overview.get_json()
            self.assertTrue(ov_data["live_mode"])
            self.assertEqual(ov_data["weather"]["temperature_c"], 8.2)
            self.assertEqual(ov_data["summary"]["average_air_aqi"], 118)

            stations_resp = self.client.get("/api/stations?category=air&lang=en")
            air_station = stations_resp.get_json()["stations"][0]
            self.assertEqual(air_station["data_source"], "live")
            self.assertEqual(air_station["score"], 118)
            self.assertEqual(air_station["status"], "unhealthy")

    def test_live_api_failure_falls_back_to_baseline(self) -> None:
        with patch.object(live_data, "fetch_json_url", side_effect=OSError("network down")):
            overview = self.client.get("/api/overview?refresh=1")
            self.assertEqual(overview.status_code, 200)
            ov_data = overview.get_json()
            self.assertFalse(ov_data["live_mode"])
            self.assertIsNone(ov_data["weather"])


if __name__ == "__main__":
    unittest.main()
