import ctypes
from ctypes import wintypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests
import webview

APP_VERSION = "1.1.3"
GITHUB_REPO = "SkylarXenophonXun/DaiXiu"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
ALLOWED_GITHUB_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "api.github.com",
}
ALLOWED_OPEN_PREFIXES = (
    f"https://github.com/{GITHUB_REPO}",
    "https://platform.minimaxi.com/",
    "https://platform.openai.com/",
    "https://aistudio.google.com/",
    "https://console.cloud.google.com/",
    "https://console.volcengine.com/",
    "https://cloud.siliconflow.cn/",
    "https://openrouter.ai/",
    "https://platform.deepseek.com/",
    "https://platform.moonshot.cn/",
    "https://dashscope.console.aliyun.com/",
    "https://open.bigmodel.cn/",
)
PREFERRED_PORTS = list(range(18421, 18441))

_active_window = None
_active_server = None
_win_subclass_ref = None
_win_hwnd = 0
_native_drag_enabled = False
_update_lock = threading.Lock()
_update_state = {
    "state": "idle",
    "downloaded": 0,
    "total": 0,
    "percent": 0,
    "message": "",
    "targetVersion": "",
    "assetName": "",
    "stagedExe": "",
    "error": "",
}


def _parse_version(tag: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", tag or "")]
    return tuple(nums) if nums else (0,)


def _is_newer_version(remote_tag: str, current: str = APP_VERSION) -> bool:
    r = _parse_version(remote_tag)
    c = _parse_version(current)
    n = max(len(r), len(c))
    return r + (0,) * (n - len(r)) > c + (0,) * (n - len(c))


def _pick_release_asset(assets: list[dict]) -> dict | None:
    if not isinstance(assets, list):
        return None
    exes = []
    zips = []
    for a in assets:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or "")
        if not name or not url:
            continue
        low = name.lower()
        info = {
            "name": name,
            "size": int(a.get("size") or 0),
            "downloadUrl": url,
            "kind": "exe" if low.endswith(".exe") else ("zip" if low.endswith(".zip") else ""),
        }
        if low.endswith(".exe"):
            exes.append(info)
        elif low.endswith(".zip"):
            zips.append(info)
    for pool in (exes, zips):
        if pool:
            pool.sort(key=lambda x: (0 if "daixiu" in x["name"].lower() else 1, x["name"].lower()))
            return pool[0]
    return None


def _update_dir() -> str:
    local_app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(local_app_data, "DaiXiu", "updates")
    os.makedirs(path, exist_ok=True)
    return path


def _clean_mirror_prefix(raw: str) -> str:
    m = (raw or "").strip()
    if not m:
        return ""
    parsed = urllib.parse.urlparse(m)
    if parsed.scheme != "https" or not parsed.netloc or any(ch.isspace() for ch in m):
        return ""
    return m.rstrip("/")


