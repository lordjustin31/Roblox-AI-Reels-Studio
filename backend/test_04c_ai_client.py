"""Standalone verification tests for Milestone 04C: AI Provider Foundation.

Tests the OmniRoute client, configuration, exceptions, and the
GET /api/ai/health endpoint using httpx.MockTransport — no real API key
or network calls are required.

Run with:  python test_04c_ai_client.py   (from the backend directory)
"""

from unittest.mock import patch
import os
import sys
import asyncio
from typing import List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import httpx
from fastapi.testclient import TestClient

import ai as ai_package
from ai.config import AISettings
from ai.exceptions import (
    AIConfigurationError,
    AIConnectionError,
    AITimeoutError,
    AIProviderError,
    AIResponseError,
)
from ai.providers.omniroute import OmniRouteClient
from ai.types import AIChatMessage, AIChatRequest, ProviderHealth
import main

passed: List[str] = []
failed: List[tuple] = []


def check(name, condition, detail=""):
    if condition:
        passed.append(name)
        print(f"  PASS: {name}")
    else:
        failed.append((name, detail))
        print(f"  FAIL: {name}  {detail}")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_transport_handler(handler):
    """Wrap a handler into an httpx.MockTransport."""
    return httpx.MockTransport(handler)


def handler_ok_models(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "data": [
                {"id": "kc/kilo-auto/free", "object": "model"},
                {"id": "kc/other/free", "object": "model"},
            ]
        },
    )


def handler_ok_chat(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl_123",
            "object": "chat.completion",
            "model": "kc/kilo-auto/free",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "Hello, world!"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        },
    )


def handler_http_error(request: httpx.Request) -> httpx.Response:
    return httpx.Response(502, json={"error": {"message": "upstream failure"}})


def handler_malformed_chat(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"not": "a chat completion"})


def handler_malformed_json(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"{not valid json")


def handler_refusal_null_content(request: httpx.Request) -> httpx.Response:
    """OmniRoute refusal shape: content is null, refusal is set."""
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl_refusal_123",
            "object": "chat.completion",
            "model": "kc/kilo-auto/free",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "refusal": "I cannot fulfill this request.",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 0, "total_tokens": 5},
        },
    )


def handler_empty_choices(request: httpx.Request) -> httpx.Response:
    """Response with no choices at all."""
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl_empty_123",
            "object": "chat.completion",
            "model": "kc/kilo-auto/free",
            "choices": [],
            "usage": {"prompt_tokens": 5, "completion_tokens": 0, "total_tokens": 5},
        },
    )


# ---------------------------------------------------------------------------
# Configuration tests
# ---------------------------------------------------------------------------

def test_settings_defaults():
    """Settings use verified OmniRoute defaults."""
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("AI_BASE_URL", None)
        os.environ.pop("AI_MODEL_ID", None)
        os.environ.pop("AI_TIMEOUT_SECONDS", None)

        s = AISettings()
        check("base_url default", s.base_url == "http://localhost:20128")
        check("model_id default", s.model_id == "kc/kilo-auto/free")
        check("timeout default", s.timeout_seconds == 60.0)


def test_settings_timeout_from_env():
    """AI_TIMEOUT_SECONDS env var overrides the default timeout."""
    with patch.dict(os.environ, {"AI_TIMEOUT_SECONDS": "120"}):
        s = AISettings()
        check("timeout env override 120", s.timeout_seconds == 120.0)


def test_settings_timeout_invalid_falls_back():
    """Invalid AI_TIMEOUT_SECONDS falls back to the default without raising."""
    os.environ["AI_TIMEOUT_SECONDS"] = "not-a-number"
    try:
        s = AISettings()
        check("timeout invalid falls back to 60", s.timeout_seconds == 60.0)
    finally:
        os.environ.pop("AI_TIMEOUT_SECONDS", None)


def test_settings_missing_api_key_unconfigured():
    """Missing AI_API_KEY yields is_configured False without raising."""
    s = AISettings()
    s.api_key = ""
    check("is_configured False without key", s.is_configured is False)


def test_settings_mask_api_key():
    """mask_api_key never reveals the full key."""
    s = AISettings()
    s.api_key = "sk-abcdef1234567890"
    masked = s.mask_api_key()
    check("masked not equal to real key", masked != s.api_key)
    check("masked contains stars", "*" in masked)
    check("masked does not reveal full key", s.api_key not in masked)


# ---------------------------------------------------------------------------
# Client: health_check via MockTransport
# ---------------------------------------------------------------------------

async def run_health_check(transport):
    s = AISettings()
    s.api_key = "test-key-12345"
    client = OmniRouteClient(s)
    client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
    try:
        return await client.health_check()
    finally:
        await client.close()


def test_health_check_success():
    async def _test():
        transport = make_transport_handler(handler_ok_models)
        health = await run_health_check(transport)
        check("health status healthy", health.status == "healthy")
        check("health provider omniroute", health.provider == "omniroute")
        check("health detail None", health.detail is None)
    asyncio.run(_test())


