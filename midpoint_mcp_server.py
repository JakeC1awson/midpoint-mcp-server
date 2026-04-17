#!/usr/bin/env python3
"""MidPoint MCP server implemented with FastMCP."""

from __future__ import annotations

import base64
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import MultiAuth
from fastmcp.server.auth.oidc_proxy import OIDCProxy
from fastmcp.server.auth.providers.jwt import JWTVerifier
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse


SUPPORTED_ENDPOINTS: Tuple[str, ...] = (
    "accessCertificationCampaigns",
    "accessCertificationDefinitions",
    "archetypes",
    "cases",
    "connectorHosts",
    "connectors",
    "dashboards",
    "forms",
    "functionLibraries",
    "genericObjects",
    "lookupTables",
    "nodes",
    "objectCollections",
    "objectTemplates",
    "orgs",
    "reportData",
    "reports",
    "resources",
    "roles",
    "securityPolicies",
    "sequences",
    "services",
    "shadows",
    "systemConfigurations",
    "tasks",
    "users",
    "valuePolicies",
)

NAME_MATCH_MODES: Tuple[str, ...] = ("exact", "startsWith", "contains")
AUTH_MODES: Tuple[str, ...] = ("none", "jwt", "oidc", "oidc+jwt")


def load_dotenv(path: str) -> Dict[str, str]:
    env: Dict[str, str] = {}
    if not os.path.exists(path):
        return env

    with open(path, "r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if value.startswith(("'", '"')) and value.endswith(("'", '"')) and len(value) >= 2:
                value = value[1:-1]
            env[key] = value

    return env


def is_debug_enabled() -> bool:
    value = os.getenv("MIDPOINT_MCP_DEBUG", "").strip().lower()
    if not value:
        value = load_dotenv(".env").get("MIDPOINT_MCP_DEBUG", "").strip().lower()
    return value in {"1", "true", "yes"}


def get_runtime_setting(name: str, default: str = "") -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    return load_dotenv(".env").get(name, default).strip()


def is_truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def split_csv(value: str) -> List[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def parse_json_object(value: str, setting_name: str) -> Optional[Dict[str, str]]:
    raw = value.strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ToolError(f"{setting_name} must contain valid JSON") from exc
    if not isinstance(parsed, dict) or not all(
        isinstance(key, str) and isinstance(item, str) for key, item in parsed.items()
    ):
        raise ToolError(f"{setting_name} must be a JSON object with string keys and values")
    return parsed


def optional_string_or_list(values: List[str]) -> Optional[str | List[str]]:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return values


def required_setting(name: str) -> str:
    value = get_runtime_setting(name).strip()
    if not value:
        raise ToolError(f"Missing required setting: {name}")
    return value


def get_auth_mode() -> str:
    raw = get_runtime_setting("MIDPOINT_MCP_AUTH_MODE", "none").strip().lower()
    normalized = raw.replace("_", "-")
    aliases = {
        "": "none",
        "disabled": "none",
        "off": "none",
        "oidc-proxy": "oidc",
        "oidc_proxy": "oidc",
        "hybrid": "oidc+jwt",
        "multi": "oidc+jwt",
        "oidc-jwt": "oidc+jwt",
    }
    mode = aliases.get(normalized, normalized)
    if mode not in AUTH_MODES:
        raise ToolError(
            "Unsupported MIDPOINT_MCP_AUTH_MODE "
            f"'{raw}'. Supported values: {', '.join(AUTH_MODES)}"
        )
    return mode


def get_auth_scopes() -> List[str]:
    return split_csv(get_runtime_setting("MIDPOINT_MCP_AUTH_REQUIRED_SCOPES"))


def build_jwt_verifier(required_scopes: List[str]) -> JWTVerifier:
    jwks_uri = get_runtime_setting("MIDPOINT_MCP_AUTH_JWKS_URI")
    public_key = get_runtime_setting("MIDPOINT_MCP_AUTH_PUBLIC_KEY")
    if bool(jwks_uri) == bool(public_key):
        raise ToolError(
            "Configure exactly one of MIDPOINT_MCP_AUTH_JWKS_URI or MIDPOINT_MCP_AUTH_PUBLIC_KEY "
            "for JWT authentication"
        )

    issuer = optional_string_or_list(split_csv(get_runtime_setting("MIDPOINT_MCP_AUTH_ISSUER")))
    audience = optional_string_or_list(split_csv(get_runtime_setting("MIDPOINT_MCP_AUTH_AUDIENCE")))
    algorithm = get_runtime_setting("MIDPOINT_MCP_AUTH_ALGORITHM") or None
    base_url = get_runtime_setting("MIDPOINT_MCP_PUBLIC_BASE_URL") or None
    ssrf_safe = is_truthy(get_runtime_setting("MIDPOINT_MCP_AUTH_SSRF_SAFE", "false"))

    return JWTVerifier(
        public_key=public_key or None,
        jwks_uri=jwks_uri or None,
        issuer=issuer,
        audience=audience,
        algorithm=algorithm,
        required_scopes=required_scopes or None,
        base_url=base_url,
        ssrf_safe=ssrf_safe,
    )


def build_oidc_proxy(required_scopes: List[str]) -> OIDCProxy:
    config_url = required_setting("MIDPOINT_MCP_AUTH_OIDC_CONFIG_URL")
    client_id = required_setting("MIDPOINT_MCP_AUTH_CLIENT_ID")
    client_secret = required_setting("MIDPOINT_MCP_AUTH_CLIENT_SECRET")
    base_url = required_setting("MIDPOINT_MCP_PUBLIC_BASE_URL")

    audience = get_runtime_setting("MIDPOINT_MCP_AUTH_AUDIENCE") or None
    redirect_path = get_runtime_setting("MIDPOINT_MCP_AUTH_REDIRECT_PATH") or None
    allowed_client_redirect_uris = split_csv(
        get_runtime_setting("MIDPOINT_MCP_AUTH_ALLOWED_CLIENT_REDIRECT_URIS")
    ) or None
    token_endpoint_auth_method = (
        get_runtime_setting("MIDPOINT_MCP_AUTH_TOKEN_ENDPOINT_AUTH_METHOD") or None
    )
    jwt_signing_key = get_runtime_setting("MIDPOINT_MCP_AUTH_JWT_SIGNING_KEY") or None
    timeout_seconds_raw = get_runtime_setting("MIDPOINT_MCP_AUTH_TIMEOUT_SECONDS", "10") or "10"
    require_authorization_consent = is_truthy(
        get_runtime_setting("MIDPOINT_MCP_AUTH_REQUIRE_CONSENT", "true")
    )
    enable_cimd = is_truthy(get_runtime_setting("MIDPOINT_MCP_AUTH_ENABLE_CIMD", "true"))
    verify_id_token = is_truthy(get_runtime_setting("MIDPOINT_MCP_AUTH_VERIFY_ID_TOKEN", "false"))
    extra_authorize_params = parse_json_object(
        get_runtime_setting("MIDPOINT_MCP_AUTH_EXTRA_AUTHORIZE_PARAMS_JSON"),
        "MIDPOINT_MCP_AUTH_EXTRA_AUTHORIZE_PARAMS_JSON",
    )
    extra_token_params = parse_json_object(
        get_runtime_setting("MIDPOINT_MCP_AUTH_EXTRA_TOKEN_PARAMS_JSON"),
        "MIDPOINT_MCP_AUTH_EXTRA_TOKEN_PARAMS_JSON",
    )

    return OIDCProxy(
        config_url=config_url,
        client_id=client_id,
        client_secret=client_secret,
        audience=audience,
        timeout_seconds=int(timeout_seconds_raw),
        required_scopes=required_scopes or None,
        verify_id_token=verify_id_token,
        base_url=base_url,
        redirect_path=redirect_path,
        allowed_client_redirect_uris=allowed_client_redirect_uris,
        token_endpoint_auth_method=token_endpoint_auth_method,
        jwt_signing_key=jwt_signing_key,
        require_authorization_consent=require_authorization_consent,
        extra_authorize_params=extra_authorize_params,
        extra_token_params=extra_token_params,
        enable_cimd=enable_cimd,
    )


class OriginValidationMiddleware(BaseHTTPMiddleware):
    """Reject HTTP/WebSocket requests whose Origin header is not in the allowlist.

    Prevents DNS rebinding attacks as required by the MCP 2025-11-25 spec
    (Transports § Security Warning).
    """

    def __init__(self, app: Any, allowed_origins: frozenset) -> None:
        super().__init__(app)
        self._allowed = allowed_origins

    async def dispatch(self, request: Request, call_next: Any) -> Any:
        origin = request.headers.get("origin")
        if origin is not None and origin not in self._allowed:
            logger.warning("Rejected request with disallowed Origin: %s", origin)
            return PlainTextResponse("Forbidden", status_code=403)
        return await call_next(request)


def build_origin_middleware(host: str, port: int) -> Middleware:
    """Build an Origin allowlist from host/port and optional env overrides."""
    allowed: set = set()

    # Derive scheme-less host candidates from the bind address.
    # When binding to 0.0.0.0 / :: we still only trust localhost variants
    # because that is what browser-originated requests carry.
    if host in ("0.0.0.0", "::", ""):
        candidate_hosts = ["localhost", "127.0.0.1"]
    elif host in ("127.0.0.1", "localhost", "::1"):
        candidate_hosts = ["localhost", "127.0.0.1"]
    else:
        candidate_hosts = [host]

    for h in candidate_hosts:
        for scheme in ("http", "https"):
            allowed.add(f"{scheme}://{h}")
            allowed.add(f"{scheme}://{h}:{port}")

    # Include origin derived from the public base URL (for reverse-proxy deployments).
    public_base_url = get_runtime_setting("MIDPOINT_MCP_PUBLIC_BASE_URL").rstrip("/")
    if public_base_url:
        parsed = urllib.parse.urlparse(public_base_url)
        if parsed.scheme and parsed.netloc:
            allowed.add(f"{parsed.scheme}://{parsed.netloc}")

    # Allow operator-configured extra origins (comma-separated).
    for extra in split_csv(get_runtime_setting("MIDPOINT_MCP_ALLOWED_ORIGINS")):
        allowed.add(extra.rstrip("/"))

    logger.debug("Origin allowlist: %s", allowed)
    return Middleware(OriginValidationMiddleware, allowed_origins=frozenset(allowed))


def build_auth_provider() -> Any:
    mode = get_auth_mode()
    if mode == "none":
        return None

    required_scopes = get_auth_scopes()

    if mode == "jwt":
        return build_jwt_verifier(required_scopes)
    if mode == "oidc":
        return build_oidc_proxy(required_scopes)
    if mode == "oidc+jwt":
        return MultiAuth(
            server=build_oidc_proxy(required_scopes),
            verifiers=[build_jwt_verifier(required_scopes)],
            required_scopes=required_scopes or None,
        )

    raise ToolError(f"Unsupported MIDPOINT_MCP_AUTH_MODE: {mode}")


@dataclass
class MidPointConfig:
    base_url: str
    username: str
    password: str
    timeout_seconds: int = 30
    verify_tls: bool = True

    @classmethod
    def from_env(cls) -> "MidPointConfig":
        file_env = load_dotenv(".env")
        base_url = os.getenv("MIDPOINT_BASE_URL", file_env.get("MIDPOINT_BASE_URL", "")).strip()
        username = os.getenv("MIDPOINT_USERNAME", file_env.get("MIDPOINT_USERNAME", "")).strip()
        password = os.getenv("MIDPOINT_PASSWORD", file_env.get("MIDPOINT_PASSWORD", ""))

        timeout_raw = os.getenv("MIDPOINT_TIMEOUT_SECONDS", file_env.get("MIDPOINT_TIMEOUT_SECONDS", "30"))
        verify_raw = os.getenv("MIDPOINT_VERIFY_TLS", file_env.get("MIDPOINT_VERIFY_TLS", "true"))

        missing = [
            name
            for name, value in (
                ("MIDPOINT_BASE_URL", base_url),
                ("MIDPOINT_USERNAME", username),
                ("MIDPOINT_PASSWORD", password),
            )
            if not value
        ]
        if missing:
            raise ToolError(f"Missing required MidPoint configuration: {', '.join(missing)}")

        return cls(
            base_url=base_url.rstrip("/"),
            username=username,
            password=password,
            timeout_seconds=int(timeout_raw),
            verify_tls=verify_raw.strip().lower() not in {"0", "false", "no"},
        )


class MidPointClient:
    def __init__(self, config: MidPointConfig) -> None:
        self.config = config
        token = base64.b64encode(
            f"{config.username}:{config.password}".encode("utf-8")
        ).decode("ascii")
        self._auth_header = f"Basic {token}"

        if config.verify_tls:
            self._ssl_context = None
        else:
            import ssl

            self._ssl_context = ssl._create_unverified_context()

    def get_object(
        self,
        endpoint: str,
        oid: str,
        options: Optional[List[str]] = None,
        include: Optional[List[str]] = None,
        exclude: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        self._validate_endpoint(endpoint)
        if not oid.strip():
            raise ToolError("oid must not be empty")

        query_params = []
        for value in options or ["raw"]:
            query_params.append(("options", value))
        for value in include or []:
            query_params.append(("include", value))
        for value in exclude or []:
            query_params.append(("exclude", value))

        path = f"/ws/rest/{endpoint}/{urllib.parse.quote(oid.strip())}"
        return self._request("GET", path, query_params=query_params)

    def search_objects(
        self,
        endpoint: str,
        query_text: Optional[str] = None,
        query: Optional[Dict[str, Any]] = None,
        options: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        self._validate_endpoint(endpoint)

        if query is not None:
            body = query
        elif query_text and query_text.strip():
            body = {"query": {"filter": {"text": query_text.strip()}}}
        else:
            body = {}

        query_params = [("options", value) for value in (options or ["raw"])]
        return self._request(
            "POST",
            f"/ws/rest/{endpoint}/search",
            body=body,
            query_params=query_params,
        )

    def get_objects_by_name(
        self,
        endpoint: str,
        name: str,
        match_mode: str = "exact",
        options: Optional[List[str]] = None,
        include: Optional[List[str]] = None,
        exclude: Optional[List[str]] = None,
        max_results: int = 10,
    ) -> Dict[str, Any]:
        self._validate_endpoint(endpoint)
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ToolError("name must not be empty")
        if match_mode not in NAME_MATCH_MODES:
            raise ToolError(
                f"Unsupported match_mode '{match_mode}'. Supported values: {', '.join(NAME_MATCH_MODES)}"
            )
        if max_results < 1:
            raise ToolError("max_results must be greater than 0")

        query_text = self._build_name_query(cleaned_name, match_mode)
        search_response = self.search_objects(
            endpoint=endpoint,
            query_text=query_text,
            options=options,
        )

        matched_objects = self._extract_object_list(search_response.get("body"))
        detailed_results = []

        for matched in matched_objects[:max_results]:
            oid = self._extract_oid(matched)
            if not oid:
                continue
            detailed_results.append(
                self.get_object(
                    endpoint=endpoint,
                    oid=oid,
                    options=options,
                    include=include,
                    exclude=exclude,
                )
            )

        return {
            "endpoint": endpoint,
            "name": cleaned_name,
            "matchMode": match_mode,
            "queryText": query_text,
            "searchResultCount": len(matched_objects),
            "returnedResultCount": len(detailed_results),
            "truncated": len(matched_objects) > len(detailed_results),
            "matches": detailed_results,
        }

    def list_objects(
        self,
        endpoint: str,
        options: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        self._validate_endpoint(endpoint)
        query_params = [("options", value) for value in (options or ["raw"])]
        return self._request("GET", f"/ws/rest/{endpoint}", query_params=query_params)

    def health_check(self) -> Dict[str, Any]:
        response = self.list_objects("users", options=["raw"])
        return {
            "status": "healthy" if response["status"] == 200 else "degraded",
            "baseUrl": self.config.base_url,
            "request": response["request"],
            "httpStatus": response["status"],
        }

    def _validate_endpoint(self, endpoint: str) -> None:
        if endpoint not in SUPPORTED_ENDPOINTS:
            raise ToolError(
                f"Unsupported endpoint '{endpoint}'. Supported endpoints: {', '.join(SUPPORTED_ENDPOINTS)}"
            )

    def _build_name_query(self, name: str, match_mode: str) -> str:
        escaped_name = name.replace("\\", "\\\\").replace('"', '\\"')
        operator = {
            "exact": "=",
            "startsWith": "startsWith",
            "contains": "contains",
        }[match_mode]
        return f'name {operator} "{escaped_name}"'

    def _extract_object_list(self, payload: Any) -> List[Dict[str, Any]]:
        if not isinstance(payload, dict):
            return []
        object_wrapper = payload.get("object")
        if not isinstance(object_wrapper, dict):
            return []
        object_list = object_wrapper.get("object")
        if isinstance(object_list, list):
            return [item for item in object_list if isinstance(item, dict)]
        if isinstance(object_list, dict):
            return [object_list]
        return []

    def _extract_oid(self, payload: Dict[str, Any]) -> Optional[str]:
        oid = payload.get("oid")
        if isinstance(oid, str) and oid.strip():
            return oid.strip()
        return None

    def _request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        query_params: Optional[Iterable[Tuple[str, str]]] = None,
    ) -> Dict[str, Any]:
        url = f"{self.config.base_url}{path}"
        if query_params:
            url = f"{url}?{urllib.parse.urlencode(list(query_params), doseq=True)}"

        data = None
        headers = {
            "Authorization": self._auth_header,
            "Accept": "application/json",
        }
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        logger.info("MidPoint REST %s %s", method, url)
        request = urllib.request.Request(url=url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(
                request,
                timeout=self.config.timeout_seconds,
                context=self._ssl_context,
            ) as response:
                raw = response.read().decode("utf-8")
                return {
                    "status": response.status,
                    "headers": dict(response.headers.items()),
                    "body": json.loads(raw) if raw else None,
                    "request": {"method": method, "url": url},
                }
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                payload: Any = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                payload = raw
            raise ToolError(
                f"MidPoint REST request failed with status {exc.code}: {payload}"
            ) from exc
        except urllib.error.URLError as exc:
            raise ToolError(f"Unable to reach MidPoint REST API: {exc.reason}") from exc


def get_client() -> MidPointClient:
    return MidPointClient(MidPointConfig.from_env())


def first_object_from_response(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    matches = payload.get("matches")
    if not isinstance(matches, list) or not matches:
        return None
    first_match = matches[0]
    if not isinstance(first_match, dict):
        return None
    body = first_match.get("body")
    if not isinstance(body, dict):
        return None
    for value in body.values():
        if isinstance(value, dict):
            return value
    return None


def first_object_type_from_response(payload: Dict[str, Any]) -> str:
    matches = payload.get("matches")
    if not isinstance(matches, list) or not matches:
        return "object"
    first_match = matches[0]
    if not isinstance(first_match, dict):
        return "object"
    body = first_match.get("body")
    if not isinstance(body, dict) or not body:
        return "object"
    return next(iter(body.keys()))


def ref_list(value: Any) -> List[Dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        return [value]
    return []


def describe_reference(ref: Dict[str, Any]) -> str:
    ref_type = ref.get("type", "object")
    oid = ref.get("oid", "unknown")
    relation = ref.get("relation", "org:default")
    return f"{ref_type} {oid} ({relation})"


def summarize_generic_object(object_type: str, obj: Dict[str, Any]) -> str:
    lines = [
        f"{object_type.capitalize()} '{obj.get('name', 'unknown')}'",
        f"OID: {obj.get('oid', 'unknown')}",
    ]
    if obj.get("displayName"):
        lines.append(f"Display name: {obj['displayName']}")
    if obj.get("description"):
        lines.append(f"Description: {obj['description']}")
    activation = obj.get("activation")
    if isinstance(activation, dict) and activation.get("effectiveStatus"):
        lines.append(f"Effective status: {activation['effectiveStatus']}")
    return "\n".join(lines)


def summarize_user_object(obj: Dict[str, Any]) -> str:
    lines = [
        f"User '{obj.get('name', 'unknown')}'",
        f"OID: {obj.get('oid', 'unknown')}",
    ]
    if obj.get("fullName"):
        lines.append(f"Full name: {obj['fullName']}")
    if obj.get("emailAddress"):
        lines.append(f"Email: {obj['emailAddress']}")
    activation = obj.get("activation")
    if isinstance(activation, dict) and activation.get("effectiveStatus"):
        lines.append(f"Effective status: {activation['effectiveStatus']}")

    assignments = ref_list(obj.get("assignment"))
    if assignments:
        lines.append("Assignments:")
        for assignment in assignments:
            target = assignment.get("targetRef")
            if isinstance(target, dict):
                lines.append(f"- {describe_reference(target)}")

    memberships = ref_list(obj.get("roleMembershipRef"))
    if memberships:
        lines.append("Effective memberships:")
        for membership in memberships:
            lines.append(f"- {describe_reference(membership)}")

    parent_org = obj.get("parentOrgRef")
    if isinstance(parent_org, dict):
        lines.append(f"Parent org: {describe_reference(parent_org)}")

    return "\n".join(lines)


def summarize_role_object(obj: Dict[str, Any]) -> str:
    lines = [
        f"Role '{obj.get('name', 'unknown')}'",
        f"OID: {obj.get('oid', 'unknown')}",
    ]
    if obj.get("displayName"):
        lines.append(f"Display name: {obj['displayName']}")
    activation = obj.get("activation")
    if isinstance(activation, dict) and activation.get("effectiveStatus"):
        lines.append(f"Effective status: {activation['effectiveStatus']}")

    inducements = ref_list(obj.get("inducement"))
    if inducements:
        lines.append("Inducements:")
        for inducement in inducements:
            target = inducement.get("targetRef")
            if isinstance(target, dict):
                lines.append(f"- {describe_reference(target)}")

    return "\n".join(lines)


def summarize_object(object_type: str, obj: Dict[str, Any]) -> str:
    if object_type == "user":
        return summarize_user_object(obj)
    if object_type == "role":
        return summarize_role_object(obj)
    return summarize_generic_object(object_type, obj)


def summarize_named_result(payload: Dict[str, Any]) -> str:
    object_type = first_object_type_from_response(payload)
    obj = first_object_from_response(payload)
    if obj is None:
        return f"No matching {object_type} was found."

    lines = [summarize_object(object_type, obj)]
    search_count = payload.get("searchResultCount", 0)
    if isinstance(search_count, int) and search_count > 1:
        lines.append(f"Additional matches found: {search_count - 1}")
    return "\n".join(lines)


def summarize_oid_result(payload: Dict[str, Any]) -> str:
    body = payload.get("body")
    if not isinstance(body, dict) or not body:
        return "No object details were returned."
    object_type = next(iter(body.keys()))
    obj = body[object_type]
    if not isinstance(obj, dict):
        return "No object details were returned."
    return summarize_object(object_type, obj)


mcp = FastMCP(
    name="midpoint-mcp",
    instructions=(
        "Provides read-only MidPoint REST access for object GET, collection list, "
        "endpoint search operations, and human-friendly object summaries. "
        "Prefer the describe tools for end-user answers and the raw tools for full JSON. "
        "Configure MIDPOINT_BASE_URL, MIDPOINT_USERNAME, and MIDPOINT_PASSWORD in the server environment. "
        "Optional HTTP authentication can be enabled with MIDPOINT_MCP_AUTH_MODE."
    ),
    mask_error_details=not is_debug_enabled(),
    on_duplicate="error",
    auth=build_auth_provider(),
)


@mcp.custom_route("/health", methods=["GET"])
async def http_health_check(_request: Request) -> PlainTextResponse:
    return PlainTextResponse("OK")


@mcp.custom_route("/health/details", methods=["GET"])
async def http_health_details(_request: Request) -> JSONResponse:
    payload = get_client().health_check()
    status_code = 200 if payload["status"] == "healthy" else 503
    return JSONResponse(payload, status_code=status_code)


@mcp.tool(name="midpoint_list_supported_endpoints")
def midpoint_list_supported_endpoints() -> Dict[str, Any]:
    """Return the MidPoint 4.10 REST object endpoints supported by this server."""
    return {
        "supportedEndpoints": list(SUPPORTED_ENDPOINTS),
        "count": len(SUPPORTED_ENDPOINTS),
    }


@mcp.tool(name="midpoint_health_check")
def midpoint_health_check() -> str:
    """Verify that the configured MidPoint REST API is reachable."""
    payload = get_client().health_check()
    return f"MidPoint REST API is {payload['status']} at {payload['baseUrl']}."


@mcp.tool(name="midpoint_get_object")
def midpoint_get_object(
    endpoint: str,
    oid: str,
    options: Optional[List[str]] = None,
    include: Optional[List[str]] = None,
    exclude: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Read a single MidPoint object by endpoint and OID, returning the full JSON payload from the REST API."""
    return get_client().get_object(
        endpoint=endpoint,
        oid=oid,
        options=options,
        include=include,
        exclude=exclude,
    )


@mcp.tool(name="midpoint_search_objects")
def midpoint_search_objects(
    endpoint: str,
    query_text: Optional[str] = None,
    query: Optional[Dict[str, Any]] = None,
    options: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Search MidPoint objects on a specific endpoint using query text or a full JSON query body."""
    return get_client().search_objects(
        endpoint=endpoint,
        query_text=query_text,
        query=query,
        options=options,
    )


@mcp.tool(name="midpoint_get_objects_by_name")
def midpoint_get_objects_by_name(
    endpoint: str,
    name: str,
    match_mode: str = "exact",
    max_results: int = 10,
    options: Optional[List[str]] = None,
    include: Optional[List[str]] = None,
    exclude: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Find MidPoint objects by name, then read each matching object by OID to return full object properties."""
    return get_client().get_objects_by_name(
        endpoint=endpoint,
        name=name,
        match_mode=match_mode,
        max_results=max_results,
        options=options,
        include=include,
        exclude=exclude,
    )


@mcp.tool(name="midpoint_describe_object_by_name")
def midpoint_describe_object_by_name(
    endpoint: str,
    name: str,
    match_mode: str = "exact",
    max_results: int = 10,
) -> str:
    """Find an object by name and return a human-friendly summary instead of raw JSON."""
    payload = get_client().get_objects_by_name(
        endpoint=endpoint,
        name=name,
        match_mode=match_mode,
        max_results=max_results,
        options=["raw"],
    )
    return summarize_named_result(payload)


@mcp.tool(name="midpoint_describe_object_by_oid")
def midpoint_describe_object_by_oid(endpoint: str, oid: str) -> str:
    """Read an object by OID and return a human-friendly summary instead of raw JSON."""
    payload = get_client().get_object(endpoint=endpoint, oid=oid, options=["raw"])
    return summarize_oid_result(payload)


@mcp.tool(name="midpoint_describe_user_access")
def midpoint_describe_user_access(name: str, match_mode: str = "exact") -> str:
    """Describe a user's assignments, parent org, and effective memberships in user-facing text."""
    payload = get_client().get_objects_by_name(
        endpoint="users",
        name=name,
        match_mode=match_mode,
        max_results=1,
        options=["raw"],
    )
    return summarize_named_result(payload)


@mcp.tool(name="midpoint_list_objects")
def midpoint_list_objects(
    endpoint: str,
    options: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """List objects from a MidPoint collection endpoint using GET, returning the raw JSON payload."""
    return get_client().list_objects(endpoint=endpoint, options=options)


if __name__ == "__main__":
    transport = get_runtime_setting("MIDPOINT_MCP_TRANSPORT", "stdio").lower() or "stdio"
    auth_mode = get_auth_mode()
    host = get_runtime_setting("MIDPOINT_MCP_HOST", "127.0.0.1") or "127.0.0.1"
    port = int(get_runtime_setting("MIDPOINT_MCP_PORT", "8000") or "8000")
    certfile = get_runtime_setting("MIDPOINT_MCP_SSL_CERTFILE")
    keyfile = get_runtime_setting("MIDPOINT_MCP_SSL_KEYFILE")
    stateless_http = is_truthy(get_runtime_setting("MIDPOINT_MCP_STATELESS_HTTP", "false"))

    if transport == "stdio":
        if auth_mode != "none":
            raise SystemExit(
                "MIDPOINT_MCP_AUTH_MODE is only supported for HTTP/HTTPS transports. "
                "Set MIDPOINT_MCP_TRANSPORT=http or disable authentication."
            )
        mcp.run()
    elif transport == "http":
        if certfile and not keyfile or keyfile and not certfile:
            raise SystemExit("Both MIDPOINT_MCP_SSL_CERTFILE and MIDPOINT_MCP_SSL_KEYFILE are required for HTTPS")
        import uvicorn

        origin_middleware = build_origin_middleware(host, port)
        app = mcp.http_app(stateless_http=stateless_http, middleware=[origin_middleware])
        uvicorn_kwargs: Dict[str, Any] = {"host": host, "port": port}
        if certfile:
            uvicorn_kwargs["ssl_certfile"] = certfile
            uvicorn_kwargs["ssl_keyfile"] = keyfile
        uvicorn.run(app, **uvicorn_kwargs)
    else:
        raise SystemExit(f"Unsupported MIDPOINT_MCP_TRANSPORT: {transport}")
