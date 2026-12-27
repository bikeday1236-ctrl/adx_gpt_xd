import unittest

from editor import provider


class LimitMessages(unittest.TestCase):
    def test_limit_classes(self):
        for data, expected in [
            ("rate limit on tokens per min (TPM): Limit 30,000, Used 20", "TPM"),
            ("requests per minute", "RPM"),
            ("requests per day", "RPD"),
            ("unknown", "не уточнил"),
            ("insufficient_quota", "квот"),
        ]:
            result = str(provider.failure(data + " SECRET", 429))
            self.assertIn(expected, result)
            self.assertNotIn("SECRET", result)
        self.assertIn("30000", str(provider.failure("tokens per minute: limit 30,000", 429)))
        self.assertIn("128000", str(provider.failure("maximum context length is 128000 tokens", 400)))

    def test_only_known_counters(self):
        self.assertEqual(provider.retry_delay({"Retry-After": "SECRET"}), "")
        self.assertIn("21 с", provider.retry_delay({"Retry-After": "21"}))
        result = provider.output_stop(
            "length",
            {
                "prompt_tokens": "SECRET",
                "completion_tokens": 8192,
                "completion_tokens_details": {"reasoning_tokens": 8000},
            },
        )
        self.assertIn("8192", result)
        self.assertIn("8000", result)
        self.assertNotIn("SECRET", result)
