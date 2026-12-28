"""Compare pool demand with the sessions a database can carry."""

from __future__ import annotations

from dataclasses import dataclass

from .inventory import Application, Database, Inventory

SEVERITIES = ("low", "medium", "high")
_RANK = {name: position for position, name in enumerate(SEVERITIES)}

RULES = {
    "CPS001": ("peak pool demand is above the usable sessions", "high"),
    "CPS002": ("an application points at a database that is not in the inventory", "high"),
    "CPS003": ("a pool keeps connections past the database idle timeout", "medium"),
    "CPS004": ("the checkout timeout lets a thread wait too long", "medium"),
    "CPS005": ("peak utilization is above the target", "medium"),
    "CPS006": ("a pool of zero opens everything at once on a cold start", "low"),
    "CPS007": ("one application holds more than half of a database's sessions", "medium"),
}

TARGET_UTILIZATION = 0.70


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    subject: str
    message: str

    def as_row(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "subject": self.subject,
            "message": self.message,
        }


@dataclass(frozen=True)
class DatabaseReport:
    """What one database's applications ask of it at peak."""

    database: Database
    demand: int
    utilization: float
    headroom: int
    applications: tuple[Application, ...]

    @property
    def over_committed(self) -> bool:
        return self.demand > self.database.usable_sessions


@dataclass(frozen=True)
class Suggestion:
    """A pool that has to come down for the database to fit its target."""

    application: str
    database: str
    current_max_pool: int
    suggested_max_pool: int
    current_peak: int
    suggested_peak: int

    @property
    def saved(self) -> int:
        return self.current_peak - self.suggested_peak

    def as_row(self) -> dict:
        return {
            "application": self.application,
            "database": self.database,
            "current_max_pool": self.current_max_pool,
            "suggested_max_pool": self.suggested_max_pool,
            "current_peak": self.current_peak,
            "suggested_peak": self.suggested_peak,
        }


@dataclass(frozen=True)
class Sizing:
    reports: tuple[DatabaseReport, ...]
    orphans: tuple[Application, ...]
    suggestions: tuple[Suggestion, ...]
    findings: tuple[Finding, ...]
    target: float

    @property
    def counts(self) -> dict[str, int]:
        counts = {name: 0 for name in SEVERITIES}
        for finding in self.findings:
            counts[finding.severity] += 1
        return counts

    @property
    def total_demand(self) -> int:
        return sum(report.demand for report in self.reports)

    @property
    def over_committed(self) -> tuple[DatabaseReport, ...]:
        return tuple(report for report in self.reports if report.over_committed)

    def at_or_above(self, severity: str) -> list[Finding]:
        floor = _RANK[severity]
        return [item for item in self.findings if _RANK[item.severity] >= floor]

    def as_dict(self) -> dict:
        return {
            "target": self.target,
            "total_demand": self.total_demand,
            "databases": [
                {
                    "database": report.database.name,
                    "usable_sessions": report.database.usable_sessions,
                    "demand": report.demand,
                    "utilization": round(report.utilization, 3),
                    "headroom": report.headroom,
                    "applications": [app.name for app in report.applications],
                }
                for report in self.reports
            ],
            "orphans": [app.name for app in self.orphans],
            "suggestions": [item.as_row() for item in self.suggestions],
            "counts": self.counts,
            "findings": [finding.as_row() for finding in self.findings],
        }


def _check_target(target: float) -> float:
    if not 0 < target < 1:
        raise ValueError("the target utilization is a fraction between zero and one")
    return target


def _report(database: Database, applications: tuple[Application, ...]) -> DatabaseReport:
    demand = sum(app.peak_connections for app in applications)
    usable = database.usable_sessions
    utilization = demand / usable if usable > 0 else float("inf")
    return DatabaseReport(database, demand, utilization, usable - demand, applications)


