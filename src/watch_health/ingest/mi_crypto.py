from __future__ import annotations

import base64
import hashlib
import http.cookiejar
import json
import os
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MI_PASSPORT_SID = "miothealth"
MI_PASSPORT_LOGIN_URL = (
    f"https://account.xiaomi.com/pass/serviceLogin?sid={MI_PASSPORT_SID}&_json=true"
)
MI_USER_AGENT = (
    "Android-7.1.1-1.0.0-ONEPLUS A3010-136-0000000000000000 "
    "APP/com.mi.health APPV/3.0.0"
)

REGION_HOSTS: dict[str, str] = {
    "cn": "hlth.io.mi.com",
    "ru": "ru.hlth.io.mi.com",
    "sg": "sg.hlth.io.mi.com",
    "de": "de.hlth.io.mi.com",
    "us": "us.hlth.io.mi.com",
    "i2": "i2.hlth.io.mi.com",
}


class MiCloudError(RuntimeError):
    """小米云端接口请求失败。"""


class MiCloudAuthError(MiCloudError):
    """小米账号登录态无效或已过期。"""


@dataclass(frozen=True, slots=True)
class MiSessionToken:
    """缓存在本地（已加入 .gitignore）的小米运动健康会话凭据。"""

    user_id: str
    pass_token: str
    region: str = "cn"
    c_user_id: str = ""
    ssecurity: str = ""
    service_token: str = ""
    updated_at: str = ""

    def has_service_session(self) -> bool:
        return bool(self.user_id and self.ssecurity and self.service_token)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = asdict(self)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "MiSessionToken | None":
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        user_id = str(data.get("user_id") or "").strip()
        pass_token = str(data.get("pass_token") or "").strip()
        if not user_id and not data.get("service_token"):
            return None
        return cls(
            user_id=user_id,
            pass_token=pass_token,
            region=str(data.get("region") or "cn").strip().lower(),
            c_user_id=str(data.get("c_user_id") or "").strip(),
            ssecurity=str(data.get("ssecurity") or "").strip(),
            service_token=str(data.get("service_token") or "").strip(),
            updated_at=str(data.get("updated_at") or "").strip(),
        )


def rc4_drop1024(key: bytes, payload: bytes) -> bytes:
    """纯 Python 实现的 RC4-Drop1024 流密码（加解密对称）。"""
    if not key:
        raise ValueError("RC4 key 不能为空")
    s = list(range(256))
    j = 0
    key_len = len(key)
    for i in range(256):
        j = (j + s[i] + key[i % key_len]) & 0xFF
        s[i], s[j] = s[j], s[i]

    i = 0
    j = 0
    # 按小米 MiCloud 协议丢弃前 1024 字节密钥流
    for _ in range(1024):
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]

    out = bytearray(len(payload))
    for idx, b in enumerate(payload):
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]
        k = s[(s[i] + s[j]) & 0xFF]
        out[idx] = b ^ k
    return bytes(out)


