import asyncio
import time
from enum import Enum
from typing import Any, Callable

import structlog
from elasticsearch import TransportError
from fastapi import HTTPException

logger = structlog.get_logger(__name__)


class State(Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


def _is_infrastructure_error(exc: Exception) -> bool:
    """
    Returns True only for errors that indicate an infrastructure failure (ES unreachable,
    timeout, node failure). HTTPException (404, 422, etc.) represents valid application
    responses and must NOT count against the circuit breaker threshold.
    """
    if isinstance(exc, HTTPException):
        return False
    if isinstance(exc, TransportError):
        return True
    # ConnectionError, TimeoutError, and similar I/O errors
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    return False


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
    ) -> None:
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self._state = State.CLOSED
        self._failure_count = 0
        self._last_failure_time: float = 0.0
        self._lock = asyncio.Lock()

    @property
    def state(self) -> State:
        if self._state == State.OPEN:
            if time.monotonic() - self._last_failure_time >= self.recovery_timeout:
                return State.HALF_OPEN
        return self._state

    async def call(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        async with self._lock:
            current_state = self.state
            if current_state == State.OPEN:
                remaining = self.recovery_timeout - (time.monotonic() - self._last_failure_time)
                retry_after = max(1, int(remaining))
                raise HTTPException(
                    status_code=503,
                    detail="Service temporarily unavailable",
                    headers={"Retry-After": str(retry_after)},
                )

        try:
            result = await func(*args, **kwargs)
            async with self._lock:
                if self._state in (State.OPEN, State.HALF_OPEN):
                    logger.info("circuit_breaker_recovered", name=self.name)
                self._state = State.CLOSED
                self._failure_count = 0
            return result

        except Exception as exc:
            if _is_infrastructure_error(exc):
                async with self._lock:
                    self._failure_count += 1
                    self._last_failure_time = time.monotonic()
                    if self._failure_count >= self.failure_threshold:
                        self._state = State.OPEN
                        logger.warning(
                            "circuit_breaker_opened",
                            name=self.name,
                            failures=self._failure_count,
                        )
            raise
