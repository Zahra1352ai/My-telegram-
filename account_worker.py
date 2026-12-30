# -*- coding: utf-8 -*-
import os
import io
import re
import time
import base64
import random
import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.functions.photos import UploadProfilePhotoRequest
from telethon.tl.functions.account import UpdatePasswordRequest
from telethon.errors import (
    SessionPasswordNeededError,
    PhoneCodeInvalidError,
    PhoneCodeExpiredError,
    FloodWaitError,
)

from receiver_bridge import inject_account_to_db, kv_get, kv_set, mark_account_delivered
from bot_patch_helpers import get_delivery_mode, build_delivery_artifacts

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("account_worker")

DEFAULT_API_ID = int(os.getenv("TG_API_ID", "0"))
DEFAULT_API_HASH = os.getenv("TG_API_HASH", "")
CONTROLLER_BOT_TOKEN = os.getenv("CONTROLLER_BOT_TOKEN", "8380472678:AAHWi79071QJ1mrmuPi8nyFdAHeBasdj9o4")
ADMIN_ID = int(os.getenv("ADMIN_ID", "8093069505"))
MEOWMAIL_BASE = "https://api.meowmail.in/api/v1"
CATCHMAIL_BASE = "https://api.catchmail.io/api/v1"


def parse_proxy(proxy_url: str) -> Optional[Tuple]:
    """
    Supports:
      socks5://user:pass@host:port
      socks4://host:port
      http://user:pass@host:port
    """
    proxy_url = (proxy_url or "").strip()
    if not proxy_url:
        return None
    try:
        import socks  # PySocks
        p = urlparse(proxy_url)
        scheme = (p.scheme or "").lower()
        if scheme == "socks5":
            ptype = socks.SOCKS5
        elif scheme == "socks4":
            ptype = socks.SOCKS4
        elif scheme in ("http", "https"):
            ptype = socks.HTTP
        else:
            return None
        if not p.hostname or not p.port:
            return None
        return (ptype, p.hostname, int(p.port), True, p.username, p.password)
    except Exception as e:
        logger.warning("Failed to parse proxy '%s': %s", proxy_url, e)
        return None


def get_next_proxy() -> Optional[str]:
    proxies = kv_get("proxies_list", [])
    if not isinstance(proxies, list) or not proxies:
        return None
    idx = kv_get("proxy_cursor", 0)
    if not isinstance(idx, int):
        idx = 0
    selected = proxies[idx % len(proxies)]
    kv_set("proxy_cursor", (idx + 1) % len(proxies))
    return str(selected).strip()


def pop_next_number() -> Optional[str]:
    lines = kv_get("uploaded_numbers_lines", [])
    if not isinstance(lines, list) or not lines:
        return None
    phone = str(lines[0]).strip()
    kv_set("uploaded_numbers_lines", lines[1:])
    return phone


def pick_avatar_bytes() -> Optional[bytes]:
    avatars = kv_get("avatars_list", [])
    if not isinstance(avatars, list) or not avatars:
        return None
    item = random.choice(avatars)
    if isinstance(item, dict):
        b64 = item.get("b64", "")
        if b64:
            try:
                return base64.b64decode(b64)
            except Exception:
                return None
        path = item.get("path", "")
        if path and os.path.exists(path):
            try:
                with open(path, "rb") as f:
                    return f.read()
            except Exception:
                return None
    elif isinstance(item, str):
        if os.path.exists(item):
            try:
                with open(item, "rb") as f:
                    return f.read()
            except Exception:
                return None
        try:
            return base64.b64decode(item)
        except Exception:
            return None
    return None


async def deliver_account_to_admin(
    account_record: Dict[str, Any],
    mode: Optional[str] = None,
    bot_token: str = CONTROLLER_BOT_TOKEN,
    admin_id: int = ADMIN_ID,
) -> bool:
    """
    Sends the created account to ADMIN_ID via Controller Bot according to
    configured delivery mode (default: 'session').
    """
    if not bot_token or not admin_id:
        return False
    resolved_mode = get_delivery_mode() if not mode else mode
    phone = str(account_record.get("phone", "account")).strip()
    clean_phone = phone.replace("+", "") or "account"
    artifacts = build_delivery_artifacts([account_record], mode=resolved_mode, prefix=f"acc_{clean_phone}")
    url = f"https://api.telegram.org/bot{bot_token}/sendDocument"
    ok_all = True
    async with httpx.AsyncClient(timeout=25.0) as client:
        for filename, content, caption in artifacts:
            files = {"document": (filename, io.BytesIO(content))}
            data = {"chat_id": str(admin_id), "caption": caption}
            try:
                r = await client.post(url, data=data, files=files)
                r.raise_for_status()
            except Exception as e:
                logger.warning("Failed to deliver %s to admin: %s", filename, e)
                ok_all = False
    if ok_all and phone:
        mark_account_delivered(phone, True)
    return ok_all