def test_health_check_unconfigured():
    s = AISettings()
    s.api_key = ""
    client = OmniRouteClient(s)
    try:
        health = asyncio.run(client.health_check())
        check("unconfigured status", health.status == "unconfigured")
        check("unconfigured detail mentions key", "API_KEY" in (health.detail or ""))
    finally:
        asyncio.run(client.close())


def test_health_check_connection_error():
    async def _test():
        def fail_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connect failed")
        transport = make_transport_handler(fail_handler)
        health = await run_health_check(transport)
        check("connection error status unhealthy", health.status == "unhealthy")
        check("connection error detail", health.detail == "connection failed")
    asyncio.run(_test())


def test_health_check_timeout():
    async def _test():
        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.TimeoutException("timeout")
        transport = make_transport_handler(timeout_handler)
        health = await run_health_check(transport)
        check("timeout status unhealthy", health.status == "unhealthy")
        check("timeout detail", health.detail == "request timed out")
    asyncio.run(_test())


def test_health_check_http_error():
    async def _test():
        transport = make_transport_handler(handler_http_error)
        health = await run_health_check(transport)
        check("http error status unhealthy", health.status == "unhealthy")
        check("http error detail no raw body", "upstream failure" not in (health.detail or ""))
    asyncio.run(_test())


# ---------------------------------------------------------------------------
# Client: chat_completion via MockTransport
# ---------------------------------------------------------------------------

async def run_chat_completion(transport, request):
    s = AISettings()
    s.api_key = "test-key-12345"
    client = OmniRouteClient(s)
    client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
    try:
        return await client.chat_completion(request)
    finally:
        await client.close()


def test_chat_completion_success():
    async def _test():
        transport = make_transport_handler(handler_ok_chat)
        req = AIChatRequest(
            messages=[AIChatMessage(role="user", content="Say hi")]
        )
        resp = await run_chat_completion(transport, req)
        check("response model id", resp.model == "kc/kilo-auto/free")
        check("first content", resp.first_content == "Hello, world!")
        check("usage present", resp.usage is not None)
    asyncio.run(_test())


def test_chat_completion_missing_config():
    s = AISettings()
    s.api_key = ""
    client = OmniRouteClient(s)
    try:
        req = AIChatRequest(messages=[AIChatMessage(role="user", content="hi")])
        try:
            asyncio.run(client.chat_completion(req))
            check("missing config raises", False, "Expected AIConfigurationError")
        except AIConfigurationError:
            check("missing config raises AIConfigurationError", True)
    finally:
        asyncio.run(client.close())


def test_chat_completion_connection_error():
    async def _test():
        def fail_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connect failed")
        transport = make_transport_handler(fail_handler)
        s = AISettings()
        s.api_key = "test-key-12345"
        client = OmniRouteClient(s)
        client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
        try:
            req = AIChatRequest(messages=[AIChatMessage(role="user", content="hi")])
            try:
                await client.chat_completion(req)
                check("connection error raises", False, "Expected AIConnectionError")
            except AIConnectionError:
                check("connection error raises AIConnectionError", True)
        finally:
            await client.close()
    asyncio.run(_test())


def test_chat_completion_timeout():
    async def _test():
        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.TimeoutException("timeout")
        transport = make_transport_handler(timeout_handler)
        s = AISettings()
        s.api_key = "test-key-12345"
        client = OmniRouteClient(s)
        client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
        try:
            req = AIChatRequest(messages=[AIChatMessage(role="user", content="hi")])
            try:
                await client.chat_completion(req)
                check("timeout raises", False, "Expected AITimeoutError")
            except AITimeoutError:
                check("timeout raises AITimeoutError", True)
        finally:
            await client.close()
    asyncio.run(_test())


def test_chat_completion_http_error():
    async def _test():
        transport = make_transport_handler(handler_http_error)
        s = AISettings()
        s.api_key = "test-key-12345"
        client = OmniRouteClient(s)
        client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
        try:
            req = AIChatRequest(messages=[AIChatMessage(role="user", content="hi")])
            try:
                await client.chat_completion(req)
                check("http error raises", False, "Expected AIProviderError")
            except AIProviderError:
                check("http error raises AIProviderError", True)
        finally:
            await client.close()
    asyncio.run(_test())


def test_chat_completion_malformed_json():
    async def _test():
        transport = make_transport_handler(handler_malformed_json)
        s = AISettings()
        s.api_key = "test-key-12345"
        client = OmniRouteClient(s)
        client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
        try:
            req = AIChatRequest(messages=[AIChatMessage(role="user", content="hi")])
            try:
                await client.chat_completion(req)
                check("malformed json raises", False, "Expected AIResponseError")
            except AIResponseError:
                check("malformed json raises AIResponseError", True)
        finally:
            await client.close()
    asyncio.run(_test())


