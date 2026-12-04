from __future__ import annotations

import io
import unittest
from types import SimpleNamespace
from unittest import mock

import yaml
from flask import Flask

from backend.routes.prediction import register_prediction_routes

_YAML = yaml.safe_dump({"sequences": [{"protein": {"id": "A", "sequence": "ACDEFGHIK"}}]})


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, int] = {}
        self.expiries: dict[str, int] = {}

    def get(self, key):
        return self.values.get(key)

    def incr(self, key):
        self.values[key] = self.values.get(key, 0) + 1
        return self.values[key]

    def expire(self, key, seconds):
        self.expiries[key] = seconds


def _app(max_daily: int) -> Flask:
    app = Flask(__name__)
    register_prediction_routes(
        app,
        require_api_token=lambda handler: handler,
        logger=mock.Mock(),
        config_module=SimpleNamespace(MSA_SERVER_URL="http://msa", TENANT_MAX_DAILY=max_daily),
        predict_task=mock.Mock(**{"apply_async.return_value": SimpleNamespace(id="task-1")}),
        parse_bool=lambda value, default: default if value is None else str(value).lower() == "true",
        parse_int=lambda value, default: default if value is None else int(value),
        infer_use_msa_server_from_yaml_text=lambda _text: True,
        extract_template_meta_from_yaml=lambda _source: {},
        normalize_chain_id_list=lambda _value: [],
        select_queue_for_capability=lambda capability, priority: {"online": True, "queue": f"cap.{capability}.{priority}"},
        capability_from_prediction_backend=lambda _backend: "protenix",
    )
    return app


def _post(app: Flask, token: str = "runtime-token", submitter: str = "", **fields):
    data = {"backend": "protenix", "workflow": "prediction", "yaml_file": (io.BytesIO(_YAML.encode()), "input.yaml")}
    data.update(fields)
    headers = {"X-API-Token": token}
    if submitter:
        headers["X-VBio-Submitter"] = submitter
    return app.test_client().post("/predict", data=data, content_type="multipart/form-data", headers=headers)


class DailyQuotaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.redis = FakeRedis()
        patcher = mock.patch("gpu_manager.get_redis_client", return_value=self.redis)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = _app(max_daily=2)

    def test_each_signed_in_user_has_their_own_quota(self) -> None:
        for _ in range(2):
            self.assertEqual(_post(self.app, submitter="user-a").status_code, 202)
        fourth = _post(self.app, submitter="user-a")
        self.assertEqual(fourth.status_code, 429)
        self.assertIn("Daily quota exhausted (2/2)", fourth.get_json()["error"])
        self.assertEqual(_post(self.app, submitter="user-b").status_code, 202, "another user's quota is untouched")

    def test_the_quota_is_stored_under_the_user_not_the_shared_credential(self) -> None:
        _post(self.app, submitter="user-a")
        self.assertEqual([key.rsplit(":", 1)[0] for key in self.redis.values], ["vbio:quota:daily:user-user-a"])
        self.assertEqual(list(self.redis.expiries.values()), [86400])

    def test_a_direct_caller_is_keyed_by_its_token(self) -> None:
        self.assertEqual(_post(self.app, token="token-one").status_code, 202)
        self.assertEqual(_post(self.app, token="token-one").status_code, 202)
        self.assertEqual(_post(self.app, token="token-one").status_code, 429)
        self.assertEqual(_post(self.app, token="token-two").status_code, 202)
        self.assertNotIn("token-one", "".join(self.redis.values), "the secret never becomes a Redis key")

    def test_a_malformed_submitter_is_refused_before_dispatch(self) -> None:
        response = _post(self.app, submitter="user a:with spaces")
        self.assertEqual((response.status_code, response.get_json()), (400, {"error": "Invalid X-VBio-Submitter header."}))
        self.assertEqual(self.redis.values, {})

    def test_a_disabled_quota_never_touches_redis(self) -> None:
        app = _app(max_daily=0)
        for _ in range(3):
            self.assertEqual(_post(app, submitter="user-a").status_code, 202)
        self.assertEqual(self.redis.values, {})


if __name__ == "__main__":
    unittest.main()
