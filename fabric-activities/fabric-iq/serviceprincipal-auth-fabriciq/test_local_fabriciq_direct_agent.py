import ast
import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx2
from agent_framework import MCPStreamableHTTPTool
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp_types.methods import validate_server_result
from pydantic import ValidationError


class DirectAgentTests(unittest.IsolatedAsyncioTestCase):
    async def run_fixture(self, *, allowed_tools=None, fail_query=False):
        requests = []
        token_scopes = []
        http_clients = []
        clients = []
        credentials = []
        test = self

        class Credential:
            def __init__(self, **kwargs):
                self.closed = False
                credentials.append(self)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.closed = True

            def get_token(self, scope):
                token_scopes.append(scope)
                return SimpleNamespace(token=f"test-token-{len(token_scopes)}")

        async def handler(request):
            message = json.loads(request.content)
            requests.append((message, request.headers))
            method = message["method"]
            if method == "notifications/initialized":
                return httpx2.Response(202)
            if method == "initialize":
                test.assertEqual(message["params"]["protocolVersion"], "2025-11-25")
                result = {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "mock-fabric", "version": "1"},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {
                    "tools": [{
                        "name": "shipment_query",
                        "description": "Query shipment totals.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"question": {"type": "string"}},
                            "required": ["question"],
                        },
                    }],
                    "resultType": "complete",
                }
            elif method == "tools/call":
                if fail_query:
                    return httpx2.Response(200, json={
                        "jsonrpc": "2.0", "id": message["id"],
                        "error": {"code": -32603, "message": "mock query failure"},
                    })
                result = {
                    "content": [{"type": "text", "text": "198 units; 8 shipments"}],
                    "structuredContent": {"reference": "https://fabric.invalid/source"},
                }
            else:
                raise AssertionError(f"Unexpected method: {method}")
            return httpx2.Response(200, json={
                "jsonrpc": "2.0", "id": message["id"], "result": result,
            })

        def make_http_client(**kwargs):
            client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler), **kwargs)
            http_clients.append(client)
            return client

        def make_mcp_client(**kwargs):
            client = Client(**kwargs)
            clients.append(client)
            return client

        class Agent:
            def __init__(self, *, tools, **kwargs):
                self.tool = tools[0]
                test.assertEqual([tool.name for tool in self.tool.functions], ["shipment_query"])

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def run(self, query):
                test.assertIn("sum of Quantity", query)
                result = await self.tool.call_tool("shipment_query", question=query)
                text = result if isinstance(result, str) else "\n".join(
                    content.text for content in result if content.text is not None
                )
                return SimpleNamespace(text=text)

        path = Path(__file__).with_name("local_fabriciq_direct_agent.py")
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        functions = [
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        namespace = {
            "os": os, "json": json,
            "httpx2": SimpleNamespace(Request=httpx2.Request, AsyncClient=make_http_client),
            "ClientSecretCredential": Credential,
            "Client": make_mcp_client,
            "MCPStreamableHTTPTool": MCPStreamableHTTPTool,
            "streamable_http_client": streamable_http_client,
            "resolve_server_url": lambda: "https://fabric.invalid/mcp",
            "Agent": Agent,
            "FoundryChatClient": lambda **kwargs: object(),
        }
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), "exec"), namespace)
        environment = {
            "TENANT_ID": "test-tenant", "CLIENT_ID": "test-client",
            "CLIENT_SECRET": "test-secret", "AZURE_AI_PROJECT_ENDPOINT": "https://foundry.invalid",
            "AZURE_AI_MODEL_DEPLOYMENT_NAME": "test-model",
        }
        if allowed_tools is not None:
            environment["ALLOWED_TOOLS"] = json.dumps(allowed_tools)
        output = io.StringIO()
        try:
            with patch.dict(os.environ, environment, clear=True), contextlib.redirect_stdout(output):
                await namespace["main"]()
        finally:
            self.assertTrue(http_clients)
            self.assertTrue(all(client.is_closed for client in http_clients))
            self.assertTrue(all(credential.closed for credential in credentials))
        self.assertEqual(clients[0].mode, "legacy")
        self.assertEqual(clients[0].read_timeout_seconds, 180)
        self.assertEqual(http_clients[0].timeout.read, 180)
        self.assertEqual(len(token_scopes), len(requests))
        self.assertEqual(set(token_scopes), {"https://api.fabric.microsoft.com/.default"})
        for index, (_, headers) in enumerate(requests, 1):
            self.assertEqual(headers["Authorization"], f"Bearer test-token-{index}")
        return requests, output.getvalue()

    async def test_legacy_discovery_and_query_without_new_cache_fields(self):
        requests, output = await self.run_fixture(allowed_tools=["shipment_query"])
        self.assertEqual(
            [message["method"] for message, _ in requests],
            ["initialize", "notifications/initialized", "ping", "tools/list", "tools/call"],
        )
        self.assertIn("198 units; 8 shipments", output)
        self.assertIn("https://fabric.invalid/source", output)

    async def test_allowlist_is_still_enforced_and_resources_close(self):
        with self.assertRaises(Exception) as caught:
            await self.run_fixture(allowed_tools=["nonexistent_tool"])
        self.assertIn("No Fabric MCP tools", self.exception_details(caught.exception))

    async def test_query_errors_propagate_and_resources_close(self):
        with self.assertRaises(Exception) as caught:
            await self.run_fixture(fail_query=True)
        self.assertIn("mock query failure", self.exception_details(caught.exception))

    def exception_details(self, error):
        if isinstance(error, BaseExceptionGroup):
            return "\n".join(self.exception_details(child) for child in error.exceptions)
        return str(error)

    def test_new_protocol_reproduces_original_validation_failure(self):
        response = {"tools": [], "resultType": "complete"}
        validate_server_result("tools/list", "2025-11-25", response)
        with self.assertRaises(ValidationError) as caught:
            validate_server_result("tools/list", "2026-07-28", response)
        fields = {error["loc"][0] for error in caught.exception.errors()}
        self.assertEqual(fields, {"cacheScope", "ttlMs"})


if __name__ == "__main__":
    unittest.main()
