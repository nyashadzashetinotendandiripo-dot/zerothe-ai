"""Egress gateway: reverse tunnel from a user's phone to this server.

The ZerotheBot phone app (built-in native module) opens ONE persistent,
authenticated WebSocket *outbound* to /api/egress/tunnel. For every live
tunnel the gateway opens a tiny SOCKS5 listener on 127.0.0.1; the Bot
browser engine points Chromium at that listener for the tunnel owner's
Bots, and the gateway relays each SOCKS CONNECT down the phone's WebSocket
as a multiplexed stream. The phone dials the real host from its own
internet connection, so the exit IP is the user's residential/mobile IP
while the phone can stay in the user's pocket — no screen control, no
second app, no PC, and nothing for the user to configure (registration is
keyed by their existing signed-in account).

Protocol over the WebSocket:
  gateway -> phone  text JSON  {"t":"open","id":N,"host":H,"port":P}
  phone   -> gateway text JSON {"t":"ok","id":N} | {"t":"err","id":N,"e":..}
  both ways          binary    8-byte big-endian stream id + payload chunk
  gateway -> phone  text JSON  {"t":"close","id":N} | {"t":"ping"}
  phone   -> gateway text JSON {"t":"close","id":N} | {"t":"pong"}
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import struct
import sys
import time

_DEBUG = bool(os.environ.get("EGRESS_DEBUG"))


def _dbg(*parts) -> None:
    if _DEBUG:
        print("[egress]", *parts, file=sys.stderr, flush=True)

MAX_STREAMS_PER_TUNNEL = 96
OPEN_TIMEOUT = 20.0
STREAM_IDLE_TIMEOUT = 900.0

_registry: dict[str, "Tunnel"] = {}


def proxy_for_owner(owner: str) -> str:
    """Local SOCKS5 URL for the owner's live phone tunnel, or ''."""
    tunnel = _registry.get(owner or "")
    if tunnel is None and owner:
        tunnel = _registry.get("")
    if tunnel is None or tunnel.closed or not tunnel.port:
        return ""
    return f"socks5://127.0.0.1:{tunnel.port}"


def status_for(owner: str) -> dict:
    tunnel = _registry.get(owner or "")
    if tunnel is None and owner:
        tunnel = _registry.get("")
    if tunnel is None or tunnel.closed:
        return {"live": False}
    return {"live": True, "proxy": f"socks5://127.0.0.1:{tunnel.port}",
            "port": tunnel.port, "connected_at": tunnel.connected_at,
            "streams": len(tunnel.streams), "owner": tunnel.owner}


