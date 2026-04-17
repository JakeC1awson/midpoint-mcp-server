#!/usr/bin/env python3
"""Create demo MidPoint objects and record MCP request/response transcripts."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from midpoint_mcp_server import load_dotenv


ROOT = Path(__file__).resolve().parent
GENERATED_DIR = ROOT / "generated"
TRANSCRIPT_PATH = GENERATED_DIR / "mcp_test_results.txt"
DOCKER_TRANSCRIPT_PATH = GENERATED_DIR / "mcp_test_results_docker.txt"
SERVER_PATH = ROOT / "midpoint_mcp_server.py"
DEFAULT_DOCKER_IMAGE = "midpoint-mcp:local"


def pretty(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=True, sort_keys=True)


class RestClient:
    def __init__(self, base_url: str, username: str, password: str, verify_tls: bool) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = 30
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        self.headers = {
            "Authorization": f"Basic {token}",
            "Accept": "application/json",
        }
        if verify_tls:
            self.ssl_context = None
        else:
            import ssl

            self.ssl_context = ssl._create_unverified_context()

    def request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        query_params: Optional[Iterable[Tuple[str, str]]] = None,
    ) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        if query_params:
            url = f"{url}?{urllib.parse.urlencode(list(query_params), doseq=True)}"
        data = None
        headers = dict(self.headers)
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout_seconds,
                context=self.ssl_context,
            ) as response:
                raw = response.read().decode("utf-8")
                return {
                    "status": response.status,
                    "headers": dict(response.headers.items()),
                    "body": json.loads(raw) if raw else None,
                    "url": url,
                }
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                payload = raw
            return {
                "status": exc.code,
                "headers": dict(exc.headers.items()),
                "body": payload,
                "url": url,
                "error": str(exc),
            }
        except urllib.error.URLError as exc:
            return {
                "status": 0,
                "headers": {},
                "body": None,
                "url": url,
                "error": str(exc),
            }


class McpSession:
    def __init__(self, command: List[str], env: Dict[str, str]) -> None:
        self.proc = subprocess.Popen(
            command,
            cwd=str(ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def request(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.proc.stdin is None or self.proc.stdout is None:
            raise RuntimeError("MCP subprocess streams unavailable")

        encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8") + b"\n"
        self.proc.stdin.write(encoded)
        self.proc.stdin.flush()

        while True:
            line = self.proc.stdout.readline()
            if not line:
                stderr = self.proc.stderr.read().decode("utf-8", "replace") if self.proc.stderr else ""
                raise RuntimeError(f"MCP server exited unexpectedly. stderr={stderr}")
            decoded = line.decode("utf-8").strip()
            if not decoded:
                continue
            message = json.loads(decoded)
            if message.get("id") == payload.get("id"):
                return message


def resolve_config() -> Dict[str, Any]:
    env_file = load_dotenv(str(ROOT / ".env"))
    username = os.getenv("MIDPOINT_USERNAME", env_file.get("MIDPOINT_USERNAME", ""))
    password = os.getenv("MIDPOINT_PASSWORD", env_file.get("MIDPOINT_PASSWORD", ""))
    base_url = os.getenv("MIDPOINT_BASE_URL", env_file.get("MIDPOINT_BASE_URL", "")).rstrip("/")
    verify_tls = os.getenv("MIDPOINT_VERIFY_TLS", env_file.get("MIDPOINT_VERIFY_TLS", "true")).lower() not in {
        "0",
        "false",
        "no",
    }

    if not base_url or not username or not password:
        raise RuntimeError("Missing MidPoint configuration from environment or .env")

    candidates = [base_url]
    if not base_url.endswith("/midpoint"):
        candidates.append(f"{base_url}/midpoint")
    parsed = urllib.parse.urlparse(base_url)
    if parsed.hostname in {"localhost", "127.0.0.1"} and parsed.port != 8080:
        fallback_netloc = f"{parsed.hostname}:8080"
        fallback_base = urllib.parse.urlunparse(
            (parsed.scheme or "http", fallback_netloc, parsed.path, "", "", "")
        ).rstrip("/")
        if fallback_base not in candidates:
            candidates.append(fallback_base)
        if not fallback_base.endswith("/midpoint"):
            candidates.append(f"{fallback_base}/midpoint")

    for candidate in candidates:
        client = RestClient(candidate, username, password, verify_tls)
        response = client.request("GET", "/ws/rest/users", query_params=[("options", "raw")])
        if response["status"] == 200:
            return {
                "base_url": candidate,
                "username": username,
                "password": password,
                "verify_tls": verify_tls,
            }

    raise RuntimeError(f"Unable to connect to MidPoint using base URL candidates: {candidates}")


def extract_oid(payload: Dict[str, Any], key: str) -> str:
    body = payload.get("body") or {}
    if not isinstance(body, dict):
        return ""
    obj = body.get(key) or {}
    if isinstance(obj, dict):
        oid = obj.get("oid", "")
        if isinstance(oid, str):
            return oid
    return ""


def ensure_object(
    client: RestClient,
    endpoint: str,
    object_key: str,
    name: str,
    extra_fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    existing = client.request(
        "POST",
        f"/ws/rest/{endpoint}/search",
        body={"query": {"filter": {"text": f'name = "{name}"'}}},
        query_params=[("options", "raw")],
    )
    body = existing.get("body") or {}
    objects = (((body.get("object") or {}).get("object")) if isinstance(body, dict) else None)
    if isinstance(objects, list) and objects:
        return {"created": False, "response": existing, "oid": objects[0].get("oid", "")}
    if isinstance(objects, dict):
        return {"created": False, "response": existing, "oid": objects.get("oid", "")}

    create_body = {object_key: {"name": name}}
    if extra_fields:
        create_body[object_key].update(extra_fields)
    created = client.request("POST", f"/ws/rest/{endpoint}", body=create_body)
    oid = extract_oid(created, object_key)
    if not oid:
        follow_up = client.request(
            "POST",
            f"/ws/rest/{endpoint}/search",
            body={"query": {"filter": {"text": f'name = "{name}"'}}},
            query_params=[("options", "raw")],
        )
        follow_body = follow_up.get("body") or {}
        follow_objects = (((follow_body.get("object") or {}).get("object")) if isinstance(follow_body, dict) else None)
        if isinstance(follow_objects, list) and follow_objects:
            oid = follow_objects[0].get("oid", "")
        elif isinstance(follow_objects, dict):
            oid = follow_objects.get("oid", "")
    return {"created": True, "response": created, "oid": oid}


def modify_object(client: RestClient, endpoint: str, oid: str, body: Dict[str, Any]) -> Dict[str, Any]:
    return client.request("PATCH", f"/ws/rest/{endpoint}/{oid}", body=body)


def build_demo_data(client: RestClient) -> Dict[str, Any]:
    suffix = time.strftime("%Y%m%d%H%M%S")
    names = {
        "org": f"mcp-demo-org-{suffix}",
        "service": f"mcp-demo-service-{suffix}",
        "role": f"mcp-demo-role-{suffix}",
        "user": f"mcp-demo-user-{suffix}",
    }

    org = ensure_object(client, "orgs", "org", names["org"], {"displayName": names["org"]})
    service = ensure_object(client, "services", "service", names["service"], {"displayName": names["service"]})
    role = ensure_object(
        client,
        "roles",
        "role",
        names["role"],
        {
            "displayName": names["role"],
            "inducement": [
                {
                    "targetRef": {
                        "oid": service["oid"],
                        "type": "c:ServiceType",
                        "relation": "org:default",
                    }
                }
            ],
        },
    )
    user = ensure_object(
        client,
        "users",
        "user",
        names["user"],
        {
            "givenName": "Mcp",
            "familyName": "Demo",
            "fullName": "MCP Demo User",
            "emailAddress": f"{names['user']}@example.com",
            "assignment": [
                {
                    "targetRef": {
                        "oid": role["oid"],
                        "type": "c:RoleType",
                        "relation": "org:default",
                    }
                },
                {
                    "targetRef": {
                        "oid": org["oid"],
                        "type": "c:OrgType",
                        "relation": "org:default",
                    }
                },
            ],
        },
    )

    return {
        "names": names,
        "org": org,
        "service": service,
        "role": role,
        "user": user,
    }


def record_section(lines: List[str], title: str, payload: Any) -> None:
    lines.append(title)
    if isinstance(payload, str):
        lines.append(payload)
    else:
        lines.append(pretty(payload))
    lines.append("")


def extract_text_content(response: Dict[str, Any]) -> str:
    result = response.get("result")
    if not isinstance(result, dict):
        return ""
    content = result.get("content")
    if not isinstance(content, list):
        return ""
    text_parts = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
            text_parts.append(item["text"])
    return "\n\n".join(text_parts)


def run_tests(config: Dict[str, Any]) -> List[str]:
    mode = os.getenv("MCP_TEST_MODE", "python").strip().lower()
    lines: List[str] = []
    lines.append("MidPoint MCP Test Transcript")
    lines.append(f"Generated at: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("")
    record_section(lines, "Execution mode", {"mcp_test_mode": mode})
    record_section(lines, "Resolved connection", {"base_url": config["base_url"], "verify_tls": config["verify_tls"]})

    client = RestClient(config["base_url"], config["username"], config["password"], config["verify_tls"])
    demo = build_demo_data(client)
    record_section(lines, "Demo data summary", demo["names"])
    record_section(lines, "Create/search org", demo["org"])
    record_section(lines, "Create/search service", demo["service"])
    record_section(lines, "Create/search role", demo["role"])
    record_section(lines, "Create/search user", demo["user"])

    session_env = os.environ.copy()
    session_env.update(
        {
            "MIDPOINT_BASE_URL": config["base_url"],
            "MIDPOINT_USERNAME": config["username"],
            "MIDPOINT_PASSWORD": config["password"],
            "MIDPOINT_VERIFY_TLS": "true" if config["verify_tls"] else "false",
            "MIDPOINT_MCP_TRANSPORT": "stdio",
            "MIDPOINT_MCP_AUTH_MODE": "none",
        }
    )
    session_command = [sys.executable, str(SERVER_PATH)]
    if mode == "docker":
        docker_image = os.getenv("MCP_TEST_DOCKER_IMAGE", DEFAULT_DOCKER_IMAGE).strip() or DEFAULT_DOCKER_IMAGE
        container_base_url = config["base_url"]
        if container_base_url.startswith("http://localhost"):
            container_base_url = container_base_url.replace("http://localhost", "http://host.docker.internal", 1)
        elif container_base_url.startswith("https://localhost"):
            container_base_url = container_base_url.replace("https://localhost", "https://host.docker.internal", 1)
        session_command = [
            "docker",
            "run",
            "--rm",
            "-i",
            "-e",
            f"MIDPOINT_BASE_URL={container_base_url}",
            "-e",
            f"MIDPOINT_USERNAME={config['username']}",
            "-e",
            f"MIDPOINT_PASSWORD={config['password']}",
            "-e",
            f"MIDPOINT_VERIFY_TLS={'true' if config['verify_tls'] else 'false'}",
            "-e",
            "MIDPOINT_TIMEOUT_SECONDS=30",
            docker_image,
        ]
        record_section(lines, "Docker launch command", session_command)
    session = McpSession(session_command, session_env)
    try:
        init_request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "midpoint-mcp-tester", "version": "1.0"},
            },
        }
        init_response = session.request(init_request)
        record_section(lines, "MCP initialize request", init_request)
        record_section(lines, "MCP initialize response", init_response)

        health_request = {
            "jsonrpc": "2.0",
            "id": 101,
            "method": "tools/call",
            "params": {
                "name": "midpoint_health_check",
                "arguments": {},
            },
        }
        health_response = session.request(health_request)
        record_section(lines, "Health check request", health_request)
        record_section(lines, "Health check response", health_response)
        record_section(lines, "Health check user-facing text", extract_text_content(health_response))

        function_tests = [
            (
                "Function test: get user by name",
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "midpoint_get_objects_by_name",
                        "arguments": {"endpoint": "users", "name": demo["names"]["user"]},
                    },
                },
            ),
            (
                "Function test: get role by oid",
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "midpoint_get_object",
                        "arguments": {"endpoint": "roles", "oid": demo["role"]["oid"]},
                    },
                },
            ),
            (
                "Function test: search names with prefix",
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "midpoint_search_objects",
                        "arguments": {"endpoint": "users", "query_text": f'name startsWith "{demo["names"]["user"].rsplit("-", 1)[0]}"'},
                    },
                },
            ),
            (
                "Function test: list orgs",
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "midpoint_list_objects",
                        "arguments": {"endpoint": "orgs"},
                    },
                },
            ),
        ]

        for title, request in function_tests:
            response = session.request(request)
            record_section(lines, f"{title} request", request)
            record_section(lines, f"{title} response", response)

        natural_language_tests = [
            (
                f'Natural language request: "Show me the user named {demo["names"]["user"]} with all assignments and memberships."',
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "midpoint_describe_user_access",
                        "arguments": {"name": demo["names"]["user"]},
                    },
                },
            ),
            (
                f'Natural language request: "Find the role called {demo["names"]["role"]} and show its inducements."',
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {
                        "name": "midpoint_describe_object_by_name",
                        "arguments": {"endpoint": "roles", "name": demo["names"]["role"]},
                    },
                },
            ),
            (
                f'Natural language request: "List org objects whose names start with {demo["names"]["org"].rsplit("-", 1)[0]}."',
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {
                        "name": "midpoint_describe_object_by_name",
                        "arguments": {
                            "endpoint": "orgs",
                            "name": demo["names"]["org"].rsplit("-", 1)[0],
                            "match_mode": "startsWith",
                            "max_results": 10,
                        },
                    },
                },
            ),
        ]

        for prompt, request in natural_language_tests:
            response = session.request(request)
            record_section(lines, prompt, "")
            record_section(lines, "Mapped MCP request", request)
            record_section(lines, "MCP response", response)
            record_section(lines, "User-facing text", extract_text_content(response))
    finally:
        session.close()

    return lines


def main() -> int:
    config = resolve_config()
    lines = run_tests(config)
    target = DOCKER_TRANSCRIPT_PATH if os.getenv("MCP_TEST_MODE", "").strip().lower() == "docker" else TRANSCRIPT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8")
    print(str(target))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
