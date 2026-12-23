"""Small Gemini REST client with request pacing and retries."""
import json
import random
import re
import time

import requests

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
RETRYABLE = {408, 429, 500, 502, 503, 504}


class FatalApiError(Exception):
    """Configuration problem (bad key, unknown model): retrying cannot help."""


class TemporaryApiError(Exception):
    """The request still failed after all retries."""


class RateLimiter:
    """Spaces requests evenly so that no minute exceeds the allowed number."""

    def __init__(self, rpm, clock=time.monotonic, sleep=time.sleep):
        self.interval = 60.0 / rpm
        self.clock, self.sleep = clock, sleep
        self.next_at = 0.0

    def wait(self):
        delay = self.next_at - self.clock()
        if delay > 0:
            self.sleep(delay)
        self.next_at = self.clock() + self.interval


def server_delay(response):
    """Seconds the server asked us to wait, or None."""
    header = response.headers.get("Retry-After", "")
    if header.isdigit():
        return float(header)
    match = re.search(r'"retryDelay":\s*"([\d.]+)s"', response.text)
    return float(match.group(1)) if match else None


class GeminiClient:
    def __init__(self, api_key, model, rpm=12, max_attempts=6, session=None,
                 sleep=time.sleep, log=print):
        self.model = model
        self.max_attempts = max_attempts
        self.session = session or requests.Session()
        self.headers = {"x-goog-api-key": api_key}
        self.sleep, self.log = sleep, log
        self.limiter = RateLimiter(rpm, sleep=sleep)

    def generate_json(self, parts, system, schema, validate):
        """Return validate(parsed JSON). Malformed answers are retried like outages."""
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": schema,
            },
        }
        problem = "no attempt made"
        for attempt in range(1, self.max_attempts + 1):
            self.limiter.wait()  # retries count against the limit too
            delay = None
            try:
                response = self.session.post(URL.format(model=self.model), json=body,
                                             headers=self.headers, timeout=90)
                if response.status_code == 200:
                    answer = response.json()["candidates"][0]["content"]["parts"]
                    text = "".join(p.get("text", "") for p in answer if not p.get("thought"))
                    return validate(json.loads(text))
                if response.status_code not in RETRYABLE:
                    raise FatalApiError(f"HTTP {response.status_code}: {response.text[:300]}")
                problem = f"HTTP {response.status_code}"
                delay = server_delay(response)
            except requests.RequestException as error:
                problem = type(error).__name__
            except (KeyError, IndexError, TypeError, ValueError) as error:
                problem = f"unusable model answer ({type(error).__name__}: {error})"
            if attempt < self.max_attempts:
                backoff = min(60, 2 ** attempt) + random.random()
                delay = min(120, max(backoff, delay or 0))
                self.log(f"    {problem}; retry {attempt}/{self.max_attempts - 1} in {delay:.0f}s")
                self.sleep(delay)
        raise TemporaryApiError(problem)
