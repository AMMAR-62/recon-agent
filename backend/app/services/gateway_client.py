from typing import Any

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class TransientGatewayError(Exception):
    """Raised on 429/503 or network timeout so tenacity retries with backoff."""


class GatewayExhaustedError(Exception):
    """Raised when all retry attempts to the external gateway are exhausted."""


class GatewayClient:
    """Async HTTP client for external Payment Gateway API with exponential backoff + jitter."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = get_settings()
        self.transport = transport

    async def fetch_transaction(
        self,
        order_id: str,
        idempotency_key: str,
        simulate_flaky: bool = False,
    ) -> dict[str, Any]:
        """Fetch gateway transaction details with automatic retry & clean exhaustion error."""

        @retry(
            retry=retry_if_exception_type(TransientGatewayError),
            stop=stop_after_attempt(self.settings.GATEWAY_MAX_RETRIES),
            wait=wait_exponential_jitter(initial=0.2, max=2.0, jitter=0.2),
            reraise=True,
        )
        async def _attempt() -> dict[str, Any]:
            url = f"{self.settings.GATEWAY_BASE_URL}/mock-gateway/transactions/{order_id}"
            headers = {"Idempotency-Key": idempotency_key}
            params = {"simulate_flaky": "true"} if simulate_flaky else {}

            try:
                async with httpx.AsyncClient(
                    timeout=self.settings.GATEWAY_TIMEOUT_SECONDS,
                    transport=self.transport,
                ) as client:
                    resp = await client.get(url, headers=headers, params=params)
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                logger.warning("gateway_network_error", order_id=order_id, error=str(exc))
                raise TransientGatewayError(str(exc)) from exc

            if resp.status_code in (429, 500, 502, 503, 504):
                logger.warning(
                    "gateway_transient_http_error",
                    order_id=order_id,
                    status_code=resp.status_code,
                )
                raise TransientGatewayError(
                    f"Gateway returned transient HTTP {resp.status_code}"
                )

            resp.raise_for_status()
            return resp.json()

        try:
            return await _attempt()
        except TransientGatewayError as exc:
            logger.error("gateway_retries_exhausted", order_id=order_id, error=str(exc))
            raise GatewayExhaustedError(str(exc)) from exc
