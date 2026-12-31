# -*- coding: utf-8 -*-
import os
import io
import re
import time
import hmac
import hashlib
import json
import random
import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateProfileRequest
from telethon.tl.functions.auth import LogOutRequest
from telethon.errors import (
    PhoneCodeInvalidError,
    PhoneCodeExpiredError,
    FloodWaitError,
)

from receiver_bridge import (
    inject_account_to_db, kv_get, kv_set, mark_account_delivered,
    pop_next_phone, record_worker_error,
)
from bot_patch_helpers import (
    get_delivery_mode,
    build_delivery_artifacts,
    get_account_with_session,
)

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

COUNTRY_PROFILE_MAP: Dict[str, Dict[str, Any]] = {
    "USA": {
        "locales": ["en_US"],
        "lang_code": "en",
        "first": ["James", "Michael", "David", "Sarah", "Emily", "Hannah"],
        "last": ["Smith", "Johnson", "Williams", "Brown", "Miller", "Davis"],
    },
    "UK": {
        "locales": ["en_GB"],
        "lang_code": "en",
        "first": ["Oliver", "Harry", "George", "Amelia", "Olivia", "Isla"],
        "last": ["Taylor", "Davies", "Evans", "Wilson", "Thomas", "Roberts"],
    },
    "DE": {
        "locales": ["de_DE"],
        "lang_code": "de",
        "first": ["Lukas", "Leon", "Finn", "Hannah", "Mia", "Emma"],
        "last": ["Müller", "Schmidt", "Schneider", "Fischer", "Weber", "Meyer"],
    },
    "CA": {
        "locales": ["en_CA", "fr_CA"],
        "lang_code": "en",
        "first": ["Liam", "Noah", "Lucas", "Charlotte", "Chloe", "Zoey"],
        "last": ["Tremblay", "Roy", "Gagnon", "MacDonald", "Lee", "Martin"],
    },
    "IR": {
        "locales": ["fa_IR"],
        "lang_code": "fa",
        "first": ["علی", "محمد", "امیر", "سارا", "مریم", "نگار"],
        "last": ["محمدی", "رضایی", "کریمی", "حسینی", "موسوی", "احمدی"],
    },
    "RU": {
        "locales": ["ru_RU"],
        "lang_code": "ru",
        "first": ["Александр", "Дмитрий", "Максим", "Анна", "Елена", "София"],
        "last": ["Иванов", "Смирнов", "Кузнецов", "Попов", "Васильев", "Соколов"],
    },
    "ID": {
        "locales": ["id_ID"],
        "lang_code": "id",
        "first": ["Budi", "Agus", "Rizky", "Siti", "Dewi", "Putri"],
        "last": ["Pratama", "Saputra", "Wijaya", "Kusuma", "Hidayat", "Nugroho"],
    },
    "BR": {
        "locales": ["pt_BR"],
        "lang_code": "pt-br",
        "first": ["Lucas", "Gabriel", "Mateus", "Julia", "Ana", "Beatriz"],
        "last": ["Silva", "Santos", "Oliveira", "Souza", "Lima", "Pereira"],
    },
    "FR": {
        "locales": ["fr_FR"],
        "lang_code": "fr",
        "first": ["Lucas", "Louis", "Hugo", "Emma", "Louise", "Camille"],
        "last": ["Martin", "Bernard", "Dubois", "Thomas", "Robert", "Richard"],
    },
    "TR": {
        "locales": ["tr_TR"],
        "lang_code": "tr",
        "first": ["Emre", "Kerem", "Arda", "Zeynep", "Elif", "Defne"],
        "last": ["Yılmaz", "Kaya", "Demir", "Çelik", "Şahin", "Yıldız"],
    },
    "AE": {
        "locales": ["ar_AE", "en_US"],
        "lang_code": "ar",
        "first": ["محمد", "أحمد", "عمر", "مريم", "فاطمة", "نورة"],
        "last": ["المنصوري", "المهيري", "الكتبي", "الشامسي", "القاسمي", "العلي"],
    },
}

