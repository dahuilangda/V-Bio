from __future__ import annotations

import json
import logging
import unittest
from typing import Any, Dict, List
from unittest import mock

from management_api.copilot_model import (
    DEFAULT_INPUT_TOKENS,
    DEFAULT_OUTPUT_TOKENS,
    ModelChannel,
    ModelLimits,
    ModelServiceError,
    estimate_tokens,
    render_transcript,
    transcript_tokens,
)

SCHEMA = {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]}
ROUND = json.dumps({"message": "hi", "questions": [], "operations": []})


class _Response:
    def __init__(self, *, ok: bool = True, status: int = 200, payload: Dict[str, Any] | None = None, text: str = "") -> None:
        self.ok = ok
        self.status_code = status
        self._payload = payload or {}
        self.text = text

    def json(self) -> Dict[str, Any]:
        return self._payload


def tool_call_response(arguments: str, finish: str = "tool_calls") -> _Response:
    return _Response(payload={"choices": [{"finish_reason": finish, "message": {"content": None, "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "submit_plan", "arguments": arguments}}]}}], "usage": {"total_tokens": 42}})


class _Session:
    def __init__(self, responses: List[_Response]) -> None:
        self.responses = list(responses)
        self.posts: List[Dict[str, Any]] = []

    def post(self, url: str, **kwargs: Any) -> _Response:
        self.posts.append({"url": url, **kwargs})
        return self.responses.pop(0)


def channel(session: Any, limits: ModelLimits | None = None) -> ModelChannel:
    return ModelChannel(api_url="https://model.invalid/v1/chat/completions", api_key="k", model="m", timeout_seconds=5,
                        session=session, logger=logging.getLogger("copilot-model-test"), limits=limits)


class TranscriptTests(unittest.TestCase):
    def test_system_prompt_stays_first_and_each_round_is_a_call_answered_by_the_harness(self) -> None:
        rendered = render_transcript([
            {"role": "system", "content": "protocol"},
            {"role": "system", "content": "context"},
            {"role": "user", "content": "alice: plan"},
            {"role": "assistant", "content": ROUND},
            {"role": "system", "content": "rejected: fix id"},
        ])
        self.assertEqual([message["role"] for message in rendered], ["system", "user", "assistant", "tool"])
        self.assertEqual(rendered[0]["content"], "protocol\n\ncontext")
        call = rendered[2]["tool_calls"][0]
        self.assertEqual((call["function"]["name"], call["function"]["arguments"]), ("submit_plan", ROUND))
        self.assertEqual(rendered[3], {"role": "tool", "tool_call_id": call["id"], "content": "rejected: fix id"})

    def test_notes_for_one_round_are_answered_together_and_a_note_without_a_submission_gets_an_empty_call(self) -> None:
        rendered = render_transcript([
            {"role": "system", "content": "protocol"},
            {"role": "user", "content": "alice: plan"},
            {"role": "system", "content": "your previous response was empty"},
        ])
        self.assertEqual([message["role"] for message in rendered], ["system", "user", "assistant", "tool"])
        self.assertEqual(rendered[2]["tool_calls"][0]["function"]["arguments"], "")
        self.assertEqual(rendered[3]["content"], "your previous response was empty")
        stacked = render_transcript([
            {"role": "system", "content": "protocol"}, {"role": "user", "content": "u"},
            {"role": "assistant", "content": ROUND}, {"role": "system", "content": "first"}, {"role": "system", "content": "second"},
        ])
        self.assertEqual(stacked[3]["content"], "first\n\nsecond")

    def test_a_submission_without_a_note_is_closed_before_the_turn_ends(self) -> None:
        rendered = render_transcript([{"role": "system", "content": "p"}, {"role": "user", "content": "u"}, {"role": "assistant", "content": ROUND}])
        self.assertEqual(rendered[-1], {"role": "tool", "tool_call_id": rendered[2]["tool_calls"][0]["id"], "content": "Continue."})

    def test_images_travel_as_content_parts_next_to_the_text(self) -> None:
        rendered = render_transcript([
            {"role": "system", "content": "p"},
            {"role": "user", "content": "alice: what is on this gel?", "images": ["data:image/png;base64,AAAA"]},
        ])
        self.assertEqual(rendered[1]["content"], [
            {"type": "text", "text": "alice: what is on this gel?"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        ])

    def test_empty_messages_are_dropped(self) -> None:
        rendered = render_transcript([{"role": "system", "content": " "}, {"role": "assistant", "content": ""}, {"role": "user", "content": "u"}])
        self.assertEqual(rendered, [{"role": "user", "content": "u"}])


class ChannelTests(unittest.TestCase):
    def test_a_round_is_one_forced_tool_call_and_its_arguments_are_the_submission(self) -> None:
        session = _Session([tool_call_response(ROUND)])
        reply = channel(session).submit([{"role": "user", "content": "plan"}], SCHEMA)
        self.assertEqual((reply.text, reply.usage), (ROUND, {"total_tokens": 42}))
        body = session.posts[0]["json"]
        self.assertEqual(body["tools"], [{"type": "function", "function": {
            "name": "submit_plan", "description": "Submit one planning round.", "parameters": SCHEMA}}])
        self.assertEqual(body["tool_choice"], {"type": "function", "function": {"name": "submit_plan"}})
        self.assertEqual((body["max_tokens"], body["temperature"]), (DEFAULT_OUTPUT_TOKENS, 0))
        self.assertNotIn("response_format", body)
        self.assertEqual(session.posts[0]["headers"]["Authorization"], "Bearer k")

    def test_a_plain_answer_is_read_when_the_model_skips_the_tool_call(self) -> None:
        reply = channel(_Session([_Response(payload={"choices": [{"finish_reason": "stop", "message": {"content": ROUND}}]})])).submit(
            [{"role": "user", "content": "plan"}], SCHEMA)
        self.assertEqual(reply.text, ROUND)

    def test_truncated_and_empty_outputs_are_output_errors(self) -> None:
        with self.assertRaisesRegex(Exception, "truncated by token limit"):
            channel(_Session([tool_call_response('{"message": "cut', finish="length")])).submit([{"role": "user", "content": "p"}], SCHEMA)
        with self.assertRaisesRegex(Exception, "empty structured response"):
            channel(_Session([tool_call_response("   ")])).submit([{"role": "user", "content": "p"}], SCHEMA)

    def test_a_refusal_is_reported_at_once_and_a_busy_endpoint_is_retried(self) -> None:
        session = _Session([_Response(ok=False, status=400, text="bad request")])
        with self.assertRaisesRegex(ModelServiceError, "HTTP 400"):
            channel(session).submit([{"role": "user", "content": "p"}], SCHEMA)
        self.assertEqual(len(session.posts), 1)

        session = _Session([_Response(ok=False, status=503), _Response(ok=False, status=429), tool_call_response(ROUND), tool_call_response(ROUND)])
        with mock.patch("management_api.copilot_model.time.sleep") as sleep:
            reply = channel(session).submit([{"role": "user", "content": "p"}], SCHEMA)
        self.assertEqual(reply.text, ROUND)
        self.assertEqual(len(session.posts), 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1.0, 2.0])

    def test_an_exhausted_endpoint_is_a_service_error(self) -> None:
        session = _Session([_Response(ok=False, status=502)] * 3)
        with mock.patch("management_api.copilot_model.time.sleep"), self.assertRaisesRegex(ModelServiceError, "HTTP 502"):
            channel(session).submit([{"role": "user", "content": "p"}], SCHEMA)
        self.assertEqual(len(session.posts), 3)

    def test_the_context_is_checked_against_the_model_limit_before_sending(self) -> None:
        limits = ModelLimits(input_tokens=2_000, output_tokens=500)
        self.assertEqual(limits.context_tokens, 1125)
        with self.assertRaisesRegex(ValueError, "tokens"):
            channel(_Session([]), limits).submit([{"role": "user", "content": "x" * 6_000}], SCHEMA)
        self.assertEqual(channel(_Session([]), limits).limits, limits)

    def test_tool_schema_counts_against_the_input_limit(self):
        model = channel(_Session([]), ModelLimits(input_tokens=2000, output_tokens=500))
        with self.assertRaisesRegex(ValueError, "tokens"):
            model.submit([{"role": "user", "content": "check"}], {"description": "描述" * 1500})

    def test_complete_requests_plain_text(self) -> None:
        session = _Session([_Response(payload={"choices": [{"finish_reason": "stop", "message": {"content": "full answer"}}]})])
        reply = channel(session).complete([{"role": "system", "content": "s"}, {"role": "user", "content": "u", "images": ["data:image/png;base64,AAAA"]}], max_tokens=99)
        self.assertEqual(reply.text, "full answer")
        body = session.posts[0]["json"]
        self.assertEqual((body["response_format"], body["max_tokens"]), ({"type": "text"}, 99))
        self.assertEqual(body["messages"][1]["content"][0], {"type": "text", "text": "u"})

    def test_limits_come_from_the_endpoint_when_it_publishes_them(self) -> None:
        class InfoSession(_Session):
            def get(self, url: str, **kwargs: Any) -> _Response:
                self.info_url = url
                return _Response(payload={"data": [{"model_name": "other", "model_info": {"max_input_tokens": 8}},
                                                   {"model_name": "m", "model_info": {"max_input_tokens": 262_144, "max_output_tokens": 8_192, "supports_vision": False}}]})

        session = InfoSession([])
        model = channel(session)
        self.assertEqual((model.limits.input_tokens, model.limits.vision), (DEFAULT_INPUT_TOKENS, True))
        self.assertEqual(model.refresh_limits(), ModelLimits(input_tokens=262_144, output_tokens=8_192, vision=False))
        self.assertEqual(session.info_url, "https://model.invalid/v1/model/info")
        self.assertEqual(channel(_Session([])).refresh_limits().input_tokens, DEFAULT_INPUT_TOKENS)


class TokenEstimateTests(unittest.TestCase):
    def test_cjk_text_costs_more_tokens_than_ascii_of_the_same_length(self) -> None:
        ascii_tokens = estimate_tokens("a" * 3_500)
        cjk_tokens = estimate_tokens("序" * 3_500)
        self.assertEqual(ascii_tokens, 1_001)
        self.assertGreater(cjk_tokens, ascii_tokens * 2)

    def test_images_count_toward_the_transcript(self) -> None:
        text = [{"role": "user", "content": "u"}]
        image = [{"role": "user", "content": [{"type": "text", "text": "u"}, {"type": "image_url", "image_url": {"url": "data:"}}]}]
        self.assertEqual(transcript_tokens(image) - transcript_tokens(text), 1_500)


if __name__ == "__main__":
    unittest.main()
