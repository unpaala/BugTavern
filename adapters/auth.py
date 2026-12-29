# -*- coding: utf-8 -*-
"""☆外部：可选登录密码的派生记录与会话令牌（标准库 scrypt）。

 · 密码只存带随机盐的 scrypt 派生记录（不存明文 / 可逆密文）；
 · 会话令牌随机生成，系统库只存令牌的 SHA-256 哈希；令牌 / 密码 / 哈希都不进操作日志；
 · 这里只做密码学与格式转换，权限判断在 core/projects/permissions.py。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

ALGO = "scrypt"
SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SALT_BYTES = 16
_MAXMEM = 64 * 1024 * 1024


def hash_password(password: str) -> dict:
    """新密码 → 带盐慢哈希派生记录（每次随机盐）。"""
    salt = secrets.token_bytes(SALT_BYTES)
    dk = hashlib.scrypt(str(password).encode("utf-8"), salt=salt,
                        n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P,
                        maxmem=_MAXMEM, dklen=SCRYPT_DKLEN)
    return {"algo": ALGO, "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P,
            "dklen": SCRYPT_DKLEN, "salt": salt.hex(), "hash": dk.hex()}


def verify_password(password, record) -> bool:
    """常量时间校验密码；记录损坏 / 算法不认识一律 False。"""
    if not isinstance(record, dict) or record.get("algo") != ALGO:
        return False
    if not isinstance(password, str) or not password:
        return False
    try:
        salt = bytes.fromhex(str(record.get("salt") or ""))
        want = bytes.fromhex(str(record.get("hash") or ""))
        n = int(record.get("n") or SCRYPT_N)
        r = int(record.get("r") or SCRYPT_R)
        p = int(record.get("p") or SCRYPT_P)
        dklen = int(record.get("dklen") or SCRYPT_DKLEN)
        if not salt or not want or n < 2 or r < 1 or p < 1 or dklen < 1:
            return False
        got = hashlib.scrypt(password.encode("utf-8"), salt=salt,
                             n=n, r=r, p=p, maxmem=_MAXMEM, dklen=dklen)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, want)


def new_session_token() -> str:
    """随机不透明会话令牌（放 Cookie；系统库只存哈希）。"""
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()
