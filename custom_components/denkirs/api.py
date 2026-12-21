"""Asynchronous client for a Denkirs gateway and its mesh fixtures.

Denkirs SMART track fixtures are Tuya BLE-mesh nodes that live behind a Wi-Fi
gateway. The gateway speaks the local Tuya LAN protocol on port 6668, and each
fixture is addressed through it by its mesh id (``cid``). This module wraps the
synchronous :mod:`tinytuya` client in an async, serialised interface so the rest
of the integration never blocks the event loop and never runs two overlapping
requests on the single gateway socket.

Local patch 2026-12-06 (robustness for gateway sub-devices):
  * an empty (``None``) acknowledgement to a write is treated as success —
    gateways often confirm sub-device writes later with an async status push;
  * partial status replies are merged into a per-fixture cache, so a reply
    without the power datapoint no longer reads as "off";
  * replies that belong to another fixture (``cid`` mismatch) are stored for
    that fixture instead of being applied to the one being polled;
  * a failed write is retried once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

import tinytuya

from .const import (
    DP_BRIGHTNESS,
    DP_COLOR_TEMP,
    DP_MODE,
    DP_POWER,
    PROTOCOL_VERSION,
    TUYA_PORT,
)

_ERROR_KEYS: Final = ("Err", "Error")
_DEFAULT_TIMEOUT: Final = 8
_SCAN_SECONDS: Final = 6
_WRITE_ATTEMPTS: Final = 2


class DenkirsError(Exception):
    """Base error for the Denkirs gateway client."""


class DenkirsConnectionError(DenkirsError):
    """The gateway was unreachable or its response could not be decoded."""


@dataclass(frozen=True, slots=True)
class LampAddress:
    """Immutable address of a fixture behind the gateway."""

    device_id: str
    cid: str


@dataclass(frozen=True, slots=True)
class LampState:
    """Snapshot of a fixture's datapoints on their native scale."""

    power: bool
    brightness: int | None
    color_temp: int | None
    mode: str | None

    @classmethod
    def from_datapoints(cls, dps: Mapping[str, Any]) -> LampState:
        """Build a state from a raw Tuya datapoint mapping."""
        return cls(
            power=bool(dps.get(DP_POWER, False)),
            brightness=_as_int(dps.get(DP_BRIGHTNESS)),
            color_temp=_as_int(dps.get(DP_COLOR_TEMP)),
            mode=_as_str(dps.get(DP_MODE)),
        )


