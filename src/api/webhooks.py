"""Webhook endpoint registration and delivery safety helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional, Tuple
from uuid import uuid4


class EndpointStatus(str, Enum):
    """Lifecycle status for a webhook endpoint."""

    ACTIVE = "active"
    DISABLED = "disabled"


@dataclass
class WebhookEndpoint:
    """A registered webhook endpoint scoped to a workspace."""

    id: str
    workspace_id: str
    url: str
    status: EndpointStatus = EndpointStatus.ACTIVE
    disabled_reason: Optional[str] = None
    disabled_at: Optional[datetime] = None


@dataclass
class WebhookDeliveryRecord:
    """Internal delivery state that is safe to persist but not expose verbatim."""

    id: str
    endpoint_id: str
    workspace_id: str
    event_id: str
    status: str
    attempt_count: int = 0
    last_status_code: Optional[int] = None
    internal_error: Optional[str] = None
    public_message: Optional[str] = None

    def public_dict(self) -> Dict[str, Any]:
        """Return a callback-safe view with no internal-only fields."""

        return {
            "id": self.id,
            "endpoint_id": self.endpoint_id,
            "workspace_id": self.workspace_id,
            "event_id": self.event_id,
            "status": self.status,
            "attempt_count": self.attempt_count,
            "last_status_code": self.last_status_code,
            "message": self.public_message,
        }


class WebhookDeliveryStore:
    """Small in-memory store used by the API and tests.

    The methods enforce workspace isolation and idempotent event delivery before
    callers can mutate endpoint state or record a delivery result.
    """

    def __init__(self) -> None:
        self._endpoints: Dict[str, WebhookEndpoint] = {}
        self._deliveries_by_key: Dict[Tuple[str, str], WebhookDeliveryRecord] = {}

    def register_endpoint(self, workspace_id: str, url: str) -> WebhookEndpoint:
        endpoint = WebhookEndpoint(id=str(uuid4()), workspace_id=workspace_id, url=url)
        self._endpoints[endpoint.id] = endpoint
        return endpoint

    def get_endpoint(self, workspace_id: str, endpoint_id: str) -> Optional[WebhookEndpoint]:
        endpoint = self._endpoints.get(endpoint_id)
        if not endpoint or endpoint.workspace_id != workspace_id:
            return None
        return endpoint

    def disable_endpoint(self, workspace_id: str, endpoint_id: str, reason: str) -> WebhookEndpoint:
        endpoint = self.get_endpoint(workspace_id, endpoint_id)
        if endpoint is None:
            raise KeyError("endpoint not found")
        if endpoint.status != EndpointStatus.DISABLED:
            endpoint.status = EndpointStatus.DISABLED
            endpoint.disabled_reason = reason
            endpoint.disabled_at = datetime.now(timezone.utc)
        return endpoint

    def record_delivery_response(
        self,
        workspace_id: str,
        endpoint_id: str,
        event_id: str,
        status_code: int,
        internal_error: Optional[str] = None,
    ) -> WebhookDeliveryRecord:
        endpoint = self.get_endpoint(workspace_id, endpoint_id)
        if endpoint is None:
            raise KeyError("endpoint not found")

        key = (endpoint_id, event_id)
        existing = self._deliveries_by_key.get(key)
        if existing is not None:
            return existing

        if endpoint.status == EndpointStatus.DISABLED:
            status = "rejected"
            public_message = "endpoint disabled"
            attempt_count = 0
        else:
            attempt_count = 1
            if status_code == 410:
                self.disable_endpoint(workspace_id, endpoint_id, "remote returned 410 Gone")
                status = "disabled"
                public_message = "endpoint disabled after 410 Gone"
            elif 200 <= status_code < 300:
                status = "delivered"
                public_message = "delivered"
            else:
                status = "retryable"
                public_message = "delivery scheduled for retry"

        record = WebhookDeliveryRecord(
            id=str(uuid4()),
            endpoint_id=endpoint_id,
            workspace_id=workspace_id,
            event_id=event_id,
            status=status,
            attempt_count=attempt_count,
            last_status_code=status_code,
            internal_error=internal_error,
            public_message=public_message,
        )
        self._deliveries_by_key[key] = record
        return record
