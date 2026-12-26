#!/usr/bin/env python3
"""In-memory WebDAV server used by the end-to-end tests.

Only the handful of methods InkPick's Nutstore client needs are implemented:
PROPFIND, GET, PUT, DELETE and MKCOL.  Files are intentionally not persisted.
"""
from __future__ import annotations

import argparse
import datetime as dt
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

FILES: dict[str, bytes] = {
    # The blank screen file is part of the real Nutstore directory and must
    # survive every cleanup run.
    "今日留白.bin": bytes([0x11]) * (480 * 800 // 2),
    # An obviously expired date file, to verify cleanup.
    "2000-01-01.bin": b"\x00" * 16,
}


def xml_response(path: str) -> bytes:
    folder = path if path.endswith("/") else path + "/"
    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<D:multistatus xmlns:D="DAV:">',
        '<D:response><D:href>%s</D:href><D:propstat><D:prop>'
        '<D:resourcetype><D:collection/></D:resourcetype>'
        '<D:displayname>%s</D:displayname>'
        '</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>'
        % (escape(urllib.parse.quote(folder)), escape(folder.rstrip("/").rsplit("/", 1)[-1] or "/")),
    ]
    for name, data in sorted(FILES.items()):
        href = urllib.parse.quote(folder + name)
        parts.append(
            '<D:response><D:href>%s</D:href><D:propstat><D:prop>'
            '<D:getcontentlength>%d</D:getcontentlength>'
            '<D:resourcetype/>'
            '<D:displayname>%s</D:displayname>'
            '</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>'
            % (escape(href), len(data), escape(name))
        )
    parts.append("</D:multistatus>")
    return "".join(parts).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: N802
        print("[mock-webdav] " + (fmt % args), flush=True)

    def _send(self, status: int, data: bytes = b"", content_type: str = "text/plain; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _name(self) -> str:
        path = urllib.parse.unquote(self.path.split("?", 1)[0])
        return path.rstrip("/").rsplit("/", 1)[-1]

    def do_GET(self):  # noqa: N802
        name = self._name()
        if name in FILES:
            self._send(200, FILES[name], "application/octet-stream")
        else:
            self._send(404, b"not found")

    def do_PUT(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(length) if length else b""
        name = self._name()
        existed = name in FILES
        FILES[name] = data
        self._send(204 if existed else 201)

    def do_DELETE(self):  # noqa: N802
        name = self._name()
        if name in FILES:
            del FILES[name]
            self._send(204)
        else:
            self._send(404, b"not found")

    def do_MKCOL(self):  # noqa: N802
        self._send(201)

    def do_PROPFIND(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        path = urllib.parse.unquote(self.path.split("?", 1)[0])
        self._send(207, xml_response(path), "application/xml; charset=utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    print(f"[mock-webdav] listening on 0.0.0.0:{args.port}; seeded {sorted(FILES)}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()