class DenkirsGateway:
    """Async, serialised client for a single Denkirs gateway."""

    def __init__(
        self,
        host: str,
        gateway_id: str,
        local_key: str,
        *,
        port: int = TUYA_PORT,
        version: float = PROTOCOL_VERSION,
    ) -> None:
        """Store connection parameters; sockets are opened lazily on first use."""
        self._host = host
        self._gateway_id = gateway_id
        self._local_key = local_key
        self._port = port
        self._version = version
        self._parent: Any = None
        self._lamps: dict[str, Any] = {}
        self._cache: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()

    @property
    def gateway_id(self) -> str:
        """Return the Tuya device id of the gateway."""
        return self._gateway_id

    def cached_state(self, cid: str) -> LampState | None:
        """Return the last known (merged) state of a fixture, if complete."""
        dps = self._cache.get(str(cid))
        if not dps or DP_POWER not in dps:
            return None
        return LampState.from_datapoints(dps)

    async def async_poll(self, address: LampAddress) -> LampState:
        """Return the current state of a fixture."""
        return await self._run(
            address, lambda device: self._read_state(address.cid, device)
        )

    async def async_apply(
        self,
        address: LampAddress,
        *,
        power: bool | None = None,
        brightness: int | None = None,
        color_temp: int | None = None,
    ) -> None:
        """Apply any combination of settings in a single atomic write.

        Brightness and colour temperature are expressed on the device's native
        scale. Passing several settings at once writes them together so the
        fixture never flickers between intermediate states.
        """
        data: dict[str, Any] = {}
        if power is not None:
            data[DP_POWER] = power
        if brightness is not None:
            data[DP_BRIGHTNESS] = brightness
        if color_temp is not None:
            data[DP_COLOR_TEMP] = color_temp
        if data:
            await self._command(address, data)

    async def async_disconnect(self) -> None:
        """Close every socket opened by this client."""
        async with self._lock:
            await asyncio.to_thread(self._close)

    async def _command(self, address: LampAddress, data: dict[str, Any]) -> None:
        await self._run(address, lambda device: self._apply(address.cid, device, data))

    async def _run[T](self, address: LampAddress, action: Callable[[Any], T]) -> T:
        async with self._lock:
            try:
                return await asyncio.to_thread(self._execute, address, action)
            except DenkirsError:
                raise
            except Exception as err:  # tinytuya raises bare Exception subclasses
                raise DenkirsConnectionError(str(err)) from err

    def _execute[T](self, address: LampAddress, action: Callable[[Any], T]) -> T:
        return action(self._lamp(address))

    # --- runs off-loop, under the lock -------------------------------------

    def _merge(self, cid: str, dps: Mapping[str, Any]) -> dict[str, Any]:
        current = self._cache.setdefault(str(cid), {})
        current.update({str(k): v for k, v in dps.items()})
        return current

    def _fallback(self, cid: str, reason: str) -> LampState:
        cached = self.cached_state(cid)
        if cached is not None:
            return cached
        raise DenkirsConnectionError(reason)

    def _read_state(self, cid: str, device: Any) -> LampState:
        response = device.status()
        if response is None:
            return self._fallback(cid, "gateway returned no status")
        if not isinstance(response, Mapping) or any(k in response for k in _ERROR_KEYS):
            return self._fallback(cid, f"gateway returned an error: {response!r}")
        dps = response.get("dps")
        if not isinstance(dps, Mapping):
            return self._fallback(cid, f"gateway response contained no datapoints: {response!r}")
        resp_cid = response.get("cid")
        if resp_cid is not None and str(resp_cid) != str(cid):
            # A push meant for another fixture arrived on the shared socket.
            self._merge(str(resp_cid), dps)
            return self._fallback(cid, f"response belonged to fixture {resp_cid}")
        merged = self._merge(cid, dps)
        if DP_POWER not in merged:
            raise DenkirsConnectionError("status without power datapoint")
        return LampState.from_datapoints(merged)

    def _apply(self, cid: str, device: Any, data: dict[str, Any]) -> None:
        """Write datapoints; an empty acknowledgement counts as success."""
        last: Any = None
        for _attempt in range(_WRITE_ATTEMPTS):
            response = device.set_multiple_values(data)
            if response is None or (
                isinstance(response, Mapping)
                and not any(k in response for k in _ERROR_KEYS)
            ):
                if isinstance(response, Mapping):
                    dps = response.get("dps")
                    resp_cid = response.get("cid")
                    if isinstance(dps, Mapping) and resp_cid is not None:
                        self._merge(str(resp_cid), dps)
                self._merge(cid, data)
                return
            last = response
        raise DenkirsConnectionError(f"gateway returned an error: {last!r}")

    def _lamp(self, address: LampAddress) -> Any:
        if self._parent is None:
            self._parent = tinytuya.Device(
                self._gateway_id,
                address=self._host,
                local_key=self._local_key,
                version=self._version,
                port=self._port,
                persist=True,
                connection_timeout=_DEFAULT_TIMEOUT,
            )
        lamp = self._lamps.get(address.cid)
        if lamp is None:
            lamp = tinytuya.Device(
                address.device_id, cid=address.cid, parent=self._parent
            )
            self._lamps[address.cid] = lamp
        return lamp

    def _close(self) -> None:
        for lamp in self._lamps.values():
            lamp.close()
        self._lamps.clear()
        if self._parent is not None:
            self._parent.close()
            self._parent = None


async def async_scan_gateway(gateway_id: str) -> tuple[str, float] | None:
    """Find a gateway's LAN address and protocol version via a broadcast scan.

    Tuya gateways announce themselves over UDP broadcast; the scan matches one
    by its device id and returns its address and protocol version so the setup
    flow never has to ask for them. Returns ``None`` when the gateway does not
    answer within the scan window, so the caller can fall back to manual entry.
    """
    try:
        found = await asyncio.to_thread(_scan)
    except Exception:  # scanning is best-effort; fall back to manual entry
        return None
    info = found.get(gateway_id)
    if not isinstance(info, Mapping) or not info.get("ip"):
        return None
    version = info.get("version")
    return str(info["ip"]), (float(version) if version else PROTOCOL_VERSION)


def _scan() -> Mapping[str, Any]:
    """Broadcast-scan the LAN for Tuya devices, keyed by device id."""
    result = tinytuya.deviceScan(maxretry=_SCAN_SECONDS, poll=False, byID=True)
    return result if isinstance(result, Mapping) else {}


def _as_int(value: Any) -> int | None:
    """Coerce a datapoint value to int, ignoring booleans and non-numerics."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value)


def _as_str(value: Any) -> str | None:
    """Return the value only when it is a string."""
    return value if isinstance(value, str) else None


def _datapoints(response: Any) -> Mapping[str, Any]:
    """Extract the datapoint mapping from a Tuya response or raise."""
    if not isinstance(response, Mapping) or any(k in response for k in _ERROR_KEYS):
        msg = f"gateway returned an error: {response!r}"
        raise DenkirsConnectionError(msg)
    dps = response.get("dps")
    if not isinstance(dps, Mapping):
        msg = f"gateway response contained no datapoints: {response!r}"
        raise DenkirsConnectionError(msg)
    return dps
