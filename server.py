import argparse
import csv
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


FAULT_MODES = {
    "valid",
    "t1a_http_500", "t1a_missing_marker", "t1a_wrong_marker",
    "t1b_http_500", "t1b_missing_marker", "t1b_wrong_marker",
    "t1c_http_500", "t1c_missing_marker", "t1c_wrong_marker",
    "t2a_login_500", "t2a_missing_token", "t2a_wrong_username",
    "t2b_create_500", "t2b_missing_order_id", "t2b_wrong_order_id",
    "t2c_search_500", "t2c_missing_product_id", "t2c_wrong_product_id",
}


class StudyState:
    def __init__(self, data_dir, mode="valid", trace_file=None):
        self.lock = threading.RLock()
        self.data_dir = Path(data_dir)
        self.trace_file = Path(trace_file) if trace_file else None
        self.users = self._load_users()
        self.reset(mode)

    def _load_users(self):
        with (self.data_dir / "users.csv").open(newline="", encoding="utf-8") as handle:
            return {row["username"]: row["password"] for row in csv.DictReader(handle)}

    def reset(self, mode="valid"):
        if mode not in FAULT_MODES:
            raise ValueError(f"Unknown mode: {mode}")
        with self.lock:
            self.mode = mode
            self.sequence = 0
            self.tokens = {}
            self.orders = {}
            self.products = {}
            self.traces = []
            if self.trace_file:
                self.trace_file.parent.mkdir(parents=True, exist_ok=True)
                self.trace_file.write_text("", encoding="utf-8")

    def next_id(self, prefix):
        with self.lock:
            self.sequence += 1
            return f"{prefix}-{self.sequence:06d}"

    def record(self, trace):
        with self.lock:
            self.traces.append(trace)
            if self.trace_file:
                with self.trace_file.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(trace, separators=(",", ":")) + "\n")


class StudyServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, state):
        super().__init__(address, StudyHandler)
        self.state = state


