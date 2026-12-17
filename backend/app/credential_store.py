"""Agent 凭据的可回读存储：签署时保留哈希用于鉴权，另存对称加密的密文供本人再次查看。

密钥来源：优先 `ITERA_CREDENTIAL_KEY`（可传 Fernet 密钥或任意口令，口令按 SHA-256 派生）；
未配置时在数据目录生成 `.credential-key` 并复用，权限尽力收紧为 0600。
密钥与数据库同等敏感：泄露即等同于可解密全部历史凭据，需随数据目录一同备份且不得外传。
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from .config import CREDENTIAL_KEY_PATH

ENV_KEY = "ITERA_CREDENTIAL_KEY"


def _normalize_key(raw: bytes) -> bytes:
    """Fernet 只接受 32 字节的 urlsafe base64；其他输入按口令派生，避免部署时格式报错。"""
    raw = raw.strip()
    try:
        Fernet(raw)
        return raw
    except ValueError:
        return base64.urlsafe_b64encode(hashlib.sha256(raw).digest())


def _load_key() -> bytes:
    env_value = os.environ.get(ENV_KEY, "").strip()
    if env_value:
        return _normalize_key(env_value.encode())
    path = CREDENTIAL_KEY_PATH
    if path.exists():
        return _normalize_key(path.read_bytes())
    key = Fernet.generate_key()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(key)
    try:
        os.chmod(path, 0o600)
    except OSError:
        # 部分挂载卷不支持 chmod；密钥仍然随机生成，不阻断签发。
        pass
    return key


@lru_cache(maxsize=1)
def _cipher() -> Fernet:
    return Fernet(_load_key())


def encrypt_secret(secret: str) -> str:
    return _cipher().encrypt(secret.encode()).decode()


def decrypt_secret(ciphertext: str | None) -> str | None:
    """密文缺失、密钥已更换或数据被篡改时返回 None，由调用方提示轮换密钥。"""
    if not ciphertext:
        return None
    try:
        return _cipher().decrypt(ciphertext.encode()).decode()
    except (InvalidToken, ValueError):
        return None