class EmailProvider:
    """Supports MeowMail, Catchmail.io, and Venus servers with dynamic domains."""

    def __init__(self, config: Dict[str, Any]):
        self.config = config or {}
        self.server = str(self.config.get("email_server", "meowmail")).lower()

    def get_domains(self) -> List[str]:
        if self.server == "catchmail":
            raw = str(self.config.get("catchmail_domain", "") or "").strip()
            return [d.strip().lstrip("@").lower() for d in re.split(r"[,\s]+", raw) if d.strip()] or ["catchmail.io"]
        if self.server in ("1", "2", "venus"):
            return ["venusads.ir"]
        raw = str(self.config.get("meowmail_domain", "") or "").strip()
        return [d.strip().lstrip("@").lower() for d in re.split(r"[,\s]+", raw) if d.strip()] or ["meowmail.in"]

    async def create_email(self, preferred_domain: str = "") -> str:
        domains = self.get_domains()
        domain = preferred_domain.strip().lstrip("@").lower() if preferred_domain else random.choice(domains)
        username = f"acc_{int(time.time() * 1000)}_{random.randint(1000, 9999)}"
        address = f"{username}@{domain}"

        async with httpx.AsyncClient(timeout=15.0) as client:
            if self.server in ("1", "2", "venus"):
                venus_url = str(self.config.get("email_api_url") or "https://venusads.ir/api/V1/email/").strip()
                venus_key = str(self.config.get("email_token") or "").strip()
                try:
                    r = await client.post(
                        venus_url,
                        headers={"Authorization": f"Bearer {venus_key}"} if venus_key else {},
                        json={"server": self.server, "action": "create"},
                    )
                    if r.status_code == 200:
                        data = r.json() if r.text else {}
                        addr = data.get("email") or data.get("address")
                        if addr:
                            return str(addr).strip()
                except Exception as e:
                    logger.debug("Venus create_email error: %s", e)
                return address

            if self.server == "catchmail":
                return address

            headers = {"Accept": "application/json", "Content-Type": "application/json"}
            api_key = str(self.config.get("meowmail_api_key", "") or "").strip()
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            try:
                await client.post(
                    f"{MEOWMAIL_BASE}/inboxes",
                    headers=headers,
                    json={"address": address, "username": username, "domain": domain},
                )
            except Exception:
                pass
        return address

    async def wait_for_code(self, address: str, timeout_sec: int = 90, poll_interval: float = 4.0) -> Optional[str]:
        deadline = time.time() + timeout_sec
        seen_codes = set()
        async with httpx.AsyncClient(timeout=12.0) as client:
            while time.time() < deadline:
                code = await self._fetch_latest_code(client, address)
                if code and code not in seen_codes:
                    seen_codes.add(code)
                    return code
                await asyncio.sleep(poll_interval)
        return None

    async def _fetch_latest_code(self, client: httpx.AsyncClient, address: str) -> Optional[str]:
        try:
            if self.server in ("1", "2", "venus"):
                venus_url = str(self.config.get("email_api_url") or "https://venusads.ir/api/V1/email/").strip()
                venus_key = str(self.config.get("email_token") or "").strip()
                r = await client.get(
                    venus_url,
                    headers={"Authorization": f"Bearer {venus_key}"} if venus_key else {},
                    params={"email": address, "server": self.server},
                )
                if r.status_code == 200:
                    m = re.findall(r"(?<!\d)(\d{5,6})(?!\d)", r.text or "")
                    if m:
                        return m[-1]
                return None

            if self.server == "catchmail":
                headers = {"Accept": "application/json"}
                api_key = str(self.config.get("catchmail_api_key", "") or "").strip()
                if api_key:
                    headers["X-API-Key"] = api_key
                r = await client.get(f"{CATCHMAIL_BASE}/mailbox", headers=headers, params={"address": address})
                if r.status_code != 200:
                    return None
                payload = r.json() if r.text else {}
                messages = payload.get("messages", []) if isinstance(payload, dict) else []
                for msg in messages[:5]:
                    subj = str(msg.get("subject", ""))
                    body = str(msg.get("body", ""))
                    m = re.findall(r"(?<!\d)(\d{5,6})(?!\d)", f"{subj}\n{body}")
                    if m:
                        return m[-1]
                return None

            headers = {"Accept": "application/json"}
            api_key = str(self.config.get("meowmail_api_key", "") or "").strip()
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            r = await client.get(f"{MEOWMAIL_BASE}/inboxes/{address}/emails", headers=headers)
            if r.status_code != 200:
                return None
            payload = r.json() if r.text else []
            messages = payload if isinstance(payload, list) else (
                payload.get("data") or payload.get("messages") or payload.get("emails") or []
            )
            for msg in messages[:5]:
                subj = str(msg.get("subject", ""))
                txt = str(msg.get("text_body") or msg.get("text") or "")
                html = re.sub(r"<[^>]+>", " ", str(msg.get("html_body") or msg.get("html") or ""))
                m = re.findall(r"(?<!\d)(\d{5,6})(?!\d)", f"{subj}\n{txt}\n{html}")
                if m:
                    return m[-1]
        except Exception as e:
            logger.debug("Email poll error for %s: %s", address, e)
        return None


