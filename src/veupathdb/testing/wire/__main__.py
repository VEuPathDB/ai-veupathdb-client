from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from veupathdb.settings import DEFAULT_OAUTH_URL, user_agent_header
from veupathdb.testing.wire.addon import WireAddon, site_hosts
from veupathdb.testing.wire.bench.facts import FactStore
from veupathdb.testing.wire.bench.fill import (
    Account,
    Budget,
    BudgetTransport,
    FillRefusedError,
    Limits,
    SystemClock,
    fill,
)
from veupathdb.testing.wire.bench.fill_plan import (
    ORGANISMS,
    pilot_plan,
    recorded_leaves,
)
from veupathdb.testing.wire.bench.from_recordings import facts_from_wire
from veupathdb.testing.wire.bench.pilot_check import pilot_check
from veupathdb.testing.wire.bench.plan import HOST, dry_run, load_plan
from veupathdb.testing.wire.bench.reproduce import reproduce, summary
from veupathdb.testing.wire.bench.search_catalog import read_catalog
from veupathdb.testing.wire.bench.snapshot import write_snapshot
from veupathdb.testing.wire.drift import render_report
from veupathdb.testing.wire.merge import merge
from veupathdb.testing.wire.refresh import WdkSession, refresh
from veupathdb.testing.wire.serve import serve
from veupathdb.testing.wire.signer import PasswordSigner
from veupathdb.testing.wire.store import WireStore
from veupathdb.wdk.site_router import load_sites_config

_TIMEOUT_SECONDS = 300.0
_CATALOG = Path("catalogs") / "plasmodb.json.gz"
_COUNTER = Path.home() / ".cache" / "veupathdb-wire" / "fill-budget.json"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m veupathdb.testing.wire")
    commands = parser.add_subparsers(dest="command", required=True)
    serving = commands.add_parser("serve")
    serving.add_argument("--mode", choices=["replay", "record"], required=True)
    serving.add_argument("--wire", type=Path, required=True)
    serving.add_argument("--sites", type=Path, required=True)
    serving.add_argument("--host", required=True)
    serving.add_argument("--port", type=int, default=8080)
    serving.add_argument("--confdir", type=Path, required=True)
    serving.add_argument("--oauth-url", default=DEFAULT_OAUTH_URL)
    serving.add_argument("--upstream", default=None)
    serving.add_argument("--login-site", default="plasmodb")
    refreshing = commands.add_parser("refresh")
    refreshing.add_argument("wire", type=Path)
    refreshing.add_argument("--sites", type=Path, required=True)
    refreshing.add_argument("--report", type=Path, required=True)
    refreshing.add_argument("--login-site", default="plasmodb")
    merging = commands.add_parser("merge")
    merging.add_argument("source", type=Path)
    merging.add_argument("target", type=Path)
    reproducing = commands.add_parser("bench-reproduce")
    reproducing.add_argument("--wire", type=Path, required=True)
    reproducing.add_argument("--site", required=True)
    checking = commands.add_parser("bench-pilot-check")
    checking.add_argument("--wire", type=Path, required=True)
    checking.add_argument("--plan", type=Path, required=True)
    checking.add_argument("--site", required=True)
    checking.add_argument("--facts", type=Path, default=None)
    planning = commands.add_parser("bench-plan")
    planned = planning.add_mutually_exclusive_group(required=True)
    planned.add_argument("--out", type=Path)
    planned.add_argument("--dry-run", type=Path)
    planning.add_argument("--seed", type=int)
    planning.add_argument("--wire", type=Path)
    planning.add_argument("--catalog", type=Path)
    planning.add_argument("--organism", action="append", default=None)
    snapshotting = commands.add_parser("bench-snapshot")
    snapshotting.add_argument("--wire", type=Path, action="append", required=True)
    snapshotting.add_argument("--site", required=True)
    snapshotting.add_argument("--out", type=Path, required=True)
    filling = commands.add_parser("bench-fill")
    filling.add_argument("--plan", type=Path, required=True)
    filling.add_argument("--out", type=Path, required=True)
    filling.add_argument("--approved", required=True)
    filling.add_argument("--counter", type=Path, default=_COUNTER)
    return parser


def _plan(args: argparse.Namespace) -> None:
    if args.out is not None:
        if args.seed is None or args.wire is None:
            message = "bench-plan --out needs --seed and --wire"
            raise SystemExit(message)
        organisms = args.organism or list(ORGANISMS)
        recorded = recorded_leaves(WireStore(args.wire), HOST, organisms[0])
        catalog = read_catalog(args.catalog or args.wire / _CATALOG)
        store = pilot_plan(args.out, args.seed, recorded, catalog, organisms)
    else:
        store = WireStore(args.dry_run)
    sys.stdout.write(f"{dry_run(store).line()}\n")


@contextmanager
def _facts(store: WireStore, site: str, kept: Path | None) -> Iterator[FactStore]:
    if kept is not None and kept.exists():
        message = f"{kept} already exists; the check writes a new fact store"
        raise SystemExit(message)
    with tempfile.TemporaryDirectory() as scratch:
        out = kept or Path(scratch) / "facts.sqlite"
        facts_from_wire(store, site, out)
        with FactStore.open(out) as facts:
            yield facts


