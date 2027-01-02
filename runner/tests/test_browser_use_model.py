"""The runner itself must be able to check the route without Browser Use installed."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from browser_use_model import _prepare_driver, _validate_route  # noqa: E402

BASE = "http://127.0.0.1:43123/v1"
TOKEN = "hr-relay-" + "a" * 32


class RouteTests(unittest.TestCase):
    def test_runner_route(self):
        for model in ("first", "org/second:free"):
            _validate_route(BASE, TOKEN, model)

    def test_endpoint_cannot_be_overridden(self):
        for base in ("", "https://api.openai.com/v1", "http://localhost:80/v1",
                     "http://127.0.0.1:0/v1", "http://127.0.0.1:65536/v1",
                     "http://127.0.0.1:80@elsewhere.invalid/v1", BASE + "?x", BASE + "/other"):
            with self.subTest(base=base), self.assertRaises(ValueError):
                _validate_route(base, TOKEN, "first")

    def test_reject_missing_or_malformed_model(self):
        for model in ("", " ", "first\nsecond", " first"):
            with self.subTest(model=model), self.assertRaises(ValueError):
                _validate_route(BASE, TOKEN, model)

    def test_no_provider_keys_or_token_in_errors(self):
        for token in ("", "provider-marker", TOKEN + "\n", TOKEN[:-1], "hr-relay-" + "g" * 32):
            with self.assertRaises(ValueError) as error:
                _validate_route(BASE, token, "first")
            if token:
                self.assertNotIn(token, str(error.exception))

    def test_ambient_configuration_fails_before_sdk_import(self):
        for key in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "BROWSER_USE_API_KEY"):
            with patch.dict(os.environ, {key: "private-marker"}, clear=True):
                with self.assertRaisesRegex(ValueError, "clean driver environment"):
                    _prepare_driver()

    def test_disable_telemetry_and_workspace_dotenv(self):
        with patch.dict(os.environ, {"ANONYMIZED_TELEMETRY": "true"}, clear=True):
            _prepare_driver()
            self.assertEqual(os.environ["PYTHON_DOTENV_DISABLED"], "1")
            self.assertEqual(os.environ["ANONYMIZED_TELEMETRY"], "false")
            self.assertEqual(os.environ["BH_TELEMETRY"], "0")


if __name__ == "__main__":
    unittest.main()
