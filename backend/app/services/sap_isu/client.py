"""SAP IS-U connectors: a deterministic mock and an OData (SAP Gateway) client.

``get_client(settings)`` returns the connector for the current configuration. The OData
client is only used when SAP_ISU_MODE=odata *and* a base URL plus credentials are set;
otherwise the mock is used and ``resolve_mode`` explains why.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx

from app.config import Settings
from app.services.sap_isu import mapping as m


class SapIsuError(Exception):
    """A failed SAP call. ``retryable`` tells the outbox whether to try again later."""

    def __init__(self, message: str, *, retryable: bool = True, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.status_code = status_code

    def __str__(self) -> str:
        return self.message


class SapIsuClient(Protocol):
    mode: str

    def upsert(
        self,
        object_type: str,
        payload: dict[str, Any],
        *,
        existing_key: str | None = None,
        local_ref: tuple[str, int] | None = None,
    ) -> str: ...

    def upsert_business_partner(self, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str: ...
    def upsert_contract_account(self, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str: ...
    def upsert_connection_object(self, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str: ...
    def upsert_premise(self, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str: ...
    def upsert_installation(self, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str: ...
    def upsert_contract(self, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str: ...
    def upsert_device(self, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str: ...
    def upload_meter_reading(self, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str: ...
    def post_billing_document(self, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str: ...
    def post_payment(self, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str: ...
    def end_contract(self, contract_key: str, payload: dict[str, Any]) -> str: ...
    def get_status(self, *, probe: bool = False) -> dict[str, Any]: ...
    def close(self) -> None: ...


class _NamedOperations:
    """Per-object convenience methods on top of a generic ``upsert``."""

    def upsert(self, object_type: str, payload: dict[str, Any], *, existing_key: str | None = None, local_ref: tuple[str, int] | None = None) -> str:  # pragma: no cover - abstract
        raise NotImplementedError

    def upsert_business_partner(self, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
        return self.upsert(m.BUSINESS_PARTNER, payload, existing_key=existing_key, local_ref=local_ref)

    def upsert_contract_account(self, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
        return self.upsert(m.CONTRACT_ACCOUNT, payload, existing_key=existing_key, local_ref=local_ref)

    def upsert_connection_object(self, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
        return self.upsert(m.CONNECTION_OBJECT, payload, existing_key=existing_key, local_ref=local_ref)

    def upsert_premise(self, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
        return self.upsert(m.PREMISE, payload, existing_key=existing_key, local_ref=local_ref)

    def upsert_installation(self, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
        return self.upsert(m.INSTALLATION, payload, existing_key=existing_key, local_ref=local_ref)

    def upsert_contract(self, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
        return self.upsert(m.CONTRACT, payload, existing_key=existing_key, local_ref=local_ref)

    def upsert_device(self, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
        return self.upsert(m.DEVICE, payload, existing_key=existing_key, local_ref=local_ref)

    def upload_meter_reading(self, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
        return self.upsert(m.METER_READING_DOCUMENT, payload, existing_key=existing_key, local_ref=local_ref)

    def post_billing_document(self, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
        return self.upsert(m.PRINT_DOCUMENT, payload, existing_key=existing_key, local_ref=local_ref)

    def post_payment(self, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
        return self.upsert(m.PAYMENT_DOCUMENT, payload, existing_key=existing_key, local_ref=local_ref)

    def end_contract(self, contract_key: str, payload: dict[str, Any]) -> str:
        # In IS-U a move-out is its own business process (move-out document). Exposed
        # services commonly accept it as an update of the contract's MoveOutDate.
        return self.upsert(m.CONTRACT, payload, existing_key=contract_key)


# --------------------------------------------------------------------------- mock


# Deterministic SAP-style number ranges per object: key = base + local id, zero padded.
_MOCK_KEY_RULES: dict[str, tuple[int, int]] = {
    m.BUSINESS_PARTNER: (1_000_000_000, 10),
    m.CONTRACT_ACCOUNT: (200_000_000_000, 12),
    m.CONNECTION_OBJECT: (4_000_000_000, 10),
    m.PREMISE: (5_000_000_000, 10),
    m.INSTALLATION: (6_000_000_000, 10),
    m.CONTRACT: (7_000_000_000, 10),
    m.DEVICE: (800_000_000_000_000_000, 18),
    m.METER_READING_DOCUMENT: (9_000_000_000, 10),
    m.PRINT_DOCUMENT: (300_000_000_000, 12),
    m.PAYMENT_DOCUMENT: (500_000_000_000, 12),
}

# Minimal required references, so the mock rejects payloads a real system would reject.
_MOCK_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    m.CONTRACT_ACCOUNT: ("BusinessPartner",),
    m.PREMISE: ("ConnectionObject",),
    m.INSTALLATION: ("Premise", "Division"),
    m.CONTRACT: ("ContractAccount", "Installation"),
    m.METER_READING_DOCUMENT: ("DeviceID", "MeterReadingResult"),
    m.PRINT_DOCUMENT: ("ContractAccount", "Contract"),
    m.PAYMENT_DOCUMENT: ("ContractAccount",),
}

# Process-wide store so objects "exist" across requests while the API runs.
_MOCK_STORE: dict[tuple[str, str], dict[str, Any]] = {}
_MOCK_LOCK = threading.Lock()


def reset_mock_store() -> None:
    with _MOCK_LOCK:
        _MOCK_STORE.clear()


class MockSapIsuClient(_NamedOperations):
    """In-process connector with deterministic keys derived from local ids. No network.

    ``fail_entities`` maps (local entity type, local id) to the number of upcoming calls
    for that record that should fail with a retryable error (to exercise retries).
    """

    mode = "mock"

    def __init__(self, *, fail_entities: dict[tuple[str, int], int] | None = None) -> None:
        self.fail_entities = dict(fail_entities or {})
        self.calls: list[tuple[str, str]] = []

    @staticmethod
    def key_for(object_type: str, local_id: int) -> str:
        base, width = _MOCK_KEY_RULES[object_type]
        return str(base + local_id).zfill(width)

    def upsert(
        self,
        object_type: str,
        payload: dict[str, Any],
        *,
        existing_key: str | None = None,
        local_ref: tuple[str, int] | None = None,
    ) -> str:
        if object_type not in _MOCK_KEY_RULES:
            raise SapIsuError(f"Unknown SAP object type {object_type}.", retryable=False)
        if local_ref is not None and self.fail_entities.get(local_ref, 0) > 0:
            self.fail_entities[local_ref] -= 1
            raise SapIsuError("Simulated SAP outage (mock connector).", retryable=True, status_code=503)
        missing = [f for f in _MOCK_REQUIRED_FIELDS.get(object_type, ()) if not payload.get(f)]
        if missing:
            raise SapIsuError(
                f"{object_type}: required field(s) {', '.join(missing)} missing.",
                retryable=False,
                status_code=400,
            )
        if existing_key:
            key = existing_key
        elif local_ref is not None:
            key = self.key_for(object_type, local_ref[1])
        else:
            raise SapIsuError(f"{object_type}: cannot derive a key without a local reference.", retryable=False)
        with _MOCK_LOCK:
            _MOCK_STORE[(object_type, key)] = dict(payload)
        self.calls.append((object_type, key))
        return key

    def get_status(self, *, probe: bool = False) -> dict[str, Any]:
        with _MOCK_LOCK:
            stored = len(_MOCK_STORE)
        return {"mode": self.mode, "reachable": True, "stored_objects": stored}

    def close(self) -> None:
        return None


# -------------------------------------------------------------------------- OData


@dataclass(frozen=True)
class EntitySet:
    path: str
    key_property: str


def build_entity_sets(service_path: str, overrides_json: str = "") -> dict[str, EntitySet]:
    """Default entity sets ``<service>/<Object>Set`` plus JSON overrides.

    An override value is either a path string (absolute when it starts with "/",
    otherwise relative to the service path) or {"path": ..., "key": ...}.
    Raises ValueError for malformed overrides.
    """
    root = "/" + service_path.strip("/") if service_path.strip("/") else ""
    sets = {obj: EntitySet(f"{root}/{obj}Set", obj) for obj in m.SAP_OBJECT_TYPES}
    if not overrides_json.strip():
        return sets
    try:
        raw = json.loads(overrides_json)
    except json.JSONDecodeError as exc:
        raise ValueError("SAP_ISU_ENTITY_SET_OVERRIDES is not valid JSON.") from exc
    if not isinstance(raw, dict):
        raise ValueError("SAP_ISU_ENTITY_SET_OVERRIDES must be a JSON object.")
    for obj, value in raw.items():
        if obj not in sets:
            raise ValueError(f"SAP_ISU_ENTITY_SET_OVERRIDES: unknown object type {obj!r}.")
        if isinstance(value, str):
            path, key = value, obj
        elif isinstance(value, dict) and isinstance(value.get("path"), str):
            path, key = value["path"], str(value.get("key") or obj)
        else:
            raise ValueError(f"SAP_ISU_ENTITY_SET_OVERRIDES: invalid value for {obj!r}.")
        if not path.startswith("/"):
            path = f"{root}/{path}"
        sets[obj] = EntitySet(path.rstrip("/"), key)
    return sets


def _sap_error_message(response: httpx.Response) -> str:
    """Extract the message from an OData V2/V4 error body, falling back to the text."""
    try:
        body = response.json()
    except ValueError:
        return (response.text or "").strip()[:300]
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, dict):
            message = message.get("value")
        code = error.get("code")
        text = str(message or "").strip()
        return f"{code}: {text}" if code else text
    return json.dumps(body)[:300]


def _quote_key(key: str) -> str:
    return "'" + key.replace("'", "''") + "'"


class ODataSapIsuClient(_NamedOperations):
    """SAP Gateway OData client: basic auth, sap-client, CSRF token fetch-then-modify.

    Creates use POST on the entity set; updates use POST with ``X-HTTP-Method: MERGE``
    on the entity (OData V2 tunnelling, widely supported by SAP Gateway).
    """

    mode = "odata"

    def __init__(
        self,
        *,
        base_url: str,
        username: str,
        password: str,
        sap_client: str = "",
        verify_ssl: bool = True,
        timeout_seconds: float = 15.0,
        service_path: str = "",
        entity_sets: dict[str, EntitySet] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.service_path = "/" + service_path.strip("/") if service_path.strip("/") else ""
        self.entity_sets = entity_sets or build_entity_sets(service_path)
        self.timeout_seconds = timeout_seconds
        self._csrf_token: str | None = None
        self._http = httpx.Client(
            base_url=self.base_url,
            auth=httpx.BasicAuth(username, password),
            verify=verify_ssl,
            timeout=timeout_seconds,
            params={"sap-client": sap_client} if sap_client else None,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            transport=transport,
        )

    # -- low level -----------------------------------------------------------------

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._http.request(method, url, **kwargs)
        except httpx.TimeoutException as exc:
            raise SapIsuError(
                f"SAP request timed out after {self.timeout_seconds:g}s ({method} {url}).",
                retryable=True,
            ) from exc
        except httpx.TransportError as exc:
            raise SapIsuError(
                f"Could not reach SAP ({type(exc).__name__}) for {method} {url}.",
                retryable=True,
            ) from exc
        return response

    def _raise_for_status(self, response: httpx.Response, context: str) -> None:
        code = response.status_code
        if code < 400:
            return
        detail = _sap_error_message(response)
        suffix = f": {detail}" if detail else ""
        if code == 401:
            raise SapIsuError(
                f"{context}: SAP authentication failed (401); check SAP_ISU_USERNAME/SAP_ISU_PASSWORD.",
                retryable=False,
                status_code=code,
            )
        if code == 403:
            raise SapIsuError(
                f"{context}: not authorized in SAP (403){suffix}", retryable=False, status_code=code
            )
        if code == 404:
            raise SapIsuError(
                f"{context}: not found in SAP (404); check the service and entity set names{suffix}",
                retryable=False,
                status_code=code,
            )
        retryable = code in (408, 425, 429) or code >= 500
        raise SapIsuError(f"{context}: SAP returned HTTP {code}{suffix}", retryable=retryable, status_code=code)

    def _fetch_csrf_token(self) -> str:
        response = self._send("GET", f"{self.service_path}/", headers={"X-CSRF-Token": "Fetch"})
        self._raise_for_status(response, "CSRF token fetch")
        token = response.headers.get("x-csrf-token")
        if not token or token.lower() == "required":
            raise SapIsuError("SAP did not return an X-CSRF-Token.", retryable=False)
        self._csrf_token = token
        return token

    def _modify(self, method: str, url: str, payload: dict[str, Any], extra_headers: dict[str, str], context: str) -> httpx.Response:
        for attempt in range(2):
            token = self._csrf_token or self._fetch_csrf_token()
            headers = {"X-CSRF-Token": token, **extra_headers}
            response = self._send(method, url, json=payload, headers=headers)
            token_rejected = (
                response.status_code == 403
                and response.headers.get("x-csrf-token", "").lower() == "required"
            )
            if token_rejected and attempt == 0:
                self._csrf_token = None  # session expired: fetch a new token once
                continue
            self._raise_for_status(response, context)
            return response
        raise SapIsuError(f"{context}: CSRF token was rejected twice.", retryable=True)  # pragma: no cover

    # -- operations ----------------------------------------------------------------

    def upsert(
        self,
        object_type: str,
        payload: dict[str, Any],
        *,
        existing_key: str | None = None,
        local_ref: tuple[str, int] | None = None,
    ) -> str:
        entity_set = self.entity_sets.get(object_type)
        if entity_set is None:
            raise SapIsuError(f"No entity set configured for {object_type}.", retryable=False)
        if existing_key:
            url = f"{entity_set.path}({_quote_key(existing_key)})"
            self._modify("POST", url, payload, {"X-HTTP-Method": "MERGE"}, f"Update {object_type} {existing_key}")
            return existing_key

        response = self._modify("POST", entity_set.path, payload, {}, f"Create {object_type}")
        try:
            body = response.json()
        except ValueError as exc:
            raise SapIsuError(f"Create {object_type}: SAP response was not JSON.", retryable=False) from exc
        entity = body.get("d", body) if isinstance(body, dict) else {}
        key = entity.get(entity_set.key_property) if isinstance(entity, dict) else None
        if not key:
            raise SapIsuError(
                f"Create {object_type}: response has no {entity_set.key_property} key.", retryable=False
            )
        return str(key)

    def get_status(self, *, probe: bool = False) -> dict[str, Any]:
        status: dict[str, Any] = {"mode": self.mode, "base_url_host": urlparse(self.base_url).hostname}
        if probe:
            try:
                self._fetch_csrf_token()
                status["reachable"] = True
            except SapIsuError as exc:
                status["reachable"] = False
                status["error"] = exc.message
        return status

    def close(self) -> None:
        self._http.close()


# ------------------------------------------------------------------------ factory


@dataclass(frozen=True)
class ResolvedMode:
    configured_mode: str
    effective_mode: str  # "mock" or "odata"
    fallback_reason: str | None = None


def resolve_mode(settings: Settings) -> ResolvedMode:
    configured = (settings.sap_isu_mode or "mock").strip().lower()
    if configured == "mock":
        return ResolvedMode(configured, "mock")
    if configured != "odata":
        return ResolvedMode(configured, "mock", f"Unknown SAP_ISU_MODE {configured!r}; using the mock connector.")
    missing = [
        name
        for name, value in (
            ("SAP_ISU_BASE_URL", settings.sap_isu_base_url.strip()),
            ("SAP_ISU_USERNAME", settings.sap_isu_username.strip()),
            ("SAP_ISU_PASSWORD", settings.sap_isu_password.get_secret_value()),
        )
        if not value
    ]
    if missing:
        return ResolvedMode(
            configured, "mock", f"OData mode needs {', '.join(missing)}; using the mock connector."
        )
    if urlparse(settings.sap_isu_base_url.strip()).scheme not in ("http", "https"):
        return ResolvedMode(configured, "mock", "SAP_ISU_BASE_URL must start with http:// or https://; using the mock connector.")
    try:
        build_entity_sets(settings.sap_isu_service_path, settings.sap_isu_entity_set_overrides)
    except ValueError as exc:
        return ResolvedMode(configured, "mock", f"{exc} Using the mock connector.")
    return ResolvedMode(configured, "odata")


def get_client(settings: Settings, *, transport: httpx.BaseTransport | None = None) -> SapIsuClient:
    resolved = resolve_mode(settings)
    if resolved.effective_mode != "odata":
        return MockSapIsuClient()
    return ODataSapIsuClient(
        base_url=settings.sap_isu_base_url.strip(),
        username=settings.sap_isu_username.strip(),
        password=settings.sap_isu_password.get_secret_value(),
        sap_client=settings.sap_isu_client.strip(),
        verify_ssl=settings.sap_isu_verify_ssl,
        timeout_seconds=settings.sap_isu_timeout_seconds,
        service_path=settings.sap_isu_service_path,
        entity_sets=build_entity_sets(settings.sap_isu_service_path, settings.sap_isu_entity_set_overrides),
        transport=transport,
    )
