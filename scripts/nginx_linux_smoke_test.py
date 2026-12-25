#!/usr/bin/env python3
"""Render HTTP and TLS sites and exercise a private loopback Nginx, without system reloads."""
from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "teamloop.example.com"


class Echo(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        for header in ("Host", "X-Forwarded-For", "X-Forwarded-Proto", "Forwarded"):
            self.wfile.write((self.headers.get(header, "-") + "\n").encode())

    def log_message(self, *_):
        pass


def free_port():
    with closing(socket.socket()) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def exercise(folder, encrypted):
    server = HTTPServer(("127.0.0.1", 0), Echo)
    site = folder / "team-loop.conf"
    cert = folder / "cert.pem"
    args = ["--certificate", cert, "--key", folder / "key.pem"] if encrypted else ["--http-only"]
    subprocess.run([sys.executable, ROOT / "scripts/render_nginx_linux.py", "--domain", DOMAIN,
                    "--port", str(server.server_port), "--output", site, *args], check=True)
    plain, secure = free_port(), free_port()
    while plain == secure:
        secure = free_port()
    config = folder / "nginx.conf"
    config.write_text(f"""pid {folder}/nginx.pid;
error_log stderr;
events {{}}
http {{
    access_log off;
    client_body_temp_path {folder}/body;
    proxy_temp_path {folder}/proxy;
    fastcgi_temp_path {folder}/fastcgi;
    uwsgi_temp_path {folder}/uwsgi;
    scgi_temp_path {folder}/scgi;
    include {site};
}}
""")
    nginx = ["nginx", "-p", str(folder), "-c", str(config), "-e", "stderr"]
    subprocess.run(nginx + ["-t"], check=True)
    site.write_text(site.read_text().replace("listen 80;", f"listen 127.0.0.1:{plain};")
                    .replace("listen 443 ssl;", f"listen 127.0.0.1:{secure} ssl;"))
    process = subprocess.Popen(nginx + ["-g", "daemon off;"], stderr=subprocess.PIPE)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def get(tls, host=DOMAIN):
        if tls:
            client = HTTPSConnection("127.0.0.1", secure, timeout=5,
                                     context=ssl.create_default_context(cafile=cert))
        else:
            client = HTTPConnection("127.0.0.1", plain, timeout=5)
        with closing(client):
            client.request("GET", "/api/health", headers={"Host": host, "X-Forwarded-For": "192.0.2.1",
                                                          "Forwarded": "for=192.0.2.1"})
            res = client.getresponse()
            return res.status, res.headers, res.read().decode()

    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError(process.stderr.read().decode())
            try:
                result = get(False)
                break
            except ConnectionRefusedError:
                time.sleep(0.05)
        else:
            raise TimeoutError("nginx failed to start")
        if encrypted:
            assert result[0] == 308 and result[1]["Location"] == f"https://{DOMAIN}/api/health", result
        status, _, body = get(encrypted)
        assert status == 200 and body.splitlines() == [
            DOMAIN, "127.0.0.1", "https" if encrypted else "http", "-"], body
        assert get(encrypted, "unexpected.example.com")[0] == 421
        server.shutdown()
        server.server_close()
        status, headers, _ = get(encrypted)
        assert status == 503 and headers["Retry-After"] == "30" and headers["Cache-Control"] == "no-store"
    finally:
        process.terminate()
        process.wait(timeout=10)
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", folder / "key.pem", "-out", folder / "cert.pem"],
                       check=True, stderr=subprocess.DEVNULL)
        exercise(folder, False)
        exercise(folder, True)
        print("PASS HTTP, TLS, redirects, Host, proxy IP, offline 503")