def rightsize(inventory: Inventory, reports: tuple[DatabaseReport, ...], target: float) -> tuple[Suggestion, ...]:
    """Pools that have to shrink so a database fits the target utilization.

    Every pool on an over-committed database comes down by the same factor, so
    the application that asked for the most sessions gives up the most, and a
    pool never goes below one connection per instance.
    """

    _check_target(target)
    suggestions: list[Suggestion] = []
    for report in reports:
        allowed = int(report.database.usable_sessions * target)
        if report.demand <= allowed or report.demand == 0:
            continue
        for app in report.applications:
            new_max = max(1, int(app.max_pool * allowed / report.demand))
            suggestions.append(
                Suggestion(
                    application=app.name,
                    database=report.database.name,
                    current_max_pool=app.max_pool,
                    suggested_max_pool=new_max,
                    current_peak=app.peak_connections,
                    suggested_peak=new_max * app.instances,
                )
            )
    suggestions.sort(key=lambda item: (-item.current_peak, item.application))
    return tuple(suggestions)


def analyse(inventory: Inventory, target: float = TARGET_UTILIZATION) -> Sizing:
    """Size every database, then report what does not fit."""

    _check_target(target)
    findings: list[Finding] = []
    known = {database.name for database in inventory.databases}

    orphans = tuple(app for app in inventory.applications if app.database not in known)
    for app in orphans:
        findings.append(
            Finding(
                "CPS002",
                RULES["CPS002"][1],
                app.name,
                f"points at {app.database}, which is not in the inventory, so nothing checks it against a session limit",
            )
        )

    reports: list[DatabaseReport] = []
    for database in inventory.databases:
        applications = inventory.apps_on(database.name)
        report = _report(database, applications)
        reports.append(report)
        usable = database.usable_sessions
        if report.over_committed:
            findings.append(
                Finding(
                    "CPS001",
                    RULES["CPS001"][1],
                    database.name,
                    f"peak demand of {report.demand} connections against {usable} usable sessions, "
                    f"{report.demand - usable} short, so the last application to start cannot connect",
                )
            )
        elif report.utilization > target:
            findings.append(
                Finding(
                    "CPS005",
                    RULES["CPS005"][1],
                    database.name,
                    f"{report.utilization * 100:.0f}% of usable sessions at peak, above the "
                    f"{target * 100:.0f}% target, which leaves {report.headroom} for admin work and a failover",
                )
            )
        if usable > 0:
            for app in applications:
                if app.peak_connections * 2 > usable:
                    share = app.peak_connections * 100 // usable
                    findings.append(
                        Finding(
                            "CPS007",
                            RULES["CPS007"][1],
                            app.name,
                            f"holds {share}% of {database.name}'s usable sessions on its own "
                            f"({app.peak_connections} of {usable}), so its pool is the first thing to trim",
                        )
                    )

    for app in inventory.applications:
        database = inventory.database(app.database)
        if database is not None and database.idle_timeout_seconds > 0:
            if app.idle_timeout_seconds >= database.idle_timeout_seconds:
                findings.append(
                    Finding(
                        "CPS003",
                        RULES["CPS003"][1],
                        app.name,
                        f"keeps a connection idle for {app.idle_timeout_seconds}s while {database.name} "
                        f"closes it at {database.idle_timeout_seconds}s, so the pool hands out dead handles",
                    )
                )
        if app.checkout_timeout_seconds == 0:
            findings.append(
                Finding(
                    "CPS004",
                    RULES["CPS004"][1],
                    app.name,
                    "waits forever for a free connection, so one slow query turns into a thread pile-up",
                )
            )
        elif app.checkout_timeout_seconds > 30:
            findings.append(
                Finding(
                    "CPS004",
                    RULES["CPS004"][1],
                    app.name,
                    f"waits {app.checkout_timeout_seconds}s for a connection, long enough to hide a leak "
                    f"until the request queue is the problem",
                )
            )
        if app.min_pool == 0 and app.max_pool > 1:
            findings.append(
                Finding(
                    "CPS006",
                    RULES["CPS006"][1],
                    app.name,
                    "starts with no connections, so a cold start opens the whole pool at once",
                )
            )

    findings.sort(key=lambda finding: (-_RANK[finding.severity], finding.code, finding.subject))
    suggestions = rightsize(inventory, tuple(reports), target)
    return Sizing(tuple(reports), orphans, suggestions, tuple(findings), target)
