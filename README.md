# JMeter Study Sample Application

This local JSON API implements every URL in the six participant scenarios. It uses only Python's standard library and binds to `127.0.0.1` by default.

## Participant Base URL

Use:

```text
http://127.0.0.1:8080
```

The participant scenarios replace `${BASE_URL}` with that value. The server must remain in `valid` mode during participant authoring and ordinary validation.

## Requirements

- Python 3.9 or newer.
- No package installation or API key.
- Port 8080 available, or use another frozen port consistently.

## Start the App

From the repository root:

```powershell
python study-kit/mock-server/server.py --port 8080 --mode valid --trace-file study-kit/mock-server/run/request-trace.jsonl
```

Confirm readiness:

```powershell
Invoke-RestMethod http://127.0.0.1:8080/health
```

Stop the process with `Ctrl+C` after the session.

## JMeter Configuration

Either place the literal base URL in the scenario or define a JMeter property and use:

```text
${__P(BASE_URL,http://127.0.0.1:8080)}
```

For a non-GUI run:

```powershell
jmeter -n -JBASE_URL=http://127.0.0.1:8080 -t submitted.jmx -l results.jtl -j jmeter.log
```

Freeze one method and apply it identically to every condition.

## Researcher Control Endpoints

Do not reveal these endpoints to participants before they finish the study.

### Reset to Valid Mode

```powershell
Invoke-RestMethod -Method Post -ContentType 'application/json' -Body '{"mode":"valid"}' http://127.0.0.1:8080/__admin/reset
```

Reset clears tokens, orders, search products, in-memory traces, counters, and the configured trace file.

### Read Captured Traces

```powershell
Invoke-RestMethod http://127.0.0.1:8080/__admin/traces
```

Login passwords are not stored in traces. The trace records only the username and whether a password was supplied.

### Select a Seeded Fault

Post one of these modes to `/__admin/reset`:

| Scenario | HTTP fault | Missing-field fault | Wrong-content fault |
|---|---|---|---|
| T1-A | `t1a_http_500` | `t1a_missing_marker` | `t1a_wrong_marker` |
| T1-B | `t1b_http_500` | `t1b_missing_marker` | `t1b_wrong_marker` |
| T1-C | `t1c_http_500` | `t1c_missing_marker` | `t1c_wrong_marker` |
| T2-A | `t2a_login_500` | `t2a_missing_token` | `t2a_wrong_username` |
| T2-B | `t2b_create_500` | `t2b_missing_order_id` | `t2b_wrong_order_id` |
| T2-C | `t2c_search_500` | `t2c_missing_product_id` | `t2c_wrong_product_id` |

Example:

```powershell
Invoke-RestMethod -Method Post -ContentType 'application/json' -Body '{"mode":"t2a_missing_token"}' http://127.0.0.1:8080/__admin/reset
```

Run one fault at a time and reset state before each run.

## Implemented Scenario Endpoints

- `GET /api/products?category=books`
- `GET /api/customers?region=west`
- `GET /api/orders?status=open`
- `POST /api/login`
- `GET /api/profile`
- `POST /api/orders`
- `GET /api/orders/{orderId}`
- `GET /api/search?q={query}`
- `GET /api/products/{productId}`

Authentication tokens, order IDs, and product IDs are generated per run and must be extracted and reused by the JMeter plan.

## Run the Tests

From the repository root:

```powershell
python -m unittest discover -s study-kit/mock-server -p "test_*.py" -v
```

The tests cover valid endpoints, correlation, trace redaction, every seeded fault mode, and invalid control modes.

## Study Safety

- Keep the default loopback binding for participant sessions.
- Do not deploy this mock server to production or expose it to the internet.
- Use only the supplied synthetic CSV data.
- Reset to `valid` mode and verify `/health` before each participant task.
- Archive the server commit/hash, Python version, startup command, and trace file with the study manifest.
