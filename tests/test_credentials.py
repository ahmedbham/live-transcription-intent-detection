import time
import unittest

from transcription_demo.credentials import CachedCredential


class CredentialTests(unittest.TestCase):
    def test_scoped_tokens_are_cached_until_near_expiry(self):
        class Credential:
            calls = 0

            def get_token(self, *_):
                self.calls += 1
                return type("Token", (), {"expires_on": time.time() + 3600})()

        underlying = Credential()
        credential = CachedCredential(underlying)
        first = credential.get_token("scope")
        self.assertIs(first, credential.get_token("scope"))
        credential.get_token("other")
        self.assertEqual(underlying.calls, 2)