def _snapshot(args: argparse.Namespace) -> None:
    stores = [WireStore(wire) for wire in args.wire]
    try:
        manifest = write_snapshot(stores, args.site, args.out)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    sys.stdout.write(
        f"snapshot {args.out}: {manifest.keyed} keyed, sha {manifest.sha}\n"
    )


def _reproduce(wire: Path, site: str) -> int:
    store = WireStore(wire)
    with _facts(store, site, None) as facts:
        verdicts = reproduce(store, site, facts)
    for line in summary(verdicts):
        sys.stdout.write(f"{line}\n")
    return 1 if any(verdict.outcome == "differs" for verdict in verdicts) else 0


def _pilot_check(args: argparse.Namespace) -> int:
    store = WireStore(args.wire)
    plan = load_plan(WireStore(args.plan))
    with _facts(store, args.site, args.facts) as facts:
        report = pilot_check(store, plan, args.site, facts)
    for line in report.lines():
        sys.stdout.write(f"{line}\n")
    return 1 if report.problems() else 0


def _checked(args: argparse.Namespace) -> int:
    if args.command == "bench-pilot-check":
        return _pilot_check(args)
    return _reproduce(args.wire, args.site)


async def _fill(args: argparse.Namespace, email: str, password: str) -> int:
    plan = load_plan(WireStore(args.plan))
    inputs = plan.inputs
    budget = Budget(args.counter, SystemClock(), Limits())
    transport = BudgetTransport(budget, httpx.AsyncHTTPTransport())
    async with httpx.AsyncClient(
        timeout=_TIMEOUT_SECONDS, headers=user_agent_header(), transport=transport
    ) as client:
        session = WdkSession({inputs.host: inputs.base_url()}, client)
        account = Account(email=email, password=SecretStr(password), host=inputs.host)
        try:
            result = await fill(
                plan, WireStore(args.out), session, budget, args.approved, account
            )
        except FillRefusedError as error:
            raise SystemExit(str(error)) from error
    sys.stdout.write(
        f"filled {result.cassettes} cassettes; {result.sent} requests sent\n"
    )
    left = ", ".join(result.remaining)
    possible = ", ".join(result.possible)
    for line in [
        *result.errors,
        *([f"stopped: {result.stopped}"] if result.stopped else []),
        *([f"left on the account: {left}"] if left else []),
        *([f"possible leftovers: {possible}"] if possible else []),
    ]:
        sys.stdout.write(f"{line}\n")
    return int(
        bool(result.errors or result.stopped or result.remaining or result.possible)
    )


async def _refresh(args: argparse.Namespace, email: str, password: str) -> int:
    config = load_sites_config(str(args.sites))
    services = {
        urlsplit(site.base_url).hostname or "": site.base_url
        for site in config.sites.values()
    }
    login = urlsplit(config.sites[args.login_site].base_url).hostname or ""
    async with httpx.AsyncClient(
        timeout=_TIMEOUT_SECONDS, headers=user_agent_header()
    ) as client:
        result = await refresh(
            args.wire, WdkSession(services, client), email, password, login
        )
    args.report.write_text(render_report(result.rows, result.builds, result.errors))
    sys.stdout.write(f"refresh report: {args.report}\n")
    return 1 if result.errors else 0


def _account() -> tuple[str, str]:
    email = os.environ.get("WDK_TEST_EMAIL", "")
    password = os.environ.get("WDK_TEST_PASSWORD", "")
    if not email or not password:
        msg = "export WDK_TEST_EMAIL and WDK_TEST_PASSWORD to record or refresh"
        raise SystemExit(msg)
    return email, password


def _signer(args: argparse.Namespace) -> PasswordSigner | None:
    if args.mode != "record":
        return None
    email, password = _account()
    service = load_sites_config(str(args.sites)).sites[args.login_site].base_url
    client = httpx.Client(
        timeout=_TIMEOUT_SECONDS, headers=user_agent_header(), proxy=args.upstream
    )
    return PasswordSigner(service, email, password, client)


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    match args.command:
        case "serve":
            addon = WireAddon(
                args.mode,
                WireStore(args.wire),
                site_hosts(args.sites),
                oauth_url=args.oauth_url,
                signer=_signer(args),
            )
            serve(
                addon,
                host=args.host,
                port=args.port,
                confdir=args.confdir,
                upstream=args.upstream,
            )
        case "refresh":
            email, password = _account()
            code = asyncio.run(_refresh(args, email, password))
            if code:
                raise SystemExit(code)
        case "bench-fill":
            email, password = _account()
            code = asyncio.run(_fill(args, email, password))
            if code:
                raise SystemExit(code)
        case "bench-plan":
            _plan(args)
        case "bench-snapshot":
            _snapshot(args)
        case "bench-reproduce" | "bench-pilot-check":
            code = _checked(args)
            if code:
                raise SystemExit(code)
        case _:
            merge(args.source, args.target)


if __name__ == "__main__":
    main()
