"""Command line entry point: size the pools against the databases they use."""

from __future__ import annotations

import argparse
import json
import sys

from .inventory import InventoryError, load_inventory
from .sizing import SEVERITIES, TARGET_UTILIZATION, Sizing, analyse

EXIT_CLEAN = 0
EXIT_INPUT_ERROR = 1
EXIT_FINDINGS = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="poolsize",
        description="Size application connection pools against the sessions a database can carry.",
    )
    parser.add_argument("inventory", help="JSON inventory of databases and applications")
    parser.add_argument("--target", type=float, default=TARGET_UTILIZATION,
                        help="utilization to size for (default 0.7)")
    parser.add_argument("--fail-on", choices=SEVERITIES,
                        help="exit 2 when a finding at or above this severity exists")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    return parser


def render(sizing: Sizing) -> str:
    lines: list[str] = []
    for report in sizing.reports:
        database = report.database
        lines.append(
            f"{database.name}: {database.usable_sessions} usable sessions "
            f"({database.max_sessions} max, {database.reserved_sessions} reserved)"
        )
        if not report.applications:
            lines.append("  no application points at it")
        for app in report.applications:
            lines.append(
                f"  {app.name:<20} {app.instances:>3} x {app.max_pool:<3} = {app.peak_connections:>5} peak"
                f", idle {app.idle_timeout_seconds}s, checkout {app.checkout_timeout_seconds}s"
            )
        lines.append(
            f"  demand {report.demand}, utilization {report.utilization * 100:.0f}%, "
            f"headroom {report.headroom}"
        )
    if sizing.orphans:
        listed = ", ".join(f"{app.name} -> {app.database}" for app in sizing.orphans)
        lines.append("")
        lines.append(f"{len(sizing.orphans)} application(s) point at a database that is not in the inventory: {listed}")
    if sizing.suggestions:
        lines.append("")
        lines.append(f"rightsizing for a {sizing.target * 100:.0f}% target:")
        for item in sizing.suggestions:
            lines.append(
                f"  {item.application:<20} max_pool {item.current_max_pool} -> {item.suggested_max_pool}"
                f"  (peak {item.current_peak} -> {item.suggested_peak})"
            )
    lines.append("")
    if not sizing.findings:
        lines.append("no findings: every database has room for the pools that point at it")
        return "\n".join(lines)
    lines.append(f"{len(sizing.findings)} finding(s):")
    for finding in sizing.findings:
        lines.append(f"  {finding.severity:6} {finding.code}  {finding.subject}: {finding.message}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        inventory = load_inventory(args.inventory)
        sizing = analyse(inventory, target=args.target)
    except (InventoryError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    if args.json:
        print(json.dumps(sizing.as_dict(), indent=2))
    else:
        print(render(sizing))

    if args.fail_on and sizing.at_or_above(args.fail_on):
        return EXIT_FINDINGS
    return EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
