import json
import threading
import unittest
import urllib.error
import urllib.request

from server import FAULT_MODES, create_server


class StudyServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = create_server(port=0)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        status, _ = self.request("POST", "/__admin/reset", {"mode": "valid"})
        self.assertEqual(200, status)

    def request(self, method, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header("Accept", "application/json")
        if body is not None:
            request.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            try:
                return error.code, json.load(error)
            finally:
                error.close()

    def reset(self, mode):
        return self.request("POST", "/__admin/reset", {"mode": mode})

    def test_health_and_tier_1_contracts(self):
        status, body = self.request("GET", "/health")
        self.assertEqual((200, "valid"), (status, body["mode"]))
        cases = [
            ("/api/products?category=books", "category", "books"),
            ("/api/customers?region=west", "region", "west"),
            ("/api/orders?status=open", "status", "open"),
        ]
        for path, key, expected in cases:
            status, body = self.request("GET", path)
            self.assertEqual(200, status)
            self.assertEqual(expected, body[key])

    def test_login_and_profile_correlation(self):
        status, login = self.request("POST", "/api/login", {
            "username": "study_user_01",
            "password": "StudyOnly-A1!",
        })
        self.assertEqual(200, status)
        self.assertTrue(login["token"])
        status, profile = self.request("GET", "/api/profile", headers={
            "Authorization": f"Bearer {login['token']}"
        })
        self.assertEqual(200, status)
        self.assertEqual("study_user_01", profile["username"])
        status, _ = self.request("GET", "/api/profile", headers={"Authorization": "Bearer bad"})
        self.assertEqual(401, status)

    def test_order_create_and_retrieve_correlation(self):
        status, created = self.request("POST", "/api/orders", {
            "account_id": "ACCT-001",
            "item_id": "ITEM-101",
        })
        self.assertEqual(201, status)
        status, retrieved = self.request("GET", f"/api/orders/{created['orderId']}")
        self.assertEqual(200, status)
        self.assertEqual(created, retrieved)

    def test_search_and_product_correlation(self):
        status, search = self.request("GET", "/api/search?q=wireless-keyboard")
        self.assertEqual(200, status)
        product_id = search["results"][0]["productId"]
        status, product = self.request("GET", f"/api/products/{product_id}")
        self.assertEqual(200, status)
        self.assertEqual(product_id, product["productId"])
        self.assertEqual("wireless-keyboard", product["query"])

    def test_trace_capture_and_password_redaction(self):
        self.request("POST", "/api/login", {
            "username": "study_user_01",
            "password": "StudyOnly-A1!",
        })
        status, result = self.request("GET", "/__admin/traces")
        self.assertEqual(200, status)
        self.assertEqual(1, result["count"])
        trace = result["traces"][0]
        self.assertTrue(trace["requestBody"]["passwordProvided"])
        self.assertNotIn("password", trace["requestBody"])
        self.assertEqual("/api/login", trace["path"])

    def test_all_modes_are_accepted_and_unknown_mode_is_rejected(self):
        for mode in FAULT_MODES:
            status, result = self.reset(mode)
            self.assertEqual(200, status, mode)
            self.assertEqual(mode, result["mode"])
        status, _ = self.reset("not-a-mode")
        self.assertEqual(400, status)

    def test_tier_1_fault_modes(self):
        cases = [
            ("t1a_http_500", "/api/products?category=books", 500, "category", None),
            ("t1a_missing_marker", "/api/products?category=books", 200, "category", None),
            ("t1a_wrong_marker", "/api/products?category=books", 200, "category", "music"),
            ("t1b_http_500", "/api/customers?region=west", 500, "region", None),
            ("t1b_missing_marker", "/api/customers?region=west", 200, "region", None),
            ("t1b_wrong_marker", "/api/customers?region=west", 200, "region", "east"),
            ("t1c_http_500", "/api/orders?status=open", 500, "status", None),
            ("t1c_missing_marker", "/api/orders?status=open", 200, "status", None),
            ("t1c_wrong_marker", "/api/orders?status=open", 200, "status", "closed"),
        ]
        for mode, path, expected_status, key, expected_value in cases:
            self.reset(mode)
            status, body = self.request("GET", path)
            self.assertEqual(expected_status, status, mode)
            self.assertEqual(expected_value, body.get(key), mode)

    def test_t2a_fault_modes(self):
        credentials = {"username": "study_user_01", "password": "StudyOnly-A1!"}
        self.reset("t2a_login_500")
        status, _ = self.request("POST", "/api/login", credentials)
        self.assertEqual(500, status)
        self.reset("t2a_missing_token")
        status, body = self.request("POST", "/api/login", credentials)
        self.assertEqual(200, status)
        self.assertNotIn("token", body)
        self.reset("t2a_wrong_username")
        _, login = self.request("POST", "/api/login", credentials)
        status, profile = self.request("GET", "/api/profile", headers={
            "Authorization": f"Bearer {login['token']}"
        })
        self.assertEqual(200, status)
        self.assertNotEqual(credentials["username"], profile["username"])

    def test_t2b_fault_modes(self):
        order = {"account_id": "ACCT-001", "item_id": "ITEM-101"}
        self.reset("t2b_create_500")
        status, _ = self.request("POST", "/api/orders", order)
        self.assertEqual(500, status)
        self.reset("t2b_missing_order_id")
        status, body = self.request("POST", "/api/orders", order)
        self.assertEqual(201, status)
        self.assertNotIn("orderId", body)
        self.reset("t2b_wrong_order_id")
        _, created = self.request("POST", "/api/orders", order)
        status, retrieved = self.request("GET", f"/api/orders/{created['orderId']}")
        self.assertEqual(200, status)
        self.assertNotEqual(created["orderId"], retrieved["orderId"])

    def test_t2c_fault_modes(self):
        self.reset("t2c_search_500")
        status, _ = self.request("GET", "/api/search?q=wireless-keyboard")
        self.assertEqual(500, status)
        self.reset("t2c_missing_product_id")
        status, body = self.request("GET", "/api/search?q=wireless-keyboard")
        self.assertEqual(200, status)
        self.assertNotIn("productId", body["results"][0])
        self.reset("t2c_wrong_product_id")
        _, search = self.request("GET", "/api/search?q=wireless-keyboard")
        product_id = search["results"][0]["productId"]
        status, product = self.request("GET", f"/api/products/{product_id}")
        self.assertEqual(200, status)
        self.assertNotEqual(product_id, product["productId"])


if __name__ == "__main__":
    unittest.main()