DEVICE_PROFILES: List[Dict[str, str]] = [
    {"device_model": "Samsung Galaxy S24", "system_version": "Android 14", "app_version": "10.14.5"},
    {"device_model": "Samsung Galaxy A55", "system_version": "Android 14", "app_version": "10.13.2"},
    {"device_model": "iPhone 15 Pro", "system_version": "iOS 17.6", "app_version": "10.14.1"},
    {"device_model": "Pixel 8 Pro", "system_version": "Android 14", "app_version": "10.14.0"},
    {"device_model": "Xiaomi 14", "system_version": "Android 14", "app_version": "10.12.4"},
]


def generate_localized_name(country: str) -> Tuple[str, str, str]:
    code = str(country or "USA").strip().upper()
    profile = COUNTRY_PROFILE_MAP.get(code, COUNTRY_PROFILE_MAP["USA"])
    locales = profile.get("locales") or ["en_US"]
    lang_code = str(profile.get("lang_code") or "en")

    try:
        from faker import Faker
        for loc in locales:
            try:
                fk = Faker(loc)
                first = str(fk.first_name()).strip()
                last = str(fk.last_name()).strip()
                if first and last:
                    return first, last, lang_code
            except Exception:
                continue
    except Exception:
        pass

    first_list = profile.get("first") or ["Alex"]
    last_list = profile.get("last") or ["Taylor"]
    return random.choice(first_list), random.choice(last_list), lang_code


def parse_proxy(proxy_url: str) -> Optional[Tuple]:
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


def _get_proxy_cooldowns() -> Dict[str, float]:
    data = kv_get("proxy_cooldowns", {})
    return data if isinstance(data, dict) else {}


def _mark_proxy_cooldown(proxy_url: str, seconds: int = 120) -> None:
    if not proxy_url:
        return
    cds = _get_proxy_cooldowns()
    cds[proxy_url] = time.time() + max(10, int(seconds))
    kv_set("proxy_cooldowns", cds)


def _get_phone_cooldowns() -> Dict[str, float]:
    data = kv_get("phone_cooldowns", {})
    return data if isinstance(data, dict) else {}


def _mark_phone_cooldown(phone: str, seconds: int = 900) -> None:
    p = (phone or "").strip()
    if not p:
        return
    cds = _get_phone_cooldowns()
    cds[p] = time.time() + max(60, int(seconds))
    kv_set("phone_cooldowns", cds)


def _is_phone_in_cooldown(phone: str) -> bool:
    cds = _get_phone_cooldowns()
    return float(cds.get((phone or "").strip(), 0.0) or 0.0) > time.time()


def get_next_proxy(require_proxy: bool = False) -> Optional[str]:
    proxies = kv_get("proxies_list", [])
    if not isinstance(proxies, list) or not proxies:
        return None
    clean_proxies = [str(p).strip() for p in proxies if str(p).strip()]
    if not clean_proxies:
        return None

    now = time.time()
    cds = _get_proxy_cooldowns()
    healthy = [p for p in clean_proxies if float(cds.get(p, 0.0) or 0.0) <= now]
    pool = healthy if healthy else clean_proxies

    idx = kv_get("proxy_cursor", 0)
    if not isinstance(idx, int):
        idx = 0
    selected = pool[idx % len(pool)]
    kv_set("proxy_cursor", (idx + 1) % len(pool))
    return selected


def _build_client(
    phone: str,
    proxy_tuple: Optional[Tuple],
    lang_code: str,
    device_profile: Optional[Dict[str, str]] = None,
    session_str: str = "",
) -> Tuple[TelegramClient, Dict[str, str]]:
    dev = device_profile or random.choice(DEVICE_PROFILES)
    client = TelegramClient(
        StringSession(session_str or ""),
        int(os.getenv("TG_API_ID", str(DEFAULT_API_ID or 0)) or 0),
        (os.getenv("TG_API_HASH", "") or DEFAULT_API_HASH or "").strip(),
        proxy=proxy_tuple,
        device_model=dev["device_model"],
        system_version=dev["system_version"],
        app_version=dev["app_version"],
        lang_code=lang_code,
        system_lang_code=lang_code,
        connection_retries=2,
        retry_delay=2,
    )
    return client, dev


