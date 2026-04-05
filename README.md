
# MidPoint MCP Server

## Disclaimer

This codebase was created with substantial assistance from an LLM. The author is not a professional software developer, and this project should be treated as an experimental starting point rather than production-ready software.

Do your own due diligence before using this MCP server in any real environment. Review the code, test it thoroughly, validate its security posture, and confirm that it meets your operational and compliance requirements.

Read-only MCP server for MidPoint IDM 4.10 REST object endpoints.

This implementation is built with Python FastMCP 3.1.1.

It is built directly from the MidPoint REST patterns documented here:

- https://docs.evolveum.com/midpoint/reference/support-4.10/interfaces/rest/
- https://docs.evolveum.com/midpoint/reference/support-4.10/interfaces/rest/endpoints/
- Example endpoint page: https://docs.evolveum.com/midpoint/reference/support-4.10/interfaces/rest/endpoints/users/
- Get operation reference: https://docs.evolveum.com/midpoint/reference/support-4.10/interfaces/rest/operations/get-op-rest/

The server focuses on reading objects and returning the full JSON payload that MidPoint exposes. By default it adds `options=raw` to avoid read side effects and to get the raw object representation described in the docs.

## Status

- Current FastMCP version: `3.1.1`
- Supported transports: `stdio`, HTTP, direct HTTPS
- Recommended transport for IDEs and remote clients: HTTP
- Verified artifacts:
  - local integration transcript: `generated/mcp_test_results.txt`
  - Docker integration transcript: `generated/mcp_test_results_docker.txt`
  - architecture review: `mcp_architecture_review.txt`

## Features

- Read a single object by endpoint and OID.
- Read objects by name and return full object payloads.
- Return human-friendly summaries for objects and user access.
- Search objects on any supported MidPoint object endpoint.
- List collection endpoints with a plain `GET`.
- Verify MidPoint connectivity with a health check tool.
- Protect HTTP/HTTPS transports with FastMCP authentication.
- Support generic JWT bearer validation, generic OIDC login, or both at once.
- Return the full JSON response body plus HTTP status, headers, and request URL.

## Supported Endpoints

The server supports the object endpoints listed on the MidPoint 4.10 REST Endpoints page:

- `accessCertificationCampaigns`
- `accessCertificationDefinitions`
- `archetypes`
- `cases`
- `connectorHosts`
- `connectors`
- `dashboards`
- `forms`
- `functionLibraries`
- `genericObjects`
- `lookupTables`
- `nodes`
- `objectCollections`
- `objectTemplates`
- `orgs`
- `reportData`
- `reports`
- `resources`
- `roles`
- `securityPolicies`
- `sequences`
- `services`
- `shadows`
- `systemConfigurations`
- `tasks`
- `users`
- `valuePolicies`

## Environment

Set these before launching the server:

```bash
export MIDPOINT_BASE_URL="https://midpoint.example.com/midpoint"
export MIDPOINT_USERNAME="administrator"
export MIDPOINT_PASSWORD="your-password"
```

Optional:

```bash
export MIDPOINT_TIMEOUT_SECONDS="30"
export MIDPOINT_VERIFY_TLS="true"
```

The server also reads values from a local `.env` file in the project root if the process environment does not already define them.

Additional runtime settings:

```bash
export MIDPOINT_MCP_TRANSPORT="stdio"
export MIDPOINT_MCP_HOST="127.0.0.1"
export MIDPOINT_MCP_PORT="8000"
export MIDPOINT_MCP_STATELESS_HTTP="false"
export MIDPOINT_MCP_SSL_CERTFILE=""
export MIDPOINT_MCP_SSL_KEYFILE=""
export MIDPOINT_MCP_PUBLIC_BASE_URL=""
export MIDPOINT_MCP_DEBUG="false"
```

Authentication settings are optional and only apply to HTTP/HTTPS transports:

```bash
export MIDPOINT_MCP_AUTH_MODE="none"
export MIDPOINT_MCP_AUTH_REQUIRED_SCOPES=""
export MIDPOINT_MCP_AUTH_JWKS_URI=""
export MIDPOINT_MCP_AUTH_PUBLIC_KEY=""
export MIDPOINT_MCP_AUTH_ISSUER=""
export MIDPOINT_MCP_AUTH_AUDIENCE=""
export MIDPOINT_MCP_AUTH_ALGORITHM=""
export MIDPOINT_MCP_AUTH_SSRF_SAFE="false"
export MIDPOINT_MCP_AUTH_OIDC_CONFIG_URL=""
export MIDPOINT_MCP_AUTH_CLIENT_ID=""
export MIDPOINT_MCP_AUTH_CLIENT_SECRET=""
export MIDPOINT_MCP_AUTH_REDIRECT_PATH="/auth/callback"
export MIDPOINT_MCP_AUTH_ALLOWED_CLIENT_REDIRECT_URIS=""
export MIDPOINT_MCP_AUTH_TOKEN_ENDPOINT_AUTH_METHOD=""
export MIDPOINT_MCP_AUTH_JWT_SIGNING_KEY=""
export MIDPOINT_MCP_AUTH_TIMEOUT_SECONDS="10"
export MIDPOINT_MCP_AUTH_REQUIRE_CONSENT="true"
export MIDPOINT_MCP_AUTH_ENABLE_CIMD="true"
export MIDPOINT_MCP_AUTH_VERIFY_ID_TOKEN="false"
export MIDPOINT_MCP_AUTH_EXTRA_AUTHORIZE_PARAMS_JSON=""
export MIDPOINT_MCP_AUTH_EXTRA_TOKEN_PARAMS_JSON=""
```

Supported authentication modes:

- `none`: no HTTP authentication
- `jwt`: verify bearer JWTs against a JWKS URL or a static public key
- `oidc`: run FastMCP's OIDC proxy against a generic OIDC identity provider
- `oidc+jwt`: accept both interactive OIDC logins and direct bearer JWTs

Notes:

- FastMCP authentication applies only to HTTP-based transports, not `stdio`.
- `MIDPOINT_MCP_PUBLIC_BASE_URL` should be the externally reachable base URL for this MCP server, for example `https://mcp.example.com`.
- For `jwt` mode, configure exactly one of `MIDPOINT_MCP_AUTH_JWKS_URI` or `MIDPOINT_MCP_AUTH_PUBLIC_KEY`.
- For `oidc` and `oidc+jwt` modes, `MIDPOINT_MCP_AUTH_OIDC_CONFIG_URL`, `MIDPOINT_MCP_AUTH_CLIENT_ID`, `MIDPOINT_MCP_AUTH_CLIENT_SECRET`, and `MIDPOINT_MCP_PUBLIC_BASE_URL` are required.
- The implementation is identity-provider agnostic as long as the provider is standard OIDC or issues JWTs with a reachable JWKS endpoint.

## Run

Install dependencies:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Then run:

```bash
.venv/bin/python midpoint_mcp_server.py
```

By default this starts the server in `stdio` mode. For HTTP:

```bash
MIDPOINT_MCP_TRANSPORT=http \
MIDPOINT_MCP_HOST=127.0.0.1 \
MIDPOINT_MCP_PORT=8000 \
.venv/bin/python midpoint_mcp_server.py
```

Useful endpoints in HTTP mode:

- MCP endpoint: `http://127.0.0.1:8000/mcp`
- Health endpoint: `http://127.0.0.1:8000/health`
- Detailed health endpoint: `http://127.0.0.1:8000/health/details`

Recommendation:

- Use `stdio` only for clients that are known to work with FastMCP stdio
- Use HTTP for Codex, remote IDE integrations, and anything that works better with a URL-based MCP server
- Use HTTP or HTTPS if you want FastMCP authentication enabled

For direct HTTPS, provide both a certificate and key:

```bash
MIDPOINT_MCP_TRANSPORT=http \
MIDPOINT_MCP_HOST=0.0.0.0 \
MIDPOINT_MCP_PORT=8443 \
MIDPOINT_MCP_SSL_CERTFILE=/absolute/path/to/cert.pem \
MIDPOINT_MCP_SSL_KEYFILE=/absolute/path/to/key.pem \
.venv/bin/python midpoint_mcp_server.py
```

Note: direct HTTPS is supported here for convenience. In production, it is usually better to terminate TLS at a reverse proxy or load balancer in front of the HTTP MCP service.

## Authentication