def _is_private_literal(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast


class _Stream:
    __slots__ = ("sid", "writer", "open_future", "closed", "last_activity")

    def __init__(self, sid: int, writer: asyncio.StreamWriter):
        self.sid = sid
        self.writer = writer
        self.open_future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.closed = False
        self.last_activity = time.time()


class Tunnel:
    def __init__(self, owner: str, send_text, send_bytes):
        self.owner = owner
        self._send_text = send_text
        self._send_bytes = send_bytes
        self._send_lock = asyncio.Lock()
        self.streams: dict[int, _Stream] = {}
        self._next_id = 1
        self._server: asyncio.Server | None = None
        self.port = 0
        self.closed = False
        self.connected_at = time.time()
        self.keys: list[str] = []

    # ------------------------------------------------------------------ util
    async def _tx_text(self, payload: dict) -> None:
        async with self._send_lock:
            await self._send_text(json.dumps(payload))

    async def _tx_bytes(self, data: bytes) -> None:
        async with self._send_lock:
            await self._send_bytes(data)

    async def start_listener(self) -> None:
        self._server = await asyncio.start_server(self._socks_client, "127.0.0.1", 0)
        sock = self._server.sockets[0]
        self.port = int(sock.getsockname()[1])

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self._server is not None:
            self._server.close()
            try:
                await self._server.wait_closed()
            except Exception:
                pass
        for stream in list(self.streams.values()):
            stream.closed = True
            if not stream.open_future.done():
                stream.open_future.set_result(False)
            try:
                stream.writer.close()
            except Exception:
                pass
        self.streams.clear()

    # ------------------------------------------------------- phone -> gateway
    async def feed_text(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except Exception:
            return
        kind = msg.get("t")
        sid = int(msg.get("id") or 0)
        if kind == "pong":
            return
        stream = self.streams.get(sid)
        if kind == "ok":
            if stream is not None and not stream.open_future.done():
                stream.open_future.set_result(True)
        elif kind == "err":
            if stream is not None and not stream.open_future.done():
                stream.open_future.set_result(False)
        elif kind == "close":
            if stream is not None:
                stream.closed = True
                if not stream.open_future.done():
                    stream.open_future.set_result(False)
                try:
                    stream.writer.close()
                except Exception:
                    pass
                self.streams.pop(sid, None)

    async def feed_bytes(self, data: bytes) -> None:
        if len(data) < 8:
            return
        sid = struct.unpack(">Q", data[:8])[0]
        stream = self.streams.get(sid)
        if stream is None or stream.closed:
            return
        stream.last_activity = time.time()
        payload = data[8:]
        _dbg("phone->browser", sid, len(data))
        if not payload:
            return
        try:
            stream.writer.write(payload)
            await stream.writer.drain()
        except Exception:
            await self._drop_stream(stream, notify_phone=False)

    async def _drop_stream(self, stream: _Stream, notify_phone: bool = True) -> None:
        if stream.sid in self.streams:
            self.streams.pop(stream.sid, None)
        stream.closed = True
        if not stream.open_future.done():
            stream.open_future.set_result(False)
        try:
            stream.writer.close()
        except Exception:
            pass
        if notify_phone and not self.closed:
            try:
                await self._tx_text({"t": "close", "id": stream.sid})
            except Exception:
                pass

    # ------------------------------------------------------------------ socks
    async def _socks_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        _dbg("socks client connected")
        stream: _Stream | None = None
        try:
            head = await asyncio.wait_for(reader.readexactly(2), 15)
            if head[0] != 5:
                return
            methods = await asyncio.wait_for(reader.readexactly(head[1]), 15)
            writer.write(b"\x05\x00")  # no auth
            await writer.drain()
            req = await asyncio.wait_for(reader.readexactly(4), 15)
            if req[0] != 5 or req[1] != 1:  # CONNECT only
                writer.write(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
                await writer.drain()
                return
            atyp = req[3]
            if atyp == 1:
                host = ".".join(str(b) for b in await asyncio.wait_for(reader.readexactly(4), 15))
            elif atyp == 3:
                ln = (await asyncio.wait_for(reader.readexactly(1), 15))[0]
                host = (await asyncio.wait_for(reader.readexactly(ln), 15)).decode("utf-8", "replace")
            elif atyp == 4:
                raw = await asyncio.wait_for(reader.readexactly(16), 15)
                host = str(ipaddress.IPv6Address(raw))
            else:
                writer.write(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
                await writer.drain()
                return
            port = struct.unpack(">H", await asyncio.wait_for(reader.readexactly(2), 15))[0]
            if _is_private_literal(host):
                writer.write(b"\x05\x02\x00\x01\x00\x00\x00\x00\x00\x00")  # not allowed
                await writer.drain()
                return
            if len(self.streams) >= MAX_STREAMS_PER_TUNNEL or self.closed:
                writer.write(b"\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00")
                await writer.drain()
                return
            sid = self._next_id
            self._next_id += 1
            stream = _Stream(sid, writer)
            self.streams[sid] = stream
            await self._tx_text({"t": "open", "id": sid, "host": host, "port": port})
            _dbg("open sent", sid, host, port)
            try:
                ok = await asyncio.wait_for(asyncio.shield(stream.open_future), OPEN_TIMEOUT)
            except asyncio.TimeoutError:
                ok = False
            _dbg("open result", sid, ok)
            if not ok or stream.closed:
                await self._drop_stream(stream, notify_phone=False)
                stream = None
                try:
                    writer.write(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
                    await writer.drain()
                except Exception:
                    pass
                return
            writer.write(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")  # success
            await writer.drain()
            # Pump browser -> phone until EOF/idle.
            while not stream.closed and not self.closed:
                try:
                    chunk = await asyncio.wait_for(reader.read(16384), STREAM_IDLE_TIMEOUT)
                except asyncio.TimeoutError:
                    break
                if not chunk:
                    break
                stream.last_activity = time.time()
                _dbg("browser->phone", sid, len(chunk))
                await self._tx_bytes(struct.pack(">Q", sid) + chunk)
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.TimeoutError):
            pass
        except Exception:
            pass
        finally:
            if stream is not None:
                await self._drop_stream(stream)


async def register(keys: list[str], tunnel: Tunnel) -> None:
    for key in keys:
        old = _registry.get(key)
        if old is not None and old is not tunnel:
            await old.close()
        _registry[key] = tunnel
    tunnel.keys = list(keys)


async def unregister(tunnel: Tunnel) -> None:
    for key in list(tunnel.keys):
        if _registry.get(key) is tunnel:
            _registry.pop(key, None)
    await tunnel.close()