class StudyHandler(BaseHTTPRequestHandler):
    server_version = "JMeterStudyMock/1.0"

    def log_message(self, format, *args):
        return

    def send_json(self, status, payload):
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            value = json.loads(self.rfile.read(length) or b"{}")
            return value if isinstance(value, dict) else None
        except (ValueError, json.JSONDecodeError):
            return None

    def trace(self, parsed, request_body, status, response_body, bindings=None):
        safe_body = request_body
        if parsed.path == "/api/login" and isinstance(request_body, dict):
            safe_body = {
                "username": request_body.get("username"),
                "passwordProvided": bool(request_body.get("password")),
            }
        trace = {
            "traceId": self.server.state.next_id("TRACE"),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "method": self.command,
            "path": parsed.path,
            "query": {key: values for key, values in sorted(parse_qs(parsed.query).items())},
            "headers": {
                key: self.headers.get(key)
                for key in ("Accept", "Content-Type", "Authorization")
                if self.headers.get(key) is not None
            },
            "requestBody": safe_body,
            "responseMode": self.server.state.mode,
            "status": status,
            "responseBody": response_body,
            "bindings": bindings or {},
        }
        self.server.state.record(trace)

    def api_response(self, parsed, request_body=None):
        path = parsed.path
        query = parse_qs(parsed.query)
        mode = self.server.state.mode
        state = self.server.state

        if self.command == "GET" and path == "/api/products" and query.get("category") == ["books"]:
            if mode == "t1a_http_500":
                return 500, {"error": "seeded failure"}, {}
            category = "music" if mode == "t1a_wrong_marker" else "books"
            body = {"items": [{"productId": "B-101"}]}
            if mode != "t1a_missing_marker":
                body["category"] = category
            return 200, body, {}

        if self.command == "GET" and path == "/api/customers" and query.get("region") == ["west"]:
            if mode == "t1b_http_500":
                return 500, {"error": "seeded failure"}, {}
            region = "east" if mode == "t1b_wrong_marker" else "west"
            body = {"customers": [{"customerId": "C-101"}]}
            if mode != "t1b_missing_marker":
                body["region"] = region
            return 200, body, {}

        if self.command == "GET" and path == "/api/orders" and query.get("status") == ["open"]:
            if mode == "t1c_http_500":
                return 500, {"error": "seeded failure"}, {}
            order_status = "closed" if mode == "t1c_wrong_marker" else "open"
            body = {"orders": [{"orderId": "O-101"}]}
            if mode != "t1c_missing_marker":
                body["status"] = order_status
            return 200, body, {}

        if self.command == "POST" and path == "/api/login":
            if mode == "t2a_login_500":
                return 500, {"error": "seeded failure"}, {}
            if not request_body or state.users.get(request_body.get("username")) != request_body.get("password"):
                return 401, {"error": "invalid credentials"}, {}
            username = request_body["username"]
            if mode == "t2a_missing_token":
                return 200, {"username": username}, {"username": username}
            token = state.next_id("TOKEN")
            with state.lock:
                state.tokens[token] = username
            return 200, {"token": token}, {"token": token, "username": username}

        if self.command == "GET" and path == "/api/profile":
            authorization = self.headers.get("Authorization", "")
            token = authorization[7:] if authorization.startswith("Bearer ") else ""
            with state.lock:
                username = state.tokens.get(token)
            if not username:
                return 401, {"error": "invalid token"}, {"token": token}
            returned = f"wrong-{username}" if mode == "t2a_wrong_username" else username
            return 200, {"username": returned}, {"token": token, "username": username}

        if self.command == "POST" and path == "/api/orders":
            if mode == "t2b_create_500":
                return 500, {"error": "seeded failure"}, {}
            if not request_body or not request_body.get("account_id") or not request_body.get("item_id"):
                return 400, {"error": "account_id and item_id are required"}, {}
            if mode == "t2b_missing_order_id":
                return 201, {"created": True}, dict(request_body)
            order_id = state.next_id("ORDER")
            order = {"orderId": order_id, "account_id": request_body["account_id"], "item_id": request_body["item_id"]}
            with state.lock:
                state.orders[order_id] = order
            return 201, order, order

        if self.command == "GET" and path.startswith("/api/orders/"):
            order_id = path.removeprefix("/api/orders/")
            with state.lock:
                order = state.orders.get(order_id)
            if not order:
                return 404, {"error": "order not found"}, {"orderId": order_id}
            body = dict(order)
            if mode == "t2b_wrong_order_id":
                body["orderId"] = f"wrong-{order_id}"
            return 200, body, order

        if self.command == "GET" and path == "/api/search" and query.get("q"):
            if mode == "t2c_search_500":
                return 500, {"error": "seeded failure"}, {}
            search_query = query["q"][0]
            if mode == "t2c_missing_product_id":
                return 200, {"query": search_query, "results": [{}]}, {"query": search_query}
            product_id = state.next_id("PRODUCT")
            with state.lock:
                state.products[product_id] = search_query
            body = {"query": search_query, "results": [{"productId": product_id}]}
            return 200, body, {"query": search_query, "productId": product_id}

        if self.command == "GET" and path.startswith("/api/products/"):
            product_id = path.removeprefix("/api/products/")
            with state.lock:
                search_query = state.products.get(product_id)
            if not search_query:
                return 404, {"error": "product not found"}, {"productId": product_id}
            returned = f"wrong-{product_id}" if mode == "t2c_wrong_product_id" else product_id
            return 200, {"productId": returned, "query": search_query}, {"productId": product_id, "query": search_query}

        return 404, {"error": "not found"}, {}

    def handle_api(self, parsed, request_body=None):
        status, payload, bindings = self.api_response(parsed, request_body)
        self.trace(parsed, request_body, status, payload, bindings)
        self.send_json(status, payload)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self.send_json(200, {"status": "ok", "mode": self.server.state.mode})
        elif parsed.path == "/__admin/traces":
            with self.server.state.lock:
                traces = list(self.server.state.traces)
            self.send_json(200, {"count": len(traces), "traces": traces})
        elif parsed.path.startswith("/api/"):
            self.handle_api(parsed)
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        body = self.read_json()
        if body is None:
            self.send_json(400, {"error": "JSON object required"})
            return
        if parsed.path == "/__admin/reset":
            try:
                self.server.state.reset(body.get("mode", "valid"))
                self.send_json(200, {"status": "reset", "mode": self.server.state.mode})
            except ValueError as error:
                self.send_json(400, {"error": str(error), "allowedModes": sorted(FAULT_MODES)})
        elif parsed.path.startswith("/api/"):
            self.handle_api(parsed, body)
        else:
            self.send_json(404, {"error": "not found"})


def create_server(host="127.0.0.1", port=8080, mode="valid", data_dir=None, trace_file=None):
    default_data = Path(__file__).resolve().parents[1] / "test-data"
    state = StudyState(data_dir or default_data, mode, trace_file)
    return StudyServer((host, port), state)


def main():
    parser = argparse.ArgumentParser(description="Local API for the JMeter Agent practitioner study")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--mode", choices=sorted(FAULT_MODES), default="valid")
    parser.add_argument("--data-dir")
    parser.add_argument("--trace-file")
    args = parser.parse_args()
    server = create_server(args.host, args.port, args.mode, args.data_dir, args.trace_file)
    print(f"JMeter study API listening on http://{args.host}:{server.server_port} in {args.mode} mode", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
