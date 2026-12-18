# Testing

Moved from the root README.

## Testing

Tests are organised into three levels. The test runner is `pytest`; async tests use `pytest-asyncio`.

### Unit Tests (no external services required)

```bash
# Run all unit tests
docker compose exec api pytest tests/unit -v

# Run a specific test module
docker compose exec api pytest tests/unit/test_api_endpoints.py -v
docker compose exec api pytest tests/unit/test_alert_engine.py -v
docker compose exec api pytest tests/unit/test_mqtt_payloads.py -v
docker compose exec api pytest tests/unit/test_mqtt_client.py -v
docker compose exec api pytest tests/unit/test_database.py -v

# Run with coverage
docker compose exec api pytest tests/unit --cov=api --cov-report=term-missing -v
```

### Integration Tests (require running services)

Start the full stack first (`docker compose up -d`), then:

```bash
# Run all integration tests
docker compose exec api pytest tests/integration -v

# Individual suites
docker compose exec api pytest tests/integration/test_mqtt_to_api.py -v
docker compose exec api pytest tests/integration/test_databases_sync.py -v
docker compose exec api pytest tests/integration/test_websocket_stream.py -v
```

Override service hostnames if running tests from outside the container:

```bash
TEST_MQTT_BROKER=localhost \
TEST_POSTGRES_HOST=localhost \
TEST_INFLUXDB_URL=http://localhost:8086 \
pytest tests/integration -v
```

### Acceptance / End-to-End Tests

```bash
docker compose exec api pytest tests/acceptance -v
```

### Run All Tests

```bash
docker compose exec api pytest -v
```

