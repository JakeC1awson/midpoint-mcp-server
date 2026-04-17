# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A read-only MCP server for MidPoint IDM 4.10, built with FastMCP 3.1.1. The entire server lives in one file: `midpoint_mcp_server.py`. The only runtime dependency is `fastmcp==3.1.1`.

# Compliance
MCP server should be compliant with https://modelcontextprotocol.io/specification/2025-11-25 and all the subdocuments included into the spec.


## Setup and run

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# stdio mode (default)
.venv/bin/python midpoint_mcp_server.py

# HTTP mode
MIDPOINT_MCP_TRANSPORT=http MIDPOINT_MCP_HOST=127.0.0.1 MIDPOINT_MCP_PORT=8000 \
  .venv/bin/python midpoint_mcp_server.py
```

Required environment variables (or in a `.env` file at the project root):
- `MIDPOINT_BASE_URL` — e.g. `https://midpoint.example.com/midpoint`
- `MIDPOINT_USERNAME`
- `MIDPOINT_PASSWORD`

## Running the integration tests

The test script requires a live MidPoint instance. It creates demo objects, fires MCP tool calls via subprocess, and writes a transcript to `generated/mcp_test_results.txt`.

```bash
# Against Python server directly
.venv/bin/python run_midpoint_mcp_tests.py

# Against Docker image
MCP_TEST_MODE=docker MCP_TEST_DOCKER_IMAGE=midpoint-mcp:local \
  .venv/bin/python run_midpoint_mcp_tests.py
```

There are no unit tests — only the live integration transcript.

## Docker

```bash
# Build
docker build -f docker/Dockerfile -t midpoint-mcp:local .

# Run stdio
docker run --rm -i -e MIDPOINT_BASE_URL=... -e MIDPOINT_USERNAME=... -e MIDPOINT_PASSWORD=... midpoint-mcp:local

# Run HTTP
docker run --rm -p 8000:8000 \
  -e MIDPOINT_MCP_TRANSPORT=http -e MIDPOINT_MCP_HOST=0.0.0.0 -e MIDPOINT_MCP_PORT=8000 \
  -e MIDPOINT_BASE_URL=... -e MIDPOINT_USERNAME=... -e MIDPOINT_PASSWORD=... midpoint-mcp:local

# Compose
cp docker/.env.example docker/.env  # then edit
docker compose --env-file docker/.env -f docker/docker-compose.yml up --build
```

## Architecture

### Configuration flow

`MidPointConfig.from_env()` reads `MIDPOINT_*` vars from the process environment, falling back to a `.env` file parsed by `load_dotenv()`. `get_runtime_setting()` applies the same fallback pattern for the `MIDPOINT_MCP_*` transport/auth vars.

### HTTP client

`MidPointClient` uses only stdlib `urllib.request` — no `httpx` or `requests`. It constructs a Basic Auth header at init time. All methods return a dict with `status`, `headers`, `body`, and `request` keys. HTTP errors raise `fastmcp.exceptions.ToolError`.

### MCP tools (registered on the `mcp` FastMCP instance)

Raw JSON tools (return full REST response dict):
- `midpoint_get_object` — GET `/ws/rest/{endpoint}/{oid}`
- `midpoint_search_objects` — POST `/ws/rest/{endpoint}/search`
- `midpoint_get_objects_by_name` — search by name, then GET each match by OID
- `midpoint_list_objects` — GET `/ws/rest/{endpoint}`

Human-friendly tools (return plain text summaries; keep structured data in `structuredContent`):
- `midpoint_describe_object_by_name`
- `midpoint_describe_object_by_oid`
- `midpoint_describe_user_access`

Utility:
- `midpoint_list_supported_endpoints`
- `midpoint_health_check`

Two custom HTTP routes are also registered: `GET /health` (plain text "OK") and `GET /health/details` (JSON from `MidPointClient.health_check()`).

### Authentication (HTTP transport only)

`build_auth_provider()` reads `MIDPOINT_MCP_AUTH_MODE` and returns `None`, a `JWTVerifier`, an `OIDCProxy`, or a `MultiAuth` wrapping both. Auth objects are passed to the `FastMCP` constructor. Authentication is silently skipped for `stdio` transport.

**Supported `MIDPOINT_MCP_AUTH_MODE` values:**

