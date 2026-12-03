import time

from fastapi.testclient import TestClient

from vbhub.api import create_app
from vbhub.config import Settings
from vbhub.drivers import VirtualDriver
from vbhub.store import Store


def make(token=None):
    s = Settings(driver="virtual", min_interval=0.01, token=token, plugins=[])
    d = VirtualDriver(echo=False)
    return TestClient(create_app(s, driver=d, store=Store(":memory:"))), d


def test_send_status_history():
    client, d = make()
    with client:
        r = client.post("/message", json={"text": "Hello from the API", "priority": "high"})
        assert r.status_code == 200 and "HELLO" in r.json()["preview"]
        time.sleep(0.2)
        st = client.get("/status").json()
        assert st["current"]["source"] == "api"
        assert len(client.get("/history").json()) == 1
        assert d.writes


def test_validation_and_auth():
    client, _ = make(token="s3cret")
    with client:
        assert client.post("/message", json={"text": "x"}).status_code == 401
        h = {"Authorization": "Bearer s3cret"}
        assert client.post("/message", json={}, headers=h).status_code == 422
        assert client.post("/message", json={"text": "a", "lines": ["b"]}, headers=h).status_code == 422
        assert client.post("/preview", json={"lines": ["OK"]}, headers=h).status_code == 200
        assert client.get("/health").status_code == 200