async def fetch_latest_login_code(phone: str, proxy_url: Optional[str] = None) -> Dict[str, Any]:
    """
    Connects using only the stored session of `phone` and checks Telegram (777000)
    for the latest login code without touching other sessions.
    """
    rec = get_account_with_session(phone)
    if not rec:
        return {"ok": False, "error": "اکانت در دیتابیس یافت نشد."}
    session_plain = str(rec.get("string_session_plain") or "").strip()
    if not session_plain:
        return {"ok": False, "error": "سشن معتبر برای این اکانت موجود نیست."}

    meta = rec.get("meta") if isinstance(rec.get("meta"), dict) else {}
    dev = meta.get("device_profile") if isinstance(meta.get("device_profile"), dict) else None
    lang_code = str(meta.get("lang_code") or "en")
    chosen_proxy = (proxy_url or meta.get("proxy") or get_next_proxy(require_proxy=False) or "").strip()
    proxy_tuple = parse_proxy(chosen_proxy) if chosen_proxy else None

    client, _ = _build_client(phone, proxy_tuple, lang_code, device_profile=dev, session_str=session_plain)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            return {"ok": False, "error": "این نشست منقضی یا خارج شده است."}
        msgs = await client.get_messages(777000, limit=3)
        for m in msgs or []:
            txt = str(getattr(m, "message", "") or "")
            match = re.search(r"\b(\d{5})\b", txt)
            if match:
                return {"ok": True, "code": match.group(1), "message": txt}
        return {"ok": False, "error": "کد جدیدی از 777000 یافت نشد."}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def logout_single_session(phone: str, proxy_url: Optional[str] = None) -> Dict[str, Any]:
    """
    Logs out ONLY the current session (auth.LogOutRequest) without calling
    ResetAuthorizations, so other active sessions remain untouched.
    """
    rec = get_account_with_session(phone)
    if not rec:
        return {"ok": False, "error": "اکانت در دیتابیس یافت نشد."}
    session_plain = str(rec.get("string_session_plain") or "").strip()
    if not session_plain:
        return {"ok": False, "error": "سشن معتبر برای این اکانت موجود نیست."}

    meta = rec.get("meta") if isinstance(rec.get("meta"), dict) else {}
    dev = meta.get("device_profile") if isinstance(meta.get("device_profile"), dict) else None
    lang_code = str(meta.get("lang_code") or "en")
    chosen_proxy = (proxy_url or meta.get("proxy") or get_next_proxy(require_proxy=False) or "").strip()
    proxy_tuple = parse_proxy(chosen_proxy) if chosen_proxy else None

    client, _ = _build_client(phone, proxy_tuple, lang_code, device_profile=dev, session_str=session_plain)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            return {"ok": False, "error": "این نشست از قبل خارج شده بود."}
        await client(LogOutRequest())
        accounts = kv_get("accounts_pool", {})
        if isinstance(accounts, dict) and phone in accounts and isinstance(accounts[phone], dict):
            accounts[phone]["status"] = "logged_out_single"
            meta_obj = accounts[phone].get("meta") if isinstance(accounts[phone].get("meta"), dict) else {}
            meta_obj["single_session_logged_out"] = True
            accounts[phone]["meta"] = meta_obj
            kv_set("accounts_pool", accounts)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def deliver_account_to_admin(
    account_record: Dict[str, Any],
    mode: Optional[str] = None,
    bot_token: str = CONTROLLER_BOT_TOKEN,
    admin_id: int = ADMIN_ID,
) -> bool:
    if not bot_token or not admin_id:
        return False
    resolved_mode = "session" if not mode else mode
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