def generate_nonce(millis: int | None = None) -> str:
    """生成小米 MiCloud 12 字节随机时间 nonce（Base64 编码）。"""
    now_ms = int(time.time() * 1000) if millis is None else millis
    minutes = int(now_ms // 60_000) & 0xFFFFFFFF
    raw = os.urandom(8) + struct.pack(">I", minutes)
    return base64.b64encode(raw).decode("ascii")


def sign_nonce(ssecurity: str, nonce: str) -> str:
    """计算 signed_nonce = Base64(SHA256(b64decode(ssecurity) + b64decode(nonce)))。"""
    digest = hashlib.sha256(base64.b64decode(ssecurity) + base64.b64decode(nonce)).digest()
    return base64.b64encode(digest).decode("ascii")


def encrypt_rc4(signed_nonce: str, plaintext: str) -> str:
    key = base64.b64decode(signed_nonce)
    cipher = rc4_drop1024(key, plaintext.encode("utf-8"))
    return base64.b64encode(cipher).decode("ascii")


def decrypt_rc4(signed_nonce: str, b64_ciphertext: str) -> str:
    key = base64.b64decode(signed_nonce)
    raw = base64.b64decode(b64_ciphertext)
    return rc4_drop1024(key, raw).decode("utf-8")


def normalize_sign_uri(uri: str) -> str:
    """小米健康网关 hlth.io.mi.com 签名需保留完整的 /app/... 相对路径。"""
    return uri if uri.startswith("/") else f"/{uri}"


def generate_enc_signature(
    uri: str,
    method: str,
    signed_nonce: str,
    params: dict[str, str],
) -> str:
    """计算小米 MiCloud SHA-1 签名（用于 rc4_hash__ 和最终 signature）。"""
    parts = [method.upper(), normalize_sign_uri(uri)]
    for key, value in params.items():
        parts.append(f"{key}={value}")
    parts.append(signed_nonce)
    digest = hashlib.sha1("&".join(parts).encode("utf-8")).digest()
    return base64.b64encode(digest).decode("ascii")


def build_encrypted_form(
    uri: str,
    method: str,
    ssecurity: str,
    payload: dict[str, Any],
    nonce: str | None = None,
) -> tuple[dict[str, str], str]:
    """构造小米 MiCloud RC4 加密表单参数，返回 (form_params, signed_nonce)。"""
    use_nonce = nonce or generate_nonce()
    s_nonce = sign_nonce(ssecurity, use_nonce)

    data_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    params: dict[str, str] = {"data": data_json}
    params["rc4_hash__"] = generate_enc_signature(uri, method, s_nonce, params)

    encrypted: dict[str, str] = {}
    for key, value in params.items():
        encrypted[key] = encrypt_rc4(s_nonce, value)

    encrypted["signature"] = generate_enc_signature(uri, method, s_nonce, encrypted)
    encrypted["_nonce"] = use_nonce
    return encrypted, s_nonce


def _strip_mi_json_prefix(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("&&&START&&&"):
        cleaned = cleaned[len("&&&START&&&") :]
    return json.loads(cleaned)


class MiHealthCloudClient:
    """纯 Python 标准库实现的小米运动健康（hlth.io.mi.com）云端客户端。"""

    def __init__(
        self,
        session: MiSessionToken,
        token_path: Path | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.session = session
        self.token_path = token_path
        self.timeout = timeout

    @property
    def host(self) -> str:
        return REGION_HOSTS.get(self.session.region.lower(), f"{self.session.region}.hlth.io.mi.com")

    def authenticate(self) -> MiSessionToken:
        """使用 userId + passToken 向小米通行证换取 miothealth 的 ssecurity 与 serviceToken。"""
        if not self.session.user_id or not self.session.pass_token:
            raise MiCloudAuthError(
                "缺少 userId 或 passToken。请先运行 `watch-health mi-login` 或在本地 .env 中配置。"
            )

        login_req = urllib.request.Request(
            MI_PASSPORT_LOGIN_URL,
            headers={
                "User-Agent": MI_USER_AGENT,
                "Cookie": f"userId={self.session.user_id}; passToken={self.session.pass_token}",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(login_req, timeout=self.timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
        except urllib.error.URLError as exc:
            raise MiCloudError(f"请求小米通行证失败: {exc}") from exc

        data = _strip_mi_json_prefix(body)
        if data.get("code") != 0 or not data.get("location") or not data.get("ssecurity"):
            desc = data.get("desc") or data.get("description") or "passToken 可能已失效"
            raise MiCloudAuthError(
                f"小米通行证鉴权失败（code={data.get('code')}）：{desc}。"
                "请重新登录 https://account.xiaomi.com 复制最新 passToken 后运行 `watch-health mi-login`。"
            )

        ssecurity = str(data["ssecurity"])
        nonce = str(data["nonce"])
        location = str(data["location"])
        c_user_id = str(data.get("cUserId") or self.session.c_user_id)

        raw_sign = f"nonce={nonce}&{ssecurity}".encode("utf-8")
        client_sign = base64.b64encode(hashlib.sha1(raw_sign).digest()).decode("ascii")
        sep = "&" if "?" in location else "?"
        sts_url = f"{location}{sep}clientSign={urllib.parse.quote(client_sign, safe='')}"

        cookie_jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
        sts_req = urllib.request.Request(sts_url, headers={"User-Agent": MI_USER_AGENT}, method="GET")
        try:
            with opener.open(sts_req, timeout=self.timeout) as sts_resp:
                sts_resp.read()
        except urllib.error.URLError as exc:
            raise MiCloudError(f"请求小米 STS 换取 serviceToken 失败: {exc}") from exc

        service_token = ""
        for cookie in cookie_jar:
            if cookie.name == "serviceToken":
                service_token = cookie.value
                break

        if not service_token:
            raise MiCloudAuthError("STS 响应中未获取到 serviceToken，请检查 passToken 是否有效。")

        self.session = MiSessionToken(
            user_id=str(data.get("userId") or self.session.user_id),
            pass_token=str(data.get("passToken") or self.session.pass_token),
            region=self.session.region,
            c_user_id=c_user_id,
            ssecurity=ssecurity,
            service_token=service_token,
            updated_at=datetime.now(tz=timezone.utc).isoformat(),
        )
        if self.token_path is not None:
            self.session.save(self.token_path)
        return self.session

    def post_encrypted(
        self,
        uri: str,
        payload: dict[str, Any],
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        """向 hlth.io.mi.com 发送 RC4 加密 POST 请求并解密 JSON 响应。"""
        if not self.session.has_service_session():
            self.authenticate()

        form, s_nonce = build_encrypted_form(
            uri=uri,
            method="POST",
            ssecurity=self.session.ssecurity,
            payload=payload,
        )
        encoded_body = urllib.parse.urlencode(form).encode("utf-8")
        url = f"https://{self.host}{uri}"
        cookie_parts = [
            f"userId={self.session.user_id}",
            f"serviceToken={self.session.service_token}",
            f"yetAnotherServiceToken={self.session.service_token}",
            "locale=zh_CN",
            "timezone=Asia/Shanghai",
        ]
        if self.session.c_user_id:
            cookie_parts.append(f"cUserId={self.session.c_user_id}")

        req = urllib.request.Request(
            url,
            data=encoded_body,
            headers={
                "User-Agent": MI_USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
                "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2",
                "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4",
                "Cookie": "; ".join(cookie_parts),
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw_text = resp.read().decode("utf-8", errors="replace").strip()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403) and retry_auth and self.session.pass_token:
                self.authenticate()
                return self.post_encrypted(uri, payload, retry_auth=False)
            err_body = exc.read().decode("utf-8", errors="replace")
            raise MiCloudError(f"小米健康接口 HTTP {exc.code} ({uri}): {err_body[:200]}") from exc
        except urllib.error.URLError as exc:
            raise MiCloudError(f"连接小米健康云端失败 ({uri}): {exc}") from exc

        parsed = self._decode_response(raw_text, s_nonce)
        code = parsed.get("code")
        if code in (2, 3, 401) and retry_auth and self.session.pass_token:
            self.authenticate()
            return self.post_encrypted(uri, payload, retry_auth=False)
        if code not in (None, 0):
            raise MiCloudError(
                f"小米健康接口返回错误 ({uri}, code={code}): {parsed.get('message') or parsed}"
            )
        return parsed

    @staticmethod
    def _decode_response(raw_text: str, signed_nonce: str) -> dict[str, Any]:
        if raw_text.startswith("{"):
            return json.loads(raw_text)
        try:
            decrypted = decrypt_rc4(signed_nonce, raw_text)
            return json.loads(decrypted)
        except Exception as exc:
            raise MiCloudError(f"解密小米健康接口响应失败: {exc}") from exc