FastMCP's authentication model is best suited to the HTTP and HTTPS transports exposed at `/mcp`. This project now supports two generic patterns:

- JWT validation with `JWTVerifier` for machine-to-machine bearer tokens
- OIDC login with `OIDCProxy` for providers such as Okta, Auth0, Azure AD, Google, and other OIDC-compliant identity systems

If you need both, use `MIDPOINT_MCP_AUTH_MODE=oidc+jwt`. That wires FastMCP `MultiAuth` so interactive clients can sign in through the OIDC proxy while service clients can continue sending bearer tokens directly.

### JWT Mode

Use this when your MCP client already has a bearer token from your identity provider.

Example:

```bash
MIDPOINT_MCP_TRANSPORT=http \
MIDPOINT_MCP_HOST=0.0.0.0 \
MIDPOINT_MCP_PORT=8000 \
MIDPOINT_MCP_PUBLIC_BASE_URL=https://mcp.example.com \
MIDPOINT_MCP_AUTH_MODE=jwt \
MIDPOINT_MCP_AUTH_JWKS_URI=https://idp.example.com/oauth2/v1/keys \
MIDPOINT_MCP_AUTH_ISSUER=https://idp.example.com/oauth2/default \
MIDPOINT_MCP_AUTH_AUDIENCE=api://midpoint-mcp \
MIDPOINT_MCP_AUTH_REQUIRED_SCOPES=mcp.read \
.venv/bin/python midpoint_mcp_server.py
```

### OIDC Mode

Use this when your client should authenticate through an OAuth/OIDC login flow and your upstream provider does not speak MCP's client registration model directly.

Example:

```bash
MIDPOINT_MCP_TRANSPORT=http \
MIDPOINT_MCP_HOST=0.0.0.0 \
MIDPOINT_MCP_PORT=8000 \
MIDPOINT_MCP_PUBLIC_BASE_URL=https://mcp.example.com \
MIDPOINT_MCP_AUTH_MODE=oidc \
MIDPOINT_MCP_AUTH_OIDC_CONFIG_URL=https://idp.example.com/.well-known/openid-configuration \
MIDPOINT_MCP_AUTH_CLIENT_ID=your-client-id \
MIDPOINT_MCP_AUTH_CLIENT_SECRET=your-client-secret \
MIDPOINT_MCP_AUTH_REQUIRED_SCOPES=openid,profile,email,mcp.read \
.venv/bin/python midpoint_mcp_server.py
```

### Okta Example

Okta is a good fit for the generic OIDC path. A typical Okta setup looks like this:

```bash
MIDPOINT_MCP_TRANSPORT=http \
MIDPOINT_MCP_HOST=0.0.0.0 \
MIDPOINT_MCP_PORT=8000 \
MIDPOINT_MCP_PUBLIC_BASE_URL=https://mcp.example.com \
MIDPOINT_MCP_AUTH_MODE=oidc+jwt \
MIDPOINT_MCP_AUTH_OIDC_CONFIG_URL=https://dev-123456.okta.com/oauth2/default/.well-known/openid-configuration \
MIDPOINT_MCP_AUTH_CLIENT_ID=your-okta-app-client-id \
MIDPOINT_MCP_AUTH_CLIENT_SECRET=your-okta-app-client-secret \
MIDPOINT_MCP_AUTH_JWKS_URI=https://dev-123456.okta.com/oauth2/default/v1/keys \
MIDPOINT_MCP_AUTH_ISSUER=https://dev-123456.okta.com/oauth2/default \
MIDPOINT_MCP_AUTH_AUDIENCE=api://default \
MIDPOINT_MCP_AUTH_REQUIRED_SCOPES=openid,profile,email,mcp.read \
.venv/bin/python midpoint_mcp_server.py
```

If your Okta tenant requires special authorize or token request parameters, you can pass them as JSON strings with:

- `MIDPOINT_MCP_AUTH_EXTRA_AUTHORIZE_PARAMS_JSON`
- `MIDPOINT_MCP_AUTH_EXTRA_TOKEN_PARAMS_JSON`

## Docker

Container files are in the `docker/` directory.

Build the image from the project root:

```bash
docker build -f docker/Dockerfile -t midpoint-mcp:local .
```

Run it directly with stdin/stdout attached for MCP:

```bash
docker run --rm -i \
  -e MIDPOINT_BASE_URL="http://midpoint.example.com/midpoint" \
  -e MIDPOINT_USERNAME="Administrator" \
  -e MIDPOINT_PASSWORD="your-password" \
  -e MIDPOINT_VERIFY_TLS="false" \
  midpoint-mcp:local
```

Important:

- This `stdio` mode works for FastMCP-compatible stdio clients
- Codex should use the HTTP mode described below instead of Docker stdio

Run it as an HTTP MCP service:

```bash
docker run --rm \
  -p 8000:8000 \
  -e MIDPOINT_MCP_TRANSPORT="http" \
  -e MIDPOINT_MCP_HOST="0.0.0.0" \
  -e MIDPOINT_MCP_PORT="8000" \
  -e MIDPOINT_MCP_PUBLIC_BASE_URL="http://localhost:8000" \
  -e MIDPOINT_BASE_URL="http://midpoint.example.com/midpoint" \
  -e MIDPOINT_USERNAME="Administrator" \
  -e MIDPOINT_PASSWORD="your-password" \
  -e MIDPOINT_VERIFY_TLS="false" \
  midpoint-mcp:local
```

HTTP MCP URL:

```text
http://localhost:8000/mcp
```

Docker health endpoints:

```text
http://localhost:8000/health
http://localhost:8000/health/details
```

Or use the helper files in `docker/`:

1. Copy `docker/.env.example` to `docker/.env`
2. Update the MidPoint connection values
3. For stdio mode, run:

```bash
sh docker/run.sh
```

4. For HTTP mode, run:

```bash
sh docker/run-http.sh
```

Compose option:

```bash
cp docker/.env.example docker/.env
docker compose --env-file docker/.env -f docker/docker-compose.yml up --build
```

To enable authentication in Docker, set the auth-related values in `docker/.env` as well. For example, an OIDC setup needs at least:

```bash
MIDPOINT_MCP_PUBLIC_BASE_URL=https://mcp.example.com
MIDPOINT_MCP_AUTH_MODE=oidc
MIDPOINT_MCP_AUTH_OIDC_CONFIG_URL=https://idp.example.com/.well-known/openid-configuration
MIDPOINT_MCP_AUTH_CLIENT_ID=your-client-id
MIDPOINT_MCP_AUTH_CLIENT_SECRET=your-client-secret
MIDPOINT_MCP_AUTH_REQUIRED_SCOPES=openid,profile,email,mcp.read
```

If you want direct HTTPS in Docker, place your certificate and key in `docker/certs/`, then set:

```bash
MIDPOINT_MCP_SSL_CERTFILE=/certs/cert.pem
MIDPOINT_MCP_SSL_KEYFILE=/certs/key.pem
MIDPOINT_MCP_PORT=8443
```

Then the MCP URL becomes:

```text
https://localhost:8443/mcp
```

## MCP Client Config Example

Example local `stdio` entry for clients that support FastMCP stdio correctly:

```json
{
  "mcpServers": {
    "midpoint": {
      "command": "/absolute/path/to/.venv/bin/python",
      "args": [
        "/absolute/path/to/midpoint_mcp_server.py"
      ],
      "env": {
        "MIDPOINT_MCP_TRANSPORT": "stdio",
        "MIDPOINT_BASE_URL": "https://midpoint.example.com/midpoint",
        "MIDPOINT_USERNAME": "administrator",
        "MIDPOINT_PASSWORD": "your-password",
        "MIDPOINT_TIMEOUT_SECONDS": "30",
        "MIDPOINT_VERIFY_TLS": "true"
      }
    }
  }
}
```

Docker-based `stdio` entry for clients that support FastMCP stdio correctly:

```json
{
  "mcpServers": {
    "midpoint-docker": {
      "command": "docker",
      "args": [
        "run",
        "--rm",
        "-i",
        "-e",
        "MIDPOINT_BASE_URL=http://midpoint.example.com/midpoint",
        "-e",
        "MIDPOINT_USERNAME=Administrator",
        "-e",
        "MIDPOINT_PASSWORD=your-password",
        "-e",
        "MIDPOINT_VERIFY_TLS=false",
        "midpoint-mcp:local"
      ]
    }
  }
}
```

