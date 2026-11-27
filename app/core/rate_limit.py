import time
from collections import defaultdict, deque

from fastapi import Request, status

from app.core.exceptions import AppException


class InMemoryRateLimiter:
    """Sliding-window rate limiter for auth & sensitive endpoints."""

    def __init__(self, max_requests: int = 30, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        bucket = self._hits[key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            raise AppException(
                message="Too many requests. Please wait a moment and try again.",
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                code="RATE_LIMITED",
            )
        bucket.append(now)


auth_rate_limiter = InMemoryRateLimiter(max_requests=40, window_seconds=60)


async def enforce_auth_rate_limit(request: Request) -> None:
    client_host = request.client.host if request.client else "unknown"
    auth_rate_limiter.check(f"auth:{client_host}")
