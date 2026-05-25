from src.api.webhooks import EndpointStatus, WebhookDeliveryStore


def test_valid_delivery_records_success_public_view():
    store = WebhookDeliveryStore()
    endpoint = store.register_endpoint("workspace-a", "https://example.com/hook")

    record = store.record_delivery_response("workspace-a", endpoint.id, "event-1", 204)

    assert record.status == "delivered"
    assert record.attempt_count == 1
    public = record.public_dict()
    assert public["status"] == "delivered"
    assert "internal_error" not in public


def test_410_gone_disables_endpoint_fail_closed():
    store = WebhookDeliveryStore()
    endpoint = store.register_endpoint("workspace-a", "https://example.com/hook")

    record = store.record_delivery_response(
        "workspace-a", endpoint.id, "event-1", 410, internal_error="upstream stack trace"
    )

    assert record.status == "disabled"
    disabled = store.get_endpoint("workspace-a", endpoint.id)
    assert disabled is not None
    assert disabled.status == EndpointStatus.DISABLED
    assert disabled.disabled_reason == "remote returned 410 Gone"
    assert disabled.disabled_at is not None
    assert "upstream stack trace" not in str(record.public_dict())


def test_disabled_endpoint_rejects_future_delivery_without_retry():
    store = WebhookDeliveryStore()
    endpoint = store.register_endpoint("workspace-a", "https://example.com/hook")
    store.record_delivery_response("workspace-a", endpoint.id, "event-1", 410)

    rejected = store.record_delivery_response("workspace-a", endpoint.id, "event-2", 200)

    assert rejected.status == "rejected"
    assert rejected.attempt_count == 0
    assert rejected.public_dict()["message"] == "endpoint disabled"


def test_delivery_is_idempotent_for_same_endpoint_and_event():
    store = WebhookDeliveryStore()
    endpoint = store.register_endpoint("workspace-a", "https://example.com/hook")

    first = store.record_delivery_response("workspace-a", endpoint.id, "event-1", 503)
    second = store.record_delivery_response("workspace-a", endpoint.id, "event-1", 204)

    assert second is first
    assert second.status == "retryable"
    assert second.attempt_count == 1
    assert second.last_status_code == 503


def test_workspace_isolation_blocks_cross_workspace_endpoint_access():
    store = WebhookDeliveryStore()
    endpoint = store.register_endpoint("workspace-a", "https://example.com/hook")

    assert store.get_endpoint("workspace-b", endpoint.id) is None
    try:
        store.record_delivery_response("workspace-b", endpoint.id, "event-1", 204)
    except KeyError as exc:
        assert str(exc) == "'endpoint not found'"
    else:
        raise AssertionError("cross-workspace delivery should fail closed")
