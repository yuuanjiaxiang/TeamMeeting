#!/usr/bin/env python3
import argparse
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description="生成 Linux Nginx 配置，不会安装或重载服务")
parser.add_argument("--domain", required=True)
parser.add_argument("--certificate", type=Path)
parser.add_argument("--key", type=Path)
parser.add_argument("--http-only", action="store_true", help="仅用于受控内网，明文 HTTP")
parser.add_argument("--port", type=int, default=8000)
parser.add_argument("--output", type=Path, default=ROOT / "data/deploy/nginx/team-loop.conf")
args = parser.parse_args()
domain = args.domain.lower()
if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", domain):
    parser.error("请提供有效的域名")
if not 1 <= args.port <= 65535:
    parser.error("端口必须为 1–65535")
if args.http_only:
    if args.certificate or args.key:
        parser.error("--http-only 不能与证书参数同时指定")
    redirect, listen, tls = "", "listen 80;", ""
else:
    if not args.certificate or not args.key:
        parser.error("HTTPS 需要同时提供 --certificate 和 --key")
    # Keep e.g. Let's Encrypt's live paths intact across certificate renewals.
    cert, key = (str(path.absolute()) for path in (args.certificate, args.key))
    if any(any(c in value for c in '\n\r"$;{}\\') for value in (cert, key)):
        parser.error("证书路径包含不支持的配置字符")
    redirect = f"""server {{
    listen 80;
    server_name {domain};
    if ($host != {domain}) {{ return 421; }}
    access_log off;
    return 308 https://{domain}$request_uri;
}}
"""
    listen = "listen 443 ssl;"
    tls = f"""    ssl_certificate "{cert}";
    ssl_certificate_key "{key}";
    ssl_protocols TLSv1.2 TLSv1.3;
"""

config = (ROOT / "config/nginx/team-loop-linux.conf.template").read_text()
for name, value in dict(DOMAIN=domain, REDIRECT=redirect, TLS=tls, PORT=str(args.port), LISTEN=listen).items():
    config = config.replace("{{" + name + "}}", value)
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text(config)
print(f"Nginx 配置已生成 {args.output}")
