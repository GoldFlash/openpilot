#!/usr/bin/env python3
"""Compact-state sidecar for Carrot3D under Modern CarrotWeb.

Modern (native) CarrotWeb owns port 7000 and does not serve
/ws/compact_state, which Carrot3D needs. This tiny read-only server
reuses the Legacy RawWsHub + ws_compact_state handler on a separate
port (default 7001) and also serves the vision_compact.js decoder
that Carrot3D fetches from the same host:port. No settings, terminal,
update or upload loops run here.
"""
import argparse
import os

from aiohttp import web

from openpilot.cereal import messaging
from openpilot.common.realtime import set_core_affinity

from .realtime.transports import RawWsHub
from .server.config import WEB_DIR
from .server.features.ws import ws_compact_state

DECODER_PATH = os.path.join(WEB_DIR, "js", "realtime", "vision_compact.js")


async def _decoder(request: web.Request) -> web.FileResponse:
  if not os.path.isfile(DECODER_PATH):
    raise web.HTTPNotFound(text="decoder not found")
  return web.FileResponse(DECODER_PATH)


async def _health(request: web.Request) -> web.Response:
  return web.Response(text="compact sidecar ok\n")


async def _on_startup(app: web.Application) -> None:
  app["realtime_raw_hub"] = RawWsHub(messaging)


async def _on_cleanup(app: web.Application) -> None:
  hub = app.get("realtime_raw_hub")
  if hub is not None:
    await hub.stop_all()


def make_app() -> web.Application:
  app = web.Application()
  app.on_startup.append(_on_startup)
  app.on_cleanup.append(_on_cleanup)
  app.router.add_get("/", _health)
  app.router.add_get("/ws/compact_state", ws_compact_state)
  app.router.add_get("/js/realtime/vision_compact.js", _decoder)
  return app


def main() -> None:
  try:
    set_core_affinity([0, 1, 2])
  except Exception:
    print("[compact_sidecar] failed to set core affinity")
  parser = argparse.ArgumentParser()
  parser.add_argument("--host", type=str, default="0.0.0.0")
  parser.add_argument("--port", type=int, default=7001)
  args = parser.parse_args()
  print(f"[compact_sidecar] starting on {args.host}:{args.port}")
  web.run_app(make_app(), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
  main()