async def build_and_deliver_account(
    phone: str,
    country: str,
    sms_code_coro,
    api_id: int = DEFAULT_API_ID,
    api_hash: str = DEFAULT_API_HASH,
    two_fa_password: str = "",
    email_domain: str = "",
    timeout_sec: int = 120,
    proxy_url: Optional[str] = None,
    strict_proxy: bool = False,
    apply_avatar: bool = True,
    send_to_admin: bool = True,
) -> Dict[str, Any]:
    """
    Connects with Telethon using proxy only when provided/configured (or strict_proxy),
    requests SMS code, optionally sets avatar & 2FA from config, saves to DB,
    and delivers to ADMIN_ID using configured delivery mode (default: session).
    """
    if not api_id or not api_hash:
        return {"ok": False, "error": "TG_API_ID / TG_API_HASH not configured"}

    config = kv_get("config", {})
    if not isinstance(config, dict):
        config = {}

    if not config.get("active", True):
        return {"ok": False, "error": "account_creation_paused"}

    chosen_country = (country or config.get("country") or "UNKNOWN").strip().upper()
    if proxy_url is not None:
        chosen_proxy = proxy_url.strip() or None
    elif strict_proxy:
        chosen_proxy = get_next_proxy()
    else:
        chosen_proxy = get_next_proxy()

    proxy_tuple = parse_proxy(chosen_proxy) if chosen_proxy else None
    client = TelegramClient(StringSession(), api_id, api_hash, proxy=proxy_tuple)

    email_provider = EmailProvider(config)
    email_used = await email_provider.create_email(preferred_domain=email_domain)
    target_2fa = (two_fa_password or (config.get("password_2fa") if config.get("use_2fa") else "") or "").strip()

    async def _run():
        await client.connect()
        sent = await client.send_code_request(phone)

        code = await sms_code_coro()
        if not code:
            raise TimeoutError("SMS code not received in time")

        try:
            await client.sign_in(phone=phone, code=str(code).strip(), phone_code_hash=sent.phone_code_hash)
        except SessionPasswordNeededError:
            if not target_2fa:
                raise
            await client.sign_in(password=target_2fa)

        avatar_applied = False
        if apply_avatar:
            avatar_bytes = pick_avatar_bytes()
            if avatar_bytes:
                try:
                    uploaded = await client.upload_file(avatar_bytes, file_name="avatar.jpg")
                    await client(UploadProfilePhotoRequest(file=uploaded))
                    avatar_applied = True
                    await asyncio.sleep(random.uniform(1.5, 3.0))
                except Exception as e:
                    logger.warning("Avatar upload failed for %s: %s", phone, e)

        if target_2fa and config.get("use_2fa", False):
            try:
                await client(UpdatePasswordRequest(password=target_2fa, hint=""))
            except Exception as e:
                logger.warning("2FA update skipped/failed for %s: %s", phone, e)

        me = await client.get_me()
        session_str = client.session.save()

        payload = {
            "phone": phone,
            "country": chosen_country,
            "string_session": session_str,
            "email": email_used,
            "two_fa": target_2fa,
            "meta": {
                "tg_id": getattr(me, "id", None),
                "username": getattr(me, "username", None),
                "proxy": chosen_proxy or "",
                "avatar_applied": avatar_applied,
                "code_received": True,
                "delivered": False,
                "created_at": int(time.time()),
            },
        }
        res = inject_account_to_db(payload)

        delivered_ok = False
        if send_to_admin:
            record_for_delivery = {
                **payload,
                "string_session_plain": session_str,
            }
            delivered_ok = await deliver_account_to_admin(record_for_delivery, mode=get_delivery_mode(config))

        return {
            **res,
            "tg_id": getattr(me, "id", None),
            "email": email_used,
            "avatar_applied": avatar_applied,
            "delivered_to_admin": delivered_ok,
        }

    try:
        return await asyncio.wait_for(_run(), timeout=timeout_sec)
    except FloodWaitError as e:
        return {"ok": False, "error": f"flood_wait_{e.seconds}s"}
    except (PhoneCodeInvalidError, PhoneCodeExpiredError) as e:
        return {"ok": False, "error": f"code_error: {type(e).__name__}"}
    except Exception as e:
        logger.exception("Account worker failed for %s", phone)
        return {"ok": False, "error": str(e)}
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass
