from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Literal, Protocol, cast, get_args

from mitmproxy import http, options
from mitmproxy.proxy.server_hooks import ServerConnectionHookData
from mitmproxy.tools.dump import DumpMaster

ServedMode = Literal["replay", "record", "answer"]
_SERVED: tuple[ServedMode, ...] = get_args(ServedMode)


def served(mode: str) -> ServedMode:
    for one in _SERVED:
        if one == mode:
            return one
    message = f"a {mode} proxy is never served"
    raise ValueError(message)


class ProxyAddon(Protocol):
    @property
    def mode(self) -> ServedMode: ...

    def request(self, flow: http.HTTPFlow) -> None: ...


class UpstreamFence:
    def __init__(self, mode: str) -> None:
        self.mode = mode

    def server_connect(self, data: ServerConnectionHookData) -> None:
        data.server.error = f"a proxy in {self.mode} mode reaches no site"


def proxy_master(
    addon: ProxyAddon,
    host: str,
    port: int,
    confdir: Path,
    upstream: str | None = None,
) -> DumpMaster:
    offline = served(addon.mode) != "record"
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
        cast("Callable[[UpstreamFence], None]", master.addons.add)(
            UpstreamFence(addon.mode)
        )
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
