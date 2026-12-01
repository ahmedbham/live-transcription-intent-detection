"""Cache credential tokens across independent SDK and HTTP clients."""

import threading
import time


class CachedCredential:
    def __init__(self, credential):
        self.credential = credential
        self._tokens = {}
        self._lock = threading.Lock()

    def get_token(self, *scopes, **kwargs):
        key = (scopes, tuple(sorted(kwargs.items())))
        with self._lock:
            token = self._tokens.get(key)
            if token is None or token.expires_on <= time.time() + 300:
                token = self.credential.get_token(*scopes, **kwargs)
                self._tokens[key] = token
            return token

    def close(self):
        self.credential.close()
