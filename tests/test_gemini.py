import json
import unittest

import requests

from expense_pipeline.gemini import FatalApiError, GeminiClient, RateLimiter, TemporaryApiError


class Response:
    def __init__(self, status, text="", answer=None):
        self.status_code, self.text, self.headers = status, text, {}
        self.answer = answer

    def json(self):
        return {"candidates": [{"content": {"parts": [{"text": self.answer}]}}]}


class Session:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)

    def post(self, *args, **kwargs):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


OK = Response(200, answer=json.dumps({"a": 1}))


class GeminiTest(unittest.TestCase):
    def ask(self, *outcomes, attempts=4):
        self.sleeps = []
        client = GeminiClient("key", "model", rpm=1e9, max_attempts=attempts,
                              session=Session(*outcomes), sleep=self.sleeps.append,
                              log=lambda message: None)
        return client.generate_json([], "", {}, lambda facts: facts)

    def test_recovers_from_temporary_errors(self):
        limited = Response(429, '{"retryDelay": "37s"}')
        self.assertEqual({"a": 1}, self.ask(limited, Response(503), requests.Timeout(), OK))
        self.assertGreaterEqual(max(self.sleeps), 37)

    def test_retries_malformed_answer(self):
        self.assertEqual({"a": 1}, self.ask(Response(200, answer="not json"), OK))

    def test_gives_up_after_max_attempts(self):
        with self.assertRaises(TemporaryApiError):
            self.ask(Response(503), Response(503), attempts=2)

    def test_bad_key_is_not_retried(self):
        with self.assertRaises(FatalApiError):
            self.ask(Response(403), OK)

    def test_rate_limiter_spaces_requests(self):
        now = [0.0]
        limiter = RateLimiter(12, clock=lambda: now[0],
                              sleep=lambda s: now.__setitem__(0, now[0] + s))
        for _ in range(13):
            limiter.wait()
        self.assertGreaterEqual(now[0], 60)


if __name__ == "__main__":
    unittest.main()
