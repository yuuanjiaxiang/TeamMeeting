"""Employee-number normalization for collector identity; no network admission rules."""
import re
from .common import AppError


def account_name(value):
    if not isinstance(value, str):
        raise AppError(400, '缺少用户工号')
    value = value.strip().rsplit('\\', 1)[-1].lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,79}', value):
        raise AppError(400, '用户工号格式不正确')
    return value
