import copy
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

# Ensure customer-backend root is on sys.path
BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from App.Dependencies.customer_auth import AuthenticatedCustomer, get_current_customer
from App.main import app


class FakeResponse:
    def __init__(self, data):
        self.data = data


class FakeQuery:
    def __init__(self, db: "FakeSupabaseClient", table_name: str):
        self.db = db
        self.table_name = table_name
        self._op = "select"
        self._filters = []
        self._order_by = []
        self._limit = None
        self._maybe_single = False
        self._payload = None

    def select(self, *_args, **_kwargs):
        self._op = "select"
        return self

    def insert(self, payload):
        self._op = "insert"
        self._payload = copy.deepcopy(payload)
        return self

    def update(self, payload):
        self._op = "update"
        self._payload = copy.deepcopy(payload)
        return self

    def delete(self):
        self._op = "delete"
        return self

    def eq(self, col, val):
        self._filters.append(("eq", col, val))
        return self

    def neq(self, col, val):
        self._filters.append(("neq", col, val))
        return self

    def in_(self, col, vals):
        self._filters.append(("in", col, list(vals)))
        return self

    def is_(self, col, val):
        self._filters.append(("is", col, val))
        return self

    def ilike(self, col, pattern):
        self._filters.append(("ilike", col, pattern))
        return self

    def order(self, col, desc=False):
        self._order_by.append((col, desc))
        return self

    def limit(self, n):
        self._limit = n
        return self

    def maybe_single(self):
        self._maybe_single = True
        return self

    def _matches(self, row: dict) -> bool:
        for op, col, val in self._filters:
            rv = row.get(col)
            if op == "eq":
                if rv != val:
                    return False
            elif op == "neq":
                if rv == val:
                    return False
            elif op == "in":
                if rv not in val:
                    return False
            elif op == "is":
                if val == "null" and rv is not None:
                    return False
            elif op == "ilike":
                pat = str(val or "").replace("%", "").lower()
                if pat not in str(rv or "").lower():
                    return False
        return True

    def execute(self):
        rows = self.db.tables.setdefault(self.table_name, [])

        if self._op == "select":
            matched = [copy.deepcopy(r) for r in rows if self._matches(r)]
            for col, desc in reversed(self._order_by):
                matched.sort(
                    key=lambda r: (r.get(col) is None, r.get(col)),
                    reverse=desc,
                )
            if self._limit is not None:
                matched = matched[: self._limit]
            if self._maybe_single:
                return FakeResponse(matched[0] if matched else None)
            return FakeResponse(matched)

        if self._op == "insert":
            payloads = (
                self._payload
                if isinstance(self._payload, list)
                else [self._payload]
            )
            inserted = []
            for p in payloads:
                if (
                    self.table_name == "bookings"
                    and not self.db.bookings_has_flash_help_columns
                ):
                    for extra_col in ("flash_help_hub_id", "booking_type"):
                        if extra_col in p:
                            raise Exception(
                                f"PGRST204: Could not find the '{extra_col}' column of 'bookings' in the schema cache"
                            )
                item = copy.deepcopy(p)
                if "id" not in item:
                    item["id"] = f"{self.table_name}-{len(rows) + 1}"
                rows.append(item)
                inserted.append(copy.deepcopy(item))
            return FakeResponse(inserted)

        if self._op == "update":
            updated = []
            for row in rows:
                if self._matches(row):
                    row.update(copy.deepcopy(self._payload))
                    updated.append(copy.deepcopy(row))
            return FakeResponse(updated)

        if self._op == "delete":
            kept = []
            deleted = []
            for row in rows:
                if self._matches(row):
                    deleted.append(copy.deepcopy(row))
                else:
                    kept.append(row)
            self.db.tables[self.table_name] = kept
            return FakeResponse(deleted)

        return FakeResponse([])


class FakeSupabaseClient:
    def __init__(self, tables: dict[str, list[dict]], bookings_has_flash_help_columns: bool = False):
        self.tables = copy.deepcopy(tables)
        self.bookings_has_flash_help_columns = bookings_has_flash_help_columns

    def table(self, name: str) -> FakeQuery:
        return FakeQuery(self, name)


