"""
mc_remote — Mission Control Cloud remote-access provider.

PROPRIETARY AND CONFIDENTIAL.
Copyright (c) 2026 Clayrune. All rights reserved.
Distributed only under the Mission Control Cloud Terms of Service.

This package implements the open `mc_remote_iface.RemoteAccessProvider` Protocol
against the clayrune.io platform. It manages:
  - Per-device Ed25519 keypair (OS keystore)
  - Browser-mediated enrollment flow
  - Spawning and supervising the proprietary `mc-tunnel` Rust binary
  - Surfacing tunnel state to MC's frontend

Importing this package registers it as the active provider and starts nothing.
MC core's Settings panel discovers it via `mc_remote_iface.get_provider()`; the
server starts the connector itself, with `start_connector()` from boot().

See `docs/remote-access/01-architecture.md` for system context.
"""
from __future__ import annotations

import logging

from . import config

log = logging.getLogger(__name__)


def _maybe_register() -> None:
    """Register with mc_remote_iface unless explicitly disabled via env."""
    if not config.REMOTE_ACCESS_ENABLED:
        log.info("mc_remote disabled via env (MC_REMOTE_ENABLED=0); not registering")
        return
    try:
        from mc_remote_iface import register_provider
    except ImportError:
        log.warning("mc_remote_iface not importable; provider not registered")
        return

    from .provider_impl import ClayruneProvider
    register_provider(ClayruneProvider())
    log.info("mc_remote registered as remote-access provider: %s", config.summary())


def start_connector() -> None:
    """Start the tunnel supervisor if a device is already enrolled.

    Called once, by server.py boot(). Importing this package must never do it:
    many processes import it only to read something (the browser pane asks for
    this computer's remote name), and each of them used to start a real
    connector on the operator's tunnel and leave it behind (2026-12-20: 25
    connectors on one machine, one of them the server's).

    MC_REMOTE_ENABLED=0 turns this off together with the registration.
    """
    if not config.REMOTE_ACCESS_ENABLED:
        return
    # Runs on a daemon thread because:
    # - tunnel_supervisor.maybe_start() calls device_keys.load_identity()
    #   which calls keyring.get_password()
    # - On headless Linux (Ubuntu desktop VM at first boot, server VMs,
    #   WSL without DBUS_SESSION_BUS_ADDRESS, etc.) keyring's secretstorage
    #   backend tries to talk to org.freedesktop.secrets over D-Bus, and
    #   when that service isn't running OR D-Bus is unavailable, the call
    #   blocks INDEFINITELY waiting for a reply
    # - Doing this synchronously meant server.py never reached app.run()
    #   and nothing served port 5199
    # The daemon thread isolates the hang: if keyring hangs forever, the
    # main MC process still starts and serves traffic; remote-access just
    # stays "not yet started" until the user explicitly clicks Enable.
    import threading
    def _bg_autostart() -> None:
        try:
            from . import tunnel_supervisor
            started = tunnel_supervisor.maybe_start(
                cp_base_url=config.control_plane_base_url(),
            )
            if started:
                log.info("tunnel supervisor auto-started (existing enrollment)")
        except Exception as e:
            log.warning("could not auto-start tunnel supervisor: %s", e)
    threading.Thread(
        target=_bg_autostart,
        name="mc_remote-autostart",
        daemon=True,
    ).start()


_maybe_register()