| Value | Aliases | Behaviour |
|---|---|---|
| `none` (default) | `off`, `disabled` | No authentication — FastMCP accepts all connections. Use this when the server sits behind a reverse proxy that handles auth. |
| `jwt` | — | Validates Bearer tokens against a JWKS endpoint or static public key. |
| `oidc` | `oidc-proxy`, `oidc_proxy` | Full OIDC Authorization Code flow proxied through FastMCP. Works with any standards-compliant OIDC provider (Keycloak, Okta, Auth0, Azure AD, Google, etc.) by pointing `MIDPOINT_MCP_AUTH_OIDC_CONFIG_URL` at the provider's discovery document (`/.well-known/openid-configuration`). |
| `oidc+jwt` | `hybrid`, `multi`, `oidc-jwt` | OIDC proxy for interactive flows **and** JWT validation for service accounts. |

**Proxy-fronted deployment (auth handled upstream):**

When a reverse proxy (nginx, Envoy, API Gateway, etc.) authenticates requests before they reach this server, set `MIDPOINT_MCP_AUTH_MODE=none` (or omit the variable entirely — it defaults to `none`). FastMCP will not inspect or require any `Authorization` header.

**OIDC provider configuration variables:**

| Variable | Required | Description |
|---|---|---|
| `MIDPOINT_MCP_AUTH_OIDC_CONFIG_URL` | yes | OIDC discovery document URL (`/.well-known/openid-configuration`) |
| `MIDPOINT_MCP_AUTH_CLIENT_ID` | yes | OAuth2 client ID registered with the IDP |
| `MIDPOINT_MCP_AUTH_CLIENT_SECRET` | yes | OAuth2 client secret |
| `MIDPOINT_MCP_PUBLIC_BASE_URL` | yes | Public base URL of this server (used for redirect URI construction) |
| `MIDPOINT_MCP_AUTH_AUDIENCE` | no | Expected token audience (IDP-specific) |
| `MIDPOINT_MCP_AUTH_REDIRECT_PATH` | no | Override the OAuth2 redirect path |
| `MIDPOINT_MCP_AUTH_ALLOWED_CLIENT_REDIRECT_URIS` | no | Comma-separated list of allowed post-auth redirect URIs |
| `MIDPOINT_MCP_AUTH_TOKEN_ENDPOINT_AUTH_METHOD` | no | Token endpoint auth method (e.g. `client_secret_post`) |
| `MIDPOINT_MCP_AUTH_REQUIRED_SCOPES` | no | Comma-separated list of scopes to require |
| `MIDPOINT_MCP_AUTH_REQUIRE_CONSENT` | no | Whether to require authorization consent (default `true`) |
| `MIDPOINT_MCP_AUTH_VERIFY_ID_TOKEN` | no | Whether to verify the OIDC ID token (default `false`) |
| `MIDPOINT_MCP_AUTH_EXTRA_AUTHORIZE_PARAMS_JSON` | no | JSON object of extra params to append to the authorization request (for IDP-specific extensions) |
| `MIDPOINT_MCP_AUTH_EXTRA_TOKEN_PARAMS_JSON` | no | JSON object of extra params to append to the token request |

**JWT-only configuration variables:**

| Variable | Required | Description |
|---|---|---|
| `MIDPOINT_MCP_AUTH_JWKS_URI` | one of two | JWKS endpoint URL (mutually exclusive with `MIDPOINT_MCP_AUTH_PUBLIC_KEY`) |
| `MIDPOINT_MCP_AUTH_PUBLIC_KEY` | one of two | Static PEM public key (mutually exclusive with `MIDPOINT_MCP_AUTH_JWKS_URI`) |
| `MIDPOINT_MCP_AUTH_ISSUER` | no | Expected token issuer(s), comma-separated |
| `MIDPOINT_MCP_AUTH_AUDIENCE` | no | Expected token audience |
| `MIDPOINT_MCP_AUTH_ALGORITHM` | no | JWT signing algorithm override |
| `MIDPOINT_MCP_AUTH_SSRF_SAFE` | no | Skip SSRF protection on JWKS fetch (default `false`) |

### Transport selection (`__main__`)

- `stdio` — calls `mcp.run()` directly; auth must be `none`
- `http` without SSL — calls `mcp.run(transport="http", ...)`
- `http` with `MIDPOINT_MCP_SSL_CERTFILE`/`MIDPOINT_MCP_SSL_KEYFILE` — calls `uvicorn.run(mcp.http_app(...), ssl_certfile=..., ssl_keyfile=...)`

### Summary helpers

`summarize_object()` dispatches to `summarize_user_object()`, `summarize_role_object()`, or `summarize_generic_object()`. These are used only by the `describe_*` tools.