def _is_allowed_github_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
        return parsed.scheme == "https" and (parsed.hostname or "").lower() in ALLOWED_GITHUB_HOSTS
    except Exception:
        return False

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
            self._send_json(
                200,
                {
                    "ok": True,
                    "app": "DaiXiu",
                    "version": APP_VERSION,
                    "frozen": bool(getattr(sys, "frozen", False)),
                },
            )
            return
        if parsed.path == "/__window/state":
            self._send_json(
                200,
                {
                    "ok": True,
                    "frameless": True,
                    "maximized": _is_window_maximized(),
                    "nativeDrag": bool(_native_drag_enabled),
                },
            )
            return
        if parsed.path == "/__update/check":
            self._handle_update_check(parsed)
            return
        if parsed.path == "/__update/status":
            self._handle_update_status()
            return
        if parsed.path == "/__music_search":
            self._handle_music_search(parsed)
            return
        if parsed.path == "/__music_lookup":
            self._handle_music_lookup(parsed)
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
        path = urllib.parse.urlparse(self.path).path
        if path == "/__window/minimize":
            self._send_json(200, _window_action("minimize"))
            return
        if path == "/__window/toggle_max":
            self._send_json(200, _window_action("toggle_max"))
            return
        if path == "/__window/close":
            self._send_json(200, _window_action("close"))
            return
        if path == "/__window/drag":
            self._send_json(200, _window_action("hit", 2))
            return
        if path == "/__window/hit":
            body = self._read_json_body(max_bytes=1024)
            if body is None:
                return
            hit = int(body.get("hit") or 0)
            self._send_json(200, _window_action("hit", hit))
            return
        if path == "/__window/theme":
            body = self._read_json_body(max_bytes=1024)
            if body is None:
                return
            _set_window_theme(str(body.get("theme") or "dark"))
            self._send_json(200, {"ok": True})
            return
        if path == "/__balance/query":
            self._handle_balance_query()
            return
        if path == "/__update/download":
            self._handle_update_download()
            return
        if path == "/__update/apply":
            self._handle_update_apply()
            return
        if path == "/__open_url":
            self._handle_open_url()
            return
        if path == "/__web_search":
            self._handle_web_search()
            return
        if path == "/__proxy":
            self._handle_proxy()
            return
        self._send_json(404, {"error": {"message": "Not Found"}})

    def _read_json_body(self, max_bytes: int = 65536) -> dict | None:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0 or length > max_bytes:
            self._send_json(400, {"ok": False, "error": "请求体无效或过大"})
            return None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                self._send_json(400, {"ok": False, "error": "JSON 格式应为对象"})
                return None
            return data
        except Exception:
            self._send_json(400, {"ok": False, "error": "JSON 解析失败"})
            return None

    def _handle_update_check(self, parsed: urllib.parse.ParseResult) -> None:
        qs = urllib.parse.parse_qs(parsed.query)
        mirror = _clean_mirror_prefix((qs.get("mirror") or [""])[0])
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"DaiXiu/{APP_VERSION}",
        }
        urls = [GITHUB_RELEASES_API]
        if mirror:
            urls.append(f"{mirror}/{GITHUB_RELEASES_API}")

        last_err = ""
        rel = None
        for idx, url in enumerate(urls):
            try:
                r = requests.get(url, headers=headers, timeout=10)
                if r.ok:
                    rel = r.json() or {}
                    break
                last_err = f"GitHub API 返回 HTTP {r.status_code}"
                if r.status_code == 403 and idx == 0 and len(urls) > 1:
                    continue
                if r.status_code == 404:
                    last_err = "尚未在 GitHub Releases 发布正式版本"
            except requests.RequestException as exc:
                last_err = f"检查更新网络超时或连接失败: {exc}"

        if rel is None:
            self._send_json(
                200,
                {
                    "ok": False,
                    "currentVersion": APP_VERSION,
                    "releaseUrl": GITHUB_RELEASES_PAGE,
                    "canSelfUpdate": bool(getattr(sys, "frozen", False)),
                    "error": last_err or "检查更新失败",
                },
            )
            return

        tag = str(rel.get("tag_name") or "").strip()
        latest_ver = ".".join(str(n) for n in _parse_version(tag)) if tag else ""
        asset = _pick_release_asset(rel.get("assets") or [])
        has_update = bool(tag and _is_newer_version(tag, APP_VERSION))
        self._send_json(
            200,
            {
                "ok": True,
                "currentVersion": APP_VERSION,
                "latestVersion": latest_ver or tag,
                "tagName": tag,
                "title": str(rel.get("name") or tag or "最新版本"),
                "notes": str(rel.get("body") or "")[:4000],
                "publishedAt": str(rel.get("published_at") or ""),
                "releaseUrl": str(rel.get("html_url") or GITHUB_RELEASES_PAGE),
                "hasUpdate": has_update,
                "canSelfUpdate": bool(getattr(sys, "frozen", False)),
                "asset": asset,
            },
        )

    def _handle_update_status(self) -> None:
        with _update_lock:
            snap = dict(_update_state)
        snap["ok"] = True
        snap["currentVersion"] = APP_VERSION
        snap["canSelfUpdate"] = bool(getattr(sys, "frozen", False))
        self._send_json(200, snap)

    def _handle_update_download(self) -> None:
        body = self._read_json_body()
        if body is None:
            return
        download_url = str(body.get("downloadUrl") or "").strip()
        asset_name = str(body.get("assetName") or "DaiXiu.exe").strip()
        target_ver = str(body.get("targetVersion") or "").strip()
        mirror = _clean_mirror_prefix(str(body.get("mirror") or ""))

        if not _is_allowed_github_url(download_url):
            self._send_json(400, {"ok": False, "error": "仅允许从 GitHub 官方发布源下载更新包"})
            return

        final_url = f"{mirror}/{download_url}" if mirror else download_url
        with _update_lock:
            if _update_state["state"] in ("downloading", "extracting"):
                self._send_json(409, {"ok": False, "error": "更新包正在下载或解压中"})
                return
            _update_state.update(
                {
                    "state": "downloading",
                    "downloaded": 0,
                    "total": 0,
                    "percent": 0,
                    "message": "正在连接下载源…",
                    "targetVersion": target_ver,
                    "assetName": asset_name,
                    "stagedExe": "",
                    "error": "",
                }
            )

        def worker() -> None:
            upd_dir = _update_dir()
            part_path = os.path.join(upd_dir, "download.part")
            staged_path = os.path.join(upd_dir, "DaiXiu-new.exe")
            for p in (part_path, staged_path):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
            try:
                with requests.get(
                    final_url,
                    headers={"User-Agent": f"DaiXiu/{APP_VERSION}"},
                    stream=True,
                    timeout=(12, 120),
                    allow_redirects=True,
                ) as r:
                    if not r.ok:
                        raise RuntimeError(f"下载更新包失败 (HTTP {r.status_code})")
                    total = int(r.headers.get("Content-Length") or "0")
                    downloaded = 0
                    with open(part_path, "wb") as f:
                        for chunk in r.iter_content(chunk_size=65536):
                            if not chunk:
                                continue
                            f.write(chunk)
                            downloaded += len(chunk)
                            pct = int(min(99, (downloaded * 100) // total)) if total > 0 else 0
                            with _update_lock:
                                _update_state.update(
                                    {
                                        "downloaded": downloaded,
                                        "total": total,
                                        "percent": pct,
                                        "message": f"正在下载 {asset_name}…",
                                    }
                                )

                if asset_name.lower().endswith(".zip"):
                    with _update_lock:
                        _update_state.update({"state": "extracting", "message": "正在解压并校验更新包…"})
                    with zipfile.ZipFile(part_path, "r") as zf:
                        members = [
                            zi for zi in zf.infolist()
                            if not zi.is_dir() and zi.filename.lower().endswith(".exe")
                        ]
                        members.sort(key=lambda zi: (0 if os.path.basename(zi.filename).lower() == "daixiu.exe" else 1, zi.filename.lower()))
                        if not members:
                            raise RuntimeError("ZIP 压缩包内未找到 DaiXiu.exe")
                        chosen = members[0]
                        if ".." in chosen.filename.replace("\\", "/").split("/"):
                            raise RuntimeError("压缩包路径不安全，已中止")
                        with zf.open(chosen, "r") as src, open(staged_path, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                    try:
                        os.remove(part_path)
                    except OSError:
                        pass
                else:
                    os.replace(part_path, staged_path)

                size = os.path.getsize(staged_path) if os.path.isfile(staged_path) else 0
                with open(staged_path, "rb") as chk:
                    magic = chk.read(2)
                if size < 1_000_000 or magic != b"MZ":
                    try:
                        os.remove(staged_path)
                    except OSError:
                        pass
                    raise RuntimeError("下载的文件不是有效的 Windows 可执行程序，可能被镜像拦截或下载不完整")

                with _update_lock:
                    _update_state.update(
                        {
                            "state": "ready",
                            "downloaded": size,
                            "total": size,
                            "percent": 100,
                            "stagedExe": staged_path,
                            "message": f"v{target_ver or asset_name} 已下载并校验通过，点击「立即重启并安装」生效",
                        }
                    )
            except Exception as exc:
                for p in (part_path, staged_path):
                    try:
                        if os.path.exists(p):
                            os.remove(p)
                    except OSError:
                        pass
                with _update_lock:
                    _update_state.update(
                        {
                            "state": "error",
                            "error": str(exc),
                            "message": str(exc),
                            "stagedExe": "",
                        }
                    )

        threading.Thread(target=worker, daemon=True).start()
        self._send_json(200, {"ok": True, "state": "downloading"})

    def _handle_update_apply(self) -> None:
        if not getattr(sys, "frozen", False):
            self._send_json(400, {"ok": False, "error": "当前为源码运行模式，仅打包后的 DaiXiu.exe 支持一键替换重启"})
            return

        with _update_lock:
            st = dict(_update_state)
        staged = st.get("stagedExe") or ""
        if st.get("state") != "ready" or not os.path.isfile(staged):
            self._send_json(400, {"ok": False, "error": "没有就绪的更新包，请先下载更新"})
            return
        with open(staged, "rb") as f:
            if f.read(2) != b"MZ":
                self._send_json(400, {"ok": False, "error": "更新包校验失败"})
                return

        target_exe = os.path.abspath(sys.executable)
        target_dir = os.path.dirname(target_exe)
        probe = os.path.join(target_dir, f".daixiu_write_probe_{os.getpid()}")
        try:
            with open(probe, "wb") as pf:
                pf.write(b"1")
            os.remove(probe)
        except OSError:
            self._send_json(403, {"ok": False, "error": "当前所在目录无写入权限（如在系统保护目录），请点击打开发布页手动覆盖安装"})
            return

        upd_dir = _update_dir()
        ps1_path = os.path.join(upd_dir, "apply_update.ps1")
        log_path = os.path.join(upd_dir, "update.log")
        staged_ps = staged.replace("'", "''")
        target_ps = target_exe.replace("'", "''")
        target_dir_ps = target_dir.replace("'", "''")
        log_ps = log_path.replace("'", "''")
        old_pid = os.getpid()
        ps_script = f"""$ErrorActionPreference = 'Stop'
$NewExe = '{staged_ps}'
$Target = '{target_ps}'
$TargetDir = '{target_dir_ps}'
$LogFile = '{log_ps}'
function Write-Log($msg) {{
  try {{ Add-Content -LiteralPath $LogFile -Value ("[" + (Get-Date -Format 'HH:mm:ss') + "] " + $msg) -Encoding UTF8 }} catch {{}}
}}
Write-Log "Updater started (old pid={old_pid})"
try {{ Wait-Process -Id {old_pid} -Timeout 10 -ErrorAction SilentlyContinue }} catch {{}}
Start-Sleep -Milliseconds 400
$copied = $false
for ($i = 0; $i -lt 100; $i++) {{
  try {{
    Copy-Item -LiteralPath $NewExe -Destination $Target -Force -ErrorAction Stop
    $copied = $true
    Write-Log "Replaced $Target on attempt $($i + 1)"
    break
  }} catch {{
    Start-Sleep -Milliseconds 300
  }}
}}
if ($copied) {{
  Remove-Item -LiteralPath $NewExe -Force -ErrorAction SilentlyContinue
  try {{
    Start-Process -FilePath $Target -WorkingDirectory $TargetDir
    Write-Log "Relaunched $Target"
  }} catch {{
    Write-Log ("Relaunch failed: " + $_.Exception.Message)
  }}
}} else {{
  Write-Log "Failed to replace $Target after 100 attempts"
}}
Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
"""
        with open(ps1_path, "w", encoding="utf-8-sig") as sf:
            sf.write(ps_script)

        clean_env = {
            k: v for k, v in os.environ.items()
            if not k.upper().startswith(("_PYI_", "_MEI", "PYINSTALLER"))
            and k.upper() not in ("PYTHONHOME", "PYTHONPATH")
        }
        ps_cmd = [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            ps1_path,
        ]
        create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        create_new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        create_breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
        launched = False
        for flags in (
            create_no_window | create_new_group | create_breakaway,
            create_no_window | create_new_group,
        ):
            try:
                subprocess.Popen(
                    ps_cmd,
                    cwd=upd_dir,
                    env=clean_env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                    close_fds=True,
                )
                launched = True
                break
            except OSError:
                continue
        if not launched:
            self._send_json(500, {"ok": False, "error": "无法启动后台更新进程，请手动从发布页下载覆盖"})
            return
        with _update_lock:
            _update_state["state"] = "applying"
            _update_state["message"] = "正在重启并替换为新版本…"

        def shutdown_app() -> None:
            time.sleep(0.35)
            try:
                if _active_window is not None:
                    _active_window.destroy()
            except Exception:
                pass
            try:
                if _active_server is not None:
                    _active_server.shutdown()
                    _active_server.server_close()
            except Exception:
                pass
            os._exit(0)

        threading.Thread(target=shutdown_app, daemon=True).start()
        self._send_json(200, {"ok": True, "restarting": True})

    def _handle_open_url(self) -> None:
        body = self._read_json_body()
        if body is None:
            return
        url = str(body.get("url") or "").strip()
        if not any(url.startswith(p) for p in ALLOWED_OPEN_PREFIXES):
            self._send_json(400, {"ok": False, "error": "仅允许打开官方发布页或主流平台账单页"})
            return
        webbrowser.open(url)
        self._send_json(200, {"ok": True})

    def _handle_balance_query(self) -> None:
        body = self._read_json_body()
        if body is None:
            return
        prov_id = str(body.get("providerId") or "").strip().lower()
        proto = str(body.get("protocol") or "").strip().lower()
        base = str(body.get("base") or "").strip()
        key = str(body.get("key") or "").strip()
        if not key:
            self._send_json(400, {"ok": False, "supported": False, "error": "请先配置 API Key"})
            return

        parsed = urllib.parse.urlparse(base if "://" in base else f"https://{base}")
        host = (parsed.hostname or "").lower()
        scheme = parsed.scheme if parsed.scheme in ("http", "https") else "https"
        origin = f"{scheme}://{parsed.netloc}" if parsed.netloc else ""
        hdrs = {"Authorization": f"Bearer {key}", "User-Agent": f"DaiXiu/{APP_VERSION}"}

        try:
            # 1. DeepSeek
            if "deepseek.com" in host:
                r = requests.get("https://api.deepseek.com/user/balance", headers=hdrs, timeout=8)
                if not r.ok:
                    self._send_json(200, {"ok": False, "supported": True, "error": f"DeepSeek 返回 HTTP {r.status_code}"})
                    return
                infos = (r.json() or {}).get("balance_infos") or []
                info = infos[0] if infos else {}
                cur = "¥" if str(info.get("currency") or "").upper() == "CNY" else "$"
                amt = float(info.get("total_balance") or 0)
                self._send_json(200, {"ok": True, "supported": True, "amount": amt, "currency": cur, "source": "DeepSeek 实时余额"})
                return

            # 2. SiliconFlow
            if "siliconflow" in host or prov_id == "siliconflow":
                sf_origin = origin or "https://api.siliconflow.cn"
                r = requests.get(f"{sf_origin}/v1/user/info", headers=hdrs, timeout=8)
                if not r.ok:
                    self._send_json(200, {"ok": False, "supported": True, "error": f"硅基流动返回 HTTP {r.status_code}"})
                    return
                d = (r.json() or {}).get("data") or {}
                amt = float(d.get("totalBalance") or d.get("balance") or 0)
                self._send_json(200, {"ok": True, "supported": True, "amount": amt, "currency": "¥", "source": "硅基流动实时余额"})
                return

            # 3. OpenRouter
            if "openrouter.ai" in host or prov_id == "openrouter":
                r = requests.get("https://openrouter.ai/api/v1/credits", headers=hdrs, timeout=8)
                if r.ok:
                    d = (r.json() or {}).get("data") or {}
                    amt = max(0.0, float(d.get("total_credits") or 0) - float(d.get("total_usage") or 0))
                    self._send_json(200, {"ok": True, "supported": True, "amount": amt, "currency": "$", "source": "OpenRouter Credits"})
                    return
                rk = requests.get("https://openrouter.ai/api/v1/auth/key", headers=hdrs, timeout=8)
                if rk.ok:
                    d = (rk.json() or {}).get("data") or {}
                    rem = d.get("limit_remaining")
                    if rem is not None:
                        self._send_json(200, {"ok": True, "supported": True, "amount": max(0.0, float(rem)), "currency": "$", "source": "OpenRouter Key 额度"})
                        return
                self._send_json(200, {"ok": False, "supported": True, "error": f"OpenRouter 返回 HTTP {r.status_code}"})
                return

            # 4. Moonshot Kimi
            if "moonshot.cn" in host:
                r = requests.get("https://api.moonshot.cn/v1/users/me/balance", headers=hdrs, timeout=8)
                if not r.ok:
                    self._send_json(200, {"ok": False, "supported": True, "error": f"Kimi 返回 HTTP {r.status_code}"})
                    return
                d = (r.json() or {}).get("data") or {}
                amt = float(d.get("available_balance") or 0)
                self._send_json(200, {"ok": True, "supported": True, "amount": amt, "currency": "¥", "source": "Kimi 实时余额"})
                return

            # 5. Official platforms without standard API-Key balance endpoint
            unsupported_hosts = ("minimax", "minimaxi", "api.openai.com", "generativelanguage.googleapis.com", "volces.com", "dashscope.aliyuncs.com", "bigmodel.cn")
            if any(h in host for h in unsupported_hosts) or proto in ("minimax-h3", "openai-image", "gemini-native", "volcengine-seedream"):
                self._send_json(200, {"ok": True, "supported": False, "reason": "官方未对普通 API Key 开放余额查询，可用本地账本校准"})
                return

            # 6. Generic OneAPI / NewAPI relay probe
            if origin and proto in ("openai-compat", "openai-chat-image"):
                sub = requests.get(f"{origin}/v1/dashboard/billing/subscription", headers=hdrs, timeout=6)
                if sub.ok:
                    sd = sub.json() or {}
                    if sd.get("hard_limit_usd") is not None:
                        hard = float(sd.get("hard_limit_usd") or 0)
                        usg = requests.get(
                            f"{origin}/v1/dashboard/billing/usage",
                            params={"start_date": "2020-01-01", "end_date": "2099-12-31"},
                            headers=hdrs,
                            timeout=6,
                        )
                        used_usd = (float((usg.json() or {}).get("total_usage") or 0) / 100.0) if usg.ok else 0.0
                        amt = max(0.0, hard - used_usd)
                        self._send_json(200, {"ok": True, "supported": True, "amount": amt, "currency": "$", "source": "中转站实时额度"})
                        return

            self._send_json(200, {"ok": True, "supported": False, "reason": "该中转站未开放标准余额接口，可用本地账本校准"})
        except requests.RequestException as exc:
            self._send_json(200, {"ok": False, "supported": True, "error": f"余额查询超时或失败: {exc}"})

    @staticmethod
    def _clean_music_query(raw: str) -> str:
        text = re.sub(r"https?://\S+", " ", raw or "")
        text = re.sub(r"分享\s*(.*?)\s*的单曲", r" \1 ", text)
        text = re.sub(r"来自@[^\s]+", " ", text)
        text = re.sub(r"@(?:网易云音乐|QQ音乐|酷狗音乐|汽水音乐)", " ", text, flags=re.I)
        text = re.sub(r"\(@[^)]+\)", " ", text)
        text = re.sub(r"[《》「」【】()（）:：]", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:120]

    @staticmethod
    def _extract_lyrics_snippet(row: dict) -> str:
        plain = (row.get("plainLyrics") or "").strip()
        synced = (row.get("syncedLyrics") or "").strip()
        raw_lrc = plain or re.sub(r"\[\d+:\d+(?:\.\d+)?\]\s*", "", synced)
        lines = [ln.strip() for ln in raw_lrc.splitlines() if ln.strip()]
        return "\n".join(lines[:14])[:650] if lines else ""

    def _fetch_itunes_tracks(self, term: str, limit: int = 10, ua: dict | None = None) -> list[dict]:
        hdrs = ua or {"User-Agent": f"DaiXiu/{APP_VERSION}"}
        results: list[dict] = []
        for country, lim in (("tw", limit), ("us", min(6, limit))):
            try:
                r = requests.get(
                    "https://itunes.apple.com/search",
                    params={"term": term, "entity": "song", "limit": lim, "country": country},
                    headers=hdrs,
                    timeout=6,
                )
                if r.ok:
                    for x in (r.json().get("results") or []):
                        results.append(
                            {
                                "source": "itunes",
                                "title": (x.get("trackName") or "").strip(),
                                "artist": (x.get("artistName") or "").strip(),
                                "album": (x.get("collectionName") or "").strip(),
                                "genre": (x.get("primaryGenreName") or "").strip(),
                                "releaseDate": (x.get("releaseDate") or "")[:10],
                                "durationMs": int(x.get("trackTimeMillis") or 0),
                                "artworkUrl": (x.get("artworkUrl100") or "").strip(),
                                "previewUrl": (x.get("previewUrl") or "").strip(),
                                "lyricsSnippet": "",
                            }
                        )
            except Exception:
                pass
            if len(results) >= 3:
                break
        return results

    def _handle_music_search(self, parsed: urllib.parse.ParseResult) -> None:
        qs = urllib.parse.parse_qs(parsed.query)
        raw_q = (qs.get("q") or [""])[0].strip()
        clean_q = self._clean_music_query(raw_q)
        if not clean_q:
            self._send_json(400, {"ok": False, "error": "请提供歌名或歌手关键词"})
            return

        ua = {"User-Agent": f"DaiXiu/{APP_VERSION} (+https://github.com/{GITHUB_REPO})"}
        out: dict = {"itunes": [], "lrclib": []}

        def fetch_it() -> None:
            out["itunes"] = self._fetch_itunes_tracks(clean_q, limit=10, ua=ua)

        def fetch_lrc() -> None:
            try:
                r = requests.get(
                    "https://lrclib.net/api/search",
                    params={"q": clean_q},
                    headers=ua,
                    timeout=6,
                )
                if r.ok:
                    items = []
                    for row in (r.json() or [])[:12]:
                        title = (row.get("trackName") or "").strip()
                        artist = (row.get("artistName") or "").strip()
                        if not title or not artist:
                            continue
                        items.append(
                            {
                                "source": "lrclib",
                                "title": title,
                                "artist": artist,
                                "album": (row.get("albumName") or "").strip(),
                                "genre": "",
                                "releaseDate": "",
                                "durationMs": int((row.get("duration") or 0) * 1000),
                                "artworkUrl": "",
                                "previewUrl": "",
                                "lyricsSnippet": self._extract_lyrics_snippet(row),
                            }
                        )
                    out["lrclib"] = items
            except Exception:
                pass

        t1 = threading.Thread(target=fetch_it, daemon=True)
        t2 = threading.Thread(target=fetch_lrc, daemon=True)
        t1.start()
        t2.start()
        t1.join(timeout=6.5)
        t2.join(timeout=6.5)

        lrc_by_pair: dict[tuple[str, str], str] = {}
        for row in out["lrclib"]:
            key = (row["title"].lower(), row["artist"].lower())
            if row["lyricsSnippet"] and key not in lrc_by_pair:
                lrc_by_pair[key] = row["lyricsSnippet"]

        candidates: list[dict] = []
        seen: set[tuple[str, str, str]] = set()
        for item in out["itunes"]:
            k = (item["title"].lower(), item["artist"].lower(), item["album"].lower())
            if k in seen:
                continue
            seen.add(k)
            pair = (item["title"].lower(), item["artist"].lower())
            if pair in lrc_by_pair:
                item["lyricsSnippet"] = lrc_by_pair[pair]
            candidates.append(item)

        for item in out["lrclib"]:
            k = (item["title"].lower(), item["artist"].lower(), item["album"].lower())
            if k in seen:
                continue
            seen.add(k)
            candidates.append(item)

        self._send_json(200, {"ok": True, "query": clean_q, "candidates": candidates[:12]})

    def _handle_music_lookup(self, parsed: urllib.parse.ParseResult) -> None:
        qs = urllib.parse.parse_qs(parsed.query)
        raw_q = (qs.get("q") or [""])[0].strip()
        track_name = (qs.get("track") or [""])[0].strip()
        artist_name = (qs.get("artist") or [""])[0].strip()
        clean_q = self._clean_music_query(raw_q or f"{artist_name} {track_name}")
        if not clean_q:
            self._send_json(400, {"ok": False, "error": "请提供有效的歌名或歌手关键词"})
            return

        ua = {"User-Agent": f"DaiXiu/{APP_VERSION} (+https://github.com/{GITHUB_REPO})"}
        out: dict = {"itunes": None, "lyrics": None}

        def fetch_itunes() -> None:
            term = f"{artist_name} {track_name}".strip() if (track_name and artist_name) else clean_q
            out["itunes"] = self._fetch_itunes_tracks(term, limit=5, ua=ua)

        def fetch_lyrics() -> None:
            try:
                if track_name and artist_name:
                    r = requests.get(
                        "https://lrclib.net/api/get",
                        params={"track_name": track_name, "artist_name": artist_name},
                        headers=ua,
                        timeout=6,
                    )
                    if r.ok:
                        row = r.json() or {}
                        snip = self._extract_lyrics_snippet(row)
                        if snip:
                            out["lyrics"] = {
                                "title": row.get("trackName") or track_name,
                                "artist": row.get("artistName") or artist_name,
                                "synced": bool(row.get("syncedLyrics") and not row.get("plainLyrics")),
                                "snippet": snip,
                            }
                            return

                lrc_q = f"{artist_name} {track_name}".strip() if (track_name and artist_name) else clean_q
                r = requests.get(
                    "https://lrclib.net/api/search",
                    params={"q": lrc_q},
                    headers=ua,
                    timeout=6,
                )
                if r.ok:
                    rows = r.json() or []
                    for row in rows[:5]:
                        snip = self._extract_lyrics_snippet(row)
                        if snip:
                            out["lyrics"] = {
                                "title": row.get("trackName") or "",
                                "artist": row.get("artistName") or "",
                                "synced": bool(row.get("syncedLyrics") and not row.get("plainLyrics")),
                                "snippet": snip,
                            }
                            break
            except Exception:
                pass

        t1 = threading.Thread(target=fetch_itunes, daemon=True)
        t2 = threading.Thread(target=fetch_lyrics, daemon=True)
        t1.start()
        t2.start()
        t1.join(timeout=6.5)
        t2.join(timeout=6.5)

        tracks = out["itunes"] or []
        self._send_json(
            200,
            {
                "ok": True,
                "query": clean_q,
                "track": tracks[0] if tracks else None,
                "tracks": tracks,
                "lyrics": out["lyrics"],
            },
        )

    def _handle_web_search(self) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0 or length > 65536:
            self._send_json(400, {"ok": False, "error": "请求体无效或过大"})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            self._send_json(400, {"ok": False, "error": "JSON 解析失败"})
            return

        provider = str(body.get("provider") or "").strip().lower()
        api_key = str(body.get("apiKey") or "").strip()
        query = str(body.get("query") or "").strip()
        if not query:
            self._send_json(400, {"ok": False, "error": "搜索关键词不能为空"})
            return
        if provider not in ("bocha", "tavily"):
            self._send_json(400, {"ok": False, "error": "仅支持 bocha 或 tavily 搜索引擎"})
            return
        if not api_key:
            self._send_json(400, {"ok": False, "error": "请先配置联网搜索 API Key"})
            return

        try:
            if provider == "bocha":
                r = requests.post(
                    "https://api.bochaai.com/v1/web-search",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"query": query, "summary": True, "count": 6},
                    timeout=10,
                )
                if not r.ok:
                    self._send_json(r.status_code, {"ok": False, "error": f"Bocha 搜索返回 HTTP {r.status_code}"})
                    return
                data = r.json() or {}
                pages = (((data.get("data") or {}).get("webPages") or {}).get("value")) or []
                results = [
                    {
                        "title": p.get("name") or p.get("title") or "",
                        "url": p.get("url") or "",
                        "snippet": (p.get("summary") or p.get("snippet") or "")[:280],
                    }
                    for p in pages[:6]
                ]
                self._send_json(200, {"ok": True, "provider": "bocha", "query": query, "answer": "", "results": results})
                return

            r = requests.post(
                "https://api.tavily.com/search",
                headers={"Content-Type": "application/json"},
                json={"api_key": api_key, "query": query, "search_depth": "basic", "max_results": 6, "include_answer": True},
                timeout=10,
            )
            if not r.ok:
                self._send_json(r.status_code, {"ok": False, "error": f"Tavily 搜索返回 HTTP {r.status_code}"})
                return
            data = r.json() or {}
            results = [
                {
                    "title": item.get("title") or "",
                    "url": item.get("url") or "",
                    "snippet": (item.get("content") or "")[:280],
                }
                for item in (data.get("results") or [])[:6]
            ]
            self._send_json(200, {"ok": True, "provider": "tavily", "query": query, "answer": data.get("answer") or "", "results": results})
        except requests.RequestException as exc:
            self._send_json(502, {"ok": False, "error": f"联网搜索请求失败: {exc}"})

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


def _get_window_hwnd() -> int:
    global _win_hwnd
    if _win_hwnd:
        return _win_hwnd
    try:
        if _active_window is not None and getattr(_active_window, "native", None) is not None:
            _win_hwnd = int(_active_window.native.Handle.ToInt64())
            return _win_hwnd
    except Exception:
        pass
    return 0


def _is_window_maximized() -> bool:
    if os.name != "nt":
        return False
    hwnd = _get_window_hwnd()
    if not hwnd:
        return False
    try:
        return bool(ctypes.windll.user32.IsZoomed(wintypes.HWND(hwnd)))
    except Exception:
        return False


def _invoke_ui(fn) -> None:
    if _active_window is None or getattr(_active_window, "native", None) is None:
        return
    form = _active_window.native
    try:
        if getattr(form, "InvokeRequired", False):
            import System  # type: ignore
            form.Invoke(System.Action(fn))
        else:
            fn()
    except Exception:
        try:
            fn()
        except Exception:
            pass


def _begin_native_hit(hit_code: int) -> None:
    if os.name != "nt" or hit_code not in (2, 10, 11, 12, 13, 14, 15, 16, 17):
        return
    hwnd = _get_window_hwnd()
    if not hwnd:
        return

    def _run() -> None:
        try:
            user32 = ctypes.windll.user32
            h = wintypes.HWND(hwnd)

            class POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            pt = POINT()
            user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
            user32.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
            lp = 0
            if user32.GetCursorPos(ctypes.byref(pt)):
                lp = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
            user32.ReleaseCapture()
            user32.PostMessageW(h, 0x00A1, wintypes.WPARAM(hit_code), wintypes.LPARAM(lp))  # WM_NCLBUTTONDOWN
        except Exception:
            pass

    _invoke_ui(_run)


def _set_window_theme(theme: str) -> None:
    if os.name != "nt" or _active_window is None or getattr(_active_window, "native", None) is None:
        return
    is_light = (theme or "").strip().lower() == "light"
    form = _active_window.native

    def _apply() -> None:
        try:
            from System.Drawing import ColorTranslator  # type: ignore
            form.BackColor = ColorTranslator.FromHtml("#eef0f5" if is_light else "#050507")
            hwnd = _get_window_hwnd()
            if hwnd:
                dark_val = ctypes.c_int(0 if is_light else 1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    wintypes.HWND(hwnd), 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val)
                )
        except Exception:
            pass

    _invoke_ui(_apply)


def _window_action(action: str, hit_code: int = 2) -> dict:
    hwnd = _get_window_hwnd()
    if os.name == "nt" and hwnd:
        user32 = ctypes.windll.user32
        h = wintypes.HWND(hwnd)
        try:
            if action == "minimize":
                user32.ShowWindow(h, 6)  # SW_MINIMIZE
                return {"ok": True}
            if action == "toggle_max":
                if user32.IsZoomed(h):
                    user32.ShowWindow(h, 9)  # SW_RESTORE
                    return {"ok": True, "maximized": False}
                user32.ShowWindow(h, 3)  # SW_MAXIMIZE
                return {"ok": True, "maximized": True}
            if action == "hit":
                _begin_native_hit(hit_code)
                return {"ok": True}
            if action == "close":
                def _close_later() -> None:
                    time.sleep(0.05)
                    try:
                        user32.PostMessageW(h, 0x0010, 0, 0)  # WM_CLOSE
                    except Exception:
                        try:
                            if _active_window is not None:
                                _active_window.destroy()
                        except Exception:
                            pass
                threading.Thread(target=_close_later, daemon=True).start()
                return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    try:
        if _active_window is None:
            return {"ok": False, "error": "window not ready"}
        if action == "minimize":
            _active_window.minimize()
            return {"ok": True}
        if action == "toggle_max":
            _active_window.maximize()
            return {"ok": True, "maximized": True}
        if action == "close":
            threading.Thread(target=_active_window.destroy, daemon=True).start()
            return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True}