def test_chat_completion_malformed_shape():
    async def _test():
        transport = make_transport_handler(handler_malformed_chat)
        s = AISettings()
        s.api_key = "test-key-12345"
        client = OmniRouteClient(s)
        client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
        try:
            req = AIChatRequest(messages=[AIChatMessage(role="user", content="hi")])
            try:
                await client.chat_completion(req)
                check("malformed shape raises", False, "Expected AIResponseError")
            except AIResponseError:
                check("malformed shape raises AIResponseError", True)
        finally:
            await client.close()
    asyncio.run(_test())


def test_chat_completion_refusal_null_content():
    """Refusal shape (content=null + refusal set) validates but yields no content."""
    async def _test():
        transport = make_transport_handler(handler_refusal_null_content)
        s = AISettings()
        s.api_key = "test-key-12345"
        client = OmniRouteClient(s)
        client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
        try:
            req = AIChatRequest(messages=[AIChatMessage(role="user", content="hi")])
            try:
                resp = await client.chat_completion(req)
                # Structurally valid response; content is None because model refused.
                check("refusal response validates", True)
                check("first_content is None", resp.first_content is None)
                check("first choice refusal present", resp.choices[0].message.refusal is not None)
            except AIResponseError:
                check("refusal response raises AIResponseError", False, "Expected no exception - refusal is structurally valid")
        finally:
            await client.close()
    asyncio.run(_test())


def test_chat_completion_empty_choices():
    """Empty choices list validates but first_content is None."""
    async def _test():
        transport = make_transport_handler(handler_empty_choices)
        s = AISettings()
        s.api_key = "test-key-12345"
        client = OmniRouteClient(s)
        client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
        try:
            req = AIChatRequest(messages=[AIChatMessage(role="user", content="hi")])
            try:
                resp = await client.chat_completion(req)
                check("empty choices validates", True)
                check("first_content is None", resp.first_content is None)
                check("choice count is 0", len(resp.choices) == 0)
            except AIResponseError:
                check("empty choices raises AIResponseError", False, "Expected no exception - empty choices is structurally valid")
        finally:
            await client.close()
    asyncio.run(_test())


# ---------------------------------------------------------------------------
# API endpoint: GET /api/ai/health via TestClient
# ---------------------------------------------------------------------------

def make_ai_client_for_app(transport):
    """Patch the AI package's module-level client to use MockTransport."""
    s = AISettings()
    s.api_key = "test-key-12345"
    client = OmniRouteClient(s)
    client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
    ai_package._client = client
    return client


def test_api_ai_health_healthy():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "kc/kilo-auto/free"}]})
    transport = make_transport_handler(handler)
    try:
        make_ai_client_for_app(transport)
        client = TestClient(main.app)
        resp = client.get("/api/ai/health")
        check("endpoint returns 200", resp.status_code == 200, resp.text)
        data = resp.json()
        check("endpoint status healthy", data.get("status") == "healthy", str(data))
        check("endpoint provider omniroute", data.get("provider") == "omniroute", str(data))
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_api_ai_health_unconfigured():
    s = AISettings()
    s.api_key = ""
    client = OmniRouteClient(s)
    ai_package._client = client
    try:
        c = TestClient(main.app)
        resp = c.get("/api/ai/health")
        check("unconfigured endpoint 200", resp.status_code == 200, resp.text)
        data = resp.json()
        check("unconfigured status", data.get("status") == "unconfigured", str(data))
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


# ---------------------------------------------------------------------------
# Test runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import traceback

    print("=" * 60)
    print("Milestone 04C: AI Provider Foundation - Verification Tests")
    print("=" * 60)

    tests = [
        # Configuration
        test_settings_defaults,
        test_settings_missing_api_key_unconfigured,
        test_settings_mask_api_key,
        test_settings_timeout_from_env,
        test_settings_timeout_invalid_falls_back,
        # Client health_check
        test_health_check_success,
        test_health_check_unconfigured,
        test_health_check_connection_error,
        test_health_check_timeout,
        test_health_check_http_error,
        # Client chat_completion
        test_chat_completion_success,
        test_chat_completion_missing_config,
        test_chat_completion_connection_error,
        test_chat_completion_timeout,
        test_chat_completion_http_error,
        test_chat_completion_malformed_json,
        test_chat_completion_malformed_shape,
        test_chat_completion_refusal_null_content,
        test_chat_completion_empty_choices,
        # API endpoint
        test_api_ai_health_healthy,
        test_api_ai_health_unconfigured,
    ]

    for test_fn in tests:
        print(f"\n{'=' * 60}")
        print(f"Running {test_fn.__name__}")
        print(f"{'=' * 60}")
        try:
            test_fn()
        except Exception as exc:
            print(f"  ERROR: {test_fn.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
            failed.append((test_fn.__name__, str(exc)))

    print("\n" + "=" * 60)
    print(f"RESULTS: {len(passed)} passed, {len(failed)} failed out of {len(tests)} tests")
    print("=" * 60)

    if failed:
        print("\nFAILED TESTS:")
        for name, detail in failed:
            print(f"  - {name}: {detail}")
        sys.exit(1)
    else:
        print("\nAll tests passed!")
        sys.exit(0)