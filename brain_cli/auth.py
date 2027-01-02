"""Sign-in against Account Centre, and a sign-out that still finishes when the server has no cancel call."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .contracts import BrainError, Cancel, Setting, SignOut
from .keystore import KEY_RE, Keystore
from .trust import client_context, reach_reason, reach_sentence

PUBLIC = "https://densitysystems.tech"
PAGE = "/account-centre?section=secrets"
CLIENT = "density-brain-cli"
CODE_WINDOW = 600.0
REVOKE_TIMEOUT = 5.0
HUB = "https://mcp.densitylabs.tech/mcp"

SETTINGS = [
    Setting(
        key="account.url",
        default=PUBLIC,
        help="Account Centre, where sign-in happens",
        env="BRAIN_ACCOUNT_ORIGIN",
        project=False,
    ),
]


class Clock:
    """Monotonic seconds. Tests pass a clock that jumps instead of sleeping."""

    def now(self) -> float:
        return time.monotonic()

    def wait(self, seconds: float, cancel: Cancel) -> bool:
        if cancel.cancelled or seconds <= 0:
            return not cancel.cancelled
        return not cancel.wait(seconds)


def clean_origin(raw: str) -> str:
    """Https, or plain http on this computer. Anything else would send the key to the wrong place."""
    parts = urlsplit((raw or "").strip())
    host = (parts.hostname or "").lower()
    local = parts.scheme == "http" and host in {"localhost", "127.0.0.1"} and not parts.username
    remote = parts.scheme == "https" and bool(host) and not parts.username
    if not (local or remote):
        return PUBLIC
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}"


def device_origin(raw: str) -> str:
    """Scheme and host of a hub URL. Empty when the URL would not be safe to ask."""
    parts = urlsplit((raw or "").strip())
    host = (parts.hostname or "").lower()
    local = parts.scheme == "http" and host in {"localhost", "127.0.0.1"} and not parts.username
    remote = parts.scheme == "https" and bool(host) and not parts.username
    if not (local or remote):
        return ""
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}"


def _short(body: dict[str, Any], fallback: str, hidden: list[str]) -> str:
    error = body.get("error")
    if not isinstance(error, str) or not error or len(error) >= 80 or "\n" in error:
        return fallback
    for secret in hidden:
        if secret and secret in error:
            return fallback
    return error


class DeviceAuth:
    """The `Auth` contract. The local key is removed on every sign-out, including a 404."""

    def __init__(
        self,
        home: Path,
        origin: str = "",
        *,
        post: Callable[..., tuple[int, dict[str, Any]]] | None = None,
        clock: Clock | None = None,
        when: Callable[[], datetime] | None = None,
        hub_url: str = "",
        hub_check: Callable[[], bool] | None = None,
        version: str = "0.4",
    ) -> None:
        self.origin = clean_origin(origin)
        self.store = Keystore(home, when)
        self._post = post
        self.clock = clock or Clock()
        self.hub_url = (hub_url or os.environ.get("BRAIN_HUB") or HUB).strip()
        self.hub_check = hub_check
        self.version = version
        self.issue = ""
        self.minutes_left = 0
        self._code_at = ""
        self._hidden: list[str] = []

    def state(self, check: bool = False) -> str:
        self.issue = ""
        record = self.store.load()
        if record is None:
            self.issue = "expired" if self.store.why == "idle" else "signed_out"
            return "expired" if self.issue == "expired" else "signed_out"
        if not check:
            return "signed_in"
        status, _body = self._request("/api/cli/device/use", None, record.key, 12, Cancel())
        again = self.store.read()
        if again is None:
            self.issue = "signed_out"
            return "signed_out"
        if again.key != record.key:
            return "signed_in"
        if status in (401, 403):
            self.store.clear()
            self.issue = "expired"
            return "expired"
        if status == 200:
            try:
                self.store.save(record.key)
            except BrainError:
                pass
            return "signed_in"
        self.issue = "network" if status == 0 else "account"
        return "unreachable"

    def key(self) -> str:
        record = self.store.load()
        if record is None:
            if self.store.why == "idle":
                raise BrainError("signed_out", "This sign-in expired.", "brain login")
            raise BrainError("signed_out", "Not signed in.", "brain login")
        return record.key

    def rejected(self) -> None:
        self.store.clear()

    def sign_in_code(self, show: Callable[[str, str], None], cancel: Cancel) -> None:
        secret, deadline, code = self._begin(cancel)
        url = self.origin + PAGE
        gap = 5.0
        slowed = False
        told_minute = -1
        while True:
            if cancel.cancelled:
                raise BrainError("refused", "Stopped.")
            left = deadline - self.clock.now()
            if left <= 0:
                raise BrainError("timeout", "That code expired.", "Ask for a new one.")
            told_minute = self._tell(show, code, url, deadline, told_minute)
            try:
                status, body = self._poll_code(secret, min(8.0, left), cancel)
            except BrainError:
                raise
            state = body.get("status") if isinstance(body.get("status"), str) else ""
            if status == 200 and state == "approved":
                self._keep(body)
                return
            if status == 200 and state == "used":
                raise BrainError("usage", "That sign-in already finished.", "Ask for a new one.")
            if status == 200 and state == "expired":
                raise BrainError("timeout", "That code expired.", "Ask for a new one.")
            if status == 503:
                raise BrainError("down", _short(body, "CLI sign-in is not available yet.", self._hidden), "Try again later.")
            if status not in (0, 200) and state != "slow_down":
                raise BrainError("down", _short(body, "Account Centre did not finish the sign-in.", self._hidden), "Try again.")
            # Not told: keep 5, or whatever a slow_down already raised it to. Told: don't go faster.
            if status == 0 or state == "slow_down":
                gap += 5
                slowed = True
            else:
                told = body.get("interval")
                if isinstance(told, (int, float)) and not isinstance(told, bool) and told > 0:
                    gap = max(float(told), gap) if slowed else float(told)
            pause = min(gap, deadline - self.clock.now())
            if pause <= 0:
                raise BrainError("timeout", "That code expired.", "Ask for a new one.")
            if not self.clock.wait(pause, cancel):
                raise BrainError("refused", "Stopped.")

    def sign_in_key(self, api_key: str) -> None:
        api_key = api_key.strip()
        if not api_key:
            raise BrainError("usage", "No API key given.", "brain login --api-key")
        self._hide(api_key)
        status, body = self._request(
            "/api/cli/device/key", {"clientId": CLIENT, "apiKey": api_key}, None, 12, Cancel(),
        )
        if status == 0:
            raise BrainError("offline", reach_sentence("Account Centre", body), "Check your connection.")
        if status == 404:
            raise BrainError("down", "Account Centre does not have this sign-in yet.", "Try again later.")
        if status != 200:
            raise BrainError("refused", _short(body, "That sign-in was not accepted.", self._hidden), "brain login")
        self._keep(body)

    def sign_out(self) -> SignOut:
        record = self.store.read()
        if record is None or self.store.why != "ok":
            return SignOut(False, "not_cancelled")
        try:
            server = self._revoke(record.key)
        finally:
            self.store.clear()
        return SignOut(True, server)

    def hub_issue(self) -> str:
        up = self.hub_check() if self.hub_check is not None else _hub_up(self.hub_url, self.version)
        return "" if up else "hub"

    def _code_places(self) -> list[tuple[str, str]]:
        """Hub first, then Account Centre. An injected post stands in for one place."""
        if self._post is not None:
            return [("Account Centre", self.origin)]
        places: list[tuple[str, str]] = []
        hub = device_origin(self.hub_url)
        if hub and hub != self.origin:
            places.append(("the hub", hub))
        places.append(("Account Centre", self.origin))
        return places

    def _issued(self, status: int, body: dict[str, Any]) -> tuple[float, str] | None:
        code = body.get("userCode")
        if status != 200 or not isinstance(code, str) or len(code) != 8 or not code.isdigit():
            return None
        window = CODE_WINDOW
        expires = body.get("expires_in")
        if isinstance(expires, (int, float)) and not isinstance(expires, bool) and 0 < expires < window:
            window = float(expires)
        return window, f"{code[:4]} {code[4:]}"

    def _begin(self, cancel: Cancel) -> tuple[str, float, str]:
        deadline = self.clock.now() + CODE_WINDOW
        places = self._code_places()
        status = 0
        body: dict[str, Any] = {}
        while not cancel.cancelled and self.clock.now() < deadline:
            account_status = 0
            account_body: dict[str, Any] = {}
            saw_account = False
            for _ in range(3):
                if cancel.cancelled:
                    raise BrainError("refused", "Stopped.")
                secret = secrets.token_urlsafe(32)
                self._hide(secret)
                digest = hashlib.sha256(secret.encode()).hexdigest()
                conflict = False
                for name, origin in places:
                    if cancel.cancelled:
                        raise BrainError("refused", "Stopped.")
                    status, body = self._request(
                        "/api/cli/device",
                        {"deviceSecretHash": digest},
                        None, 12, cancel, origin,
                    )
                    if name == "Account Centre":
                        saw_account = True
                        account_status, account_body = status, body
                    if status == 409:
                        conflict = True
                        continue
                    issued = self._issued(status, body)
                    if issued is not None:
                        window, shown = issued
                        self._code_at = origin
                        return secret, self.clock.now() + window, shown
                if not conflict:
                    break
            if saw_account:
                status, body = account_status, account_body
            if status == 0:
                raise BrainError("offline", reach_sentence("Account Centre", body), "Check your connection.")
            if status == 404:
                raise BrainError("down", "Account Centre does not have this sign-in yet.", "Try again later.")
            raise BrainError("down", _short(body, "Account Centre did not issue a code.", self._hidden), "Try again.")
        if cancel.cancelled:
            raise BrainError("refused", "Stopped.")
        raise BrainError("offline", reach_sentence("Account Centre", body), "Check your connection.")

    def _poll_code(self, secret: str, timeout: float, cancel: Cancel) -> tuple[int, dict[str, Any]]:
        """Ask the place that issued the code. If it does not answer, ask the other."""
        origin = self._code_at or self.origin
        status, body = self._request(
            "/api/cli/device/poll", {"deviceSecret": secret}, None, timeout, cancel, origin,
        )
        if self._post is not None or status not in (0, 404, 503):
            return status, body
        for _name, other in self._code_places():
            if other == origin:
                continue
            status2, body2 = self._request(
                "/api/cli/device/poll", {"deviceSecret": secret}, None, timeout, cancel, other,
            )
            if status2 not in (0, 404, 503):
                self._code_at = other
                return status2, body2
        return status, body

    def _tell(self, show: Callable[[str, str], None], code: str, url: str, deadline: float, previous: int) -> int:
        left = deadline - self.clock.now()
        minutes = max(0, math.ceil(left / 60)) if left > 0 else 0
        self.minutes_left = minutes
        if minutes != previous:
            show(code, url)
        return minutes

    def _keep(self, body: dict[str, Any]) -> None:
        key = body.get("key")
        if not isinstance(key, str) or KEY_RE.fullmatch(key) is None:
            raise BrainError("protocol", "The sign-in did not return a device key.", "Try again.")
        self._hide(key)
        try:
            self.store.save(key)
        except BrainError as exc:
            raise BrainError(exc.code, self._scrub(exc.message), exc.hint) from None

    def _revoke(self, key: str) -> str:
        """200 with revoked, or 401, is cancelled. 404 means this server has no cancel call yet."""
        self._hide(key)
        status, body = self._request("/api/cli/device/revoke", None, key, REVOKE_TIMEOUT, Cancel())
        if status == 200 and body.get("revoked") is True:
            return "cancelled"
        if status == 401:
            return "cancelled"
        if status == 404:
            return "not_supported"
        return "not_cancelled"

    def _request(
        self,
        path: str,
        payload: dict[str, Any] | None,
        key: str | None,
        timeout: float,
        cancel: Cancel,
        origin: str = "",
    ) -> tuple[int, dict[str, Any]]:
        if cancel.cancelled:
            raise BrainError("refused", "Stopped.")
        if key:
            self._hide(key)
        headers = {"Authorization": "Bearer " + key} if key else {}
        try:
            if self._post is not None:
                status, body = self._post(path, payload, headers, timeout, cancel)
            else:
                status, body = _http(origin or self.origin, path, payload, headers, timeout, self.version)
        except BrainError as exc:
            raise BrainError(exc.code, self._scrub(exc.message), self._scrub(exc.hint)) from None
        except OSError as exc:
            return 0, {"error": reach_reason(exc)}
        except Exception as exc:
            raise BrainError("internal", self._scrub(str(exc)) or "Something went wrong.", "") from None
        if not isinstance(body, dict):
            return status, {}
        return status, body

    def _hide(self, secret: str) -> None:
        if secret and secret not in self._hidden:
            self._hidden.append(secret)

    def _scrub(self, text: str) -> str:
        for secret in self._hidden:
            if secret:
                text = text.replace(secret, "a key")
        return re.sub(r"dcli_[A-Za-z0-9_-]{43}", "a key", text)


def open_auth(home: Path, settings: Any | None = None, env: Mapping[str, str] | None = None) -> DeviceAuth:
    env = os.environ if env is None else env
    raw = ""
    hub = ""
    if settings is not None:
        raw = settings.get("account.url") or ""
        hub = settings.get("hub.url") or ""
    if not raw:
        raw = env.get("BRAIN_ACCOUNT_ORIGIN", "")
    if not hub:
        hub = env.get("BRAIN_HUB", "")
    return DeviceAuth(home, raw, hub_url=hub)


def _http(
    origin: str,
    path: str,
    payload: dict[str, Any] | None,
    headers: dict[str, str],
    timeout: float,
    version: str,
) -> tuple[int, dict[str, Any]]:
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        origin + path,
        data=data,
        method="POST",
        headers={
            "Accept": "application/json",
            "User-Agent": f"Density-Brain-CLI/{version}",
            **headers,
            **({"Content-Type": "application/json"} if data is not None else {}),
        },
    )

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req: Any, fp: Any, code: int, msg: str, hdrs: Any, newurl: str) -> None:
            return None

    opener = urllib.request.build_opener(
        _NoRedirect, urllib.request.HTTPSHandler(context=client_context()),
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(8192)
            status = getattr(response, "status", 200)
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(8192)
        finally:
            exc.close()
        status = exc.code
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 0, {"error": reach_reason(exc)}
    try:
        body = json.loads(raw.decode("utf-8", errors="replace") or "{}")
    except json.JSONDecodeError:
        body = {}
    return status, body if isinstance(body, dict) else {}


def _hub_up(url: str, version: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return False
    request = urllib.request.Request(url, method="GET", headers={"User-Agent": f"Density-Brain-CLI/{version}"})
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            response.read(256)
            return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, TimeoutError, OSError):
        return False
