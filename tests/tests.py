import os
import sys
import time
import uuid
import unittest
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import wraps
from typing import Optional, Dict, Any, List, Tuple

import requests
from requests import RequestException

# ============================================================================
# Configuration
# ============================================================================
USER_BASE_URL = os.getenv("USER_BASE_URL", "http://localhost:8081")
TRIP_BASE_URL = os.getenv("TRIP_BASE_URL", "http://localhost:8082")
NOTIFICATION_BASE_URL = os.getenv("NOTIFICATION_BASE_URL", "http://localhost:8083")
RABBIT_API_URL = os.getenv("RABBIT_API_URL", "http://localhost:15672/api")
RABBIT_USER = os.getenv("RABBIT_USER", "guest")
RABBIT_PASSWORD = os.getenv("RABBIT_PASSWORD", "guest")

LOG_FILE = "log.txt"
MAX_RETRIES = 3
RETRY_DELAY = 1.5


# ============================================================================
# Logger
# ============================================================================
class DetailedLogger:
    def __init__(self, log_file: str):
        self.log_file = log_file

    def log(self, message: str) -> None:
        with open(self.log_file, 'a', encoding='utf-8') as f:
            f.write(message + '\n')

    def log_step(self, step_num: int, title: str) -> None:
        self.log(f"\n{'='*80}")
        self.log(f"STEP {step_num:02d}: {title}")
        self.log(f"{'='*80}")

    def log_request(self, method: str, url: str, headers: Optional[Dict] = None,
                    params: Optional[Dict] = None, json_data: Optional[Dict] = None) -> None:
        self.log(f"  -> REQUEST: {method} {url}")
        if headers:
            safe_headers = self._sanitize_headers(headers)
            self.log(f"     headers: {self._pretty(safe_headers)}")
        if params:
            self.log(f"     params:  {self._pretty(params)}")
        if json_data:
            self.log(f"     json:    {self._pretty(json_data)}")

    def log_response(self, status_code: int, body: Any) -> None:
        self.log(f"  <- RESPONSE STATUS: {status_code}")
        if body:
            self.log(f"     json: {self._pretty(body)}")

    def _sanitize_headers(self, headers: Dict) -> Dict:
        safe = dict(headers)
        if "Authorization" in safe:
            safe["Authorization"] = "Bearer ***"
        return safe

    def _pretty(self, value: Any) -> str:
        try:
            return requests.models.complexjson.dumps(value, ensure_ascii=False, indent=2)
        except Exception:
            return str(value)


detailed_logger = DetailedLogger(LOG_FILE)


# ============================================================================
# Helper Functions
# ============================================================================
def generate_unique_suffix() -> str:
    return uuid.uuid4().hex[:8]


def generate_phone(base: str, timestamp: int) -> str:
    return f"+{base}{timestamp % 10_000_000:07d}"


