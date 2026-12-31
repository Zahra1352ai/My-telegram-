# -*- coding: utf-8 -*-
import os
import json
import hmac
import base64
import hashlib
import sqlite3
import threading
import logging
from typing import Any, Dict, Optional
from aiohttp import web
from cryptography.fernet import Fernet, InvalidToken

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("receiver_bridge")

DB_PATH = os.getenv("DB_PATH", "bot_database.db")
BRIDGE_HOST = os.getenv("BRIDGE_HOST", "127.0.0.1")
BRIDGE_PORT = int(os.getenv("BRIDGE_PORT", "8088"))
BRIDGE_SECRET = os.getenv("BRIDGE_SECRET", "change-this-secret-key")
SESSION_ENC_KEY = os.getenv("SESSION_ENC_KEY", "")

_db_lock = threading.RLock()


def _derive_fernet_key(secret: str) -> bytes:
    if secret:
        try:
            raw = secret.encode("utf-8")
            Fernet(raw)
            return raw
        except Exception:
            digest = hashlib.sha256(secret.encode("utf-8")).digest()
            return base64.urlsafe_b64encode(digest)
    digest = hashlib.sha256(BRIDGE_SECRET.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


_fernet = Fernet(_derive_fernet_key(SESSION_ENC_KEY))


def encrypt_session(session_str: str) -> str:
    if not session_str:
        return ""
    if session_str.startswith("enc::"):
        return session_str
    token = _fernet.encrypt(session_str.encode("utf-8")).decode("utf-8")
    return f"enc::{token}"


def decrypt_session(value: str) -> str:
    if not value:
        return ""
    if not value.startswith("enc::"):
        return value
    token = value[5:].encode("utf-8")
    try:
        return _fernet.decrypt(token).decode("utf-8")
    except InvalidToken:
        logger.error("Failed to decrypt session string; check SESSION_ENC_KEY.")
        return ""


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def init_db() -> None:
    with _db_lock:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS kv_store (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )
        conn.commit()
        conn.close()


def kv_get(key: str, default: Any) -> Any:
    with _db_lock:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("SELECT value FROM kv_store WHERE key = ?", (key,))
        row = cur.fetchone()
        conn.close()
        if not row or row[0] is None:
            return default
        try:
            return json.loads(row[0])
        except Exception:
            return default


def kv_set(key: str, value: Any) -> None:
    with _db_lock:
        conn = get_conn()
        cur = conn.cursor()
        payload = json.dumps(value, ensure_ascii=False)
        cur.execute(
            "INSERT OR REPLACE INTO kv_store (key, value) VALUES (?, ?)",
            (key, payload),
        )
        conn.commit()
        conn.close()


def inject_account_to_db(account_payload: Dict[str, Any]) -> Dict[str, Any]:
    phone = str(account_payload.get("phone", "")).strip()
    country = str(account_payload.get("country", "UNKNOWN")).strip().upper()
    session_str = str(account_payload.get("string_session", "")).strip()
    email_used = str(account_payload.get("email", "")).strip()
    two_fa = str(account_payload.get("two_fa", "")).strip()
    meta = account_payload.get("meta") if isinstance(account_payload.get("meta"), dict) else {}

    if not phone or not session_str:
        raise ValueError("phone and string_session are required")

    encrypted_session = encrypt_session(session_str)

    with _db_lock:
        init_db()
        accounts = kv_get("accounts_pool", {})
        if not isinstance(accounts, dict):
            accounts = {}

        record = {
            "phone": phone,
            "country": country,
            "string_session": encrypted_session,
            "email": email_used,
            "two_fa": two_fa,
            "meta": meta,
            "status": "ready",
            "delivered": bool(meta.get("delivered", False)),
            "code_received": bool(meta.get("code_received", False)),
        }
        accounts[phone] = record
        kv_set("accounts_pool", accounts)

        by_country = kv_get("accounts_by_country", {})
        if not isinstance(by_country, dict):
            by_country = {}
        country_list = by_country.get(country, [])
        if not isinstance(country_list, list):
            country_list = []
        if phone not in country_list:
            country_list.append(phone)
        by_country[country] = country_list
        kv_set("accounts_by_country", by_country)

    return {"ok": True, "phone": phone, "country": country}


def mark_account_delivered(phone: str, delivered: bool = True) -> bool:
    phone = str(phone).strip()
    with _db_lock:
        accounts = kv_get("accounts_pool", {})
        if not isinstance(accounts, dict) or phone not in accounts:
            return False
        rec = accounts[phone]
        if not isinstance(rec, dict):
            return False
        rec["delivered"] = bool(delivered)
        accounts[phone] = rec
        kv_set("accounts_pool", accounts)
    return True


def _verify_signature(raw_body: bytes, signature_header: Optional[str]) -> bool:
    if not BRIDGE_SECRET:
        return True
    if not signature_header:
        return False
    expected = hmac.new(BRIDGE_SECRET.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


async def health_handler(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "service": "receiver_bridge"})


async def deliver_handler(request: web.Request) -> web.Response:
    raw_body = await request.read()
    sig = request.headers.get("X-Bridge-Signature")
    if not _verify_signature(raw_body, sig):
        return web.json_response({"ok": False, "error": "invalid_signature"}, status=401)

    try:
        data = json.loads(raw_body.decode("utf-8"))
        if not isinstance(data, dict):
            return web.json_response({"ok": False, "error": "invalid_json"}, status=400)
        result = inject_account_to_db(data)
        logger.info("Injected account %s (%s) into %s", result["phone"], result["country"], DB_PATH)
        return web.json_response(result)
    except ValueError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    except Exception as e:
        logger.exception("Failed to inject account")
        return web.json_response({"ok": False, "error": str(e)}, status=500)


def create_app() -> web.Application:
    init_db()
    app = web.Application()
    app.router.add_get("/health", health_handler)
    app.router.add_post("/deliver", deliver_handler)
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host=BRIDGE_HOST, port=BRIDGE_PORT)