def build_seed_tables() -> dict[str, list[dict]]:
    return {
        "main_categories": [
            {
                "id": "cat-fh",
                "name": "Flash Help",
                "icon_url": "https://cdn.example.com/fh.png",
                "sort_order": 1,
            },
            {
                "id": "cat-clean",
                "name": "Deep Cleaning",
                "icon_url": "https://cdn.example.com/dc.png",
                "sort_order": 2,
            },
        ],
        "services": [
            {
                "id": "svc-fh-60",
                "title": "FlashHelp - 60 Mins",
                "duration": "60",
                "price": "₹150",
                "original_price": "₹250",
                "discount_percent": 0,
                "discount_label": "Special Offer",
                "tax_percent": "0",
                "service_type": "House help",
                "main_category_id": "cat-fh",
                "category_icon_url": "https://cdn.example.com/hh.png",
                "category_order": 1,
                "sort_order": 1,
                "image": "https://cdn.example.com/s1.png",
            },
            {
                "id": "svc-fh-120",
                "title": "FlashHelp - 120 Mins",
                "duration": "120",
                "price": "₹300",
                "original_price": "₹400",
                "discount_percent": 0,
                "discount_label": "Special Offer",
                "tax_percent": "10",
                "service_type": "House help",
                "main_category_id": "cat-fh",
                "category_icon_url": "https://cdn.example.com/hh.png",
                "category_order": 1,
                "sort_order": 2,
                "image": "https://cdn.example.com/s2.png",
            },
            {
                "id": "svc-fh-iron",
                "title": "Express Ironing",
                "duration": "45",
                "price": "₹120",
                "original_price": "₹180",
                "discount_percent": 0,
                "discount_label": None,
                "tax_percent": "0",
                "service_type": "Laundry help",
                "main_category_id": "cat-fh",
                "category_icon_url": "https://cdn.example.com/lh.png",
                "category_order": 2,
                "sort_order": 1,
                "image": "https://cdn.example.com/s3.png",
            },
            {
                "id": "svc-reg-kitchen",
                "title": "Kitchen Deep Cleaning",
                "duration": "2 hrs",
                "price": "₹999",
                "original_price": "₹1299",
                "discount_percent": 0,
                "discount_label": None,
                "tax_percent": "0",
                "service_type": "KITCHEN",
                "main_category_id": "cat-clean",
                "category_icon_url": "https://cdn.example.com/k.png",
                "category_order": 1,
                "sort_order": 1,
                "image": "https://cdn.example.com/reg.png",
            },
        ],
        "flash_help_hubs": [
            {
                "id": "hub-500",
                "building_name": "Srikara Residency",
                "address": "Madinaguda, Hyderabad, 500049",
                "latitude": 17.492235,
                "longitude": 78.348064,
                "radius_meters": 500,
                "configured_female_partner_count": 2,
                "is_active": True,
            },
            {
                "id": "hub-1000",
                "building_name": "Cyber Towers Hub",
                "address": "Hitech City, Hyderabad, 500081",
                "latitude": 17.4504,
                "longitude": 78.3808,
                "radius_meters": 1000,
                "configured_female_partner_count": 3,
                "is_active": True,
            },
            {
                "id": "hub-inactive",
                "building_name": "Inactive Plaza",
                "address": "Kukatpally, Hyderabad, 500072",
                "latitude": 17.4849,
                "longitude": 78.4138,
                "radius_meters": 1000,
                "configured_female_partner_count": 2,
                "is_active": False,
            },
        ],
        "flash_help_hub_services": [
            {
                "id": "map-1",
                "hub_id": "hub-500",
                "category_id": "cat-fh",
                "service_id": "svc-fh-60",
                "is_active": True,
            },
            {
                "id": "map-2",
                "hub_id": "hub-500",
                "category_id": "cat-fh",
                "service_id": "svc-fh-120",
                "is_active": True,
            },
            {
                "id": "map-3",
                "hub_id": "hub-1000",
                "category_id": "cat-fh",
                "service_id": "svc-fh-60",
                "is_active": True,
            },
            {
                "id": "map-4",
                "hub_id": "hub-1000",
                "category_id": "cat-fh",
                "service_id": "svc-fh-iron",
                "is_active": True,
            },
            {
                "id": "map-inactive",
                "hub_id": "hub-inactive",
                "category_id": "cat-fh",
                "service_id": "svc-fh-60",
                "is_active": True,
            },
        ],
        "bookings": [],
        "profile": [{"id": "cust-1", "full_name": "Test User", "phone": "9876543210"}],
        "wallet": [{"user_id": "cust-1", "balance": 100.0}],
        "wallet_transactions": [],
        "coupons": [],
        "offers": [],
        "promotional_banners": [],
        "cart_items": [],
    }


class FlashHelpBackendTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeSupabaseClient(build_seed_tables())
        app.dependency_overrides[get_current_customer] = lambda: AuthenticatedCustomer(
            user_id="cust-1", phone="9876543210", email="test@example.com"
        )
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def _with_db(self):
        return patch(
            "App.Routers.flash_help.get_supabase_client",
            return_value=self.db,
        ), patch(
            "App.Routers.bookings.get_supabase_client",
            return_value=self.db,
        )

    def test_catalogue_returns_only_flash_help_categories_and_services(self):
        p1, p2 = self._with_db()
        with p1, p2:
            resp = self.client.get("/api/v1/customer/flash-help/catalogue")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        cat_ids = [c["id"] for c in body["data"]["categories"]]
        svc_ids = [s["id"] for s in body["data"]["services"]]
        self.assertEqual(cat_ids, ["cat-fh"])
        self.assertCountEqual(svc_ids, ["svc-fh-60", "svc-fh-120", "svc-fh-iron"])
        self.assertNotIn("svc-reg-kitchen", svc_ids)

    def test_scenario_1_inside_500m_hub_radius(self):
        p1, p2 = self._with_db()
        with p1, p2:
            # ~160m north of Srikara Residency (17.492235, 78.348064)
            resp = self.client.get(
                "/api/v1/customer/flash-help/availability",
                params={"latitude": 17.4936, "longitude": 78.348064},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["available"])
        self.assertEqual(data["hub"]["id"], "hub-500")
        self.assertEqual(data["hub"]["radius_meters"], 500)
        self.assertLessEqual(data["hub"]["distance_meters"], 500)
        self.assertCountEqual(data["mapped_service_ids"], ["svc-fh-60", "svc-fh-120"])

    def test_scenario_2_outside_500m_hub_radius(self):
        p1, p2 = self._with_db()
        with p1, p2:
            # ~750m north of Srikara Residency (outside 500m)
            resp = self.client.get(
                "/api/v1/customer/flash-help/availability",
                params={"latitude": 17.4990, "longitude": 78.348064},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["available"])
        self.assertEqual(data["reason"], "OUTSIDE_SERVICE_AREA")
        self.assertIsNone(data["hub"])

    def test_scenario_3_inside_1000m_hub_radius(self):
        p1, p2 = self._with_db()
        with p1, p2:
            # ~780m north of Cyber Towers Hub (radius 1000m)
            resp = self.client.get(
                "/api/v1/customer/flash-help/availability",
                params={"latitude": 17.4574, "longitude": 78.3808},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["available"])
        self.assertEqual(data["hub"]["id"], "hub-1000")
        self.assertEqual(data["hub"]["radius_meters"], 1000)
        self.assertCountEqual(data["mapped_service_ids"], ["svc-fh-60", "svc-fh-iron"])

    def test_scenario_4_outside_all_configured_hub_radii(self):
        p1, p2 = self._with_db()
        with p1, p2:
            resp = self.client.get(
                "/api/v1/customer/flash-help/availability",
                params={"latitude": 17.3850, "longitude": 78.4867},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["available"])
        self.assertEqual(data["reason"], "OUTSIDE_SERVICE_AREA")

    def test_scenario_5_inside_inactive_hub(self):
        p1, p2 = self._with_db()
        with p1, p2:
            # Exact coordinates of hub-inactive (is_active = False)
            resp = self.client.get(
                "/api/v1/customer/flash-help/availability",
                params={"latitude": 17.4849, "longitude": 78.4138},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["available"])
        self.assertIsNone(data["hub"])

    def test_scenario_6_multiple_active_hubs_selects_closest_eligible_hub(self):
        # Add a second overlapping active hub near hub-500 (closer to customer)
        self.db.tables["flash_help_hubs"].append({
            "id": "hub-overlap",
            "building_name": "Closer Towers",
            "address": "Madinaguda West",
            "latitude": 17.4945,
            "longitude": 78.348064,
            "radius_meters": 1000,
            "configured_female_partner_count": 1,
            "is_active": True,
        })
        self.db.tables["flash_help_hub_services"].append({
            "id": "map-overlap",
            "hub_id": "hub-overlap",
            "category_id": "cat-fh",
            "service_id": "svc-fh-iron",
            "is_active": True,
        })
        p1, p2 = self._with_db()
        with p1, p2:
            # 17.4943 is ~22m from hub-overlap and ~230m from hub-500 (both cover!)
            resp = self.client.get(
                "/api/v1/customer/flash-help/availability",
                params={"latitude": 17.4943, "longitude": 78.348064},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["available"])
        self.assertEqual(data["hub"]["id"], "hub-overlap")
        self.assertEqual(data["mapped_service_ids"], ["svc-fh-iron"])
        self.assertEqual(len(data["eligible_hubs"]), 2)

    def test_scenario_10_booking_rejected_when_outside_service_area(self):
        p1, p2 = self._with_db()
        with p1, p2:
            resp = self.client.post(
                "/api/v1/customer/bookings/create",
                json={
                    "customer_name": "Test User",
                    "phone_number": "9876543210",
                    "full_address": "Far Away - 500001",
                    "latitude": 17.3850,
                    "longitude": 78.4867,
                    "services": [
                        {
                            "id": "svc-fh-60",
                            "title": "FlashHelp - 60 Mins",
                            "duration": "60",
                            "price": "₹1",  # tampered client price
                            "quantity": 1,
                        }
                    ],
                    "booking_date": "2026-12-13",
                    "booking_time": "10:00 am",
                    "total_amount": 1.0,
                    "payment_status": "pending",
                    "payment_method": "razorpay",
                    "flash_help_hub_id": "hub-500",
                    "booking_type": "FLASH_HELP",
                },
            )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(len(self.db.tables["bookings"]), 0)

    def test_booking_rejected_even_if_client_omits_flash_help_hub_id(self):
        p1, p2 = self._with_db()
        with p1, p2:
            resp = self.client.post(
                "/api/v1/customer/bookings/create",
                json={
                    "customer_name": "Test User",
                    "phone_number": "9876543210",
                    "full_address": "Far Away - 500001",
                    "latitude": 17.3850,
                    "longitude": 78.4867,
                    "services": [
                        {
                            "id": "svc-fh-60",
                            "title": "FlashHelp - 60 Mins",
                            "duration": "60",
                            "price": "₹150",
                            "quantity": 1,
                        }
                    ],
                    "booking_date": "2026-12-13",
                    "booking_time": "10:00 am",
                    "total_amount": 150.0,
                },
            )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(len(self.db.tables["bookings"]), 0)

    def test_booking_rejected_for_inactive_hub_and_unmapped_service(self):
        p1, p2 = self._with_db()
        with p1, p2:
            # Inactive hub
            r_inactive = self.client.post(
                "/api/v1/customer/bookings/create",
                json={
                    "customer_name": "Test User",
                    "phone_number": "9876543210",
                    "full_address": "Kukatpally - 500072",
                    "latitude": 17.4849,
                    "longitude": 78.4138,
                    "services": [{"id": "svc-fh-60", "quantity": 1}],
                    "booking_date": "2026-12-13",
                    "booking_time": "10:00 am",
                    "total_amount": 150.0,
                    "flash_help_hub_id": "hub-inactive",
                },
            )
            self.assertEqual(r_inactive.status_code, 400)

            # Unmapped service for hub-500 (svc-fh-iron is only on hub-1000)
            r_unmapped = self.client.post(
                "/api/v1/customer/bookings/create",
                json={
                    "customer_name": "Test User",
                    "phone_number": "9876543210",
                    "full_address": "Madinaguda - 500049",
                    "latitude": 17.4923,
                    "longitude": 78.3481,
                    "services": [{"id": "svc-fh-iron", "quantity": 1}],
                    "booking_date": "2026-12-13",
                    "booking_time": "10:00 am",
                    "total_amount": 120.0,
                    "flash_help_hub_id": "hub-500",
                },
            )
            self.assertEqual(r_unmapped.status_code, 400)

    def test_scenario_11_complete_flash_help_booking_uses_trusted_pricing_and_duration(self):
        p1, p2 = self._with_db()
        with p1, p2:
            # Tampered client price/total (₹1) should be overridden by trusted DB price (₹300 + 10% tax = ₹330)
            resp = self.client.post(
                "/api/v1/customer/bookings/create",
                json={
                    "customer_name": "Test User",
                    "phone_number": "9876543210",
                    "full_address": "Madinaguda - 500049",
                    "latitude": 17.4923,
                    "longitude": 78.3481,
                    "services": [
                        {
                            "id": "svc-fh-120",
                            "title": "Tampered Title",
                            "duration": "1",
                            "price": "₹1",
                            "quantity": 1,
                        }
                    ],
                    "booking_date": "2026-12-13",
                    "booking_time": "10:00 am",
                    "total_amount": 1.0,
                    "payment_status": "pending",
                    "payment_method": "razorpay",
                    "flash_help_hub_id": "hub-500",
                    "booking_type": "FLASH_HELP",
                },
            )
        self.assertEqual(resp.status_code, 200)
        created = resp.json()["data"]
        self.assertEqual(created["total_amount"], 330.0)
        self.assertEqual(created["hub_name"], "Srikara Residency")
        self.assertEqual(created["services"][0]["title"], "FlashHelp - 120 Mins")
        self.assertEqual(created["services"][0]["duration"], "120")
        self.assertEqual(created["services"][0]["price"], "₹300")
        self.assertTrue(created["services"][0]["is_flash_help"])
        self.assertEqual(created["services"][0]["flash_help_hub_id"], "hub-500")

    def test_booking_populates_flash_help_columns_when_migrated(self):
        self.db.bookings_has_flash_help_columns = True
        p1, p2 = self._with_db()
        with p1, p2:
            resp = self.client.post(
                "/api/v1/customer/bookings/create",
                json={
                    "customer_name": "Test User",
                    "phone_number": "9876543210",
                    "full_address": "Madinaguda - 500049",
                    "latitude": 17.4923,
                    "longitude": 78.3481,
                    "services": [{"id": "svc-fh-60", "quantity": 1}],
                    "booking_date": "2026-12-13",
                    "booking_time": "10:00 am",
                    "total_amount": 150.0,
                    "payment_status": "pending",
                    "flash_help_hub_id": "hub-500",
                    "booking_type": "FLASH_HELP",
                },
            )
        self.assertEqual(resp.status_code, 200)
        created = resp.json()["data"]
        self.assertEqual(created["flash_help_hub_id"], "hub-500")
        self.assertEqual(created["booking_type"], "FLASH_HELP")

    def test_scenario_12_regular_service_booking_unchanged(self):
        p1, p2 = self._with_db()
        with p1, p2:
            resp = self.client.post(
                "/api/v1/customer/bookings/create",
                json={
                    "customer_name": "Test User",
                    "phone_number": "9876543210",
                    "full_address": "Pragathi Nagar - 500090",
                    "services": [
                        {
                            "id": "svc-reg-kitchen",
                            "title": "Kitchen Deep Cleaning",
                            "duration": "2 hrs",
                            "price": "₹999",
                            "quantity": 1,
                        }
                    ],
                    "booking_date": "2026-12-13",
                    "booking_time": "11:00 am",
                    "total_amount": 999.0,
                    "payment_status": "pending",
                    "payment_method": "razorpay",
                },
            )
        self.assertEqual(resp.status_code, 200)
        created = resp.json()["data"]
        self.assertEqual(created["total_amount"], 999.0)
        self.assertEqual(created["services"][0]["id"], "svc-reg-kitchen")
        self.assertNotIn("flash_help_hub_id", created)

    def test_scenario_13_admin_changes_reflected_dynamically(self):
        p1, p2 = self._with_db()
        with p1, p2:
            # 1. Expand hub-500 radius to 1000m -> previously outside point (750m) becomes available
            self.db.tables["flash_help_hubs"][0]["radius_meters"] = 1000
            r1 = self.client.get(
                "/api/v1/customer/flash-help/availability",
                params={"latitude": 17.4990, "longitude": 78.348064},
            )
            self.assertTrue(r1.json()["available"])

            # 2. Disable svc-fh-120 mapping on hub-500 -> removed from mapped services immediately
            for m in self.db.tables["flash_help_hub_services"]:
                if m["id"] == "map-2":
                    m["is_active"] = False
            r2 = self.client.get(
                "/api/v1/customer/flash-help/availability",
                params={"latitude": 17.4990, "longitude": 78.348064},
            )
            self.assertEqual(r2.json()["mapped_service_ids"], ["svc-fh-60"])

            # 3. Deactivate hub-500 -> unavailable immediately
            self.db.tables["flash_help_hubs"][0]["is_active"] = False
            r3 = self.client.get(
                "/api/v1/customer/flash-help/availability",
                params={"latitude": 17.4923, "longitude": 78.3481},
            )
            self.assertFalse(r3.json()["available"])

    def test_capacity_check_and_backend_error_returns_503(self):
        self.db.tables["bookings"].append({
            "id": "b-1",
            "booking_date": "2026-12-13",
            "booking_time": "10:00 am",
            "hub_name": "Srikara Residency",
            "work_status": "CONFIRMED",
        })
        p1, p2 = self._with_db()
        with p1, p2:
            cap = self.client.get(
                "/api/v1/customer/flash-help/capacity-check",
                params={"booking_date": "2026-12-13", "hub_id": "hub-500"},
            )
            self.assertEqual(cap.status_code, 200)
            self.assertEqual(cap.json()["data"]["staff_count"], 2)
            self.assertEqual(cap.json()["data"]["booked_slots"], {"10:00 am": 1})

        with patch(
            "App.Routers.flash_help.get_supabase_client",
            side_effect=RuntimeError("DB unreachable"),
        ):
            err_resp = self.client.get(
                "/api/v1/customer/flash-help/availability",
                params={"latitude": 17.4923, "longitude": 78.3481},
            )
            self.assertEqual(err_resp.status_code, 503)


if __name__ == "__main__":
    unittest.main()