# ============================================================================
# Test Class
# ============================================================================
class TaxiServiceE2ETest(unittest.TestCase):

    # Class-level state
    passenger_id: Optional[str] = None
    driver_id: Optional[str] = None
    trip_id: Optional[str] = None
    token: Optional[str] = None
    step_counter: int = 0

    # ========================================================================
    # Setup & Teardown
    # ========================================================================
    @classmethod
    def setUpClass(cls) -> None:
        if os.path.exists(LOG_FILE):
            os.remove(LOG_FILE)

    def setUp(self) -> None:
        """Reset assertion counter for better error messages"""
        self.maxDiff = None

    # ========================================================================
    # Logging Helpers
    # ========================================================================
    def _log_step(self, title: str) -> None:
        TaxiServiceE2ETest.step_counter += 1
        detailed_logger.log_step(self.step_counter, title)

    def _pretty(self, value: Any) -> str:
        return detailed_logger._pretty(value)

    def _skip_if_no_trip(self) -> None:
        if self.trip_id is None:
            self.skipTest("Trip was not created in test_04_create_trip")

    # ========================================================================
    # Request Helpers
    # ========================================================================
    def _request(self, method: str, url: str, expected_status: int,
                 **kwargs) -> Optional[Dict]:
        """Make HTTP request and validate response status"""
        request_json = kwargs.get("json")
        request_params = kwargs.get("params")
        request_headers = kwargs.get("headers") or {}

        detailed_logger.log_request(method, url, request_headers, request_params, request_json)

        response = requests.request(method, url, timeout=15, **kwargs)

        response_json = None
        if response.text.strip():
            try:
                response_json = response.json()
            except Exception:
                pass

        detailed_logger.log_response(response.status_code, response_json)

        self.assertEqual(
            expected_status, response.status_code,
            msg=f"{method} {url} -> {response.status_code}, body: {response.text}"
        )

        return response_json

    def _post(self, url: str, expected_status: int, **kwargs) -> Optional[Dict]:
        return self._request("POST", url, expected_status, **kwargs)

    def _get(self, url: str, expected_status: int, **kwargs) -> Optional[Dict]:
        return self._request("GET", url, expected_status, **kwargs)

    def _patch(self, url: str, expected_status: int, **kwargs) -> Optional[Dict]:
        return self._request("PATCH", url, expected_status, **kwargs)

    def _create_trip_with_retry(self, headers: Dict, payload: Dict,
                                 attempts: int = MAX_RETRIES,
                                 delay: float = RETRY_DELAY) -> Optional[Dict]:
        """Create trip with retry mechanism for race conditions"""
        last_error = None
        for attempt in range(attempts):
            try:
                return self._post(
                    f"{TRIP_BASE_URL}/trips", 201,
                    headers=headers, json=payload
                )
            except (AssertionError, RequestException) as exc:
                last_error = exc
                if attempt < attempts - 1:
                    time.sleep(delay)
                    continue
                raise
        raise AssertionError(f"Failed to create trip after {attempts} retries: {last_error}")

    def _get_rabbit_publish_count(self) -> Optional[int]:
        """Get RabbitMQ queue publish count via management API"""
        try:
            response = requests.get(
                f"{RABBIT_API_URL}/queues/%2F/trip.events.queue",
                auth=(RABBIT_USER, RABBIT_PASSWORD),
                timeout=5,
            )
            if response.status_code != 200:
                return None
            data = response.json()
            stats = data.get("message_stats") or {}
            return int(stats.get("publish", 0))
        except Exception:
            return None

    def _wait_for_notifications(self, trip_id: str, max_attempts: int = 10,
                                delay: float = 1.0) -> List[Dict]:
        """Wait for notifications to appear"""
        for _ in range(max_attempts):
            notifications = self._get(
                f"{NOTIFICATION_BASE_URL}/notifications", 200,
                params={"trip_id": trip_id}
            )
            if notifications:
                return notifications
            time.sleep(delay)
        return []

    # ========================================================================
    # User Creation Helpers
    # ========================================================================
    def _create_passenger(self, suffix: str, name_prefix: str) -> Dict:
        """Create a passenger user"""
        return self._post(
            f"{USER_BASE_URL}/auth/register", 201,
            json={
                "email": f"passenger_{suffix}@test.com",
                "password": "123456",
                "name": f"[TEST] {name_prefix} Passenger",
                "phone": generate_phone("7900", int(time.time())),
                "userType": "PASSENGER",
            }
        )

    def _create_driver(self, suffix: str, name_prefix: str) -> Dict:
        """Create a driver user"""
        return self._post(
            f"{USER_BASE_URL}/auth/register", 201,
            json={
                "email": f"driver_{suffix}@test.com",
                "password": "123456",
                "name": f"[TEST] {name_prefix} Driver",
                "phone": generate_phone("7911", int(time.time())),
                "userType": "DRIVER",
                "licenseNumber": f"LIC-{suffix.upper()}",
            }
        )

    def _set_driver_available(self, driver_id: str, token: str) -> None:
        """Set driver status to AVAILABLE"""
        self._patch(
            f"{USER_BASE_URL}/drivers/{driver_id}/status", 200,
            headers={"Authorization": f"Bearer {token}"},
            json={"status": "AVAILABLE"}
        )

    # ========================================================================
    # Tests
    # ========================================================================
    def test_01_register_passenger(self):
        """Register a new passenger user"""
        self._log_step("Register passenger")

        suffix = generate_unique_suffix()
        result = self._create_passenger(suffix, "test_01_register_passenger")

        self.assertIn("token", result)
        self.assertIn("userId", result)

        TaxiServiceE2ETest.token = result["token"]
        TaxiServiceE2ETest.passenger_id = result["userId"]

    def test_02_register_driver(self):
        """Register a new driver and set AVAILABLE status"""
        self._log_step("Register driver and set AVAILABLE")

        suffix = generate_unique_suffix()
        result = self._create_driver(suffix, "test_02_register_driver")

        self.assertIn("userId", result)
        TaxiServiceE2ETest.driver_id = result["userId"]

        self.assertIsNotNone(self.token, "Passenger token must be created first")
        self._set_driver_available(self.driver_id, self.token)

    def test_03_check_user_profiles(self):
        """Verify passenger and driver profiles exist"""
        self._log_step("Get passenger and driver profiles")

        self.assertIsNotNone(self.passenger_id, "Passenger must be created first")
        self.assertIsNotNone(self.driver_id, "Driver must be created first")
        self.assertIsNotNone(self.token, "Token must be received first")

        headers = {"Authorization": f"Bearer {self.token}"}

        passenger = self._get(
            f"{USER_BASE_URL}/passengers/{self.passenger_id}", 200,
            headers=headers
        )
        self.assertEqual(self.passenger_id, passenger["id"])

        driver = self._get(
            f"{USER_BASE_URL}/drivers/{self.driver_id}", 200,
            headers=headers
        )
        self.assertEqual(self.driver_id, driver["id"])

    def test_04_create_trip(self):
        """Create a new trip (driver assigned automatically)"""
        self._log_step("Create trip")

        self.assertIsNotNone(self.passenger_id, "Passenger must be created first")
        self.assertIsNotNone(self.token, "Token must be received first")

        headers = {"Authorization": f"Bearer {self.token}"}
        payload = {
            "passengerId": self.passenger_id,
            "origin": "Moscow, Lenina 1",
            "destination": "Moscow, Pushkina 10",
        }

        trip = self._create_trip_with_retry(headers, payload)

        self.assertIn("id", trip)
        self.assertIsNotNone(trip.get("driverId"))
        self.assertEqual("DRIVER_ASSIGNED", trip["status"])
        self.assertGreater(trip.get("price", 0), 0)

        TaxiServiceE2ETest.trip_id = trip["id"]

    def test_05_get_trip_and_passenger_history(self):
        """Retrieve trip by ID and passenger trip history"""
        self._log_step("Get trip by id and passenger history")
        self._skip_if_no_trip()

        headers = {"Authorization": f"Bearer {self.token}"}

        trip = self._get(
            f"{TRIP_BASE_URL}/trips/{self.trip_id}", 200,
            headers=headers
        )
        self.assertEqual(self.trip_id, trip["id"])

        trips = self._get(
            f"{TRIP_BASE_URL}/trips", 200,
            headers=headers,
            params={"passenger_id": self.passenger_id}
        )
        self.assertTrue(any(t["id"] == self.trip_id for t in trips))

    def test_06_update_trip_statuses(self):
        """Update trip status from DRIVER_ASSIGNED → IN_PROGRESS → COMPLETED"""
        self._log_step("Update trip statuses to IN_PROGRESS and COMPLETED")
        self._skip_if_no_trip()

        headers = {"Authorization": f"Bearer {self.token}"}

        in_progress = self._patch(
            f"{TRIP_BASE_URL}/trips/{self.trip_id}/status", 200,
            headers=headers, json={"status": "IN_PROGRESS"}
        )
        self.assertEqual("IN_PROGRESS", in_progress["status"])

        completed = self._patch(
            f"{TRIP_BASE_URL}/trips/{self.trip_id}/status", 200,
            headers=headers, json={"status": "COMPLETED"}
        )
        self.assertEqual("COMPLETED", completed["status"])

    def test_07_rate_trip(self):
        """Rate a completed trip"""
        self._log_step("Rate completed trip")
        self._skip_if_no_trip()

        headers = {"Authorization": f"Bearer {self.token}"}

        rated = self._post(
            f"{TRIP_BASE_URL}/trips/{self.trip_id}/rate", 200,
            headers=headers, json={"rating": 5}
        )
        self.assertEqual(5, rated["rating"])

    def test_08_get_stats(self):
        """Get trip statistics"""
        self._log_step("Get trip statistics")

        headers = {"Authorization": f"Bearer {self.token}"}
        stats = self._get(f"{TRIP_BASE_URL}/trips/stats", 200, headers=headers)

        self.assertGreaterEqual(stats.get("tripsToday", 0), 1)
        self.assertGreaterEqual(stats.get("averagePrice", 0), 0)

    def test_09_notifications_created_by_event(self):
        """Verify notifications are created automatically from trip events"""
        self._log_step("Check notifications created from trip event")
        self._skip_if_no_trip()

        notifications = self._wait_for_notifications(self.trip_id)

        self.assertGreaterEqual(
            len(notifications), 1,
            msg="No notifications found for trip, check RabbitMQ/worker service"
        )

        statuses = {n["status"] for n in notifications}
        self.assertTrue(
            statuses & {"PENDING", "IN_PROGRESS", "SENT", "FAILED"},
            msg=f"Unexpected notification statuses: {statuses}"
        )

    def test_10_manual_notification_endpoint(self):
        """Create notification directly via API"""
        self._log_step("Create notification via API")
        self._skip_if_no_trip()

        payload = {
            "tripId": self.trip_id,
            "recipientType": "PASSENGER",
            "recipientId": self.passenger_id,
            "message": f"[TEST] Manual API notification test at {time.time()}",
        }

        created = self._post(
            f"{NOTIFICATION_BASE_URL}/notifications", 201,
            json=payload
        )
        self.assertEqual(self.trip_id, created["tripId"])

    def test_11_driver_not_assigned_to_two_trips_concurrently(self):
        """Verify that a driver cannot be assigned to two trips concurrently"""
        self._log_step("Concurrent trips: verify unique driver assignment")

        # Create concurrent passengers
        passengers = self._create_concurrent_passengers(4)

        # Create concurrent drivers
        self._create_concurrent_drivers(4, passengers[0][1] if passengers else None)

        # Create trips concurrently
        successful_driver_ids = self._create_concurrent_trips(passengers)

        self.assertGreaterEqual(
            len(successful_driver_ids), 2,
            msg="Expected at least 2 successful concurrent assignments"
        )
        self.assertEqual(
            len(successful_driver_ids), len(set(successful_driver_ids)),
            msg=f"Same driver assigned concurrently: {successful_driver_ids}"
        )

    def _create_concurrent_passengers(self, count: int) -> List[Tuple[str, str]]:
        """Create multiple passenger users"""
        passengers = []
        for i in range(count):
            suffix = generate_unique_suffix()
            reg = self._post(
                f"{USER_BASE_URL}/auth/register", 201,
                json={
                    "email": f"p_conc_{suffix}@test.com",
                    "password": "123456",
                    "name": f"[TEST] test_11_concurrency Passenger {i}",
                    "phone": generate_phone("7922", int(time.time() * 1000)),
                    "userType": "PASSENGER",
                }
            )
            passengers.append((reg["userId"], reg["token"]))
        return passengers

    def _create_concurrent_drivers(self, count: int, admin_token: Optional[str]) -> None:
        """Create multiple driver users and set them available"""
        for i in range(count):
            suffix = generate_unique_suffix()
            reg = self._post(
                f"{USER_BASE_URL}/auth/register", 201,
                json={
                    "email": f"d_conc_{suffix}@test.com",
                    "password": "123456",
                    "name": f"[TEST] test_11_concurrency Driver {i}",
                    "phone": generate_phone("7933", int(time.time() * 1000)),
                    "userType": "DRIVER",
                    "licenseNumber": f"LIC-C-{suffix.upper()}",
                }
            )
            driver_id = reg["userId"]
            if admin_token:
                self._set_driver_available(driver_id, admin_token)

    def _create_concurrent_trips(self, passengers: List[Tuple[str, str]]) -> List[str]:
        """Create trips concurrently for multiple passengers"""
        def create_trip(user: Tuple[str, str]) -> Tuple[int, str]:
            passenger_id, token = user
            headers = {"Authorization": f"Bearer {token}"}
            payload = {
                "passengerId": passenger_id,
                "origin": "Moscow, Parallel A",
                "destination": "Moscow, Parallel B",
            }
            response = requests.post(
                f"{TRIP_BASE_URL}/trips", headers=headers, json=payload, timeout=15
            )
            return response.status_code, response.text

        successful_driver_ids = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(create_trip, user) for user in passengers]
            for future in as_completed(futures):
                status_code, body = future.result()
                if status_code == 201:
                    data = requests.models.complexjson.loads(body)
                    successful_driver_ids.append(data.get("driverId"))

        return successful_driver_ids

    def test_12_trip_event_published_to_rabbit_queue(self):
        """Verify trip events are published to RabbitMQ queue"""
        self._log_step("RabbitMQ queue publish counter check")

        publish_before = self._get_rabbit_publish_count()
        if publish_before is None:
            self.skipTest("RabbitMQ management API is unavailable on localhost:15672")

        # Create test users
        suffix = generate_unique_suffix()

        passenger = self._post(
            f"{USER_BASE_URL}/auth/register", 201,
            json={
                "email": f"p_queue_{suffix}@test.com",
                "password": "123456",
                "name": f"[TEST] test_12_rabbitmq Passenger",
                "phone": generate_phone("7944", int(time.time() * 1000)),
                "userType": "PASSENGER",
            }
        )

        driver = self._post(
            f"{USER_BASE_URL}/auth/register", 201,
            json={
                "email": f"d_queue_{suffix}@test.com",
                "password": "123456",
                "name": f"[TEST] test_12_rabbitmq Driver",
                "phone": generate_phone("7955", int(time.time() * 1000)),
                "userType": "DRIVER",
                "licenseNumber": f"LIC-Q-{suffix.upper()}",
            }
        )

        token = passenger["token"]
        self._set_driver_available(driver["userId"], token)

        self._post(
            f"{TRIP_BASE_URL}/trips", 201,
            headers={"Authorization": f"Bearer {token}"},
            json={
                "passengerId": passenger["userId"],
                "origin": "Moscow, Lenina 1",
                "destination": "Moscow, kreml",
            }
        )

        # Wait for publish counter to increase
        publish_after = publish_before
        for _ in range(5):
            time.sleep(1)
            current = self._get_rabbit_publish_count()
            if current is not None:
                publish_after = current
            if publish_after > publish_before:
                break

        self.assertGreater(
            publish_after, publish_before,
            msg=f"Queue publish counter did not increase: before={publish_before}, after={publish_after}"
        )


# ============================================================================
# Main Entry Point
# ============================================================================
if __name__ == "__main__":
    # Clean up log file
    if os.path.exists(LOG_FILE):
        os.remove(LOG_FILE)

    # Run tests
    suite = unittest.TestLoader().loadTestsFromTestCase(TaxiServiceE2ETest)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)

    print(f"\nDetailed logs saved to: {LOG_FILE}")
    sys.exit(0 if result.wasSuccessful() else 1)