import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests
import webview

PREFERRED_PORTS = list(range(18421, 18441))

FETCH_BRIDGE_SCRIPT = r"""<script>
(() => {
  if (window.__DAIXIU_NATIVE_BRIDGE__) return;
  window.__DAIXIU_NATIVE_BRIDGE__ = true;
  const origFetch = window.fetch.bind(window);
  window.fetch = function(input, init) {
    try {
      const rawUrl = (typeof input === 'string') ? input : (input && input.url ? input.url : '');
      if (/^https?:\/\//i.test(rawUrl)) {
        const parsed = new URL(rawUrl, window.location.href);
        if (parsed.origin !== window.location.origin) {
          const proxyUrl = window.location.origin + '/__proxy?url=' + encodeURIComponent(parsed.href);
          if (typeof input === 'string') {
            return origFetch(proxyUrl, init);
          }
          const req = new Request(proxyUrl, input);
          return origFetch(req, init);
        }
      }
    } catch (e) {}
    return origFetch(input, init);
  };
})();
</script>
"""


def _resource_dir() -> str:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return sys._MEIPASS  # type: ignore[attr-defined]
    return os.path.dirname(os.path.abspath(__file__))


def _load_html_bytes() -> bytes:
    exe_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else _resource_dir()
    custom_path = os.path.join(exe_dir, "daixiu-custom.html")
    bundled_path = os.path.join(_resource_dir(), "daixiu.html")
    html_path = custom_path if os.path.isfile(custom_path) else bundled_path

    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()

    marker = "<script>"
    idx = html.find(marker)
    if idx != -1:
        html = html[:idx] + FETCH_BRIDGE_SCRIPT + html[idx:]
    else:
        html = html.replace("</body>", FETCH_BRIDGE_SCRIPT + "</body>")
    return html.encode("utf-8")


class DaiXiuHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    html_bytes: bytes = b""

    def log_message(self, format: str, *args) -> None:
        return

    def _send_json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _handle_proxy(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        target = (qs.get("url") or [""])[0].strip()
        if not target or not target.lower().startswith(("http://", "https://")):
            self._send_json(400, {"error": {"message": "Invalid proxy target URL"}})
            return

        if self.command == "OPTIONS":
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header("Access-Control-Allow-Methods", "GET,POST,PUT,DELETE,OPTIONS")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        content_len = int(self.headers.get("Content-Length") or "0")
        body = self.rfile.read(content_len) if content_len > 0 else None

        skip_headers = {
            "host", "origin", "referer", "content-length",
            "connection", "accept-encoding", "keep-alive",
            "proxy-connection", "transfer-encoding", "upgrade"
        }
        fwd_headers = {}
        for k, v in self.headers.items():
            if k.lower() not in skip_headers:
                fwd_headers[k] = v

        try:
            resp = requests.request(
                method=self.command,
                url=target,
                headers=fwd_headers,
                data=body,
                timeout=600,
                allow_redirects=True,
            )
        except requests.RequestException as exc:
            self._send_json(502, {"error": {"message": f"本地代理请求失败: {exc}"}})
            return

        payload = resp.content
        self.send_response(resp.status_code)
        ctype = resp.headers.get("Content-Type")
        if ctype:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/__daixiu_ping":
            self._send_json(200, {"ok": True, "app": "DaiXiu", "version": "1.0"})
            return
        if parsed.path == "/__proxy":
            self._handle_proxy()
            return
        if parsed.path in ("/", "/index.html"):
            data = self.html_bytes or _load_html_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        self._send_json(404, {"error": {"message": "Not Found"}})

    def do_POST(self) -> None:
        if urllib.parse.urlparse(self.path).path == "/__proxy":
            self._handle_proxy()
            return
        self._send_json(404, {"error": {"message": "Not Found"}})

    def do_PUT(self) -> None:
        if urllib.parse.urlparse(self.path).path == "/__proxy":
            self._handle_proxy()
            return
        self._send_json(404, {"error": {"message": "Not Found"}})

    def do_DELETE(self) -> None:
        if urllib.parse.urlparse(self.path).path == "/__proxy":
            self._handle_proxy()
            return
        self._send_json(404, {"error": {"message": "Not Found"}})

    def do_OPTIONS(self) -> None:
        if urllib.parse.urlparse(self.path).path == "/__proxy":
            self._handle_proxy()
            return
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()


class ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False


def start_local_server() -> tuple[ThreadingHTTPServer, int]:
    DaiXiuHandler.html_bytes = _load_html_bytes()
    last_err = None
    for port in PREFERRED_PORTS:
        try:
            srv = ExclusiveThreadingHTTPServer(("127.0.0.1", port), DaiXiuHandler)
            srv.daemon_threads = True
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            return srv, port
        except OSError as exc:
            last_err = exc
    raise RuntimeError(f"无法绑定本地端口: {last_err}")


def main() -> None:
    srv, port = start_local_server()
    local_app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    storage_dir = os.path.join(local_app_data, "DaiXiu", "webview2")
    os.makedirs(storage_dir, exist_ok=True)

    try:
        webview.create_window(
            title="DaiXiu 1.0 · 全模型 AI 代修图工作台",
            url=f"http://127.0.0.1:{port}/",
            width=1380,
            height=860,
            min_size=(960, 640),
            background_color="#050507",
        )
        webview.start(gui="edgechromium", private_mode=False, storage_path=storage_dir)
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    main()
