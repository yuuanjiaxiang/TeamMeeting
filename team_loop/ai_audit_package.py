"""Build a small credential-free onboarding bundle from allowlisted plugin files."""
import base64
import io
import json
import tarfile
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from .common import AppError


def validate_endpoint(endpoint):
    if not isinstance(endpoint, str) or len(endpoint) > 500:
        raise AppError(400, '采集地址不正确')
    try:
        url = urlsplit(endpoint)
        url.port  # Validate malformed and out-of-range ports before packaging.
    except ValueError:
        raise AppError(400, '采集地址不正确') from None
    if (url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password
            or url.query or url.fragment or url.path.rstrip('/') != '/api/ai-audit'
            or any(c.isspace() for c in endpoint)):
        raise AppError(400, '请使用完整 HTTPS 采集地址，本机试用可用 HTTP')
    if url.scheme == 'http' and url.hostname not in ('127.0.0.1', 'localhost', '::1'):
        raise AppError(400, '非本机部署必须使用 HTTPS 采集地址')
    return endpoint.rstrip('/')


def onboarding_package(endpoint, task_type='software', verify_tls=True):
    endpoint = validate_endpoint(endpoint)
    if task_type not in ('software', 'document', 'diagnosis'):
        raise AppError(400, '未知任务类型')
    root = Path(__file__).resolve().parents[1] / 'plugins' / 'dsh-team-audit'
    files = {}
    for name in ('package.json', 'LICENSE', 'README.md', 'cordis.patch.yml', 'auto-connect.cmd', 'import-connection.cmd'):
        files[name] = (root / name).read_bytes()
    for directory in ('src', 'bin', 'docs', 'examples'):
        for path in sorted((root / directory).rglob('*')):
            if path.is_file() and not path.is_symlink() and path.suffix in ('.mjs', '.ps1', '.md', '.json', '.yml'):
                if not path.resolve().is_relative_to(root.resolve()):
                    raise AppError(500, '插件资源路径不正确')
                files[path.relative_to(root).as_posix()] = path.read_bytes()
    config = dict(schema_version=2, identityMode='os-user', endpoint=endpoint.rstrip('/'),
                  autoBind=True, taskType=task_type, tlsRejectUnauthorized=verify_tls)
    files['examples/teammeeting-auto.json'] = json.dumps(config, ensure_ascii=False, indent=2).encode()
    version = json.loads(files['package.json'])['version']
    package = io.BytesIO()
    with tarfile.open(fileobj=package, mode='w:gz') as archive:
        for name, content in files.items():
            entry = tarfile.TarInfo('package/' + name)
            entry.size, entry.mode = len(content), 0o644
            archive.addfile(entry, io.BytesIO(content))
    bundle = io.BytesIO()
    with zipfile.ZipFile(bundle, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f'dsh-team-audit-{version}.tgz', package.getvalue())
        for name, content in files.items():
            archive.writestr('setup/' + name, content)
        archive.writestr('START-HERE.txt', ('1. 完全退出 DSH，通过宿主插件管理器导入同目录 tgz。\n'
                            '2. 双击 setup/auto-connect.cmd，选择允许采集的工程。\n'
                            '3. 重启 DSH，调用 audit_status 检查连接。\n'
                            '无需新增环境变量或手填 Token。工号须已存在于系统成员资料。\n'
                            '只采集元数据；不修改工程、流程或 Skills，不启动验证命令。\n'
                            f'采集地址：{config["endpoint"]}\n'
                            '本机地址不能用于其他电脑；内网部署请从内网域名下载接入包。\n').encode('utf-8'))
    return {'filename': f'dsh-team-audit-{version}-onboarding.zip', 'version': version,
            'archive_base64': base64.b64encode(bundle.getvalue()).decode('ascii')}


def cpd_package(endpoint, verify_tls=True):
    endpoint = validate_endpoint(endpoint)
    root = Path(__file__).resolve().parents[1] / 'plugins' / 'cpd-team-audit'
    output = io.BytesIO()
    config = dict(schema_version=1, collector='cpd-local', endpoint=endpoint, tlsRejectUnauthorized=verify_tls)
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in ('reporter.py', 'README.md', 'setup.cmd', 'setup.ps1', 'start.cmd'):
            archive.writestr(name, (root / name).read_bytes())
        archive.writestr('connection.json', json.dumps(config, ensure_ascii=False, indent=2))
    return {'filename': 'cpd-team-audit-0.1.0.zip', 'version': '0.1.0',
            'archive_base64': base64.b64encode(output.getvalue()).decode('ascii')}