async def deliver_account_to_receiver_api(
    account_record: Dict[str, Any],
    config: Optional[Dict[str, Any]] = None,
) -> bool:
    cfg = config if isinstance(config, dict) else kv_get("config", {})
    if not isinstance(cfg, dict):
        return False
    if not bool(cfg.get("receiver_api_enabled", False)):
        return False
    api_url = str(cfg.get("receiver_api_url") or "").strip()
    if not api_url:
        record_worker_error("Receiver API is enabled but URL is empty.")
        return False

    api_key = str(cfg.get("receiver_api_key") or "").strip()
    payload = {
        "phone": account_record.get("phone", ""),
        "country": account_record.get("country", ""),
        "string_session": account_record.get("string_session_plain") or account_record.get("string_session", ""),
        "email": account_record.get("email", ""),
        "two_fa": account_record.get("two_fa", ""),
        "meta": account_record.get("meta", {}),
    }
    raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        headers["X-API-Key"] = api_key
        sig = hmac.new(api_key.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        headers["X-Bridge-Signature"] = sig

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.post(api_url, content=raw_body, headers=headers)
            r.raise_for_status()
            return True
    except Exception as e:
        logger.warning("Failed to deliver account to receiver API: %s", e)
        record_worker_error(f"Receiver API delivery failed for {payload.get('phone')}: {e}")
        return False


class EmailProvider:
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


async def build_and_deliver_account(
    phone: str,
    country: str,
    sms_code_coro,
    api_id: int = DEFAULT_API_ID,
    api_hash: str = DEFAULT_API_HASH,
    email_domain: str = "",
    timeout_sec: int = 120,
    proxy_url: Optional[str] = None,
    strict_proxy: bool = True,
    send_to_admin: bool = True,
) -> Dict[str, Any]:
    if not api_id or not api_hash:
        return {"ok": False, "error": "TG_API_ID / TG_API_HASH not configured"}

    if _is_phone_in_cooldown(phone):
        return {"ok": False, "error": "phone_in_cooldown"}

    config = kv_get("config", {})
    if not isinstance(config, dict):
        config = {}

    if not config.get("active", True):
        return {"ok": False, "error": "account_creation_paused"}

    chosen_country = (country or config.get("country") or "UNKNOWN").strip().upper()
    chosen_proxy = (proxy_url.strip() if proxy_url else "") or get_next_proxy(require_proxy=strict_proxy)
    if strict_proxy and not chosen_proxy:
        record_worker_error(f"Blocked account creation for {phone}: no proxy configured in bot.")
        return {"ok": False, "error": "proxy_required_for_anti_freeze"}

    proxy_tuple = parse_proxy(chosen_proxy) if chosen_proxy else None
    if strict_proxy and not proxy_tuple:
        _mark_proxy_cooldown(chosen_proxy, 180)
        record_worker_error(f"Invalid proxy format for {phone}: {chosen_proxy}")
        return {"ok": False, "error": "invalid_proxy_format"}

    first_name, last_name, lang_code = generate_localized_name(chosen_country)
    client, device_profile = _build_client(phone, proxy_tuple, lang_code)

    email_provider = EmailProvider(config)
    email_used = await email_provider.create_email(preferred_domain=email_domain)

    async def _run():
        await asyncio.sleep(random.uniform(1.5, 4.0))
        await client.connect()
        sent = await client.send_code_request(phone)
        await asyncio.sleep(random.uniform(1.0, 2.5))

        code = await sms_code_coro()
        if not code:
            raise TimeoutError("SMS code not received in time")

        await client.sign_in(phone=phone, code=str(code).strip(), phone_code_hash=sent.phone_code_hash)
        await asyncio.sleep(random.uniform(2.0, 4.5))

        profile_updated = False
        try:
            await client(UpdateProfileRequest(first_name=first_name, last_name=last_name, about=""))
            profile_updated = True
            await asyncio.sleep(random.uniform(1.5, 3.0))
        except Exception as e:
            logger.warning("UpdateProfileRequest failed for %s: %s", phone, e)

        me = await client.get_me()
        session_str = client.session.save()

        payload = {
            "phone": phone,
            "country": chosen_country,
            "string_session": session_str,
            "email": email_used,
            "two_fa": "",
            "meta": {
                "tg_id": getattr(me, "id", None),
                "username": getattr(me, "username", None),
                "first_name": first_name,
                "last_name": last_name,
                "lang_code": lang_code,
                "device_profile": device_profile,
                "profile_updated": profile_updated,
                "proxy": chosen_proxy or "",
                "code_received": True,
                "delivered": False,
                "created_at": int(time.time()),
            },
        }
        res = inject_account_to_db(payload)

        record_for_delivery = {
            **payload,
            "string_session_plain": session_str,
        }

        receiver_ok = await deliver_account_to_receiver_api(record_for_delivery, config=config)
        delivered_ok = await deliver_account_to_admin(record_for_delivery, mode="session")

        return {
            **res,
            "tg_id": getattr(me, "id", None),
            "email": email_used,
            "first_name": first_name,
            "last_name": last_name,
            "delivered_to_receiver_api": receiver_ok,
            "delivered_to_admin": delivered_ok,
        }

    try:
        return await asyncio.wait_for(_run(), timeout=timeout_sec)
    except FloodWaitError as e:
        _mark_phone_cooldown(phone, min(int(e.seconds) + 300, 3600))
        if chosen_proxy:
            _mark_proxy_cooldown(chosen_proxy, min(int(e.seconds) + 60, 900))
        return {"ok": False, "error": f"flood_wait_{e.seconds}s"}
    except (PhoneCodeInvalidError, PhoneCodeExpiredError) as e:
        _mark_phone_cooldown(phone, 300)
        return {"ok": False, "error": f"code_error: {type(e).__name__}"}
    except Exception as e:
        if chosen_proxy:
            _mark_proxy_cooldown(chosen_proxy, 120)
        logger.exception("Account worker failed for %s", phone)
        return {"ok": False, "error": str(e)}
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def _process_one_job(job: Dict[str, Any], cfg: Dict[str, Any]) -> None:
    phone = str(job.get("phone") or "").strip()
    country = str(job.get("country") or cfg.get("country") or "USA").strip().upper()
    if not phone:
        return
    if _is_phone_in_cooldown(phone):
        logger.info("Skipping %s: currently in phone cooldown.", phone)
        return
    api_id = int(os.getenv("TG_API_ID", str(DEFAULT_API_ID or 0)) or 0)
    api_hash = (os.getenv("TG_API_HASH", "") or DEFAULT_API_HASH or "").strip()
    if not api_id or not api_hash:
        record_worker_error(f"TG_API_ID/TG_API_HASH missing for {phone} ({country})")
        await asyncio.sleep(5)
        return

    proxy_url = get_next_proxy(require_proxy=True)
    if not proxy_url:
        record_worker_error(f"Skipped {phone} ({country}): no proxy configured in bot (anti-freeze).")
        await asyncio.sleep(5)
        return

    proxy_tuple = parse_proxy(proxy_url)
    if not proxy_tuple:
        _mark_proxy_cooldown(proxy_url, 180)
        record_worker_error(f"Invalid proxy for {phone} ({country}): {proxy_url}")
        await asyncio.sleep(3)
        return

    first_name, last_name, lang_code = generate_localized_name(country)
    client, _device_profile = _build_client(phone, proxy_tuple, lang_code)
    try:
        await asyncio.sleep(random.uniform(2.0, 5.0))
        await client.connect()
        sent = await client.send_code_request(phone)
        logger.info(
            "Code request sent for %s (%s, name=%s %s, proxy=%s), hash=%s",
            phone, country, first_name, last_name, proxy_url, getattr(sent, "phone_code_hash", "")
        )
        record_worker_error(
            f"Pending OTP for {phone} ({country}, {first_name} {last_name}) via proxy - awaiting receiver/code"
        )
    except FloodWaitError as e:
        _mark_phone_cooldown(phone, min(int(e.seconds) + 300, 3600))
        _mark_proxy_cooldown(proxy_url, min(int(e.seconds) + 60, 900))
        record_worker_error(f"FloodWait {e.seconds}s on {phone} (proxy & phone cooled down)")
        await asyncio.sleep(min(int(e.seconds), 60))
    except Exception as e:
        _mark_proxy_cooldown(proxy_url, 120)
        record_worker_error(f"Worker error on {phone}: {e}")
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def worker_loop() -> None:
    logger.info("Account worker auto-loop started (anti-freeze + localized names + no-2FA).")
    while True:
        try:
            cfg = kv_get("config", {})
            if not isinstance(cfg, dict) or not cfg.get("active", False):
                await asyncio.sleep(3)
                continue
            job = pop_next_phone()
            if not job:
                await asyncio.sleep(3)
                continue
            await _process_one_job(job, cfg)
            await asyncio.sleep(random.uniform(4.0, 9.0))
        except Exception as e:
            record_worker_error(f"Loop exception: {e}")
            await asyncio.sleep(5)


def main_worker() -> None:
    asyncio.run(worker_loop())


if __name__ == "__main__":
    main_worker()