def enqueue_phones(phones, country: str = "USA") -> int:
    clean = [str(p).strip() for p in (phones or []) if str(p).strip()]
    if not clean:
        return 0
    queue = kv_get("pending_phones_queue", [])
    if not isinstance(queue, list):
        queue = []
    for p in clean:
        queue.append({"phone": p, "country": country})
    kv_set("pending_phones_queue", queue)
    by_c = kv_get("accounts_by_country", {})
    if not isinstance(by_c, dict):
        by_c = {}
    lst = by_c.get(country, [])
    if not isinstance(lst, list):
        lst = []
    for p in clean:
        if p not in lst:
            lst.append(p)
    by_c[country] = lst
    kv_set("accounts_by_country", by_c)
    return len(clean)

def get_queue_count() -> int:
    queue = kv_get("pending_phones_queue", [])
    return len(queue) if isinstance(queue, list) else 0

def clear_phone_queue() -> None:
    kv_set("pending_phones_queue", [])

def get_recent_errors(limit: int = 5):
    errs = kv_get("worker_errors", [])
    if not isinstance(errs, list):
        return []
    return [str(e) for e in errs[-limit:]]


def pop_next_phone():
    with _db_lock:
        queue = kv_get("pending_phones_queue", [])
        if not isinstance(queue, list) or not queue:
            return None
        item = queue.pop(0)
        kv_set("pending_phones_queue", queue)
        return item

def record_worker_error(msg: str, limit: int = 25) -> None:
    with _db_lock:
        errs = kv_get("worker_errors", [])
        if not isinstance(errs, list):
            errs = []
        errs.append(str(msg))
        kv_set("worker_errors", errs[-limit:])


# === V6 Helpers: Worker Status, Logs & Snapshots ===
def clear_worker_errors() -> None:
    kv_set("worker_errors", [])


def get_db_snapshot() -> Dict[str, Any]:
    with _db_lock:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("SELECT key, value FROM kv_store")
        rows = cur.fetchall()
        conn.close()
        out: Dict[str, Any] = {}
        for k, v in rows:
            try:
                out[k] = json.loads(v) if v is not None else None
            except Exception:
                out[k] = v
        return out


def get_worker_status_summary() -> Dict[str, Any]:
    cfg = kv_get("config", {})
    if not isinstance(cfg, dict):
        cfg = {}
    queue = kv_get("pending_phones_queue", [])
    q_len = len(queue) if isinstance(queue, list) else 0
    accounts = kv_get("accounts_pool", {})
    acc_len = len(accounts) if isinstance(accounts, dict) else 0
    errs = kv_get("worker_errors", [])
    err_len = len(errs) if isinstance(errs, list) else 0
    return {
        "active": bool(cfg.get("active", True)),
        "worker_autostart": bool(cfg.get("worker_autostart", True)),
        "country": str(cfg.get("country", "USA")),
        "queue_count": q_len,
        "accounts_count": acc_len,
        "errors_count": err_len,
    }
