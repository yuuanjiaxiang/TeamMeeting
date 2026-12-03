"""OS account claims for explicitly trusted collector networks; not a login mechanism."""
import ipaddress
import re
from .common import AppError


def account_name(value):
    if not isinstance(value, str):
        raise AppError(400, '缺少系统登录工号')
    value = value.strip().rsplit('\\', 1)[-1].lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,79}', value):
        raise AppError(400, '系统登录工号格式不正确')
    return value


def collector_networks(values):
    if not isinstance(values, list) or not 1 <= len(values) <= 32:
        raise AppError(400, '请配置1至32个可信来源网段')
    result = []
    for value in values:
        try:
            network = ipaddress.ip_network(value, strict=False)
        except (ValueError, TypeError):
            raise AppError(400, '可信来源须为IP或CIDR网段')
        if network.prefixlen == 0:
            raise AppError(400, '工号声明接入不能向全部互联网开放')
        result.append(str(network))
    return list(dict.fromkeys(result))


def trusted_source(address, networks):
    try:
        source = ipaddress.ip_address(address)
        return any(source in ipaddress.ip_network(network) for network in networks)
    except ValueError:
        return False
