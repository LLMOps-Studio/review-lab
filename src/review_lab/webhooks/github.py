"""Checks for GitHub webhooks: the HMAC signature and the URLs in the payload.

Without a signature check, anyone who can reach the endpoint can send a
fake pull_request event. The lab then fetches a URL from that payload and
posts the review, with GITHUB_TOKEN, to another URL from it. So the token
could go to any server. The signature proves that GitHub sent the body;
the URL check is a second barrier.
"""

import hashlib
import hmac
import os
from urllib.parse import urlsplit


class GitHubWebhook:
    SIGNATURE_HEADER = "X-Hub-Signature-256"
    SECRET_ENV = "GITHUB_WEBHOOK_SECRET"
    PREFIX = "sha256="
    # Hosts of PR diffs and of the comments API.
    DIFF_HOSTS = frozenset(
        {"github.com", "api.github.com", "patch-diff.githubusercontent.com"}
    )
    API_HOSTS = frozenset({"api.github.com"})

    def __init__(self, secret: str) -> None:
        self._secret = secret.encode("utf-8")

    @classmethod
    def from_env(cls) -> "GitHubWebhook | None":
        """None when no secret is set: the endpoint then refuses all events."""
        secret = os.getenv(cls.SECRET_ENV, "")
        return cls(secret) if secret else None

    def signature(self, body: bytes) -> str:
        digest = hmac.new(self._secret, body, hashlib.sha256).hexdigest()
        return self.PREFIX + digest

    def verify(self, body: bytes, header: str | None) -> bool:
        """True when ``header`` is the signature of the raw ``body``.

        The check uses the bytes as received: a parsed and re-encoded JSON
        body can differ and so fail. The comparison takes constant time.
        """
        if not header or not header.startswith(self.PREFIX):
            return False
        return hmac.compare_digest(self.signature(body), header)

    @classmethod
    def is_diff_url(cls, url: str) -> bool:
        return cls._https_host(url) in cls.DIFF_HOSTS

    @classmethod
    def is_api_url(cls, url: str) -> bool:
        return cls._https_host(url) in cls.API_HOSTS

    @staticmethod
    def _https_host(url: str) -> str | None:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.username or parts.password or parts.port:
            return None
        return (parts.hostname or "").lower()
