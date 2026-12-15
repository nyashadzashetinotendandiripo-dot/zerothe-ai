"""Desktop stand-in for the phone tunnel client (protocol tester).

Connects outbound to the ZerotheBot egress gateway exactly like the APK's
built-in service will, then dials whatever the gateway asks for from THIS
machine's internet connection and relays bytes both ways:

    python work/egress_phone_sim.py --url wss://HOST/api/egress/tunnel --token TOKEN

Proves the server side end-to-end (exit IP = this machine's home IP)
before the Android module ships. Refuses private/loopback targets, same
rule as the phone client.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import struct
import sys


def _bad_target(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved


async def main() -> int:
    ap = argparse.ArgumentParser(description="Egress gateway phone-client simulator")
    ap.add_argument("--url", required=True, help="ws(s)://HOST/api/egress/tunnel")
    ap.add_argument("--token", default="", help="Bearer/session token (or ?token= in URL)")
    args = ap.parse_args()
    try:
        import websockets
    except ImportError:
        print("pip install websockets first", file=sys.stderr)
        return 2
    headers = {"Authorization": f"Bearer {args.token}"} if args.token else None
    streams: dict[int, asyncio.StreamWriter] = {}

    async def pump(sid: int, reader: asyncio.StreamReader, ws) -> None:
        try:
            while True:
                chunk = await reader.read(16384)
                if not chunk:
                    break
                print(f"sim->socket {sid} {len(chunk)} bytes", flush=True)
                await ws.send(struct.pack(">Q", sid) + chunk)
        except Exception:
            pass
        finally:
            streams.pop(sid, None)
            try:
                await ws.send(json.dumps({"t": "close", "id": sid}))
            except Exception:
                pass

    async with websockets.connect(args.url, additional_headers=headers, max_size=None) as ws:
        print("connected to gateway", flush=True)
        async for raw in ws:
            if isinstance(raw, bytes):
                if len(raw) >= 8:
                    sid = struct.unpack(">Q", raw[:8])[0]
                    w = streams.get(sid)
                    if w is not None:
                        try:
                            w.write(raw[8:])
                            await w.drain()
                        except Exception:
                            pass
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            kind = msg.get("t")
            if kind == "ping":
                await ws.send(json.dumps({"t": "pong"}))
            elif kind == "close":
                w = streams.pop(int(msg.get("id") or 0), None)
                if w is not None:
                    try:
                        w.close()
                    except Exception:
                        pass
            elif kind == "open":
                sid = int(msg["id"])
                host, port = str(msg["host"]), int(msg["port"])
                if _bad_target(host):
                    await ws.send(json.dumps({"t": "err", "id": sid, "e": "private target refused"}))
                    continue
                try:
                    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 20)
                except Exception as exc:
                    await ws.send(json.dumps({"t": "err", "id": sid, "e": str(exc)[:120]}))
                    continue
                streams[sid] = writer
                await ws.send(json.dumps({"t": "ok", "id": sid}))
                asyncio.create_task(pump(sid, reader, ws))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
