#!/usr/bin/env python3
"""Small, dependency-free APK publisher with HTTP range support.

The default ``python -m http.server`` is fine for small files, but it does not
provide the range semantics Android needs to resume a large APK after a mobile
connection drops.  This server only exposes the three release artifacts and
streams them in bounded chunks.
"""
from __future__ import annotations

import argparse
import mimetypes
import os
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit


RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
ALLOWED = {"ZerotheBot.apk", "update.json", "release.json"}


class ReleaseHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ZerotheBotRelease/1.0"

    def _path(self) -> Path | None:
        name = Path(unquote(urlsplit(self.path).path).lstrip("/")).name
        if name not in ALLOWED or name != urlsplit(self.path).path.lstrip("/"):
            return None
        root = self.server.release_root  # type: ignore[attr-defined]
        path = (root / name).resolve()
        try:
            path.relative_to(root.resolve())
        except ValueError:
            return None
        return path if path.is_file() else None

    def _send_file(self, head_only: bool = False) -> None:
        path = self._path()
        if path is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        size = path.stat().st_size
        start, end = 0, size - 1
        range_header = self.headers.get("Range", "").strip()
        if range_header:
            match = RANGE_RE.match(range_header)
            if not match or "," in range_header:
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return
            raw_start, raw_end = match.groups()
            if raw_start:
                start = int(raw_start)
                if start >= size:
                    self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    return
                end = min(int(raw_end), size - 1) if raw_end else size - 1
            elif raw_end:
                length = min(int(raw_end), size)
                start = size - length
            else:
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return
            if end < start:
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return
            status = HTTPStatus.PARTIAL_CONTENT
        else:
            status = HTTPStatus.OK

        length = end - start + 1
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.name.endswith(".apk"):
            content_type = "application/vnd.android.package-archive"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store" if path.name.endswith(".apk") else "no-cache")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        # Android's downloader (and the tunnel in front of this port) waits for
        # EOF when a response is chunked. Keep-alive never sends one, which is
        # why a complete 80 MiB transfer appears to stick on its last byte.
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        if head_only:
            return
        try:
            with path.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining:
                    chunk = fh.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            # The phone aborted or resumed; nothing to do.
            self.close_connection = True

    def do_HEAD(self) -> None:  # noqa: N802
        self._send_file(head_only=True)

    def do_GET(self) -> None:  # noqa: N802
        self._send_file()

    def log_message(self, fmt: str, *args) -> None:
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", default="/tmp/apkserve")
    parser.add_argument("--port", type=int, default=8888)
    args = parser.parse_args()
    root = Path(args.directory).resolve()
    root.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("0.0.0.0", args.port), ReleaseHandler)
    server.release_root = root  # type: ignore[attr-defined]
    print(f"serving release files from {root} on :{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
