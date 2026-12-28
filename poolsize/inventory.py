"""Read the connection-pool inventory and refuse anything it cannot trust."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


class InventoryError(ValueError):
    """Raised when the inventory cannot be read."""


@dataclass(frozen=True)
class Database:
    """One database and the sessions it can hand out."""

    name: str
    max_sessions: int
    reserved_sessions: int
    idle_timeout_seconds: int

    @property
    def usable_sessions(self) -> int:
        """Sessions applications may use once the reserved ones are set aside."""

        return self.max_sessions - self.reserved_sessions


@dataclass(frozen=True)
class Application:
    """One application and the pool each of its instances holds."""

    name: str
    database: str
    instances: int
    max_pool: int
    min_pool: int
    idle_timeout_seconds: int
    checkout_timeout_seconds: int

    @property
    def peak_connections(self) -> int:
        """Connections the application can hold when every instance is full."""

        return self.instances * self.max_pool

    @property
    def floor_connections(self) -> int:
        """Connections the application holds when every instance is idle."""

        return self.instances * self.min_pool


@dataclass(frozen=True)
class Inventory:
    """Every database and application the run knows about."""

    databases: tuple[Database, ...]
    applications: tuple[Application, ...]

    def database(self, name: str) -> Database | None:
        """The database with this name, or None when the inventory has no such name."""

        for item in self.databases:
            if item.name == name:
                return item
        return None

    def apps_on(self, name: str) -> tuple[Application, ...]:
        """Applications that point at the named database."""

        return tuple(item for item in self.applications if item.database == name)


def _require(payload: dict, key: str, where: str):
    if key not in payload:
        raise InventoryError(f"{where} is missing {key}")
    return payload[key]


def _text(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InventoryError(f"{where} must be a non-empty string")
    return value.strip()


def _whole(value, where: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InventoryError(f"{where} is not a number")
    number = int(value)
    if number != value:
        raise InventoryError(f"{where} must be a whole number")
    if number < minimum:
        raise InventoryError(f"{where} must be at least {minimum}")
    return number


def _database(payload: dict, position: int) -> Database:
    where = f"database {position}"
    name = _text(_require(payload, "name", where), f"{where} name")
    max_sessions = _whole(_require(payload, "max_sessions", f"database {name}"), f"{name} max_sessions")
    reserved = _whole(payload.get("reserved_sessions", 0), f"{name} reserved_sessions", minimum=0)
    if reserved >= max_sessions:
        raise InventoryError(
            f"{name} reserves {reserved} of {max_sessions} sessions, which leaves nothing to hand out"
        )
    idle = _whole(payload.get("idle_timeout_seconds", 0), f"{name} idle_timeout_seconds", minimum=0)
    return Database(name, max_sessions, reserved, idle)


def _application(payload: dict, position: int) -> Application:
    where = f"application {position}"
    name = _text(_require(payload, "name", where), f"{where} name")
    database = _text(_require(payload, "database", f"application {name}"), f"{name} database")
    instances = _whole(_require(payload, "instances", f"application {name}"), f"{name} instances")
    if instances > 1000:
        raise InventoryError(f"{name} claims {instances} instances, which is an inventory mistake")
    max_pool = _whole(_require(payload, "max_pool", f"application {name}"), f"{name} max_pool")
    if max_pool > 1000:
        raise InventoryError(f"{name} claims a pool of {max_pool}, which is not a pool")
    min_pool = _whole(payload.get("min_pool", 0), f"{name} min_pool", minimum=0)
    if min_pool > max_pool:
        raise InventoryError(f"{name} keeps {min_pool} connections but allows only {max_pool}")
    idle = _whole(payload.get("idle_timeout_seconds", 0), f"{name} idle_timeout_seconds", minimum=0)
    checkout = _whole(payload.get("checkout_timeout_seconds", 0), f"{name} checkout_timeout_seconds", minimum=0)
    if checkout > 300:
        raise InventoryError(f"{name} waits {checkout}s for a connection, which is not a timeout")
    return Application(name, database, instances, max_pool, min_pool, idle, checkout)


def load_inventory(path: str | Path) -> Inventory:
    """Read the inventory from a JSON file."""

    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except json.JSONDecodeError as exc:
        raise InventoryError(f"the inventory is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise InventoryError("the inventory must be a JSON object")
    raw_databases = _require(payload, "databases", "the inventory")
    raw_applications = _require(payload, "applications", "the inventory")
    if not isinstance(raw_databases, list) or not raw_databases:
        raise InventoryError("the inventory needs a non-empty databases list")
    if not isinstance(raw_applications, list) or not raw_applications:
        raise InventoryError("the inventory needs a non-empty applications list")

    databases: list[Database] = []
    seen: set[str] = set()
    for position, entry in enumerate(raw_databases, start=1):
        if not isinstance(entry, dict):
            raise InventoryError(f"database {position} must be a JSON object")
        database = _database(entry, position)
        if database.name in seen:
            raise InventoryError(f"database {database.name} appears twice")
        seen.add(database.name)
        databases.append(database)

    applications: list[Application] = []
    seen_apps: set[str] = set()
    for position, entry in enumerate(raw_applications, start=1):
        if not isinstance(entry, dict):
            raise InventoryError(f"application {position} must be a JSON object")
        application = _application(entry, position)
        if application.name in seen_apps:
            raise InventoryError(f"application {application.name} appears twice")
        seen_apps.add(application.name)
        applications.append(application)

    return Inventory(tuple(databases), tuple(applications))
