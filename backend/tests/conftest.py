import socket
from urllib.parse import urlsplit

import pytest


@pytest.fixture(autouse=True)
def isolate_brokers(monkeypatch):
    def blocked(*args, **kwargs):
        raise RuntimeError("unit tests must not reach the production broker")

    from backend.core import celery_app as celery_module
    from redis.connection import Connection

    from backend.scheduling import fair_queue
    from backend.tests.fake_redis import FakeRedis

    monkeypatch.setattr(celery_module.celery_app, "send_task", blocked)
    monkeypatch.setattr(celery_module.celery_app.control, "revoke", blocked)
    monkeypatch.setattr(Connection, "connect", blocked)
    monkeypatch.setattr(fair_queue, "get_redis_client", FakeRedis)


@pytest.fixture(autouse=True)
def isolate_esm3(monkeypatch):
    from backend.core import config

    endpoint = urlsplit(config.ESM3_SERVER_URL)
    port = endpoint.port or (443 if endpoint.scheme == "https" else 80)
    connect = socket.socket.connect

    def guarded(self, address):
        if isinstance(address, tuple) and address[1] == port:
            raise RuntimeError("unit tests must not reach the ESM3 service")
        return connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)


@pytest.fixture(autouse=True)
def isolate_storage(monkeypatch, tmp_path_factory):
    from backend.core import config

    root = tmp_path_factory.mktemp("storage")
    monkeypatch.setattr(config, "RESULTS_BASE_DIR", str(root / "results"))
    monkeypatch.setattr(config, "EXPORTS_BASE_DIR", str(root / "results" / "exports"))
    monkeypatch.setattr(config, "WORKER_SHARED_TMP_ROOT", "")
    monkeypatch.setattr(config, "VBIO_ASSET_DIR", str(root / "assets"))
    monkeypatch.setattr(config, "VBIO_RUNS_DIR", str(root / "runs"))
    monkeypatch.setattr(config, "VBIO_STATE_DIR", "")
