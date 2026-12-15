from __future__ import annotations

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.cleaning.locate import VlmConfig, locate_quad
from PIL import Image, ImageDraw


class _VlmHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        content = json.dumps(
            {
                "quad": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
                "complete": True,
                "confidence": 0.86,
                "note": "local-http-test",
            }
        )
        body = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _scene() -> bytes:
    image = Image.new("RGB", (800, 800), (240, 240, 235))
    ImageDraw.Draw(image).rectangle([90, 90, 710, 710], outline=(20, 20, 20), width=6)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_vlm_http_protocol_round_trip():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _VlmHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}/v1"
        config = VlmConfig(base=base, api_key="local-test", model="mock-vlm", samples=1)
        result = locate_quad(_scene(), config=config, samples=1)
        assert result["method"] == "vlm_locate+cv_snap"
        assert result["quad"][0][0] == 80.0
        assert result["candidates"]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)