from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast

from mitmproxy import http, options
from mitmproxy.tools.dump import DumpMaster


class ProxyAddon(Protocol):
    @property
    def mode(self) -> str: ...

    def request(self, flow: http.HTTPFlow) -> None: ...


def proxy_master(
    addon: ProxyAddon,
    host: str,
    port: int,
    confdir: Path,
    upstream: str | None = None,
) -> DumpMaster:
    offline = addon.mode != "record"
    opts = options.Options(listen_host=host, listen_port=port, confdir=str(confdir))
    if upstream is not None:
        if offline:
            msg = (
                f"a proxy in {addon.mode} mode reaches no site, so it takes no upstream"
            )
            raise ValueError(msg)
        opts.mode = [f"upstream:{upstream}"]
    master = DumpMaster(opts, with_termlog=True, with_dumper=False)
    if offline:
        master.options.connection_strategy = "lazy"
        master.options.upstream_cert = False
    cast("Callable[[ProxyAddon], None]", master.addons.add)(addon)
    return master


async def _run(
    addon: ProxyAddon, host: str, port: int, confdir: Path, upstream: str | None
) -> None:
    await proxy_master(addon, host, port, confdir, upstream).run()


def serve(
    addon: ProxyAddon,
    *,
    host: str,
    port: int,
    confdir: Path,
    upstream: str | None = None,
) -> None:
    asyncio.run(_run(addon, host, port, confdir, upstream))
