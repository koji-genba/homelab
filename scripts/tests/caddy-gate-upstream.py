"""Local echo/stream/WebSocket server, plus a recording proxy to real Dagu."""

import base64
import hashlib
import http.client
import json
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

hits = []


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def reply(self, status, data):
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == '/__hits':
            return self.reply(200, json.dumps(hits).encode())
        body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        record = {'method': self.command, 'path': self.path,
                  'headers': dict(self.headers), 'body': body.decode()}
        hits.append(record)
        if self.path == '/__ws':
            # RFC 6455 handshake and a small text echo frame.
            key = self.headers['Sec-WebSocket-Key']
            accept = base64.b64encode(hashlib.sha1(
                (key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
            self.send_response(101)
            self.send_header('Upgrade', 'websocket')
            self.send_header('Connection', 'Upgrade')
            self.send_header('Sec-WebSocket-Accept', accept.decode())
            self.end_headers()
            first, length = self.rfile.read(2)
            assert first == 0x81 and length & 0x80
            mask = self.rfile.read(4)
            data = self.rfile.read(length & 0x7f)
            data = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
            self.wfile.write(struct.pack('BB', 0x81, len(data)) + data)
            self.wfile.flush()
            self.close_connection = True
            return
        if self.path == '/__stream':
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Connection', 'close')
            self.end_headers()
            for event in (b'data: first\n\n', b'data: second\n\n'):
                self.wfile.write(event)
                self.wfile.flush()
                time.sleep(0.7)
            self.close_connection = True
            return
        if (self.headers.get('Host', '').startswith('hf-downloader.')
                and not self.path.startswith('/__')):
            conn = http.client.HTTPConnection('real-dagu', 8080, timeout=8)
            conn.request(self.command, self.path, body, dict(self.headers))
            response = conn.getresponse()
            self.send_response(response.status)
            for key, value in response.getheaders():
                if key.lower() not in ('connection', 'transfer-encoding', 'content-length'):
                    self.send_header(key, value)
            if response.getheader('Content-Type', '').startswith('text/event-stream'):
                self.send_header('Connection', 'close')
                self.end_headers()
                try:
                    while chunk := response.read1(4096):
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    pass
                self.close_connection = True
            else:
                data = response.read()
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            conn.close()
            return
        self.reply(200, json.dumps(record).encode())

    do_HEAD = do_GET
    do_OPTIONS = do_GET
    do_POST = do_GET
    do_PUT = do_GET
    do_PATCH = do_GET
    do_DELETE = do_GET


for port in (3000, 5555, 5601, 8000, 8080, 9120):
    threading.Thread(target=ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever,
                     daemon=True).start()
threading.Event().wait()