Codex HTTP MCP entry:

```bash
codex mcp add midpoint-http --url http://127.0.0.1:8000/mcp
```

Codex HTTPS MCP entry:

```bash
codex mcp add midpoint-https --url https://127.0.0.1:8443/mcp
```

Codex note:

- Do not use the current FastMCP `stdio` mode with Codex
- Use HTTP or HTTPS instead
- The FastMCP `stdio` transport and Codex `stdio` framing are not compatible in the current setup
- If you enable authentication, point Codex at the public `/mcp` URL exposed by your HTTP or HTTPS deployment

VS Code / other IDE note:

- Prefer the HTTP endpoint when available
- Use the `stdio` examples only if the client is known to be compatible with FastMCP stdio

## Tools

### `midpoint_list_supported_endpoints`

Returns the supported MidPoint REST object endpoints.

### `midpoint_health_check`

Checks that the configured MidPoint REST API is reachable and returns a short human-readable status message.

### `midpoint_get_object`

Reads a single object and returns all properties MidPoint includes in the JSON response.

Example arguments:

```json
{
  "endpoint": "users",
  "oid": "00000000-0000-0000-0000-000000000002"
}
```

Optional arguments:

- `options`: MidPoint get options. Defaults to `["raw"]`.
- `include`: extra fields to include.
- `exclude`: fields to exclude.

### `midpoint_search_objects`

Searches objects using either simple query text or a full MidPoint JSON query body.

Query text example:

```json
{
  "endpoint": "users",
  "query_text": "name startsWith \"a\""
}
```

Full JSON query example:

```json
{
  "endpoint": "roles",
  "query": {
    "query": {
      "filter": {
        "text": "name = \"Superuser\""
      }
    }
  }
}
```

### `midpoint_get_objects_by_name`

Finds objects by `name`, then reads each matched object by OID so the response includes full object properties instead of only the search result payload.

Exact match example:

```json
{
  "endpoint": "users",
  "name": "administrator"
}
```

Prefix match example:

```json
{
  "endpoint": "roles",
  "name": "Super",
  "match_mode": "startsWith",
  "max_results": 5
}
```

Optional arguments:

- `match_mode`: one of `exact`, `startsWith`, `contains`. Default is `exact`.
- `max_results`: maximum number of matching objects to fully read. Default is `10`.
- `options`: MidPoint read/search options. Defaults to `["raw"]`.
- `include`: extra fields to include on follow-up object reads.
- `exclude`: fields to exclude on follow-up object reads.

### `midpoint_describe_object_by_name`

Finds an object by name and returns a compact human-readable summary instead of raw JSON.

Example:

```json
{
  "endpoint": "roles",
  "name": "mcp-demo-role"
}
```

### `midpoint_describe_object_by_oid`

Reads an object by OID and returns a compact human-readable summary.

### `midpoint_describe_user_access`

Looks up a user by name and summarizes assignments, parent org, and effective memberships.

Example:

```json
{
  "name": "administrator"
}
```

### `midpoint_list_objects`

Lists a collection endpoint using `GET /ws/rest/{endpoint}`.

Example arguments:

```json
{
  "endpoint": "resources"
}
```

## Notes

- The server is read-only by design.
- The implementation is pinned to FastMCP `3.1.1` in `requirements.txt`.
- Search uses `POST /ws/rest/{endpoint}/search`, following the MidPoint REST examples.
- For full object details, `midpoint_get_object` is the safest default because the docs explicitly document `GET /ws/rest/{endpoint}/{oid}?options=raw` for reading an object with its properties.
- Collection `GET` and `/search` return whatever MidPoint returns for that endpoint. If you need every property for a specific object, read it by OID with `midpoint_get_object`.
- `midpoint_get_objects_by_name` is the most convenient option when callers know the object name but not the OID.
- The `describe_*` tools are intended for natural-language client experiences. They keep the full structured payload in `structuredContent` while making the visible text much easier to read.
- When running in Docker on macOS or Windows, `host.docker.internal` is usually the correct hostname for reaching a MidPoint instance running on the host machine.
- HTTP mode is the recommended option for remote IDE and agent integrations.
- Direct HTTPS is available, but reverse-proxy TLS termination is usually the cleaner production deployment model.