def _setup_win32_frameless_snap() -> None:
    global _win_subclass_ref, _native_drag_enabled
    if os.name != "nt":
        return
    if _active_window is None or getattr(_active_window, "native", None) is None:
        return
    form = _active_window.native

    def _apply() -> None:
        global _win_subclass_ref, _native_drag_enabled
        hwnd = _get_window_hwnd()
        if not hwnd:
            return
        try:
            import System.Windows.Forms as WinForms  # type: ignore
            user32 = ctypes.windll.user32
            dwmapi = ctypes.windll.dwmapi
            comctl32 = ctypes.windll.comctl32

            is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
            LONG_PTR = ctypes.c_longlong if is_64 else ctypes.c_long
            UINT_PTR = ctypes.c_ulonglong if is_64 else ctypes.c_ulong
            LRESULT = LONG_PTR

            get_window_long = user32.GetWindowLongPtrW if is_64 else user32.GetWindowLongW
            set_window_long = user32.SetWindowLongPtrW if is_64 else user32.SetWindowLongW
            get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
            get_window_long.restype = LONG_PTR
            set_window_long.argtypes = [wintypes.HWND, ctypes.c_int, LONG_PTR]
            set_window_long.restype = LONG_PTR

            class MARGINS(ctypes.Structure):
                _fields_ = [
                    ("cxLeftWidth", ctypes.c_int),
                    ("cxRightWidth", ctypes.c_int),
                    ("cyTopHeight", ctypes.c_int),
                    ("cyBottomHeight", ctypes.c_int),
                ]

            class NCCALCSIZE_PARAMS(ctypes.Structure):
                _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]

            SUBCLASSPROC = ctypes.WINFUNCTYPE(
                LRESULT,
                wintypes.HWND,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
                UINT_PTR,
                UINT_PTR,
            )

            comctl32.SetWindowSubclass.argtypes = [wintypes.HWND, SUBCLASSPROC, UINT_PTR, UINT_PTR]
            comctl32.SetWindowSubclass.restype = wintypes.BOOL
            comctl32.RemoveWindowSubclass.argtypes = [wintypes.HWND, SUBCLASSPROC, UINT_PTR]
            comctl32.RemoveWindowSubclass.restype = wintypes.BOOL
            comctl32.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            comctl32.DefSubclassProc.restype = LRESULT

            try:
                dpi = float(user32.GetDpiForWindow(wintypes.HWND(hwnd)))
            except Exception:
                dpi = 96.0
            scale = max(1.0, dpi / 96.0)
            resize_pad = max(5, int(round(5 * scale)))
            edge_b = max(7, int(round(7 * scale)))
            corner_b = edge_b * 2

            def _sync_padding(*_args) -> None:
                try:
                    is_max = bool(user32.IsZoomed(wintypes.HWND(hwnd)))
                    target = 0 if is_max else resize_pad
                    if form.Padding.Left != target:
                        form.Padding = WinForms.Padding(target)
                        form.PerformLayout()
                except Exception:
                    pass

            _sync_padding()
            form.Resize += _sync_padding

            WM_NCDESTROY = 0x0082
            WM_NCCALCSIZE = 0x0083
            WM_NCHITTEST = 0x0084
            SM_CXSIZEFRAME = 32
            SM_CYSIZEFRAME = 33
            SM_CXPADDEDBORDER = 92

            def _wnd_proc(w_hwnd, msg, wparam, lparam, uid, ref_data):
                if msg == WM_NCCALCSIZE and wparam:
                    if user32.IsZoomed(w_hwnd):
                        params = ctypes.cast(lparam, ctypes.POINTER(NCCALCSIZE_PARAMS)).contents
                        pad = user32.GetSystemMetrics(SM_CXPADDEDBORDER)
                        fx = user32.GetSystemMetrics(SM_CXSIZEFRAME) + pad
                        fy = user32.GetSystemMetrics(SM_CYSIZEFRAME) + pad
                        params.rgrc[0].left += fx
                        params.rgrc[0].top += fy
                        params.rgrc[0].right -= fx
                        params.rgrc[0].bottom -= fy
                    return 0
                if msg == WM_NCHITTEST and not user32.IsZoomed(w_hwnd):
                    x = ctypes.c_short(lparam & 0xFFFF).value
                    y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
                    rect = wintypes.RECT()
                    if user32.GetWindowRect(w_hwnd, ctypes.byref(rect)):
                        on_l = x < rect.left + edge_b
                        on_r = x >= rect.right - edge_b
                        on_t = y < rect.top + edge_b
                        on_b = y >= rect.bottom - edge_b
                        in_cl = x < rect.left + corner_b
                        in_cr = x >= rect.right - corner_b
                        in_ct = y < rect.top + corner_b
                        in_cb = y >= rect.bottom - corner_b
                        if (on_t and in_cl) or (on_l and in_ct):
                            return 13  # HTTOPLEFT
                        if (on_t and in_cr) or (on_r and in_ct):
                            return 14  # HTTOPRIGHT
                        if (on_b and in_cl) or (on_l and in_cb):
                            return 16  # HTBOTTOMLEFT
                        if (on_b and in_cr) or (on_r and in_cb):
                            return 17  # HTBOTTOMRIGHT
                        if on_l:
                            return 10  # HTLEFT
                        if on_r:
                            return 11  # HTRIGHT
                        if on_t:
                            return 12  # HTTOP
                        if on_b:
                            return 15  # HTBOTTOM
                if msg == WM_NCDESTROY:
                    try:
                        comctl32.RemoveWindowSubclass(w_hwnd, _win_subclass_ref, 1)
                    except Exception:
                        pass
                return comctl32.DefSubclassProc(w_hwnd, msg, wparam, lparam)

            h = wintypes.HWND(hwnd)
            _win_subclass_ref = SUBCLASSPROC(_wnd_proc)
            ok = bool(comctl32.SetWindowSubclass(h, _win_subclass_ref, 1, 0))

            GWL_STYLE = -16
            WS_CAPTION = 0x00C00000
            WS_THICKFRAME = 0x00040000
            WS_MINIMIZEBOX = 0x00020000
            WS_MAXIMIZEBOX = 0x00010000
            WS_SYSMENU = 0x00080000

            style = int(get_window_long(h, GWL_STYLE))
            if ok:
                style |= WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU
            else:
                style &= ~WS_CAPTION
                style |= WS_MINIMIZEBOX | WS_MAXIMIZEBOX
            set_window_long(h, GWL_STYLE, style)

            dark_val = ctypes.c_int(1)
            dwmapi.DwmSetWindowAttribute(h, 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val))
            corner_pref = ctypes.c_int(2)
            dwmapi.DwmSetWindowAttribute(h, 33, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref))
            margins = MARGINS(0, 0, 1, 0)
            dwmapi.DwmExtendFrameIntoClientArea(h, ctypes.byref(margins))

            SWP_FLAGS = 0x0020 | 0x0002 | 0x0001 | 0x0004 | 0x0010
            user32.SetWindowPos(h, 0, 0, 0, 0, 0, SWP_FLAGS)

            # Hook WebView2 CoreWebView2: enable native CSS app-region drag + direct UI-thread edge resize
            wv = getattr(form, "webview", None)
            if wv is None and getattr(form, "browser", None) is not None:
                wv = getattr(form.browser, "webview", None)

            def _on_web_msg(_sender, args) -> None:
                try:
                    raw = args.TryGetWebMessageAsString()
                    if not raw:
                        return
                    msg_obj = json.loads(raw)
                    if isinstance(msg_obj, dict) and msg_obj.get("type") == "win_hit":
                        _begin_native_hit(int(msg_obj.get("hit") or 0))
                except Exception:
                    pass

            def _bind_core(core) -> None:
                global _native_drag_enabled
                if core is None:
                    return
                try:
                    if not getattr(core, "_daixiu_msg_bound", False):
                        core.WebMessageReceived += _on_web_msg
                        core._daixiu_msg_bound = True
                except Exception:
                    pass
                try:
                    settings = core.Settings
                    if hasattr(settings, "IsNonClientRegionSupportEnabled"):
                        was_enabled = bool(settings.IsNonClientRegionSupportEnabled)
                        if not was_enabled:
                            settings.IsNonClientRegionSupportEnabled = True
                            _native_drag_enabled = True
                            core.Reload()
                        else:
                            _native_drag_enabled = True
                except Exception:
                    pass

            if wv is not None:
                if getattr(wv, "CoreWebView2", None) is not None:
                    _bind_core(wv.CoreWebView2)
                else:
                    def _on_wv_init(_s, e) -> None:
                        try:
                            if e.IsSuccess and getattr(wv, "CoreWebView2", None) is not None:
                                _bind_core(wv.CoreWebView2)
                        except Exception:
                            pass
                    wv.CoreWebView2InitializationCompleted += _on_wv_init
        except Exception:
            pass

    _invoke_ui(_apply)


def main() -> None:
    global _active_server, _active_window
    srv, port = start_local_server()
    _active_server = srv
    local_app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    storage_dir = os.path.join(local_app_data, "DaiXiu", "webview2")
    os.makedirs(storage_dir, exist_ok=True)

    try:
        win = webview.create_window(
            title=f"DaiXiu {APP_VERSION} · 全模型 AI 代修图工作台",
            url=f"http://127.0.0.1:{port}/",
            width=1380,
            height=860,
            min_size=(960, 640),
            background_color="#050507",
            frameless=True,
            easy_drag=False,
            shadow=True,
            resizable=True,
        )
        _active_window = win
        win.events.shown += _setup_win32_frameless_snap
        webview.start(gui="edgechromium", private_mode=False, storage_path=storage_dir)
    finally:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
