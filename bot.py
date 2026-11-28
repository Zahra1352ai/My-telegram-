# -*- coding: utf-8 -*-
import threading
import os
import json
import random
import time
import re
import asyncio
import httpx
import logging
import zipfile
import sqlite3
from datetime import datetime, timezone, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler
from telegram import (
    Update, ReplyKeyboardMarkup, InlineKeyboardButton, 
    InlineKeyboardMarkup, CopyTextButton
)
from telegram.error import BadRequest, RetryAfter, TimedOut, NetworkError
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, 
    MessageHandler, filters, ContextTypes, ApplicationBuilder
)
from telegram.request import HTTPXRequest
from faker import Faker

# ==========================================
# Logging Configuration
# ==========================================
logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = context.error
    if isinstance(err, BadRequest) and "message is not modified" in str(err).lower():
        return
    if isinstance(err, (TimedOut, NetworkError)):
        logging.warning(f"⚠️ Transient Telegram Network Error: {err}")
        return
    logging.error(f"⚠️ Unexpected Bot Error: {err}", exc_info=err)

# ==========================================
# Email Servers Configuration (Venus 1 & 2 + Mail.tm)
# ==========================================
DEFAULT_VENUS_API_KEY = "7587257111:KxJDbyeLJqhnGSTEdKhV"
DEFAULT_VENUS_BASE_URL = "https://venusads.ir/api/V1/email/"
MAIL_TM_BASE = "https://api.mail.tm"
IRAN_TZ = timezone(timedelta(hours=3, minutes=30))
mail_tm_pool = []
used_mail_addresses = set()
email_retry_counts = {}

# ==========================================
# Web Server to keep the bot alive on Render
# ==========================================
class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-type', 'text/plain')
        self.end_headers()
        self.wfile.write(b"Bot is alive and running on Render!")
        
    def do_HEAD(self):
        self.send_response(200)
        self.send_header('Content-type', 'text/plain')
        self.end_headers()
    
    def log_message(self, format, *args):
        pass

def run_web_server():
    port = int(os.environ.get('PORT', 10000))
    server = HTTPServer(('0.0.0.0', port), KeepAliveHandler)
    server.serve_forever()

threading.Thread(target=run_web_server, daemon=True).start()

# ==========================================
# Main Bot Configuration (Token & Admin)
# ==========================================
TOKEN = "9009320488:AAEaG0F-yEKLuoKpiS_nRWC8sActNEeKJc0"
ADMIN_ID = 8093069505
SUPPORT_USERNAME = "@GlobalNumSupport" # For support button

fake_en = Faker('en_US')
fake_zh = Faker('zh_CN')
_faker_cache = {
    'en_US': fake_en,
    'zh_CN': fake_zh,
}

COUNTRY_LOCALE_MAP = {
    "usa": "en_US", "us": "en_US", "united states": "en_US", "america": "en_US",
    "uk": "en_GB", "united kingdom": "en_GB", "england": "en_GB", "britain": "en_GB",
    "canada": "en_CA",
    "australia": "en_AU",
    "china": "zh_CN", "cn": "zh_CN",
    "taiwan": "zh_TW",
    "france": "fr_FR", "fr": "fr_FR", "french": "fr_FR",
    "germany": "de_DE", "de": "de_DE", "deutschland": "de_DE",
    "spain": "es_ES", "es": "es_ES",
    "mexico": "es_MX",
    "italy": "it_IT", "it": "it_IT",
    "russia": "ru_RU", "ru": "ru_RU",
    "iran": "fa_IR", "ir": "fa_IR", "persia": "fa_IR",
    "turkey": "tr_TR", "tr": "tr_TR", "turkiye": "tr_TR",
    "japan": "ja_JP", "jp": "ja_JP",
    "korea": "ko_KR", "south korea": "ko_KR", "kr": "ko_KR",
    "india": "en_IN", "in": "en_IN",
    "brazil": "pt_BR", "br": "pt_BR",
    "portugal": "pt_PT", "pt": "pt_PT",
    "netherlands": "nl_NL", "nl": "nl_NL", "holland": "nl_NL",
    "poland": "pl_PL", "pl": "pl_PL",
    "ukraine": "uk_UA", "ua": "uk_UA",
    "sweden": "sv_SE", "se": "sv_SE",
    "norway": "no_NO", "no": "no_NO",
    "denmark": "da_DK", "dk": "da_DK",
    "finland": "fi_FI", "fi": "fi_FI",
    "romania": "ro_RO", "ro": "ro_RO",
    "czech": "cs_CZ", "czech republic": "cs_CZ",
    "greece": "el_GR", "gr": "el_GR",
    "hungary": "hu_HU", "hu": "hu_HU",
    "indonesia": "id_ID", "id": "id_ID",
    "vietnam": "vi_VN", "vn": "vi_VN",
    "thailand": "th_TH", "th": "th_TH",
    "saudi": "ar_SA", "saudi arabia": "ar_SA", "uae": "ar_AE", "emirates": "ar_AE", "egypt": "ar_EG", "iraq": "ar_IQ",
    "israel": "he_IL", "il": "he_IL",
    "philippines": "fil_PH", "ph": "fil_PH",
    "malaysia": "ms_MY", "my": "ms_MY",
    "argentina": "es_AR", "colombia": "es_CO", "chile": "es_CL",
}

PREFIX_LOCALE_MAP = {
    "1": "en_US",
    "7": "ru_RU",
    "20": "ar_EG",
    "27": "en_ZA",
    "30": "el_GR",
    "31": "nl_NL",
    "33": "fr_FR",
    "34": "es_ES",
    "36": "hu_HU",
    "39": "it_IT",
    "40": "ro_RO",
    "44": "en_GB",
    "45": "da_DK",
    "46": "sv_SE",
    "47": "no_NO",
    "48": "pl_PL",
    "49": "de_DE",
    "52": "es_MX",
    "54": "es_AR",
    "55": "pt_BR",
    "56": "es_CL",
    "57": "es_CO",
    "60": "ms_MY",
    "61": "en_AU",
    "62": "id_ID",
    "63": "fil_PH",
    "66": "th_TH",
    "81": "ja_JP",
    "82": "ko_KR",
    "84": "vi_VN",
    "86": "zh_CN",
    "90": "tr_TR",
    "91": "en_IN",
    "98": "fa_IR",
    "351": "pt_PT",
    "358": "fi_FI",
    "380": "uk_UA",
    "420": "cs_CZ",
    "886": "zh_TW",
    "966": "ar_SA",
    "971": "ar_AE",
    "972": "he_IL",
}

def resolve_country_locale(country: str, prefix: str = "", label: str = "") -> str:
    candidates = [
        str(country or "").strip(),
        str(label or "").strip(),
    ]
    cleaned_tokens = []
    for raw in candidates:
        no_emoji = re.sub(r'[^\w\s+-]', ' ', raw).strip().lower()
        no_emoji = re.sub(r'\+\d+', '', no_emoji).strip()
        if no_emoji:
            cleaned_tokens.append(no_emoji)
            cleaned_tokens.extend(no_emoji.split())

    for tok in cleaned_tokens:
        if tok in COUNTRY_LOCALE_MAP:
            return COUNTRY_LOCALE_MAP[tok]

    pref = re.sub(r'\D', '', str(prefix or ""))
    if pref and pref in PREFIX_LOCALE_MAP:
        return PREFIX_LOCALE_MAP[pref]

    return "en_US"

def get_faker_for_country(country: str) -> Faker:
    cfg = get_country_config(country) if "get_country_config" in globals() else {}
    locale = str(cfg.get("locale", "")).strip() or resolve_country_locale(
        country,
        prefix=str(cfg.get("prefix", "")),
        label=str(cfg.get("label", ""))
    )
    if locale not in _faker_cache:
        try:
            _faker_cache[locale] = Faker(locale)
        except Exception:
            _faker_cache[locale] = fake_en
    return _faker_cache[locale]

# ==========================================
# SQLite Database Management
# ==========================================
DB_FILE = "bot_database.db"
_db_lock = threading.RLock()

def _get_db_conn():
    conn = sqlite3.connect(DB_FILE, timeout=15.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn

def init_sqlite_db():
    with _db_lock:
        conn = _get_db_conn()
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS kv_store (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        conn.commit()
        conn.close()

init_sqlite_db()

def load_db(name, default):
    with _db_lock:
        conn = _get_db_conn()
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM kv_store WHERE key = ?", (name,))
        row = cursor.fetchone()
        conn.close()
        
        if row is None:
            save_db(name, default)
            return default
        try:
            return json.loads(row[0])
        except Exception:
            return default

def save_db(name, data_obj):
    with _db_lock:
        conn = _get_db_conn()
        cursor = conn.cursor()
        val_str = json.dumps(data_obj, ensure_ascii=False)
        cursor.execute("INSERT OR REPLACE INTO kv_store (key, value) VALUES (?, ?)", (name, val_str))
        conn.commit()
        conn.close()

async def save_db_async(name, data_obj):
    await asyncio.to_thread(save_db, name, data_obj)

DEFAULT_COUNTRY_SETTINGS = {
    "USA": {
        "label": "🇺🇸 USA",
        "btn_text": "🇺🇸 USA +1 Telegram",
        "upload_label": "🇺🇸 USA (Upload)",
        "otp_digits": 5,
        "strip_prefix": True,
        "prefix": "1",
        "locale": "en_US"
    },
    "China": {
        "label": "🇨🇳 China",
        "btn_text": "🇨🇳 China +86 Telegram",
        "upload_label": "🇨🇳 China (Upload)",
        "otp_digits": 6,
        "strip_prefix": True,
        "prefix": "86",
        "locale": "zh_CN"
    },
    "Canada": {
        "label": "🇨🇦 Canada",
        "btn_text": "🇨🇦 Canada +1 Telegram",
        "upload_label": "🇨🇦 Canada (Upload)",
        "otp_digits": 5,
        "strip_prefix": True,
        "prefix": "1",
        "locale": "en_CA"
    }
}

DEFAULT_PROXY_PRICES = {
    "daily_5": 5.0,
    "daily_15": 13.5,
    "daily_30": 24.0,
    "count_500": 5.0,
    "count_1000": 9.0,
    "count_2000": 16.0
}

PROXY_PLAN_META = {
    "daily_5": {"category": "daily", "title": "5 Days", "days": 5, "quota": 0},
    "daily_15": {"category": "daily", "title": "15 Days", "days": 15, "quota": 0},
    "daily_30": {"category": "daily", "title": "30 Days", "days": 30, "quota": 0},
    "count_500": {"category": "count", "title": "500 Proxies", "days": 0, "quota": 500},
    "count_1000": {"category": "count", "title": "1000 Proxies", "days": 0, "quota": 1000},
    "count_2000": {"category": "count", "title": "2000 Proxies", "days": 0, "quota": 2000},
}

# Load database tables
data = load_db("data", {"USA": [], "China": [], "Canada": [], "used_names": [], "used_numbers": [], "canceled": []})
for _ck in ["USA", "China", "Canada"]:
    if _ck not in data:
        data[_ck] = []
if "used_names" not in data:
    data["used_names"] = []
if "used_numbers" not in data:
    data["used_numbers"] = []
if "canceled" not in data:
    data["canceled"] = []

used_names_set = set(data.get("used_names", []))
used_numbers_set = set(data.get("used_numbers", []))
for _c_init in list(data.keys()):
    if isinstance(data[_c_init], list) and _c_init not in ["used_names", "used_numbers", "canceled"]:
        for _itm in data[_c_init]:
            if isinstance(_itm, dict) and _itm.get("number"):
                if _itm.get("status") != "free":
                    used_numbers_set.add(str(_itm["number"]))
                if _itm.get("identity"):
                    used_names_set.add(str(_itm["identity"]))
for _citm in data.get("canceled", []):
    if isinstance(_citm, dict) and _citm.get("number"):
        used_numbers_set.add(str(_citm["number"]))
data["used_names"] = list(used_names_set)
data["used_numbers"] = list(used_numbers_set)

users_db = load_db("users", {})
history_db = load_db("history", [])
if not isinstance(history_db, list):
    history_db = []
invoices_db = load_db("invoices", [])
if not isinstance(invoices_db, list):
    invoices_db = []
proxies_db = load_db("proxies", {"proxies": []})
if "proxies" not in proxies_db or not isinstance(proxies_db["proxies"], list):
    proxies_db["proxies"] = []

config_db = load_db("config", {
    "active": True,
    "prices": {"USA": 0.175, "China": 0.195, "Canada": 0.175, "MailTM": 0.01, "Proxy": 5.0},
    "proxy_prices": dict(DEFAULT_PROXY_PRICES),
    "discounts": {},
    "low_stock_notified": False,
    "base_costs": {"USA": 0.100, "China": 0.120, "Canada": 0.100},
    "usdt_bep20_address": "0xYourDefaultUSDT_BEP20_Wallet_Address_Here",
    "total_deposits": 0.0,
    "email_server": "mail_tm",
    "email_token": DEFAULT_VENUS_API_KEY,
    "email_api_url": DEFAULT_VENUS_BASE_URL,
    "proxy_token": "",
    "proxy_api_url": "",
    "country_settings": json.loads(json.dumps(DEFAULT_COUNTRY_SETTINGS)),
    "custom_countries": {}
})
mail_tokens_db = load_db("mail_tokens", {})
for _mt_val in mail_tokens_db.values():
    if isinstance(_mt_val, dict) and _mt_val.get("email"):
        used_mail_addresses.add(_mt_val["email"])

config_db.setdefault("prices", {"USA": 0.175, "China": 0.195, "Canada": 0.175, "MailTM": 0.01, "Proxy": 5.0})
config_db["prices"].setdefault("USA", 0.175)
config_db["prices"].setdefault("China", 0.195)
config_db["prices"].setdefault("Canada", 0.175)
config_db["prices"].setdefault("MailTM", 0.01)
config_db["prices"].setdefault("Proxy", 5.0)
config_db.setdefault("proxy_prices", dict(DEFAULT_PROXY_PRICES))
for _ppk, _ppv in DEFAULT_PROXY_PRICES.items():
    config_db["proxy_prices"].setdefault(_ppk, _ppv)
config_db.setdefault("discounts", {})
config_db.setdefault("low_stock_notified", False)
config_db.setdefault("email_server", "mail_tm")
config_db.setdefault("email_token", DEFAULT_VENUS_API_KEY)
config_db.setdefault("email_api_url", DEFAULT_VENUS_BASE_URL)
config_db.setdefault("proxy_token", "")
config_db.setdefault("proxy_api_url", "")
config_db.pop("proxy_menus", None)

config_db.setdefault("base_costs", {"USA": 0.100, "China": 0.120, "Canada": 0.100})
config_db["base_costs"].setdefault("USA", 0.100)
config_db["base_costs"].setdefault("China", 0.120)
config_db["base_costs"].setdefault("Canada", 0.100)

config_db.setdefault("custom_countries", {})
config_db.setdefault("country_settings", {})
for _bk, _bcfg in DEFAULT_COUNTRY_SETTINGS.items():
    if _bk not in config_db["country_settings"]:
        config_db["country_settings"][_bk] = dict(_bcfg)
    else:
        for _sk, _sv in _bcfg.items():
            config_db["country_settings"][_bk].setdefault(_sk, _sv)

for _ck, _ccfg in config_db["custom_countries"].items():
    if _ck not in data:
        data[_ck] = []
    config_db["prices"].setdefault(_ck, _ccfg.get("price", 0.175))
    config_db["base_costs"].setdefault(_ck, _ccfg.get("base_cost", 0.100))
    _ccfg.setdefault("label", f"🌍 {_ck}")
    _ccfg.setdefault("btn_text", f"{_ccfg['label']} Number")
    _ccfg.setdefault("upload_label", f"{_ccfg['label']} (Upload)")
    _ccfg.setdefault("otp_digits", 5)
    _ccfg.setdefault("strip_prefix", False)
    _ccfg.setdefault("prefix", "")

save_db("data", data)
save_db("config", config_db)

admin_states = {}
user_deposit_amounts = {}
pending_new_country = {}

def get_all_country_keys():
    base = ["USA", "China", "Canada"]
    custom = list(config_db.get("custom_countries", {}).keys())
    return base + custom

def get_country_config(country_key):
    if country_key in config_db.get("country_settings", {}):
        return config_db["country_settings"][country_key]
    if country_key in config_db.get("custom_countries", {}):
        return config_db["custom_countries"][country_key]
    return {
        "label": country_key,
        "btn_text": f"🌍 {country_key}",
        "upload_label": f"{country_key} (Upload)",
        "otp_digits": 5,
        "strip_prefix": False,
        "prefix": ""
    }

def format_country_with_prefix(country_key: str) -> str:
    cfg = get_country_config(country_key)
    label = str(cfg.get("label") or country_key).strip()
    pref = re.sub(r'\D', '', str(cfg.get("prefix", "")))
    if not pref:
        btn_m = re.search(r'\+(\d+)', str(cfg.get("btn_text", "")))
        if btn_m:
            pref = btn_m.group(1)
    if pref and f"+{pref}" not in label:
        return f"{label} (+{pref})"
    return label

def find_country_by_upload_text(text):
    for c_key in get_all_country_keys():
        cfg = get_country_config(c_key)
        if cfg.get("upload_label") == text:
            return c_key
    return None

# ==========================================
# Pricing, Discount & Low-Stock Helpers
# ==========================================
def get_discount_percent(discount_key: str) -> float:
    discounts = config_db.get("discounts", {})
    if discount_key in discounts:
        return max(0.0, min(100.0, float(discounts.get(discount_key, 0.0) or 0.0)))
    if discount_key.startswith("proxy_") and "all_proxies" in discounts:
        return max(0.0, min(100.0, float(discounts.get("all_proxies", 0.0) or 0.0)))
    if discount_key.startswith("country_") and "all_numbers" in discounts:
        return max(0.0, min(100.0, float(discounts.get("all_numbers", 0.0) or 0.0)))
    return 0.0

def apply_discount(base_price: float, discount_key: str) -> float:
    pct = get_discount_percent(discount_key)
    if pct <= 0:
        return round(float(base_price), 4)
    final_p = float(base_price) * (1.0 - (pct / 100.0))
    return round(max(0.0, final_p), 4)

def get_country_effective_price(country_key: str) -> float:
    base_p = float(config_db.get("prices", {}).get(country_key, 0.175))
    return apply_discount(base_p, f"country_{country_key}")

def get_email_effective_price() -> float:
    base_p = float(config_db.get("prices", {}).get("MailTM", 0.01))
    return apply_discount(base_p, "email_MailTM")

def get_proxy_plan_effective_price(plan_key: str) -> float:
    base_p = float(config_db.get("proxy_prices", {}).get(plan_key, DEFAULT_PROXY_PRICES.get(plan_key, 5.0)))
    return apply_discount(base_p, f"proxy_{plan_key}")

def get_total_free_numbers_count() -> int:
    total_free = 0
    for ck in get_all_country_keys():
        total_free += len([
            n for n in data.get(ck, [])
            if n.get("status") == "free" and str(n.get("number", "")) not in used_numbers_set
        ])
    return total_free

async def check_and_notify_low_stock(bot):
    """Sends a one-time alert to the admin when total free numbers reach 20 (or drop to <= 20)."""
    total_free = get_total_free_numbers_count()
    if total_free > 20:
        if config_db.get("low_stock_notified", False):
            config_db["low_stock_notified"] = False
            await save_db_async("config", config_db)
        return

    if total_free <= 20 and not config_db.get("low_stock_notified", False):
        config_db["low_stock_notified"] = True
        await save_db_async("config", config_db)
        breakdown_lines = []
        for ck in get_all_country_keys():
            cfg = get_country_config(ck)
            c_free = len([
                n for n in data.get(ck, [])
                if n.get("status") == "free" and str(n.get("number", "")) not in used_numbers_set
            ])
            breakdown_lines.append(f"• {cfg.get('label', ck)}: `{c_free}`")
        alert_msg = (
            f"⚠️ **LOW NUMBER INVENTORY ALERT**\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📉 Total available (free) numbers in the bot have reached **`{total_free}`**!\n\n"
            + "\n".join(breakdown_lines) +
            f"\n━━━━━━━━━━━━━━━━━━━━\n"
            f"➕ *Please upload fresh numbers via* **➕ Add Numbers** *in the Admin Panel.*"
        )
        try:
            await bot.send_message(chat_id=ADMIN_ID, text=alert_msg, parse_mode="Markdown")
        except Exception as e:
            logging.error(f"Failed to send low stock alert to admin: {e}")

# ==========================================
# Shared HTTP Client & Safe Telegram Helpers
# ==========================================
_shared_http_client = None

def get_http_client() -> httpx.AsyncClient:
    global _shared_http_client
    if _shared_http_client is None or _shared_http_client.is_closed:
        limits = httpx.Limits(max_connections=50, max_keepalive_connections=20, keepalive_expiry=30.0)
        _shared_http_client = httpx.AsyncClient(timeout=15.0, limits=limits, follow_redirects=True)
    return _shared_http_client

async def http_request_with_retry(method: str, url: str, retries: int = 2, timeout: float = 12.0, **kwargs):
    client = get_http_client()
    last_exc = None
    for attempt in range(retries + 1):
        try:
            resp = await client.request(method, url, timeout=timeout, **kwargs)
            return resp
        except (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError) as e:
            last_exc = e
            if attempt < retries:
                await asyncio.sleep(0.35 * (attempt + 1))
        except Exception as e:
            last_exc = e
            break
    if last_exc:
        raise last_exc

async def safe_edit_message_text(target, text: str, parse_mode: str = "Markdown", reply_markup=None):
    try:
        await target.edit_message_text(text=text, parse_mode=parse_mode, reply_markup=reply_markup)
    except BadRequest as e:
        if "message is not modified" in str(e).lower():
            return
        logging.warning(f"safe_edit_message_text BadRequest: {e}")
    except Exception as e:
        logging.error(f"safe_edit_message_text error: {e}")

async def send_long_markdown(bot_or_msg, text: str, chat_id: int = None, reply_markup=None):
    chunks = []
    if len(text) <= 4000:
        chunks = [text]
    else:
        current = []
        curr_len = 0
        for line in text.splitlines():
            if curr_len + len(line) + 1 > 3900 and current:
                chunks.append("\n".join(current))
                current = [line]
                curr_len = len(line)
            else:
                current.append(line)
                curr_len += len(line) + 1
        if current:
            chunks.append("\n".join(current))

    for i, chunk in enumerate(chunks):
        rm = reply_markup if i == len(chunks) - 1 else None
        if chat_id is not None:
            await bot_or_msg.send_message(chat_id=chat_id, text=chunk, parse_mode="Markdown", reply_markup=rm)
        else:
            await bot_or_msg.reply_text(chunk, parse_mode="Markdown", reply_markup=rm)

# ==========================================
# Mail.tm Functions
# ==========================================
async def create_mail_tm_account():
    try:
        domains_res = await http_request_with_retry("GET", f"{MAIL_TM_BASE}/domains", retries=2, timeout=12.0)
        if domains_res.status_code != 200:
            return None, None
            
        domains = domains_res.json().get("hydra:member", [])
        if not domains:
            return None, None
        domain = domains[0]["domain"]

        for _ in range(10):
            username = f"user_{int(time.time() * 1000)}_{random.randint(10000, 99999)}"
            address = f"{username}@{domain}"
            if address not in used_mail_addresses and address not in {x["address"] for x in mail_tm_pool}:
                break
        password = f"SecPass_{random.randint(100000, 999999)}!"

        reg_res = await http_request_with_retry("POST", f"{MAIL_TM_BASE}/accounts", retries=1, timeout=12.0, json={
            "address": address,
            "password": password
        })
        
        if reg_res.status_code in [200, 201]:
            token_res = await http_request_with_retry("POST", f"{MAIL_TM_BASE}/token", retries=1, timeout=12.0, json={
                "address": address,
                "password": password
            })
            if token_res.status_code in [200, 201]:
                token = token_res.json().get("token")
                if token:
                    used_mail_addresses.add(address)
                    return address, token
    except Exception as e:
        logging.error(f"Exception in create_mail_tm_account: {e}")
    return None, None

async def prefetch_mail_tm_pool():
    global mail_tm_pool
    while True:
        try:
            if len(mail_tm_pool) < 5:
                addr, token = await create_mail_tm_account()
                if addr and token:
                    mail_tm_pool.append({"address": addr, "token": token})
        except Exception as e:
            logging.error(f"Error in prefetch pool: {e}")
        await asyncio.sleep(2)

async def check_mail_tm_code(token):
    try:
        headers = {"Authorization": f"Bearer {token}"}
        messages_res = await http_request_with_retry("GET", f"{MAIL_TM_BASE}/messages", retries=1, timeout=10.0, headers=headers)
        
        if messages_res.status_code != 200:
            return None
            
        messages = messages_res.json().get("hydra:member", [])
        if messages:
            msg_id = messages[0]["id"]
            msg_res = await http_request_with_retry("GET", f"{MAIL_TM_BASE}/messages/{msg_id}", retries=1, timeout=10.0, headers=headers)
            if msg_res.status_code == 200:
                msg_data = msg_res.json()
                content = msg_data.get("text", "") or msg_data.get("intro", "")
                
                codes = re.findall(r'\b\d{5,6}\b', content)
                if codes:
                    return codes[-1]
    except Exception as e:
        logging.error(f"Exception in check_mail_tm_code: {e}")
    return None

# ==========================================
# Helper Functions (Backup, Random Name, Line Processing)
# ==========================================
def save_all_dbs():
    with _db_lock:
        conn = _get_db_conn()
        cursor = conn.cursor()
        items = [
            ("data", data),
            ("users", users_db),
            ("config", config_db),
            ("mail_tokens", mail_tokens_db),
            ("proxies", proxies_db),
            ("history", history_db),
            ("invoices", invoices_db),
        ]
        for k, obj in items:
            val_str = json.dumps(obj, ensure_ascii=False)
            cursor.execute("INSERT OR REPLACE INTO kv_store (key, value) VALUES (?, ?)", (k, val_str))
        conn.commit()
        conn.close()

async def save_all_dbs_async():
    await asyncio.to_thread(save_all_dbs)

def create_backup_zip():
    with _db_lock:
        save_all_dbs()
        backup_filename = "database_backup.zip"
        snapshot_db = "snapshot_bot_database.db"
        if os.path.exists(DB_FILE):
            src_conn = _get_db_conn()
            dst_conn = sqlite3.connect(snapshot_db)
            with dst_conn:
                src_conn.backup(dst_conn)
            dst_conn.close()
            src_conn.close()
            with zipfile.ZipFile(backup_filename, 'w', zipfile.ZIP_DEFLATED) as zipf:
                zipf.write(snapshot_db, arcname=DB_FILE)
            if os.path.exists(snapshot_db):
                os.remove(snapshot_db)
        return backup_filename

def generate_unique_name_sync(country):
    fk = get_faker_for_country(country)
    cfg = get_country_config(country)
    loc = str(cfg.get("locale", "")).strip() or resolve_country_locale(
        country,
        prefix=str(cfg.get("prefix", "")),
        label=str(cfg.get("label", ""))
    )
    is_cjk = loc in {"zh_CN", "zh_TW", "ja_JP"}
    for _ in range(500):
        if is_cjk:
            name = f"{fk.last_name()}{fk.first_name()}"
        else:
            name = f"{fk.first_name()} {fk.last_name()}"
        name = name.strip()
        if name and name not in used_names_set:
            used_names_set.add(name)
            data["used_names"].append(name)
            return name
    fallback = f"User_{int(time.time() * 1000)}_{random.randint(1000, 9999)}"
    used_names_set.add(fallback)
    data["used_names"].append(fallback)
    return fallback

async def get_unique_name(country):
    name = generate_unique_name_sync(country)
    await save_db_async("data", data)
    return name

def process_data_line(line, country="USA"):
    line = line.strip()
    if not line:
        return None, None
        
    link_match = re.search(r'(https?://[^\s]+)', line)
    if not link_match:
        return None, None
        
    link = link_match.group(1).strip()
    remainder = line.replace(link, "")
    phone = re.sub(r'[^\d+]', '', remainder)
    
    cfg = get_country_config(country)
    if cfg.get("strip_prefix", False):
        prefix = str(cfg.get("prefix", "")).strip()
        if prefix:
            phone_digits_only = re.sub(r'\D', '', phone)
            if phone_digits_only.startswith(prefix):
                phone = phone_digits_only[len(prefix):]

    if not phone:
        return None, None
        
    return link, phone

def get_user_record(user_id):
    u_str = str(user_id)
    if u_str not in users_db:
        users_db[u_str] = {
            "balance": 0.0,
            "total_purchased": 0,
            "total_spent": 0.0,
            "banned": False,
            "referrals": 0,
            "ref_earnings": 0.0,
            "referred_by": None,
            "deposit_history": [],
            "canceled_count": 0,
            "last_proxy_idx": -1
        }
        save_db("users", users_db)
    if "canceled_count" not in users_db[u_str]:
        users_db[u_str]["canceled_count"] = 0
    if "last_proxy_idx" not in users_db[u_str]:
        users_db[u_str]["last_proxy_idx"] = -1
    if "total_used_numbers" not in users_db[u_str]:
        users_db[u_str]["total_used_numbers"] = 0
    if "total_used_emails" not in users_db[u_str]:
        users_db[u_str]["total_used_emails"] = 0
    if "total_used_proxies" not in users_db[u_str]:
        users_db[u_str]["total_used_proxies"] = 0
    if "active_proxy" not in users_db[u_str]:
        users_db[u_str]["active_proxy"] = ""
    if "active_proxy_plan" not in users_db[u_str]:
        users_db[u_str]["active_proxy_plan"] = ""
    if "proxy_expires_at" not in users_db[u_str]:
        users_db[u_str]["proxy_expires_at"] = 0.0
    if "proxy_subscribed_at" not in users_db[u_str]:
        users_db[u_str]["proxy_subscribed_at"] = 0.0
    if "proxy_remaining_count" not in users_db[u_str]:
        users_db[u_str]["proxy_remaining_count"] = 0
    if "purchase_logs" not in users_db[u_str]:
        users_db[u_str]["purchase_logs"] = []
    if "balance_adjustments" not in users_db[u_str]:
        users_db[u_str]["balance_adjustments"] = []
    if "free_email_expires_at" not in users_db[u_str]:
        users_db[u_str]["free_email_expires_at"] = 0.0
    if "free_email_count" not in users_db[u_str]:
        users_db[u_str]["free_email_count"] = 0
    if "free_number_count" not in users_db[u_str]:
        users_db[u_str]["free_number_count"] = 0
    return users_db[u_str]

def has_active_proxy_membership(u_rec, now_ts=None):
    if now_ts is None:
        now_ts = time.time()
    exp_ts = float(u_rec.get("proxy_expires_at", 0.0) or 0.0)
    rem_cnt = int(u_rec.get("proxy_remaining_count", 0) or 0)
    return exp_ts > now_ts or rem_cnt > 0

def get_today_iran_str():
    return datetime.now(IRAN_TZ).strftime('%Y-%m-%d')

_daily_usage_cache = {"date": "", "user": {}, "total": {}}

def _sync_daily_usage_cache():
    today_str = get_today_iran_str()
    if _daily_usage_cache["date"] == today_str:
        return
    u_map = {}
    t_map = {"number": 0, "email": 0, "proxy": 0}
    for h in history_db:
        rec_date = h.get("date") or datetime.fromtimestamp(h.get("ts", 0), IRAN_TZ).strftime('%Y-%m-%d')
        if rec_date == today_str:
            uid_s = str(h.get("user_id"))
            itype = h.get("type", "")
            u_map[(uid_s, itype)] = u_map.get((uid_s, itype), 0) + 1
            t_map[itype] = t_map.get(itype, 0) + 1
    _daily_usage_cache["date"] = today_str
    _daily_usage_cache["user"] = u_map
    _daily_usage_cache["total"] = t_map

def get_today_usage(user_id, item_type):
    _sync_daily_usage_cache()
    return _daily_usage_cache["user"].get((str(user_id), item_type), 0)

def get_total_today_usage_by_type(item_type):
    _sync_daily_usage_cache()
    return _daily_usage_cache["total"].get(item_type, 0)

async def log_usage_action(user_id, item_type, detail="", price=0.0, extra=None):
    global history_db
    u_rec = get_user_record(user_id)
    now_ts = time.time()
    iran_dt = datetime.fromtimestamp(now_ts, IRAN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    if item_type == "number":
        u_rec["total_used_numbers"] = u_rec.get("total_used_numbers", 0) + 1
    elif item_type == "email":
        u_rec["total_used_emails"] = u_rec.get("total_used_emails", 0) + 1
    elif item_type == "proxy":
        u_rec["total_used_proxies"] = u_rec.get("total_used_proxies", 0) + 1

    purchase_entry = {
        "type": item_type,
        "detail": str(detail),
        "price": round(float(price or 0.0), 4),
        "ts": now_ts,
        "date_iran": iran_dt
    }
    if extra and isinstance(extra, dict):
        purchase_entry.update(extra)
    u_rec.setdefault("purchase_logs", []).append(purchase_entry)
    await save_db_async("users", users_db)

    today_str = get_today_iran_str()
    _sync_daily_usage_cache()
    _daily_usage_cache["user"][(str(user_id), item_type)] = _daily_usage_cache["user"].get((str(user_id), item_type), 0) + 1
    _daily_usage_cache["total"][item_type] = _daily_usage_cache["total"].get(item_type, 0) + 1

    hist_entry = {
        "user_id": int(user_id),
        "type": item_type,
        "detail": str(detail),
        "price": round(float(price or 0.0), 4),
        "ts": now_ts,
        "date": today_str,
        "date_iran": iran_dt
    }
    if extra and isinstance(extra, dict):
        hist_entry.update(extra)
    history_db.append(hist_entry)
    await save_db_async("history", history_db)

# ==========================================
# Nightly Report — Only 24h cycle counts (resets at 12:00 AM Iran Time)
# ==========================================
def get_daily_stats():
    if "daily_stats" not in config_db:
        config_db["daily_stats"] = {
            "since_ts": time.time(),
            "last_sent_date": ""
        }
    for ck in get_all_country_keys():
        config_db["daily_stats"].setdefault(ck, {"assigned": 0, "nocode": 0})
    save_db("config", config_db)
    return config_db["daily_stats"]

def reset_daily_stats(sent_date_str=""):
    st = {
        "since_ts": time.time(),
        "last_sent_date": sent_date_str
    }
    for ck in get_all_country_keys():
        st[ck] = {"assigned": 0, "nocode": 0}
    config_db["daily_stats"] = st
    save_db("config", config_db)

def build_nightly_report():
    """Nightly report based only on current 24h cycle (resets to 0 after 12:00 AM report)"""
    d_stats = get_daily_stats()
    since_ts = d_stats.get("since_ts", 0)
    
    iran_tz = timezone(timedelta(hours=3, minutes=30))
    now_str = datetime.now(iran_tz).strftime("%Y-%m-%d %H:%M")
    
    lines = [f"🌙 **Nightly 24-Hour Report — {now_str} (Iran Time)**", "━━━━━━━━━━━━━━━━━━"]
    
    total_otp = 0
    total_assigned = 0
    total_nocode = 0
    
    for country in get_all_country_keys():
        flag = get_country_config(country).get("label", country)
        
        otp_items = [
            n for n in data.get(country, [])
            if n.get("status") == "used"
            and n.get("has_code", False)
            and n.get("code_received_at", 0) >= since_ts
        ]
        
        c_stats = d_stats.get(country, {"assigned": 0, "nocode": 0})
        assigned_count = max(c_stats.get("assigned", 0), len(otp_items))
        nocode_count = c_stats.get("nocode", 0)
        
        count = len(otp_items)
        total_otp += count
        total_assigned += assigned_count
        total_nocode += nocode_count
        
        lines.append(f"{flag} **{country}:**")
        lines.append(f"   ├ ✅ OTP Received: `{count}`")
        lines.append(f"   ├ 📱 Assigned: `{assigned_count}`")
        lines.append(f"   └ ⏳ No OTP (Refunded/Canceled): `{nocode_count}`")
        lines.append("")
        
        if otp_items:
            lines.append(f"   📋 **{country} Details (OTP Received):**")
            for n in otp_items[-20:]:
                t = datetime.fromtimestamp(n["code_received_at"], iran_tz).strftime("%H:%M")
                lines.append(f"   • `{n['number']}` — {t}")
            lines.append("")
    
    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append(f"📈 **24-Hour Total:**")
    lines.append(f"   ├ 🔢 Total OTP Received: `{total_otp}`")
    lines.append(f"   ├ 📱 Total Assigned: `{total_assigned}`")
    lines.append(f"   └ ⏳ Total No OTP: `{total_nocode}`")
    
    return "\n".join(lines)

async def nightly_report_worker(application: Application):
    """Checks every 20 seconds so 12:00 AM Iran Time is never missed, sends report, and resets stats to 0"""
    iran_tz = timezone(timedelta(hours=3, minutes=30))
    while True:
        try:
            now = datetime.now(iran_tz)
            today_str = now.strftime("%Y-%m-%d")
            d_stats = get_daily_stats()
            
            if now.hour == 0 and now.minute < 5 and d_stats.get("last_sent_date") != today_str:
                report = build_nightly_report()
                await send_long_markdown(application.bot, report, chat_id=ADMIN_ID)
                reset_daily_stats(sent_date_str=today_str)
                await save_db_async("config", config_db)
                logging.info(f"✅ Nightly report sent and daily stats reset for {today_str}")
        except Exception as e:
            logging.error(f"Nightly report error: {e}")
        await asyncio.sleep(20)

# ==========================================
# Full User Report
# ==========================================
def build_user_report():
    """Full activity report of all users"""
    iran_tz = timezone(timedelta(hours=3, minutes=30))
    now_str = datetime.now(iran_tz).strftime("%Y-%m-%d %H:%M")
    
    lines = [f"👥 **Full User Report — {now_str} (Iran Time)**", "━━━━━━━━━━━━━━━━━━"]
    
    if not users_db:
        lines.append("❌ No users registered yet.")
        return "\n".join(lines)
    
    for uid, u in users_db.items():
        per_c = {}
        any_used = False
        for country in get_all_country_keys():
            used_c = otp_c = nocode_c = 0
            for n in data.get(country, []):
                if n.get("user_id") == int(uid) and n.get("status") == "used":
                    used_c += 1
                    any_used = True
                    if n.get("has_code"):
                        otp_c += 1
                    else:
                        nocode_c += 1
            per_c[country] = (used_c, otp_c, nocode_c)
        
        canceled = u.get("canceled_count", 0)
        bal = u.get("balance", 0.0)
        
        if not any_used and canceled == 0 and bal == 0.0:
            continue
        
        lines.append(f"🆔 **User ID:** `{uid}`")
        lines.append(f"   ├ 💰 Balance: `${bal:.3f}`")
        for country in get_all_country_keys():
            used_c, otp_c, nocode_c = per_c[country]
            lbl = get_country_config(country).get("label", country)
            lines.append(f"   ├ {lbl} → Purchased: `{used_c}` | OTP: `{otp_c}` | No OTP: `{nocode_c}`")
        lines.append(f"   └ ❌ Canceled: `{canceled}`")
        lines.append("")
    
    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append(f"📊 **Total Active Users:** `{len(users_db)}`")
    return "\n".join(lines)

# ==========================================
# Background Auto-Refund Worker (10-minute timeout)
# ==========================================
async def auto_refund_worker(application: Application):
    while True:
        await asyncio.sleep(15)
        try:
            current_time = time.time()
            updated = False
            for country in get_all_country_keys():
                for item in data.get(country, []):
                    if item.get("status") == "used" and not item.get("has_code", False):
                        assigned_time = item.get("assigned_at", 0)
                        if assigned_time > 0 and (current_time - assigned_time) >= 600: # 10 Mins
                            user_id = item.get("user_id")
                            if user_id:
                                u_rec = get_user_record(user_id)
                                refund_amount = item.get("paid_price", get_country_effective_price(country))
                                if item.get("used_free_credit", False):
                                    u_rec["free_number_count"] = int(u_rec.get("free_number_count", 0) or 0) + 1
                                else:
                                    u_rec["balance"] = round(u_rec.get("balance", 0.0) + refund_amount, 4)
                                
                                num_str = str(item.get("number", ""))
                                if num_str:
                                    used_numbers_set.add(num_str)
                                    if num_str not in data["used_numbers"]:
                                        data["used_numbers"].append(num_str)
                                data.setdefault("canceled", []).append({
                                    "country": country,
                                    "number": num_str,
                                    "link": item.get("link", ""),
                                    "user_id": user_id,
                                    "reason": "auto_refund_10m",
                                    "ts": current_time
                                })
                                item["status"] = "nocode"
                                item["cancel_reason"] = "auto_refund_10m"
                                item["assigned_at"] = 0
                                d_st = get_daily_stats()
                                d_st[country]["nocode"] = d_st[country].get("nocode", 0) + 1
                                updated = True

                                ref_detail = "🎁 `1 Free Number` credit has been restored to your account." if item.get("used_free_credit", False) else f"`${refund_amount:.3f} USD` has been refunded to your balance."
                                refund_text = (
                                    f"⏰ **Automatic Refund (10-Min Timeout)**\n\n"
                                    f"No OTP was received within 10 minutes for your {country} number. "
                                    f"{ref_detail}"
                                )
                                buy_again_markup = build_country_selection_markup()
                                chat_id = item.get("chat_id") or int(user_id)
                                message_id = item.get("message_id")

                                edited = False
                                if message_id:
                                    try:
                                        await application.bot.edit_message_text(
                                            chat_id=int(chat_id),
                                            message_id=int(message_id),
                                            text=refund_text,
                                            parse_mode="Markdown",
                                            reply_markup=buy_again_markup
                                        )
                                        edited = True
                                    except BadRequest as e:
                                        if "message is not modified" in str(e).lower():
                                            edited = True
                                    except Exception:
                                        pass

                                if not edited:
                                    try:
                                        await application.bot.send_message(
                                            chat_id=int(user_id),
                                            text=refund_text,
                                            parse_mode="Markdown",
                                            reply_markup=buy_again_markup
                                        )
                                    except Exception:
                                        pass
            if updated:
                await save_db_async("config", config_db)
                await save_db_async("users", users_db)
                await save_db_async("data", data)
        except Exception as e:
            logging.error(f"Error in auto_refund_worker: {e}")

# ==========================================
# Reply Keyboards
# ==========================================
def get_main_keyboard(user_id):
    keys = [
        ["⚡ Buy Number", "📧 Buy Email"],
        ["🌐 Buy Proxy", "💼 Deposit"],
        ["🎁 Refer & Earn", "👀 Support"],
        ["🆔 Profile"]
    ]
    if user_id == ADMIN_ID:
        keys.append(["⚙️ Admin Panel"])
    return ReplyKeyboardMarkup(keys, resize_keyboard=True)

def get_admin_keyboard():
    return ReplyKeyboardMarkup([
        ["➕ Add Numbers", "💰 Manage Balance"],
        ["💵 Set Prices", "🏷 Manage Discounts"],
        ["🏦 Set USDT Wallet", "🌐 Proxy & Email Settings"],
        ["📊 Statistics", "👥 User Report"],
        ["🗑 Delete", "📥 Export"],
        ["📢 Broadcast", "⚙️ System Toggle"],
        ["📁 Send Database", "🔙 User Menu"]
    ], resize_keyboard=True)

def get_services_keyboard():
    return ReplyKeyboardMarkup([
        ["🌐 Proxy Settings", "📧 Email Settings"],
        ["🔙 Back to Admin"]
    ], resize_keyboard=True)

def get_email_admin_keyboard(current_server="mail_tm"):
    s1 = "✅ Venus Server 1 (Active)" if str(current_server) == "1" else "1️⃣ Venus Server 1"
    s2 = "✅ Venus Server 2 (Active)" if str(current_server) == "2" else "2️⃣ Venus Server 2"
    s3 = "✅ Mail.tm Server (Active)" if str(current_server) == "mail_tm" else "🌐 Mail.tm Server"
    return ReplyKeyboardMarkup([
        [s1, s2],
        [s3],
        ["🔑 Set Venus API Key", "🔗 Set Venus API URL"],
        ["🔙 Back to Admin"]
    ], resize_keyboard=True)

def get_proxy_admin_keyboard():
    return ReplyKeyboardMarkup([
        ["➕ Add Proxy", "🗑 Delete All Proxies"],
        ["📋 View Proxies", "🔑 Set Proxy Token"],
        ["⚡ Set Proxy API URL", "🔙 Back to Admin"]
    ], resize_keyboard=True)

def get_country_upload_keyboard():
    rows = []
    row = []
    for c_key in get_all_country_keys():
        cfg = get_country_config(c_key)
        row.append(cfg.get("upload_label", f"{c_key} (Upload)"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append(["🔙 Back to Admin"])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

def get_price_country_keyboard():
    prices = config_db.get("prices", {"USA": 0.175, "China": 0.195, "Canada": 0.175, "MailTM": 0.01, "Proxy": 5.0})
    p_prices = config_db.get("proxy_prices", DEFAULT_PROXY_PRICES)
    rows = []
    row = []
    for c_key in get_all_country_keys():
        cfg = get_country_config(c_key)
        p_val = prices.get(c_key, 0.175)
        row.append(f"💵 {cfg.get('label', c_key)} (${p_val:.3f})")
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([f"📧 Email (${prices.get('MailTM', 0.01):.3f})"])
    rows.append([
        f"🌐 Proxy 5D (${float(p_prices.get('daily_5', 5.0)):.2f})",
        f"🌐 Proxy 15D (${float(p_prices.get('daily_15', 13.5)):.2f})"
    ])
    rows.append([
        f"🌐 Proxy 30D (${float(p_prices.get('daily_30', 24.0)):.2f})",
        f"🌐 Proxy 500x (${float(p_prices.get('count_500', 5.0)):.2f})"
    ])
    rows.append([
        f"🌐 Proxy 1000x (${float(p_prices.get('count_1000', 9.0)):.2f})",
        f"🌐 Proxy 2000x (${float(p_prices.get('count_2000', 16.0)):.2f})"
    ])
    rows.append(["➕ Add Number Menu", "🗑 Delete Number Menu"])
    rows.append(["💲 Set Base Costs", "📈 Profit Statistics"])
    rows.append(["🔙 Back to Admin"])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

def get_discount_menu_keyboard():
    rows = [
        ["🎁 User Perks / Free Quota", "📋 View User Perks"],
        ["🏷 All Numbers Discount", "🏷 Email Discount"],
        ["🏷 All Proxies Discount", "🗑 Clear All Discounts"]
    ]
    row = []
    for c_key in get_all_country_keys():
        cfg = get_country_config(c_key)
        pct = get_discount_percent(f"country_{c_key}")
        row.append(f"🏷 {cfg.get('label', c_key)} ({pct:g}%)")
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([
        f"🏷 Proxy 5D ({get_discount_percent('proxy_daily_5'):g}%)",
        f"🏷 Proxy 15D ({get_discount_percent('proxy_daily_15'):g}%)"
    ])
    rows.append([
        f"🏷 Proxy 30D ({get_discount_percent('proxy_daily_30'):g}%)",
        f"🏷 Proxy 500x ({get_discount_percent('proxy_count_500'):g}%)"
    ])
    rows.append([
        f"🏷 Proxy 1000x ({get_discount_percent('proxy_count_1000'):g}%)",
        f"🏷 Proxy 2000x ({get_discount_percent('proxy_count_2000'):g}%)"
    ])
    rows.append(["🔙 Back to Admin"])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

def get_prefix_choice_keyboard():
    return ReplyKeyboardMarkup([
        ["✂️ Strip Prefix", "📌 Keep Prefix"],
        ["🔙 Back to Admin"]
    ], resize_keyboard=True)

def get_delete_keyboard():
    return ReplyKeyboardMarkup([
        ["♻️ Delete Used (OTP Received)", "🗑 Delete All Numbers"],
        ["🔙 Back to Admin"]
    ], resize_keyboard=True)

def get_export_keyboard():
    return ReplyKeyboardMarkup([
        ["📦 Unreceived Numbers", "❌ Canceled & No OTP"],
        ["✅ OTP Received", "🔙 Back to Admin"]
    ], resize_keyboard=True)

def get_target_keyboard():
    return ReplyKeyboardMarkup([
        ["🌐 All Users", "👤 Specific User"],
        ["🔙 Back to Admin"]
    ], resize_keyboard=True)

def get_cancel_admin_keyboard():
    return ReplyKeyboardMarkup([["🔙 Back to Admin"]], resize_keyboard=True)

def get_cancel_user_keyboard():
    return ReplyKeyboardMarkup([["❌ Cancel"]], resize_keyboard=True)

# ==========================================
# Inline Keyboard Builders
# ==========================================
def build_country_selection_markup():
    buttons = []
    for c_key in get_all_country_keys():
        free_cnt = len([n for n in data.get(c_key, []) if n.get("status") == "free" and str(n.get("number", "")) not in used_numbers_set])
        if free_cnt > 0:
            cfg = get_country_config(c_key)
            raw_btn = cfg.get('btn_text', cfg.get('label', c_key))
            pref = re.sub(r'\D', '', str(cfg.get('prefix', '')))
            if pref and f"+{pref}" not in raw_btn:
                raw_btn = f"{cfg.get('label', c_key)} +{pref}"
            base_p = float(config_db.get("prices", {}).get(c_key, 0.175))
            eff_p = get_country_effective_price(c_key)
            disc_pct = get_discount_percent(f"country_{c_key}")
            if disc_pct > 0 and eff_p < base_p:
                btn_label = f"{raw_btn} USD {eff_p:.3f} (-{disc_pct:g}%)"
            else:
                btn_label = f"{raw_btn} USD {eff_p:.3f}"
            buttons.append([InlineKeyboardButton(btn_label, callback_data=f"buy_country_{c_key}")])
    if not buttons:
        return None
    return InlineKeyboardMarkup(buttons)

def build_proxy_main_inline_markup():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📅 Daily", callback_data="proxy_cat_daily"),
            InlineKeyboardButton("🔢 Quantity", callback_data="proxy_cat_count")
        ]
    ])

def build_proxy_daily_inline_markup():
    rows = []
    for plan_key, label_prefix in [
        ("daily_5", "📅 5 Days"),
        ("daily_15", "📅 15 Days"),
        ("daily_30", "📅 30 Days")
    ]:
        base_p = float(config_db.get("proxy_prices", {}).get(plan_key, DEFAULT_PROXY_PRICES[plan_key]))
        eff_p = get_proxy_plan_effective_price(plan_key)
        disc_pct = get_discount_percent(f"proxy_{plan_key}")
        if disc_pct > 0 and eff_p < base_p:
            btn_text = f"{label_prefix} — ${eff_p:g} (-{disc_pct:g}%)"
        else:
            btn_text = f"{label_prefix} — ${eff_p:g}"
        rows.append([InlineKeyboardButton(btn_text, callback_data=f"buy_proxy_plan_{plan_key}")])
    rows.append([InlineKeyboardButton("🔙 Back", callback_data="proxy_cat_back")])
    return InlineKeyboardMarkup(rows)

def build_proxy_count_inline_markup():
    rows = []
    for plan_key, label_prefix in [
        ("count_500", "🔢 500 Proxies"),
        ("count_1000", "🔢 1000 Proxies"),
        ("count_2000", "🔢 2000 Proxies")
    ]:
        base_p = float(config_db.get("proxy_prices", {}).get(plan_key, DEFAULT_PROXY_PRICES[plan_key]))
        eff_p = get_proxy_plan_effective_price(plan_key)
        disc_pct = get_discount_percent(f"proxy_{plan_key}")
        if disc_pct > 0 and eff_p < base_p:
            btn_text = f"{label_prefix} — ${eff_p:g} (-{disc_pct:g}%)"
        else:
            btn_text = f"{label_prefix} — ${eff_p:g}"
        rows.append([InlineKeyboardButton(btn_text, callback_data=f"buy_proxy_plan_{plan_key}")])
    rows.append([InlineKeyboardButton("🔙 Back", callback_data="proxy_cat_back")])
    return InlineKeyboardMarkup(rows)

# ==========================================
# Command & Text Message Handlers
# ==========================================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.message.from_user
    user_id = user.id
    u_rec = get_user_record(user_id)
    admin_states.pop(user_id, None)
    user_deposit_amounts.pop(user_id, None)

    if user_id != ADMIN_ID:
        if not config_db.get("active", True):
            await update.message.reply_text("🔴 The bot is currently under maintenance. Please try again later.")
            return
        if u_rec.get("banned", False):
            await update.message.reply_text("⛔ You have been banned from using this bot.")
            return

    if len(context.args) > 0 and u_rec.get("referred_by") is None and u_rec.get("total_purchased", 0) == 0 and len(u_rec.get("deposit_history", [])) == 0:
        referrer_id = str(context.args[0]).strip()
        if referrer_id.isdigit() and referrer_id != str(user_id) and referrer_id in users_db:
            u_rec["referred_by"] = referrer_id
            users_db[referrer_id]["referrals"] = users_db[referrer_id].get("referrals", 0) + 1
            await save_db_async("users", users_db)

    welcome_text = (
        f"👋 **Welcome, {user.first_name}!**\n\n"
        f"⚡ Instant Virtual Numbers, Temp Emails & Automated OTP Delivery.\n"
        f"Select an option from the menu below:"
    )
    await update.message.reply_text(welcome_text, parse_mode="Markdown", reply_markup=get_main_keyboard(user_id))

async def send_export_file(update, export_lines, filename="export.txt"):
    if not export_lines:
        await update.message.reply_text("❌ No records found matching your criteria.", reply_markup=get_admin_keyboard())
        return
    
    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(export_lines))
        
    with open(filename, "rb") as f:
        await update.message.reply_document(
            document=f,
            filename=filename,
            caption=f"📥 **Exported Numbers**\n\nTotal Count: `{len(export_lines)}`",
            parse_mode="Markdown",
            reply_markup=get_admin_keyboard()
        )
    if os.path.exists(filename):
        os.remove(filename)

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    user_id = update.message.from_user.id
    u_rec = get_user_record(user_id)

    state = admin_states.get(user_id)

    is_deposit_step = state in ["WAITING_DEPOSIT_AMOUNT", "WAITING_DEPOSIT_HASH"]

    if user_id != ADMIN_ID and not is_deposit_step:
        if not config_db.get("active", True):
            await update.message.reply_text("🔴 The bot is currently under maintenance.")
            return
        if u_rec.get("banned", False):
            await update.message.reply_text("⛔ You are banned from using this bot.")
            return

    if text == "❌ Cancel":
        admin_states.pop(user_id, None)
        user_deposit_amounts.pop(user_id, None)
        pending_new_country.pop(user_id, None)
        await update.message.reply_text("❌ Process canceled.", reply_markup=get_main_keyboard(user_id))
        return

    if text == "🔙 User Menu":
        admin_states.pop(user_id, None)
        await update.message.reply_text("🏠 Switched to User Menu:", reply_markup=get_main_keyboard(user_id))
        return
    elif text == "🔙 Back to Admin" and user_id == ADMIN_ID:
        admin_states.pop(user_id, None)
        pending_new_country.pop(user_id, None)
        await update.message.reply_text("⚙️ Admin Panel:", reply_markup=get_admin_keyboard())
        return

    # ==========================================
    # Buy Email Flow (Venus Server 1, Venus Server 2 & Mail.tm)
    # ==========================================
    if text in ["📧 Buy Email", "📧 Mail.tm Email"]:
        now_ts = time.time()
        has_free_email_days = float(u_rec.get("free_email_expires_at", 0.0) or 0.0) > now_ts
        free_email_credits = int(u_rec.get("free_email_count", 0) or 0)
        using_free_email_quota = False

        if has_free_email_days:
            price = 0.0
        elif free_email_credits > 0:
            price = 0.0
            using_free_email_quota = True
        else:
            price = get_email_effective_price()

        if price > 0 and u_rec.get("balance", 0.0) < price:
            await update.message.reply_text(
                f"❌ **Insufficient Balance!**\n\n"
                f"💵 **Email Price:** `${price:.3f} USD`\n"
                f"💰 **Your Balance:** `${u_rec.get('balance', 0.0):.3f} USD`\n\n"
                f"Please top up your account via **💼 Deposit**.",
                parse_mode="Markdown"
            )
            return

        email_server = str(config_db.get("email_server", "mail_tm"))

        if email_server == "mail_tm":
            email_addr, mail_token = None, None
            if mail_tm_pool:
                item = mail_tm_pool.pop(0)
                email_addr, mail_token = item["address"], item["token"]
            else:
                wait_msg = await update.message.reply_text("⏳ Generating fresh email address...")
                email_addr, mail_token = await create_mail_tm_account()
                try:
                    await wait_msg.delete()
                except Exception:
                    pass

            if email_addr and mail_token:
                if using_free_email_quota:
                    u_rec["free_email_count"] = max(0, int(u_rec.get("free_email_count", 0)) - 1)
                u_rec["balance"] = round(u_rec.get("balance", 0.0) - price, 4)
                u_rec["total_purchased"] = u_rec.get("total_purchased", 0) + 1
                u_rec["total_spent"] = round(u_rec.get("total_spent", 0.0) + price, 4)
                await log_usage_action(user_id, "email", detail=email_addr, price=price, extra={"server": email_server, "free_perk": price == 0.0})

                req_key = f"mtm_{int(time.time())}_{random.randint(1000, 9999)}"
                mail_tokens_db[req_key] = {
                    "token": mail_token,
                    "email": email_addr,
                    "user_id": user_id,
                    "attempts": 0,
                    "price": price,
                    "codes": []
                }
                await save_db_async("mail_tokens", mail_tokens_db)

                msg = (
                    f"📧 **Temporary Email Assigned**\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"✉️ **Email:** `{email_addr}`\n"
                    f"💵 **Price:** `${price:.3f} USD`\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"💡 *Tap the email above to copy, request your verification code, then press* **Get Code** *below (up to 2 codes per email).*"
                )
                markup = InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Get Code", callback_data=f"mtm_code_{req_key}")]
                ])
                await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=markup)
            else:
                await update.message.reply_text("❌ Failed to generate an email address right now. No balance was deducted. Please try again.")
            return

        # Venus Server 1 or Venus Server 2
        api_key = config_db.get("email_token", DEFAULT_VENUS_API_KEY)
        base_url = config_db.get("email_api_url", DEFAULT_VENUS_BASE_URL)
        if not base_url.endswith("/"):
            base_url += "/"

        url = f"{base_url}getEmail/?key={api_key}&server={email_server}"
        wait_msg = await update.message.reply_text("⏳ Generating fresh email address...")

        try:
            response = await http_request_with_retry("GET", url, retries=2, timeout=12.0)
            try:
                res = response.json()
            except Exception:
                res = response.text
        except Exception:
            try:
                await wait_msg.delete()
            except Exception:
                pass
            await update.message.reply_text("❌ Failed to generate an email address right now. No balance was deducted. Please try again.")
            return

        try:
            await wait_msg.delete()
        except Exception:
            pass

        email_addr = None
        req_id = None
        if isinstance(res, dict):
            email_addr = res.get("email")
            req_id = res.get("requestID") or res.get("id") or res.get("request_id")

        if email_addr and req_id:
            if using_free_email_quota:
                u_rec["free_email_count"] = max(0, int(u_rec.get("free_email_count", 0)) - 1)
            u_rec["balance"] = round(u_rec.get("balance", 0.0) - price, 4)
            u_rec["total_purchased"] = u_rec.get("total_purchased", 0) + 1
            u_rec["total_spent"] = round(u_rec.get("total_spent", 0.0) + price, 4)
            await log_usage_action(user_id, "email", detail=email_addr, price=price, extra={"server": email_server, "free_perk": price == 0.0})

            req_id_str = str(req_id)
            mail_tokens_db[f"venus_{req_id_str}"] = {
                "provider": "venus",
                "server": email_server,
                "request_id": req_id_str,
                "email": email_addr,
                "user_id": user_id,
                "attempts": 0,
                "price": price,
                "codes": []
            }
            await save_db_async("mail_tokens", mail_tokens_db)

            msg = (
                f"📧 **Temporary Email Assigned**\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"✉️ **Email:** `{email_addr}`\n"
                f"💵 **Price:** `${price:.3f} USD`\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"💡 *Tap the email above to copy, request your verification code, then press* **Get Code** *below (up to 2 codes per email).*"
            )
            markup = InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Get Code", callback_data=f"get_code_venus_{req_id_str}")]
            ])
            await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=markup)
        else:
            await update.message.reply_text("❌ Failed to generate an email address right now. No balance was deducted. Please try again.")
        return

    # ==========================================
    # Buy Proxy Flow (Daily & Quantity Inline Menus)
    # ==========================================
    if text == "🌐 Buy Proxy":
        proxy_list = proxies_db.get("proxies", [])
        if not proxy_list:
            await update.message.reply_text(
                "❌ **Out of Stock!**\n\nNo proxies are currently available. Please check back later.",
                parse_mode="Markdown"
            )
            return

        proxy_intro = (
            f"🌐 **High-Speed Dedicated Proxy Store**\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🚀 *Fast, private, and reliable proxies delivered automatically with your numbers.*\n"
            f"⚡ *Choose between time-based* **Daily** *plans or usage-based* **Quantity** *packages below:*"
        )
        await update.message.reply_text(
            proxy_intro,
            parse_mode="Markdown",
            reply_markup=build_proxy_main_inline_markup()
        )
        return

    # ==========================================
    # Deposit Flow
    # ==========================================
    if text == "💼 Deposit":
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("🟢 BEP20 (USDT)", callback_data="deposit_bep20")]
        ])
        await update.message.reply_text("💰 Choose a deposit method:", reply_markup=markup)
        return

    if state == "WAITING_DEPOSIT_AMOUNT":
        try:
            amount = float(text.strip())
            if amount <= 0:
                raise ValueError
            
            user_deposit_amounts[user_id] = round(amount, 4)
            admin_states[user_id] = "WAITING_DEPOSIT_HASH"
            
            msg = "💯 Now enter your Order ID / Transaction Hash (TxID):"
            markup = InlineKeyboardMarkup([
                [InlineKeyboardButton("❌ Cancel", callback_data="cancel_deposit_inline")]
            ])
            await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=markup)
        except ValueError:
            await update.message.reply_text("❌ Invalid amount! Please enter a valid positive number in USD (e.g., `10`).", parse_mode="Markdown")
        return

    if state == "WAITING_DEPOSIT_HASH":
        tx_hash = text.strip()
        if len(tx_hash) < 10:
            await update.message.reply_text("❌ Invalid Transaction Hash! Please send a valid TxID.")
            return

        amount = user_deposit_amounts.pop(user_id, 0.0)
        admin_states.pop(user_id, None)
        
        user_obj = update.message.from_user
        username_str = f"@{user_obj.username}" if user_obj.username else "No Username"
        
        admin_invoice = (
            f"🔔 **NEW DEPOSIT REQUEST**\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 **User:** {user_obj.first_name} ({username_str})\n"
            f"🆔 **User ID:** `{user_id}`\n"
            f"💵 **Amount:** `${amount:.3f} USD (USDT BEP20)`\n"
            f"🔗 **Transaction Hash (TxID):**\n`{tx_hash}`\n"
            f"━━━━━━━━━━━━━━━━━━━━"
        )
        
        admin_markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Confirm & Add Balance", callback_data=f"dep_approve_{user_id}_{amount}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"dep_reject_{user_id}_{amount}")
            ]
        ])
        
        inv_record = {
            "invoice_id": f"INV_{int(time.time() * 1000)}_{user_id}",
            "user_id": int(user_id),
            "username": username_str,
            "first_name": user_obj.first_name,
            "amount": float(amount),
            "tx_hash": tx_hash,
            "status": "pending",
            "created_at": time.time(),
            "created_iran": datetime.now(IRAN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        }
        invoices_db.append(inv_record)
        u_rec.setdefault("deposit_history", []).append({
            "invoice_id": inv_record["invoice_id"],
            "amount": float(amount),
            "tx_hash": tx_hash,
            "status": "pending",
            "date": inv_record["created_iran"]
        })
        await save_db_async("invoices", invoices_db)
        await save_db_async("users", users_db)

        invoice_sent = False
        try:
            await context.bot.send_message(
                chat_id=ADMIN_ID,
                text=admin_invoice,
                parse_mode="Markdown",
                reply_markup=admin_markup
            )
            invoice_sent = True
        except Exception as e:
            logging.error(f"Failed to send deposit invoice to admin: {e}")
            await update.message.reply_text(
                f"⚠️ **System Error:**\nCould not forward your invoice to the admin.\n"
                f"Error: `{str(e)}`\n\nPlease contact support directly.",
                parse_mode="Markdown"
            )
            return

        if invoice_sent:
            await update.message.reply_text(
                "⏳ **Transaction Submitted!**\n\n"
                "Your payment invoice and transaction hash have been sent to the admin for verification. "
                "You will be notified as soon as it is approved.",
                parse_mode="Markdown",
                reply_markup=get_main_keyboard(user_id)
            )
        return

    # ==========================================
    # Profile, Referral & Support
    # ==========================================
    if text == "🆔 Profile":
        bal = u_rec.get("balance", 0.0)
        purchased = u_rec.get("total_purchased", 0)
        spent = u_rec.get("total_spent", 0.0)
        refs = u_rec.get("referrals", 0)
        ref_earn = u_rec.get("ref_earnings", 0.0)
        
        today_nums = get_today_usage(user_id, "number")
        today_emails = get_today_usage(user_id, "email")
        today_proxies = get_today_usage(user_id, "proxy")
        now_ts = time.time()
        perk_lines = []
        free_nums = int(u_rec.get("free_number_count", 0) or 0)
        free_em_cnt = int(u_rec.get("free_email_count", 0) or 0)
        free_em_exp = float(u_rec.get("free_email_expires_at", 0.0) or 0.0)
        prox_exp = float(u_rec.get("proxy_expires_at", 0.0) or 0.0)
        prox_cnt = int(u_rec.get("proxy_remaining_count", 0) or 0)
        if free_nums > 0:
            perk_lines.append(f"   ├ 📱 Free Numbers: `{free_nums}`")
        if free_em_exp > now_ts:
            rem_em_h = round((free_em_exp - now_ts) / 3600, 1)
            perk_lines.append(f"   ├ 📧 Free Email Time: `{rem_em_h}h` left")
        if free_em_cnt > 0:
            perk_lines.append(f"   ├ 📧 Free Emails: `{free_em_cnt}`")
        if prox_exp > now_ts:
            rem_pr_d = round((prox_exp - now_ts) / 86400, 1)
            perk_lines.append(f"   ├ 🌐 Proxy Days: `{rem_pr_d}d` left")
        if prox_cnt > 0:
            perk_lines.append(f"   ├ 🌐 Proxy Quota: `{prox_cnt}` left")
        perks_block = ""
        if perk_lines:
            perk_lines[-1] = perk_lines[-1].replace("├", "└", 1)
            perks_block = "\n🎁 **Active Perks & Quotas:**\n" + "\n".join(perk_lines)

        profile_msg = (
            f"🎉 **Your Profile**\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"🆔 **User ID:** `{user_id}`\n"
            f"📩 **Name:** {update.message.from_user.first_name}\n"
            f"💰 **Balance:** {bal:.3f} USDT\n"
            f"👑 **Total Purchased:** {purchased} items\n"
            f"💵 **Total Spent:** {spent:.3f} USDT\n"
            f"📅 **Today's Usage (Iran Time):**\n"
            f"   ├ 📱 Numbers: `{today_nums}`\n"
            f"   ├ 📧 Emails: `{today_emails}`\n"
            f"   └ 🌐 Proxies: `{today_proxies}`\n"
            f"📊 **Referrals:** {refs} ({ref_earn:.3f} USDT earned)"
            f"{perks_block}"
        )
        
        profile_markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("🏅 My Referrals", callback_data="my_referrals"), 
             InlineKeyboardButton("💳 My Orders", callback_data="my_orders")]
        ])
        await update.message.reply_text(profile_msg, parse_mode="Markdown", reply_markup=profile_markup)
        return

    if text == "👀 Support":
        support_text = (
            "🌟 **Support & Refund Policy**\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "🚨 • Fresh Link numbers have no auto refunds.\n"
            "• Panel numbers can be canceled after 5 mins and auto-refund after **10 mins** if no OTP arrives.\n\n"
            "For any issue, please message our Admin directly:"
        )
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("🗣 Contact Admin Support", url=f"https://t.me/{SUPPORT_USERNAME.replace('@', '')}")]
        ])
        await update.message.reply_text(support_text, parse_mode="Markdown", reply_markup=markup)
        return

    if text == "🎁 Refer & Earn":
        bot_username = context.bot.username
        ref_link = f"https://t.me/{bot_username}?start={user_id}"
        refs = u_rec.get("referrals", 0)
        ref_earn = u_rec.get("ref_earnings", 0.0)
        
        ref_msg = (
            "📊 **Refer & Earn Program**\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Invite friends using your referral link and earn **3% Commission** on every deposit they make!\n\n"
            f"🎉 **Total Referrals:** {refs}\n"
            f"💰 **Referral Earnings:** {ref_earn:.3f} USDT\n\n"
            f"🔗 **Your Referral Link (Tap to copy):**\n`{ref_link}`"
        )
        
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("📩 Share Referral Link", url=f"https://t.me/share/url?url={ref_link}&text=Join%20and%20earn!")]
        ])
        await update.message.reply_text(ref_msg, parse_mode="Markdown", reply_markup=markup)
        return

    if text == "⚡ Buy Number":
        markup = build_country_selection_markup()
        if not markup:
            await update.message.reply_text("❌ **Out of Stock!**\nNo numbers are currently available. Please check back later.", parse_mode="Markdown")
            return
        await update.message.reply_text("🌍 **Select a country:**", parse_mode="Markdown", reply_markup=markup)
        return

    # ==========================================
    # Admin Panel Section
    # ==========================================
    if user_id != ADMIN_ID:
        return

    if text == "⚙️ Admin Panel":
        admin_states.pop(user_id, None)
        await update.message.reply_text("⚙️ **Welcome to Admin Panel:**", parse_mode="Markdown", reply_markup=get_admin_keyboard())
        return

    if text == "🏦 Set USDT Wallet":
        current_wallet = config_db.get("usdt_bep20_address", "Not Set")
        admin_states[user_id] = "WAITING_USDT_WALLET"
        await update.message.reply_text(
            f"🏦 **USDT (BEP20) Wallet Settings**\n\n📍 **Current Address:**\n`{current_wallet}`\n\n✍️ Send the new wallet address:",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if state == "WAITING_USDT_WALLET":
        new_wallet = text.strip()
        if len(new_wallet) < 15:
            await update.message.reply_text("❌ Invalid wallet address!")
            return
        config_db["usdt_bep20_address"] = new_wallet
        await save_db_async("config", config_db)
        admin_states.pop(user_id, None)
        await update.message.reply_text(f"✅ Wallet Updated to:\n`{new_wallet}`", parse_mode="Markdown", reply_markup=get_admin_keyboard())
        return

    if text == "📁 Send Database":
        try:
            backup_filename = await asyncio.to_thread(create_backup_zip)
            if os.path.exists(backup_filename):
                with open(backup_filename, "rb") as f:
                    await update.message.reply_document(document=f, filename=backup_filename, caption="📁 Database Backup", reply_markup=get_admin_keyboard())
        except Exception as e:
            await update.message.reply_text(f"❌ Backup error: {e}")
        return

    if text == "➕ Add Numbers":
        await update.message.reply_text("📂 Select country to upload numbers:", reply_markup=get_country_upload_keyboard())
        return

    upload_ck = find_country_by_upload_text(text)
    if upload_ck:
        admin_states[user_id] = f"WAITING_FILE_{upload_ck}"
        await update.message.reply_text("📄 Please send the `.txt` file:", parse_mode="Markdown", reply_markup=get_cancel_admin_keyboard())
        return

    if text == "💰 Manage Balance":
        admin_states[user_id] = "WAITING_BAL_USER_ID"
        await update.message.reply_text("🆔 Enter the **User ID**:", parse_mode="Markdown", reply_markup=get_cancel_admin_keyboard())
        return

    if state == "WAITING_BAL_USER_ID":
        if not text.isdigit():
            await update.message.reply_text("❌ Invalid User ID.")
            return
        target_rec = get_user_record(int(text))
        admin_states[user_id] = f"WAITING_BAL_AMOUNT_{text}"
        await update.message.reply_text(
            f"👤 **User ID:** `{text}`\n"
            f"💵 **Current Balance:** `${target_rec.get('balance', 0.0):.3f} USD`\n\n"
            f"✍️ Enter the amount in USD to add or deduct:\n"
            f"• Example `5` to **add** `$5.00 USD`\n"
            f"• Example `-4` to **deduct** `$4.00 USD`",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if state and state.startswith("WAITING_BAL_AMOUNT_"):
        target_id = state.split("_")[-1]
        try:
            amount = float(text.strip())
            if amount == 0:
                await update.message.reply_text("❌ Amount cannot be zero. Enter a positive or negative number (e.g., `5` or `-4`).", parse_mode="Markdown")
                return
            target_rec = get_user_record(int(target_id))
            old_bal = float(target_rec.get("balance", 0.0))
            new_bal = round(max(0.0, old_bal + amount), 4)
            actual_diff = round(new_bal - old_bal, 4)
            target_rec["balance"] = new_bal

            now_ts = time.time()
            iran_dt = datetime.fromtimestamp(now_ts, IRAN_TZ).strftime("%Y-%m-%d %H:%M:%S")
            adj_record = {
                "type": "admin_balance_adjustment",
                "user_id": int(target_id),
                "requested_change": round(amount, 4),
                "actual_change": actual_diff,
                "old_balance": old_bal,
                "new_balance": new_bal,
                "ts": now_ts,
                "date": get_today_iran_str(),
                "date_iran": iran_dt
            }
            target_rec.setdefault("balance_adjustments", []).append(adj_record)
            history_db.append(adj_record)
            await save_all_dbs_async()

            notified = False
            try:
                if amount > 0:
                    user_notice = (
                        f"💰 **BALANCE CREDITED**\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"➕ **Amount Added:** `+${amount:.3f} USD`\n"
                        f"💵 **New Balance:** `${new_bal:.3f} USD`\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"✅ *Your account balance has been increased by the admin.*"
                    )
                else:
                    deducted_amt = abs(actual_diff) if actual_diff < 0 else abs(amount)
                    user_notice = (
                        f"💸 **BALANCE DEDUCTED**\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"➖ **Amount Deducted:** `-${deducted_amt:.3f} USD`\n"
                        f"💵 **New Balance:** `${new_bal:.3f} USD`\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"ℹ️ *This amount has been deducted from your account balance by the admin.*"
                    )
                await context.bot.send_message(
                    chat_id=int(target_id),
                    text=user_notice,
                    parse_mode="Markdown"
                )
                notified = True
            except Exception as notify_err:
                logging.warning(f"Could not notify user {target_id} about balance change: {notify_err}")

            notify_status = "📩 User notified." if notified else "⚠️ Balance saved, but user could not be messaged (has not started bot or blocked it)."
            action_word = f"+${amount:.3f} USD added" if amount > 0 else f"-${abs(amount):.3f} USD deducted"
            await update.message.reply_text(
                f"✅ **Balance Updated for `{target_id}`**\n"
                f"▫️ **Change:** `{action_word}`\n"
                f"▫️ **Previous Balance:** `${old_bal:.3f} USD`\n"
                f"▫️ **New Balance:** `${new_bal:.3f} USD`\n"
                f"{notify_status}",
                parse_mode="Markdown",
                reply_markup=get_admin_keyboard()
            )
            admin_states.pop(user_id, None)
        except ValueError:
            await update.message.reply_text("❌ Invalid number format. Use e.g. `5` or `-4`.", parse_mode="Markdown")
        return

    # ==========================================
    # Set Prices (Numbers, Email, & All 6 Proxy Plans)
    # ==========================================
    if text == "💵 Set Prices":
        prices = config_db.get("prices", {"USA": 0.175, "China": 0.195, "Canada": 0.175, "MailTM": 0.01, "Proxy": 5.0})
        p_prices = config_db.get("proxy_prices", DEFAULT_PROXY_PRICES)
        base_costs = config_db.get("base_costs", {"USA": 0.100, "China": 0.120, "Canada": 0.100})
        lines_p = ["💵 **Current Base Prices:**"]
        for ck in get_all_country_keys():
            cfg = get_country_config(ck)
            lines_p.append(f"{cfg.get('label', ck)}: `${prices.get(ck, 0.175):.3f}` (Cost: ${base_costs.get(ck, 0.100):.3f})")
        lines_p.append(f"📧 Email: `${prices.get('MailTM', 0.01):.3f}`")
        lines_p.append("\n🌐 **Proxy Plans:**")
        lines_p.append(f"   ├ 📅 5 Days: `${float(p_prices.get('daily_5', 5.0)):.2f}`")
        lines_p.append(f"   ├ 📅 15 Days: `${float(p_prices.get('daily_15', 13.5)):.2f}`")
        lines_p.append(f"   ├ 📅 30 Days: `${float(p_prices.get('daily_30', 24.0)):.2f}`")
        lines_p.append(f"   ├ 🔢 500 Proxies: `${float(p_prices.get('count_500', 5.0)):.2f}`")
        lines_p.append(f"   ├ 🔢 1000 Proxies: `${float(p_prices.get('count_1000', 9.0)):.2f}`")
        lines_p.append(f"   └ 🔢 2000 Proxies: `${float(p_prices.get('count_2000', 16.0)):.2f}`")
        lines_p.append("\nSelect an option to change price or manage number menus:")
        await update.message.reply_text(
            "\n".join(lines_p),
            parse_mode="Markdown",
            reply_markup=get_price_country_keyboard()
        )
        return

    # ==========================================
    # Manage Discounts (Numbers, Email, Proxies)
    # ==========================================
    if text == "🏷 Manage Discounts":
        admin_states.pop(user_id, None)
        discounts = config_db.get("discounts", {})
        active_lines = []
        for dk, dv in discounts.items():
            if float(dv or 0) > 0:
                active_lines.append(f"• `{dk}`: **{float(dv):g}% OFF**")
        summary_block = "\n".join(active_lines) if active_lines else "• *No active discounts right now.*"
        await update.message.reply_text(
            f"🏷 **Discount Management**\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"**Active Discounts:**\n{summary_block}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Select any menu or category below to apply or remove a percentage discount (0–100%):",
            parse_mode="Markdown",
            reply_markup=get_discount_menu_keyboard()
        )
        return

    if text == "🎁 User Perks / Free Quota":
        admin_states[user_id] = "WAITING_USER_PERK_CMD"
        guide_msg = (
            f"🎁 **User Perks & Custom Quota Manager**\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"Command format:\n"
            f"`USER_ID [em|pr|num] [+/-AMOUNT] [optional day] [optional country for num]`\n\n"
            f"📌 **Rules:**\n"
            f"• Short keys: `em` (Email), `pr` (Proxy), `num` (Number)\n"
            f"• Prefix `-` deducts quota/days; omitting `-` adds quota/days\n"
            f"• Add `day` after amount for **day-based** duration; omit `day` for **count-based** quota\n"
            f"• For `num`, add a country name for **that country**; omit for **all countries**\n\n"
            f"💡 **Examples:**\n"
            f"`123456789 em 5`\n"
            f"`123456789 pr 3 day`\n"
            f"`123456789 pr -1 day`\n"
            f"`123456789 num 4 iran`\n"
            f"`123456789 num 2`"
        )
        await update.message.reply_text(
            guide_msg,
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if text == "📋 View User Perks":
        now_ts = time.time()
        perk_users = []
        for uid_s, u_data in users_db.items():
            f_num = int(u_data.get("free_number_count", 0) or 0)
            f_em_c = int(u_data.get("free_email_count", 0) or 0)
            f_em_e = float(u_data.get("free_email_expires_at", 0.0) or 0.0)
            p_exp = float(u_data.get("proxy_expires_at", 0.0) or 0.0)
            p_cnt = int(u_data.get("proxy_remaining_count", 0) or 0)
            items = []
            if f_num > 0:
                items.append(f"📱 Free Nums: `{f_num}`")
            if f_em_e > now_ts:
                rem_d = round((f_em_e - now_ts) / 86400, 2)
                items.append(f"📧 Free Email: `{rem_d}d`")
            if f_em_c > 0:
                items.append(f"📧 Free Email Count: `{f_em_c}`")
            if p_exp > now_ts:
                rem_pd = round((p_exp - now_ts) / 86400, 2)
                items.append(f"🌐 Proxy Days: `{rem_pd}d`")
            if p_cnt > 0:
                items.append(f"🌐 Proxy Quota: `{p_cnt}`")
            if items:
                perk_users.append(f"🆔 `{uid_s}` → " + " | ".join(items))
        if not perk_users:
            await update.message.reply_text(
                "ℹ️ No users currently have active free quotas or proxy subscriptions.",
                reply_markup=get_discount_menu_keyboard()
            )
        else:
            report_txt = "📋 **Users with Active Perks & Quotas:**\n━━━━━━━━━━━━━━━━━━━━\n" + "\n".join(perk_users)
            await send_long_markdown(update.message, report_txt, reply_markup=get_discount_menu_keyboard())
        return

    if state == "WAITING_USER_PERK_CMD":
        parts = text.strip().split()
        if len(parts) < 3 or not parts[0].isdigit():
            await update.message.reply_text(
                "❌ Invalid format!\nExamples:\n`123456789 em 5`\n`123456789 pr -2 day`\n`123456789 num 4 iran`\n`123456789 num 3`",
                parse_mode="Markdown"
            )
            return

        target_uid = int(parts[0])
        item_short = parts[1].lower().strip()
        if item_short not in {"em", "pr", "num"}:
            await update.message.reply_text(
                "❌ Second argument must be one of: `em` (Email), `pr` (Proxy), `num` (Number).",
                parse_mode="Markdown"
            )
            return

        amt_tok = parts[2].strip().lower()
        rest_toks = parts[3:]
        is_day_mode = False

        attached_match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)day", amt_tok)
        if attached_match:
            raw_num_str = attached_match.group(1)
            is_day_mode = True
        else:
            if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", amt_tok):
                await update.message.reply_text(
                    "❌ Third argument must be a number (e.g., `5` or `-3`) with optional `day` (e.g., `5 day` or `5day`).",
                    parse_mode="Markdown"
                )
                return
            raw_num_str = amt_tok
            if rest_toks and rest_toks[0].lower() == "day":
                is_day_mode = True
                rest_toks = rest_toks[1:]

        country_filter = ""
        if rest_toks:
            if item_short != "num":
                await update.message.reply_text(
                    "❌ Country name is only supported for `num` (Number).",
                    parse_mode="Markdown"
                )
                return
            country_filter = " ".join(rest_toks).strip()

        try:
            delta_val = float(raw_num_str) if is_day_mode else int(float(raw_num_str))
            if delta_val == 0:
                raise ValueError
        except ValueError:
            await update.message.reply_text("❌ Amount cannot be zero.", parse_mode="Markdown")
            return

        t_rec = get_user_record(target_uid)
        now_ts = time.time()
        user_notice_line = ""
        admin_summary_line = ""
        action_key = ""

        if item_short == "em":
            if is_day_mode:
                action_key = "email_days"
                curr_exp = float(t_rec.get("free_email_expires_at", 0.0) or 0.0)
                base_ts = curr_exp if curr_exp > now_ts else now_ts
                new_exp = base_ts + (delta_val * 86400.0)
                if new_exp <= now_ts:
                    t_rec["free_email_expires_at"] = 0.0
                    rem_days = 0.0
                else:
                    t_rec["free_email_expires_at"] = new_exp
                    rem_days = round((new_exp - now_ts) / 86400.0, 2)
                sign_str = f"+{delta_val:g}" if delta_val > 0 else f"{delta_val:g}"
                admin_summary_line = f"📧 **Email (`em`) [Daily]:** `{sign_str}d` (Remaining: `{rem_days}d`)"
                user_notice_line = (
                    f"🎁 **Free Email Daily Access Updated!**\n"
                    f"▫️ **Change:** `{sign_str} day(s)`\n"
                    f"▫️ **Remaining Free Email Time:** `{rem_days} day(s)`"
                )
            else:
                action_key = "email_free"
                old_cnt = int(t_rec.get("free_email_count", 0) or 0)
                new_cnt = max(0, old_cnt + int(delta_val))
                t_rec["free_email_count"] = new_cnt
                sign_str = f"+{int(delta_val)}" if delta_val > 0 else f"{int(delta_val)}"
                admin_summary_line = f"📧 **Email (`em`) [Count]:** `{sign_str}` (Total Remaining: `{new_cnt}`)"
                user_notice_line = (
                    f"🎁 **Free Email Quota Updated!**\n"
                    f"▫️ **Change:** `{sign_str} email(s)`\n"
                    f"▫️ **Remaining Free Emails:** `{new_cnt}`"
                )

        elif item_short == "pr":
            if is_day_mode:
                action_key = "proxy_days"
                curr_exp = float(t_rec.get("proxy_expires_at", 0.0) or 0.0)
                base_ts = curr_exp if curr_exp > now_ts else now_ts
                new_exp = base_ts + (delta_val * 86400.0)
                if new_exp <= now_ts:
                    t_rec["proxy_expires_at"] = 0.0
                    rem_days = 0.0
                else:
                    t_rec["proxy_expires_at"] = new_exp
                    proxy_list = proxies_db.get("proxies", [])
                    if not str(t_rec.get("active_proxy", "")).strip() and proxy_list:
                        last_idx = t_rec.get("last_proxy_idx", -1)
                        next_idx = (last_idx + 1) % len(proxy_list)
                        t_rec["last_proxy_idx"] = next_idx
                        t_rec["active_proxy"] = proxy_list[next_idx]
                    rem_days = round((new_exp - now_ts) / 86400.0, 2)
                sign_str = f"+{delta_val:g}" if delta_val > 0 else f"{delta_val:g}"
                admin_summary_line = f"🌐 **Proxy (`pr`) [Daily]:** `{sign_str}d` (Remaining: `{rem_days}d`)"
                user_notice_line = (
                    f"🌐 **Proxy Subscription Days Updated!**\n"
                    f"▫️ **Change:** `{sign_str} day(s)`\n"
                    f"▫️ **Remaining Proxy Days:** `{rem_days} day(s)`"
                )
            else:
                action_key = "proxy_count"
                old_cnt = int(t_rec.get("proxy_remaining_count", 0) or 0)
                new_cnt = max(0, old_cnt + int(delta_val))
                t_rec["proxy_remaining_count"] = new_cnt
                if new_cnt > 0:
                    proxy_list = proxies_db.get("proxies", [])
                    if not str(t_rec.get("active_proxy", "")).strip() and proxy_list:
                        last_idx = t_rec.get("last_proxy_idx", -1)
                        next_idx = (last_idx + 1) % len(proxy_list)
                        t_rec["last_proxy_idx"] = next_idx
                        t_rec["active_proxy"] = proxy_list[next_idx]
                sign_str = f"+{int(delta_val)}" if delta_val > 0 else f"{int(delta_val)}"
                admin_summary_line = f"🌐 **Proxy (`pr`) [Count]:** `{sign_str}` (Total Remaining: `{new_cnt}`)"
                user_notice_line = (
                    f"🌐 **Proxy Quantity Quota Updated!**\n"
                    f"▫️ **Change:** `{sign_str} proxy(s)`\n"
                    f"▫️ **Remaining Proxy Deliveries:** `{new_cnt}`"
                )

        elif item_short == "num":
            norm_c = country_filter.strip().lower()
            t_rec.setdefault("free_number_by_country", {})
            if norm_c:
                action_key = f"num_free_{norm_c}"
                old_cnt = int(t_rec["free_number_by_country"].get(norm_c, 0) or 0)
                new_cnt = max(0, old_cnt + int(delta_val))
                t_rec["free_number_by_country"][norm_c] = new_cnt
                sign_str = f"+{int(delta_val)}" if delta_val > 0 else f"{int(delta_val)}"
                admin_summary_line = f"📱 **Number (`num`) [{country_filter}]:** `{sign_str}` (Total Remaining: `{new_cnt}`)"
                user_notice_line = (
                    f"📱 **Free Number Quota ({country_filter}) Updated!**\n"
                    f"▫️ **Change:** `{sign_str} number(s)`\n"
                    f"▫️ **Remaining Free Numbers ({country_filter}):** `{new_cnt}`"
                )
            else:
                action_key = "num_free"
                old_cnt = int(t_rec.get("free_number_count", 0) or 0)
                new_cnt = max(0, old_cnt + int(delta_val))
                t_rec["free_number_count"] = new_cnt
                sign_str = f"+{int(delta_val)}" if delta_val > 0 else f"{int(delta_val)}"
                admin_summary_line = f"📱 **Number (`num`) [All]:** `{sign_str}` (Total Remaining: `{new_cnt}`)"
                user_notice_line = (
                    f"📱 **Free Number Quota Updated!**\n"
                    f"▫️ **Change:** `{sign_str} number(s)`\n"
                    f"▫️ **Remaining Free Numbers:** `{new_cnt}`"
                )

        history_db.append({
            "type": "admin_user_perk",
            "user_id": target_uid,
            "action": action_key,
            "country": country_filter,
            "is_day": is_day_mode,
            "delta": delta_val,
            "ts": now_ts,
            "date": get_today_iran_str(),
            "date_iran": datetime.fromtimestamp(now_ts, IRAN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        })
        await save_db_async("users", users_db)
        await save_db_async("history", history_db)
        admin_states.pop(user_id, None)

        notified = False
        try:
            await context.bot.send_message(
                chat_id=target_uid,
                text=f"🔔 **ACCOUNT PERK NOTIFICATION**\n━━━━━━━━━━━━━━━━━━━━\n{user_notice_line}",
                parse_mode="Markdown"
            )
            notified = True
        except Exception as e:
            logging.warning(f"Could not notify user {target_uid} about perk change: {e}")

        notify_txt = "📩 User notified." if notified else "⚠️ Saved, but user could not be messaged."
        await update.message.reply_text(
            f"✅ **Updated User `{target_uid}`**\n"
            f"{admin_summary_line}\n"
            f"{notify_txt}",
            parse_mode="Markdown",
            reply_markup=get_discount_menu_keyboard()
        )
        return

    if text == "🗑 Clear All Discounts":
        config_db["discounts"] = {}
        await save_db_async("config", config_db)
        await update.message.reply_text(
            "✅ All discounts have been cleared.",
            reply_markup=get_discount_menu_keyboard()
        )
        return

    if text == "🏷 All Numbers Discount":
        admin_states[user_id] = "WAITING_DISC_all_numbers"
        curr = get_discount_percent("all_numbers")
        await update.message.reply_text(
            f"🏷 **All Numbers Discount** (Current: `{curr:g}%`)\n\nEnter discount percentage (`0` to remove, e.g. `15` for 15% OFF):",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if text == "🏷 Email Discount":
        admin_states[user_id] = "WAITING_DISC_email_MailTM"
        curr = get_discount_percent("email_MailTM")
        await update.message.reply_text(
            f"🏷 **Email Discount** (Current: `{curr:g}%`)\n\nEnter discount percentage (`0` to remove, e.g. `20` for 20% OFF):",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if text == "🏷 All Proxies Discount":
        admin_states[user_id] = "WAITING_DISC_all_proxies"
        curr = get_discount_percent("all_proxies")
        await update.message.reply_text(
            f"🏷 **All Proxies Discount** (Current: `{curr:g}%`)\n\nEnter discount percentage (`0` to remove, e.g. `10` for 10% OFF):",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    proxy_disc_map = {
        "🏷 Proxy 5D": ("proxy_daily_5", "Proxy 5 Days"),
        "🏷 Proxy 15D": ("proxy_daily_15", "Proxy 15 Days"),
        "🏷 Proxy 30D": ("proxy_daily_30", "Proxy 30 Days"),
        "🏷 Proxy 500x": ("proxy_count_500", "Proxy 500 Count"),
        "🏷 Proxy 1000x": ("proxy_count_1000", "Proxy 1000 Count"),
        "🏷 Proxy 2000x": ("proxy_count_2000", "Proxy 2000 Count"),
    }
    for p_prefix, (d_key, d_title) in proxy_disc_map.items():
        if text.startswith(p_prefix):
            admin_states[user_id] = f"WAITING_DISC_{d_key}"
            curr = get_discount_percent(d_key)
            await update.message.reply_text(
                f"🏷 **{d_title} Discount** (Current: `{curr:g}%`)\n\nEnter discount percentage (`0` to remove, e.g. `15` for 15% OFF):",
                parse_mode="Markdown",
                reply_markup=get_cancel_admin_keyboard()
            )
            return

    for _ck in get_all_country_keys():
        _cfg = get_country_config(_ck)
        if text.startswith(f"🏷 {_cfg.get('label', _ck)} ("):
            admin_states[user_id] = f"WAITING_DISC_country_{_ck}"
            curr = get_discount_percent(f"country_{_ck}")
            await update.message.reply_text(
                f"🏷 **{_cfg.get('label', _ck)} Discount** (Current: `{curr:g}%`)\n\nEnter discount percentage (`0` to remove, e.g. `10` for 10% OFF):",
                parse_mode="Markdown",
                reply_markup=get_cancel_admin_keyboard()
            )
            return

    if state and state.startswith("WAITING_DISC_"):
        disc_key = state.replace("WAITING_DISC_", "", 1)
        try:
            pct = float(text.strip().replace("%", ""))
            if pct < 0 or pct > 100:
                raise ValueError
            config_db.setdefault("discounts", {})
            if pct == 0:
                config_db["discounts"].pop(disc_key, None)
                msg_res = f"✅ Discount removed for `{disc_key}`."
            else:
                config_db["discounts"][disc_key] = round(pct, 2)
                msg_res = f"✅ Discount of **`{pct:g}% OFF`** applied to `{disc_key}`."
            await save_db_async("config", config_db)
            admin_states.pop(user_id, None)
            await update.message.reply_text(msg_res, parse_mode="Markdown", reply_markup=get_discount_menu_keyboard())
        except ValueError:
            await update.message.reply_text("❌ Invalid percentage. Enter a number between `0` and `100`.", parse_mode="Markdown")
        return

    # ==========================================
    # Proxy & Email Settings (Admin)
    # ==========================================
    if text == "🌐 Proxy & Email Settings":
        admin_states.pop(user_id, None)
        await update.message.reply_text(
            "⚙️ **Proxy & Email Settings**\n\nSelect the section you want to manage:",
            parse_mode="Markdown",
            reply_markup=get_services_keyboard()
        )
        return

    if text == "🌐 Proxy Settings":
        total_p = len(proxies_db.get("proxies", []))
        p_prices = config_db.get("proxy_prices", DEFAULT_PROXY_PRICES)
        await update.message.reply_text(
            f"🌐 **Proxy Management**\n\n"
            f"📦 **Stored Proxies:** `{total_p}`\n"
            f"💵 **Daily Plans:** 5D `${p_prices.get('daily_5', 5.0):g}` | 15D `${p_prices.get('daily_15', 13.5):g}` | 30D `${p_prices.get('daily_30', 24.0):g}`\n"
            f"🔢 **Quantity Plans:** 500x `${p_prices.get('count_500', 5.0):g}` | 1000x `${p_prices.get('count_1000', 9.0):g}` | 2000x `${p_prices.get('count_2000', 16.0):g}`",
            parse_mode="Markdown",
            reply_markup=get_proxy_admin_keyboard()
        )
        return

    if text == "➕ Add Proxy":
        admin_states[user_id] = "WAITING_PROXY"
        await update.message.reply_text(
            "🔗 Send the new proxy or list of proxies (one per line):",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if state == "WAITING_PROXY":
        new_proxies = [line.strip() for line in text.splitlines() if line.strip()]
        if not new_proxies:
            await update.message.reply_text("❌ No valid proxy found. Please try again.")
            return
        proxies_db.setdefault("proxies", []).extend(new_proxies)
        await save_db_async("proxies", proxies_db)
        admin_states.pop(user_id, None)
        await update.message.reply_text(
            f"✅ Added `{len(new_proxies)}` proxy(s). Total stored: `{len(proxies_db['proxies'])}`.",
            parse_mode="Markdown",
            reply_markup=get_proxy_admin_keyboard()
        )
        return

    if text == "📋 View Proxies":
        plist = proxies_db.get("proxies", [])
        if not plist:
            await update.message.reply_text("❌ No proxies stored in database.", reply_markup=get_proxy_admin_keyboard())
            return
        preview = "\n".join([f"{i+1}. `{p}`" for i, p in enumerate(plist[:30])])
        extra = f"\n... and `{len(plist) - 30}` more." if len(plist) > 30 else ""
        await update.message.reply_text(
            f"📋 **Stored Proxies ({len(plist)}):**\n\n{preview}{extra}",
            parse_mode="Markdown",
            reply_markup=get_proxy_admin_keyboard()
        )
        return

    if text == "🗑 Delete All Proxies":
        proxies_db["proxies"] = []
        await save_db_async("proxies", proxies_db)
        await update.message.reply_text("✅ All proxies have been deleted.", reply_markup=get_proxy_admin_keyboard())
        return

    if text == "🔑 Set Proxy Token":
        admin_states[user_id] = "WAITING_PROXY_TOKEN"
        await update.message.reply_text(
            "🔑 Send the new **Proxy Token** text (or upload a `.txt` token file):",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if state == "WAITING_PROXY_TOKEN":
        config_db["proxy_token"] = text.strip()
        await save_db_async("config", config_db)
        admin_states.pop(user_id, None)
        await update.message.reply_text("✅ Proxy token updated.", reply_markup=get_proxy_admin_keyboard())
        return

    if text == "⚡ Set Proxy API URL":
        admin_states[user_id] = "WAITING_PROXY_API"
        await update.message.reply_text(
            "⚡ Send the new **Proxy API URL**:",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if state == "WAITING_PROXY_API":
        config_db["proxy_api_url"] = text.strip()
        await save_db_async("config", config_db)
        admin_states.pop(user_id, None)
        await update.message.reply_text("✅ Proxy API URL updated.", reply_markup=get_proxy_admin_keyboard())
        return

    if text == "📧 Email Settings":
        curr_server = str(config_db.get("email_server", "mail_tm"))
        if curr_server == "mail_tm":
            server_display = "Mail.tm Server"
        else:
            server_display = f"Venus Server {curr_server}"
        e_price = config_db.get("prices", {}).get("MailTM", 0.01)
        await update.message.reply_text(
            f"📧 **Email Server Settings**\n\n"
            f"🟢 **Active Server:** `{server_display}`\n"
            f"💵 **Email Price:** `${e_price:.3f} USD`\n\n"
            f"Select which email server should be active for users:",
            parse_mode="Markdown",
            reply_markup=get_email_admin_keyboard(curr_server)
        )
        return

    if text in [
        "1️⃣ Venus Server 1", "2️⃣ Venus Server 2", "🌐 Mail.tm Server",
        "✅ Venus Server 1 (Active)", "✅ Venus Server 2 (Active)", "✅ Mail.tm Server (Active)"
    ]:
        if "Mail.tm" in text:
            selected_server = "mail_tm"
            server_title = "Mail.tm Server"
        elif "Server 2" in text:
            selected_server = "2"
            server_title = "Venus Server 2"
        else:
            selected_server = "1"
            server_title = "Venus Server 1"

        config_db["email_server"] = selected_server
        await save_db_async("config", config_db)
        await update.message.reply_text(
            f"✅ **Active Email Server Switched!**\n\nAll email purchases and OTP checks will now use **{server_title}**.",
            parse_mode="Markdown",
            reply_markup=get_email_admin_keyboard(selected_server)
        )
        return

    if text == "🔑 Set Venus API Key":
        admin_states[user_id] = "WAITING_VENUS_API_KEY"
        curr_key = config_db.get("email_token", DEFAULT_VENUS_API_KEY)
        await update.message.reply_text(
            f"🔑 **Current Venus API Key:**\n`{curr_key}`\n\nSend the new Venus API Key:",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if state == "WAITING_VENUS_API_KEY":
        config_db["email_token"] = text.strip()
        await save_db_async("config", config_db)
        admin_states.pop(user_id, None)
        await update.message.reply_text(
            "✅ Venus API Key updated.",
            reply_markup=get_email_admin_keyboard(config_db.get("email_server", "mail_tm"))
        )
        return

    if text == "🔗 Set Venus API URL":
        admin_states[user_id] = "WAITING_VENUS_API_URL"
        curr_url = config_db.get("email_api_url", DEFAULT_VENUS_BASE_URL)
        await update.message.reply_text(
            f"🔗 **Current Venus API URL:**\n`{curr_url}`\n\nSend the new Venus API Base URL:",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if state == "WAITING_VENUS_API_URL":
        config_db["email_api_url"] = text.strip()
        await save_db_async("config", config_db)
        admin_states.pop(user_id, None)
        await update.message.reply_text(
            "✅ Venus API URL updated.",
            reply_markup=get_email_admin_keyboard(config_db.get("email_server", "mail_tm"))
        )
        return

    if text == "➕ Add Number Menu":
        pending_new_country[user_id] = {}
        admin_states[user_id] = "NEW_COUNTRY_NAME"
        await update.message.reply_text(
            "🆕 **Add New Number Menu**\n\nEnter the menu/country name (e.g., `UAE`, `UK`, or `Turkey`):",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if state == "NEW_COUNTRY_NAME":
        title_clean = text.strip()
        if not title_clean:
            await update.message.reply_text("❌ Name cannot be empty.")
            return
        safe_key = re.sub(r'[^A-Za-z0-9_]', '_', title_clean)
        if not safe_key or safe_key in get_all_country_keys():
            safe_key = f"Custom_{int(time.time()) % 10000}"
        label = title_clean if any(ord(ch) > 127 for ch in title_clean) else f"🌍 {title_clean}"
        pending_new_country[user_id] = {
            "key": safe_key,
            "label": label,
            "btn_text": f"{label} Number",
            "upload_label": f"{label} (Upload)"
        }
        admin_states[user_id] = "NEW_COUNTRY_PRICE"
        await update.message.reply_text(
            f"💵 Enter the **Sell Price** in USD for **{label}** (e.g., `0.18`):",
            parse_mode="Markdown",
            reply_markup=get_cancel_admin_keyboard()
        )
        return

    if state == "NEW_COUNTRY_PRICE":
        try:
            p_val = float(text.strip())
            if p_val < 0:
                raise ValueError
            pending_new_country[user_id]["price"] = round(p_val, 4)
            admin_states[user_id] = "NEW_COUNTRY_OTP_DIGITS"
            await update.message.reply_text(
                "🔢 How many digits is the **OTP code** for this menu? (Usually `5` or `6` — enter a number):",
                parse_mode="Markdown",
                reply_markup=get_cancel_admin_keyboard()
            )
        except ValueError:
            await update.message.reply_text("❌ Please enter a valid price.")
        return

    if state == "NEW_COUNTRY_OTP_DIGITS":
        try:
            digits = int(text.strip())
            if digits < 3 or digits > 10:
                raise ValueError
            pending_new_country[user_id]["otp_digits"] = digits
            admin_states[user_id] = "NEW_COUNTRY_PREFIX_MODE"
            await update.message.reply_text(
                "✂️ Should numbers in this menu strip a prefix when uploaded?",
                parse_mode="Markdown",
                reply_markup=get_prefix_choice_keyboard()
            )
        except ValueError:
            await update.message.reply_text("❌ Please enter a valid digit count (e.g., `5` or `6`).")
        return

    if state == "NEW_COUNTRY_PREFIX_MODE":
        if text == "✂️ Strip Prefix":
            pending_new_country[user_id]["strip_prefix"] = True
            admin_states[user_id] = "NEW_COUNTRY_PREFIX_VAL"
            await update.message.reply_text(
                "🔢 Enter the prefix to strip from the beginning of numbers (e.g., `1`, `971`, or `44`):",
                parse_mode="Markdown",
                reply_markup=get_cancel_admin_keyboard()
            )
        elif text == "📌 Keep Prefix":
            pending_new_country[user_id]["strip_prefix"] = False
            admin_states[user_id] = "NEW_COUNTRY_PREFIX_VAL"
            await update.message.reply_text(
                "🔢 Enter the country calling code/prefix to show next to the country name (e.g., `33` for France, `971` for UAE, or `0` if none):",
                parse_mode="Markdown",
                reply_markup=get_cancel_admin_keyboard()
            )
        return

    if state == "NEW_COUNTRY_PREFIX_VAL":
        raw_pref = re.sub(r'\D', '', text.strip())
        prefix_clean = "" if raw_pref in ["", "0"] else raw_pref
        cfg_draft = pending_new_country.pop(user_id, {})
        c_key = cfg_draft["key"]
        strip_flag = bool(cfg_draft.get("strip_prefix", False) and prefix_clean)
        btn_txt = f"{cfg_draft['label']} +{prefix_clean} Telegram" if prefix_clean else cfg_draft["btn_text"]
        detected_locale = resolve_country_locale(c_key, prefix=prefix_clean, label=cfg_draft["label"])
        new_cfg = {
            "label": cfg_draft["label"],
            "btn_text": btn_txt,
            "upload_label": cfg_draft["upload_label"],
            "price": cfg_draft["price"],
            "otp_digits": cfg_draft["otp_digits"],
            "strip_prefix": strip_flag,
            "prefix": prefix_clean,
            "locale": detected_locale
        }
        config_db["custom_countries"][c_key] = new_cfg
        config_db["prices"][c_key] = new_cfg["price"]
        config_db.setdefault("base_costs", {}).setdefault(c_key, round(new_cfg["price"] * 0.6, 4))
        if c_key not in data:
            data[c_key] = []
        get_daily_stats()
        await save_all_dbs_async()
        admin_states.pop(user_id, None)
        await update.message.reply_text(
            f"✅ New menu **{format_country_with_prefix(c_key)}** created and added to **Buy Number** and **Add Numbers**.\n"
            f"▫️ Price: `${new_cfg['price']:.3f}` | OTP: `{new_cfg['otp_digits']}` digits | Prefix: `+{prefix_clean or 'None'}` | Locale: `{detected_locale}`",
            parse_mode="Markdown",
            reply_markup=get_admin_keyboard()
        )
        return

    if text.startswith("📧 Email") or text.startswith("📧 Mail.tm"):
        admin_states[user_id] = "WAITING_PRICE_MailTM"
        await update.message.reply_text("✍️ Enter new **Sell Price** for **Email**:", parse_mode="Markdown", reply_markup=get_cancel_admin_keyboard())
        return

    proxy_price_btn_map = {
        "🌐 Proxy 5D": ("daily_5", "Proxy 5 Days"),
        "🌐 Proxy 15D": ("daily_15", "Proxy 15 Days"),
        "🌐 Proxy 30D": ("daily_30", "Proxy 30 Days"),
        "🌐 Proxy 500x": ("count_500", "Proxy 500 Count"),
        "🌐 Proxy 1000x": ("count_1000", "Proxy 1000 Count"),
        "🌐 Proxy 2000x": ("count_2000", "Proxy 2000 Count"),
    }
    for p_btn_prefix, (p_plan_key, p_plan_title) in proxy_price_btn_map.items():
        if text.startswith(p_btn_prefix):
            admin_states[user_id] = f"WAITING_PROXY_PLAN_PRICE_{p_plan_key}"
            await update.message.reply_text(
                f"✍️ Enter new **Sell Price** in USD for **{p_plan_title}**:",
                parse_mode="Markdown",
                reply_markup=get_cancel_admin_keyboard()
            )
            return

    if state and state.startswith("WAITING_PROXY_PLAN_PRICE_"):
        plan_key = state.replace("WAITING_PROXY_PLAN_PRICE_", "", 1)
        try:
            new_price = float(text.strip())
            if new_price < 0:
                raise ValueError
            config_db.setdefault("proxy_prices", dict(DEFAULT_PROXY_PRICES))[plan_key] = round(new_price, 4)
            await save_db_async("config", config_db)
            title = PROXY_PLAN_META.get(plan_key, {}).get("title", plan_key)
            await update.message.reply_text(
                f"✅ **Proxy ({title})** Price updated to `${new_price:g}`.",
                parse_mode="Markdown",
                reply_markup=get_price_country_keyboard()
            )
            admin_states.pop(user_id, None)
        except ValueError:
            await update.message.reply_text("❌ Invalid price.")
        return

    for _ck in get_all_country_keys():
        _cfg = get_country_config(_ck)
        if text.startswith(f"💵 {_cfg.get('label', _ck)}"):
            admin_states[user_id] = f"WAITING_PRICE_{_ck}"
            await update.message.reply_text(f"✍️ Enter new **Sell Price** for **{_cfg.get('label', _ck)}**:", parse_mode="Markdown", reply_markup=get_cancel_admin_keyboard())
            return

    if state and state.startswith("WAITING_PRICE_"):
        c_key = state.replace("WAITING_PRICE_", "", 1)
        try:
            new_price = float(text)
            if new_price < 0:
                raise ValueError
            if "prices" not in config_db:
                config_db["prices"] = {}
            config_db["prices"][c_key] = round(new_price, 4)
            if c_key in config_db.get("custom_countries", {}):
                config_db["custom_countries"][c_key]["price"] = round(new_price, 4)

            await save_db_async("config", config_db)
            await update.message.reply_text(f"✅ **{c_key}** Price updated to `${new_price:.3f}`.", parse_mode="Markdown", reply_markup=get_admin_keyboard())
            admin_states.pop(user_id, None)
        except ValueError:
            await update.message.reply_text("❌ Invalid price.")
        return
        
    if text == "📈 Profit Statistics":
        prices = config_db.get("prices", {"USA": 0.175, "China": 0.195, "Canada": 0.175, "MailTM": 0.01, "Proxy": 5.0})
        base_costs = config_db.get("base_costs", {"USA": 0.100, "China": 0.120, "Canada": 0.100})
        total_deposits = float(config_db.get("total_deposits", 0.0))
        total_users = len(users_db)
        total_bal = sum(float(u.get("balance", 0.0)) for u in users_db.values())

        lines_profit = [
            "📈 **COUNTRY & FINANCIAL PROFIT STATISTICS**",
            "━━━━━━━━━━━━━━━━━━━━",
            f"👥 **Total Users:** `{total_users}` | 💵 **Users Balance:** `${total_bal:.3f} USD`",
            "━━━━━━━━━━━━━━━━━━━━"
        ]

        total_country_sales = 0.0
        total_country_cost = 0.0
        total_country_profit = 0.0
        total_otp_all = 0

        for ck in get_all_country_keys():
            cfg = get_country_config(ck)
            c_all = data.get(ck, [])
            otp_items = [n for n in c_all if n.get("status") == "used" and n.get("has_code", False)]
            otp_cnt = len(otp_items)
            total_otp_all += otp_cnt

            unit_sell = float(prices.get(ck, 0.175))
            unit_cost = float(base_costs.get(ck, 0.100))
            unit_margin = unit_sell - unit_cost

            c_revenue = sum(float(n.get("paid_price", unit_sell)) for n in otp_items)
            c_cost = otp_cnt * unit_cost
            c_profit = c_revenue - c_cost

            total_country_sales += c_revenue
            total_country_cost += c_cost
            total_country_profit += c_profit

            lines_profit.append(
                f"{cfg.get('label', ck)}:\n"
                f"   ├ 💵 Sell Price: `${unit_sell:.3f}` | Base Cost: `${unit_cost:.3f}`\n"
                f"   ├ 📊 Unit Margin: `${unit_margin:.3f}`\n"
                f"   ├ ✅ Sold (OTP): `{otp_cnt}`\n"
                f"   ├ 💰 Revenue: `${c_revenue:.3f}` | Cost: `${c_cost:.3f}`\n"
                f"   └ 🟢 **Net Profit:** `${c_profit:.3f} USD`"
            )

        email_sales = sum(float(h.get("price", 0.0)) for h in history_db if h.get("type") == "email")
        proxy_sales = sum(float(h.get("price", 0.0)) for h in history_db if h.get("type") == "proxy")
        all_sales = sum(float(u.get("total_spent", 0.0)) for u in users_db.values())
        overall_net_profit = all_sales - total_country_cost

        lines_profit.append(
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🌍 **Numbers Summary (All Countries):**\n"
            f"   ├ ✅ Total OTP Sold: `{total_otp_all}`\n"
            f"   ├ 💵 Numbers Revenue: `${total_country_sales:.3f}`\n"
            f"   ├ 📉 Numbers Base Cost: `${total_country_cost:.3f}`\n"
            f"   └ 🟢 **Numbers Net Profit:** `${total_country_profit:.3f} USD`\n\n"
            f"💰 **Overall Financials:**\n"
            f"   ├ 🏦 Total Deposits: `${total_deposits:.3f} USD`\n"
            f"   ├ 📧 Email Sales: `${email_sales:.3f} USD`\n"
            f"   ├ 🌐 Proxy Sales: `${proxy_sales:.3f} USD`\n"
            f"   ├ 💳 Total Sales: `${all_sales:.3f} USD`\n"
            f"   └ 🏆 **Total Net Profit:** `${overall_net_profit:.3f} USD`"
        )

        await send_long_markdown(update.message, "\n\n".join(lines_profit), reply_markup=get_price_country_keyboard())
        return

    if text == "💲 Set Base Costs":
        admin_states[user_id] = "WAITING_BASE_COST_COUNTRY"
        await update.message.reply_text("💲 Enter country to set base cost (`USA`, `China`, `Canada` or custom key):", parse_mode="Markdown", reply_markup=get_cancel_admin_keyboard())
        return

    if state == "WAITING_BASE_COST_COUNTRY":
        raw_c = text.strip()
        c_key = None
        for ck in get_all_country_keys():
            if ck.lower() == raw_c.lower() or get_country_config(ck).get("label") == raw_c:
                c_key = ck
                break
        if not c_key:
            await update.message.reply_text("❌ Invalid country.")
            return
        admin_states[user_id] = f"WAITING_BASE_COST_AMT_{c_key}"
        await update.message.reply_text(f"✍️ Enter new **Base Cost** for **{c_key}**:", parse_mode="Markdown")
        return

    if state and state.startswith("WAITING_BASE_COST_AMT_"):
        c_key = state.replace("WAITING_BASE_COST_AMT_", "", 1)
        try:
            new_cost = float(text)
            config_db.setdefault("base_costs", {})[c_key] = round(new_cost, 4)
            await save_db_async("config", config_db)
            await update.message.reply_text(f"✅ **{c_key}** Base Cost updated to `${new_cost:.3f}`.", parse_mode="Markdown", reply_markup=get_admin_keyboard())
            admin_states.pop(user_id, None)
        except ValueError:
            await update.message.reply_text("❌ Invalid number.")
        return

    # ==========================================
    # Statistics (Complete Country & Bot Number Breakdown in English)
    # ==========================================
    if text == "📊 Statistics":
        country_summary_lines = ["🔢 **BOT NUMBER STATISTICS**", "━━━━━━━━━━━━━━━━━━"]
        grand_total_all = 0
        grand_received_all = 0
        grand_otp_all = 0
        grand_nocode_all = 0
        grand_free_all = 0

        for ck in get_all_country_keys():
            cfg = get_country_config(ck)
            c_all = data.get(ck, [])
            c_total = len(c_all)
            c_avail = len([n for n in c_all if n.get("status") == "free"])
            c_otp = len([n for n in c_all if n.get("status") == "used" and n.get("has_code", False)])
            c_nocode_list = len([
                n for n in c_all
                if n.get("status") in ["nocode", "canceled"] or (n.get("status") == "used" and not n.get("has_code", False))
            ])
            c_received = c_otp + c_nocode_list

            grand_total_all += c_total
            grand_received_all += c_received
            grand_otp_all += c_otp
            grand_nocode_all += c_nocode_list
            grand_free_all += c_avail

            country_summary_lines.append(
                f"{cfg.get('label', ck)}:\n"
                f"   🔹 Total Numbers: `{c_total}`\n"
                f"   🔸 Assigned Numbers: `{c_received}`\n"
                f"      ├ ✅ OTP Received: `{c_otp}`\n"
                f"      └ ⏳ No OTP / Canceled: `{c_nocode_list}`\n"
                f"   🆓 Available (Unassigned): `{c_avail}`"
            )

        country_summary_lines.append(
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📊 **OVERALL TOTAL (ALL COUNTRIES):**\n"
            f"   🔹 Total Numbers: `{grand_total_all}`\n"
            f"   🔸 Assigned Numbers: `{grand_received_all}`\n"
            f"      ├ ✅ OTP Received: `{grand_otp_all}`\n"
            f"      └ ⏳ No OTP / Canceled: `{grand_nocode_all}`\n"
            f"   🆓 Available (Unassigned): `{grand_free_all}`"
        )
        await send_long_markdown(update.message, "\n\n".join(country_summary_lines))

        report = build_nightly_report()
        await send_long_markdown(update.message, report)
        return

    if text == "👥 User Report":
        report = build_user_report()
        if len(report) > 4000:
            filename = "user_report.txt"
            with open(filename, "w", encoding="utf-8") as f:
                f.write(report)
            with open(filename, "rb") as f:
                await update.message.reply_document(
                    document=f,
                    filename=filename,
                    caption="👥 **User Report** (Too long, sent as file)",
                    parse_mode="Markdown",
                    reply_markup=get_admin_keyboard()
                )
            os.remove(filename)
        else:
            await update.message.reply_text(report, parse_mode="Markdown", reply_markup=get_admin_keyboard())
        return

    if text == "🗑 Delete Number Menu":
        custom_keys = list(config_db.get("custom_countries", {}).keys())
        if not custom_keys:
            await update.message.reply_text("❌ No custom number menus exist to delete.", reply_markup=get_price_country_keyboard())
            return
        rows = []
        row = []
        for ck in custom_keys:
            lbl = get_country_config(ck).get("label", ck)
            row.append(f"❌ Remove {lbl}")
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append(["🔙 Back to Admin"])
        admin_states[user_id] = "DELETE_CUSTOM_COUNTRY_MENU"
        await update.message.reply_text(
            "🗑 **Delete Number Menu**\n\nSelect the custom menu you want to remove:",
            parse_mode="Markdown",
            reply_markup=ReplyKeyboardMarkup(rows, resize_keyboard=True)
        )
        return

    if state == "DELETE_CUSTOM_COUNTRY_MENU":
        target_ck = None
        for ck in list(config_db.get("custom_countries", {}).keys()):
            lbl = get_country_config(ck).get("label", ck)
            if text == f"❌ Remove {lbl}":
                target_ck = ck
                break
        if not target_ck:
            await update.message.reply_text("❌ Invalid selection. Choose a menu from the buttons.")
            return
        removed_cfg = config_db["custom_countries"].pop(target_ck, {})
        config_db.get("prices", {}).pop(target_ck, None)
        config_db.get("base_costs", {}).pop(target_ck, None)
        data.pop(target_ck, None)
        if "daily_stats" in config_db:
            config_db["daily_stats"].pop(target_ck, None)
        await save_all_dbs_async()
        admin_states.pop(user_id, None)
        await update.message.reply_text(
            f"✅ Number menu **{removed_cfg.get('label', target_ck)}** has been deleted.",
            parse_mode="Markdown",
            reply_markup=get_admin_keyboard()
        )
        return

    if text == "🗑 Delete":
        admin_states[user_id] = "DELETE_MENU"
        await update.message.reply_text("🗑 **Delete Management:**", parse_mode="Markdown", reply_markup=get_delete_keyboard())
        return

    if state == "DELETE_MENU":
        if text == "♻️ Delete Used (OTP Received)":
            released_count = 0
            deleted_count = 0
            for country in get_all_country_keys():
                new_list = []
                for n in data.get(country, []):
                    st = n.get("status")
                    if st == "used" and n.get("has_code", False):
                        deleted_count += 1
                        continue
                    elif st in ["nocode", "canceled"] or (st == "used" and not n.get("has_code", False)):
                        num_str = str(n.get("number", ""))
                        used_numbers_set.discard(num_str)
                        n["status"] = "free"
                        n["user_id"] = None
                        n["assigned_at"] = 0
                        n.pop("cancel_reason", None)
                        released_count += 1
                        new_list.append(n)
                    else:
                        new_list.append(n)
                data[country] = new_list
            data["canceled"] = []
            data["used_numbers"] = list(used_numbers_set)
            await save_db_async("data", data)
            await check_and_notify_low_stock(context.bot)
            await update.message.reply_text(
                f"✅ Deleted `{deleted_count}` OTP-received numbers and restored `{released_count}` canceled/no-OTP numbers back to available stock.",
                parse_mode="Markdown",
                reply_markup=get_admin_keyboard()
            )
            admin_states.pop(user_id, None)
            
        elif text == "🗑 Delete All Numbers":
            for ck in get_all_country_keys():
                data[ck] = []
            data["canceled"] = []
            used_numbers_set.clear()
            data["used_numbers"] = []
            await save_db_async("data", data)
            await check_and_notify_low_stock(context.bot)
            await update.message.reply_text("✅ All numbers cleared.", reply_markup=get_admin_keyboard())
            admin_states.pop(user_id, None)
        return

    if text == "📥 Export":
        admin_states[user_id] = "EXPORT_MENU"
        await update.message.reply_text("📥 **Export Numbers:**", parse_mode="Markdown", reply_markup=get_export_keyboard())
        return

    if state == "EXPORT_MENU":
        if text == "📦 Unreceived Numbers":
            export_lines = []
            for country in get_all_country_keys():
                for item in data.get(country, []):
                    if item.get("status") == "free":
                        export_lines.append(f"{item.get('number', '')}:{item.get('link', '')}")
            await send_export_file(update, export_lines, "unreceived_numbers.txt")
            admin_states.pop(user_id, None)
        elif text == "❌ Canceled & No OTP":
            admin_states[user_id] = "EXPORT_CANCELED_NOCODE"
            await update.message.reply_text("Export Canceled & No-OTP numbers for which users?", reply_markup=get_target_keyboard())
        elif text == "✅ OTP Received":
            admin_states[user_id] = "EXPORT_OTP"
            await update.message.reply_text("Export OTP-received numbers for which users?", reply_markup=get_target_keyboard())
        return

    if state in ["EXPORT_OTP", "EXPORT_CANCELED_NOCODE"]:
        if text == "🌐 All Users":
            export_lines = []
            if state == "EXPORT_OTP":
                for country in get_all_country_keys():
                    for item in data.get(country, []):
                        if item.get("status") == "used" and item.get("has_code", False):
                            export_lines.append(f"{item.get('number', '')}:{item.get('link', '')}")
                await send_export_file(update, export_lines, "otp_received.txt")
            elif state == "EXPORT_CANCELED_NOCODE":
                seen_pairs = set()
                for country in get_all_country_keys():
                    for item in data.get(country, []):
                        if item.get("status") in ["nocode", "canceled"] or (item.get("status") == "used" and not item.get("has_code", False)):
                            pair = f"{item.get('number', '')}:{item.get('link', '')}"
                            if pair not in seen_pairs:
                                seen_pairs.add(pair)
                                export_lines.append(pair)
                for item in data.get("canceled", []):
                    pair = f"{item.get('number', '')}:{item.get('link', '')}"
                    if pair not in seen_pairs:
                        seen_pairs.add(pair)
                        export_lines.append(pair)
                await send_export_file(update, export_lines, "canceled_and_no_otp.txt")
            admin_states.pop(user_id, None)
        elif text == "👤 Specific User":
            admin_states[user_id] = f"WAITING_{state}_ID"
            await update.message.reply_text("🆔 Please send the User ID:", reply_markup=get_cancel_admin_keyboard())
        return

    if state and state.startswith("WAITING_EXPORT_"):
        try:
            target_id = int(text)
            export_lines = []
            if "EXPORT_OTP" in state:
                for country in get_all_country_keys():
                    for item in data.get(country, []):
                        if item.get("status") == "used" and item.get("has_code", False) and item.get("user_id") == target_id:
                            export_lines.append(f"{item.get('number', '')}:{item.get('link', '')}")
                fname = f"user_{target_id}_otp_received.txt"
            elif "EXPORT_CANCELED_NOCODE" in state:
                seen_pairs = set()
                for country in get_all_country_keys():
                    for item in data.get(country, []):
                        if item.get("user_id") == target_id and (item.get("status") in ["nocode", "canceled"] or (item.get("status") == "used" and not item.get("has_code", False))):
                            pair = f"{item.get('number', '')}:{item.get('link', '')}"
                            if pair not in seen_pairs:
                                seen_pairs.add(pair)
                                export_lines.append(pair)
                for item in data.get("canceled", []):
                    if item.get("user_id") == target_id:
                        pair = f"{item.get('number', '')}:{item.get('link', '')}"
                        if pair not in seen_pairs:
                            seen_pairs.add(pair)
                            export_lines.append(pair)
                fname = f"user_{target_id}_canceled_and_no_otp.txt"
            else:
                fname = f"user_{target_id}.txt"
            await send_export_file(update, export_lines, fname)
        except ValueError:
            await update.message.reply_text("❌ Invalid User ID.")
        admin_states.pop(user_id, None)
        return

    if text == "📢 Broadcast":
        admin_states[user_id] = "WAITING_BROADCAST"
        await update.message.reply_text("📢 Send the message to broadcast:", reply_markup=get_cancel_admin_keyboard())
        return

    if state == "WAITING_BROADCAST":
        sent_count = 0
        failed_count = 0
        status_msg = await update.message.reply_text("⏳ Broadcasting message...")
        for uid in list(users_db.keys()):
            try:
                await context.bot.send_message(chat_id=int(uid), text=text)
                sent_count += 1
                await asyncio.sleep(0.04)
            except RetryAfter as e:
                await asyncio.sleep(float(e.retry_after) + 0.5)
                try:
                    await context.bot.send_message(chat_id=int(uid), text=text)
                    sent_count += 1
                except Exception:
                    failed_count += 1
            except Exception:
                failed_count += 1
        await safe_edit_message_text(status_msg, f"✅ Broadcast finished: `{sent_count}` sent, `{failed_count}` failed.")
        await update.message.reply_text("⚙️ Back to Admin Panel:", reply_markup=get_admin_keyboard())
        admin_states.pop(user_id, None)
        return

    if text == "⚙️ System Toggle":
        config_db["active"] = not config_db.get("active", True)
        await save_db_async("config", config_db)
        status = "ONLINE 🟢" if config_db["active"] else "OFFLINE 🔴"
        await update.message.reply_text(f"🤖 Bot Status: **{status}**", parse_mode="Markdown")
        return

# ==========================================
# Document Handler
# ==========================================
async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    if user_id != ADMIN_ID:
        return

    global data, users_db, config_db, mail_tokens_db, proxies_db, history_db, invoices_db
    state = admin_states.get(user_id)
    doc_name = update.message.document.file_name

    if state == "WAITING_PROXY_TOKEN":
        file = await context.bot.get_file(update.message.document.file_id)
        file_path = "temp_proxy_token.txt"
        await file.download_to_drive(file_path)
        with open(file_path, "r", encoding="utf-8") as f:
            token_content = f.read().strip()
        if os.path.exists(file_path):
            os.remove(file_path)
        config_db["proxy_token"] = token_content
        await save_db_async("config", config_db)
        admin_states.pop(user_id, None)
        await update.message.reply_text("✅ Proxy token file loaded and saved.", reply_markup=get_proxy_admin_keyboard())
        return

    if doc_name and doc_name.endswith('.zip'):
        status_msg = await update.message.reply_text("⏳ Restoring SQLite database from backup...")
        file = await context.bot.get_file(update.message.document.file_id)
        zip_path = "temp_backup.zip"
        await file.download_to_drive(zip_path)
        try:
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                zip_ref.extractall(".")
            os.remove(zip_path)
            proxies_db = load_db("proxies", {"proxies": []})
            history_db = load_db("history", [])
            invoices_db = load_db("invoices", [])
            data = load_db("data", {"USA": [], "China": [], "Canada": [], "used_names": [], "canceled": []})
            for _ck in ["USA", "China", "Canada"]:
                if _ck not in data:
                    data[_ck] = []
            if "canceled" not in data:
                data["canceled"] = []
            users_db = load_db("users", {})
            config_db = load_db("config", {
                "active": True,
                "prices": {"USA": 0.175, "China": 0.195, "Canada": 0.175, "MailTM": 0.01, "Proxy": 5.0},
                "proxy_prices": dict(DEFAULT_PROXY_PRICES),
                "discounts": {},
                "low_stock_notified": False,
                "base_costs": {"USA": 0.100, "China": 0.120, "Canada": 0.100},
                "usdt_bep20_address": "0xYourDefaultUSDT_BEP20_Wallet_Address_Here",
                "total_deposits": 0.0,
                "country_settings": json.loads(json.dumps(DEFAULT_COUNTRY_SETTINGS)),
                "custom_countries": {}
            })
            config_db.setdefault("prices", {"USA": 0.175, "China": 0.195, "Canada": 0.175, "MailTM": 0.01, "Proxy": 5.0})
            config_db["prices"].setdefault("USA", 0.175)
            config_db["prices"].setdefault("China", 0.195)
            config_db["prices"].setdefault("Canada", 0.175)
            config_db["prices"].setdefault("MailTM", 0.01)
            config_db.setdefault("proxy_prices", dict(DEFAULT_PROXY_PRICES))
            for _ppk, _ppv in DEFAULT_PROXY_PRICES.items():
                config_db["proxy_prices"].setdefault(_ppk, _ppv)
            config_db.setdefault("discounts", {})
            config_db.setdefault("low_stock_notified", False)
            config_db.setdefault("base_costs", {"USA": 0.100, "China": 0.120, "Canada": 0.100})
            config_db.setdefault("usdt_bep20_address", "0xYourDefaultUSDT_BEP20_Wallet_Address_Here")
            config_db.setdefault("total_deposits", 0.0)
            config_db.setdefault("custom_countries", {})
            config_db.setdefault("country_settings", json.loads(json.dumps(DEFAULT_COUNTRY_SETTINGS)))
            config_db.pop("proxy_menus", None)
            mail_tokens_db = load_db("mail_tokens", {})
            data.setdefault("used_names", [])
            data.setdefault("used_numbers", [])
            used_names_set.clear()
            used_names_set.update(data["used_names"])
            used_numbers_set.clear()
            used_numbers_set.update(data["used_numbers"])
            for _ck_r in get_all_country_keys():
                for _itm_r in data.get(_ck_r, []):
                    if _itm_r.get("status") != "free" and _itm_r.get("number"):
                        used_numbers_set.add(str(_itm_r["number"]))
            data["used_numbers"] = list(used_numbers_set)
            for _mt_v in mail_tokens_db.values():
                if isinstance(_mt_v, dict) and _mt_v.get("email"):
                    used_mail_addresses.add(_mt_v["email"])
            await save_all_dbs_async()
            await check_and_notify_low_stock(context.bot)
            prices = config_db["prices"]
            wallet = config_db["usdt_bep20_address"]
            stock_summary = " | ".join([f"{ck}: `{len([n for n in data.get(ck, []) if n.get('status') == 'free'])}`" for ck in get_all_country_keys()])
            await status_msg.edit_text(
                f"✅ **Full Database Restored!**\n\n"
                f"👥 Users: `{len(users_db)}`\n"
                f"📦 Stock: {stock_summary}\n"
                f"💵 Prices: USA `${prices.get('USA', 0.175):.3f}` | China `${prices.get('China', 0.195):.3f}` | Canada `${prices.get('Canada', 0.175):.3f}` | Mail.tm `${prices.get('MailTM', 0.01):.3f}`\n"
                f"🏦 Wallet: `{wallet}`",
                parse_mode="Markdown"
            )
        except Exception as e:
            await status_msg.edit_text(f"❌ Restore error: {e}")
        return

    if state and state.startswith("WAITING_FILE_"):
        if not doc_name or not doc_name.lower().endswith('.txt'):
            await update.message.reply_text("❌ Please upload a valid `.txt` file!")
            return

        status_msg = await update.message.reply_text("⏳ Processing...")
        country = state.replace("WAITING_FILE_", "", 1)
        data.setdefault(country, [])
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M")
        batch_id = f"{country}_{timestamp_str}"
        
        file = await context.bot.get_file(update.message.document.file_id)
        file_path = f"temp_{country}.txt"
        await file.download_to_drive(file_path)
        
        valid_count = 0
        skipped_dup = 0
        existing_in_stock = set()
        for _ck_chk in get_all_country_keys():
            for _itm_chk in data.get(_ck_chk, []):
                if _itm_chk.get("number"):
                    existing_in_stock.add(str(_itm_chk["number"]))

        with open(file_path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
        
        for line in lines:
            link, phone = process_data_line(line, country)
            if link and phone:
                phone_str = str(phone)
                if phone_str in used_numbers_set or phone_str in existing_in_stock:
                    skipped_dup += 1
                    continue
                existing_in_stock.add(phone_str)
                unique_name = generate_unique_name_sync(country)
                data[country].append({
                    "number": phone_str, "link": link, "identity": unique_name,
                    "status": "free", "user_id": None, "assigned_at": 0,
                    "has_code": False, "batch_id": batch_id
                })
                valid_count += 1
                
        await save_db_async("data", data)
        await check_and_notify_low_stock(context.bot)
        os.remove(file_path)
        dup_note = f" (Skipped duplicates: `{skipped_dup}`)" if skipped_dup else ""
        await status_msg.edit_text(f"✅ File Processed! Added: `{valid_count}` numbers.{dup_note}", parse_mode="Markdown")
        await update.message.reply_text("⚙️ Back to Admin Panel:", reply_markup=get_admin_keyboard())
        admin_states.pop(user_id, None)

# ==========================================
# Inline Callback Handler
# ==========================================
async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    action = query.data
    user_id = query.from_user.id
    u_rec = get_user_record(user_id)

    if user_id != ADMIN_ID and (not config_db.get("active", True) or u_rec.get("banned", False)):
        await query.answer("⛔ Access denied.", show_alert=True)
        return

    # ==========================================
    # Mail.tm Get Code Callback (Max 2 attempts)
    # ==========================================
    if action.startswith("mtm_code_"):
        req_key = action.replace("mtm_code_", "")
        item_data = mail_tokens_db.get(req_key)

        if not item_data:
            await query.answer("❌ Email session expired or not found.", show_alert=True)
            return

        if item_data.get("user_id") and item_data.get("user_id") != user_id:
            await query.answer("⛔ Unauthorized.", show_alert=True)
            return

        attempts = item_data.get("attempts", 0)
        if attempts >= 2:
            await query.answer("⚠️ Maximum code checks (2) reached for this email.", show_alert=True)
            return

        mail_token = item_data["token"]
        email_addr = item_data["email"]
        prev_codes = item_data.get("codes", [])

        code = await check_mail_tm_code(mail_token)

        if code:
            if attempts == 1 and prev_codes and code == prev_codes[-1]:
                await query.answer("⏳ No new code arrived yet. Please wait and try again.", show_alert=True)
                return

            attempts += 1
            prev_codes.append(code)
            mail_tokens_db[req_key]["attempts"] = attempts
            mail_tokens_db[req_key]["codes"] = prev_codes
            await save_db_async("mail_tokens", mail_tokens_db)

            if attempts == 1:
                new_text = (
                    f"📧 **Temporary Email**\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"✉️ **Email:** `{email_addr}`\n"
                    f"🔐 **Code:** `{code}`\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"✅ *Code received! Need a second code on this email? Click below:*"
                )
                markup = InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Get Code Again", callback_data=f"mtm_code_{req_key}")]
                ])
            else:
                new_text = (
                    f"📧 **Temporary Email**\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"✉️ **Email:** `{email_addr}`\n"
                    f"🔐 **Code 1:** `{prev_codes[0]}`\n"
                    f"🔐 **Code 2:** `{code}`\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"✔️ *Both codes received. This email session is now complete.*"
                )
                markup = None

            try:
                await safe_edit_message_text(query, text=new_text, parse_mode="Markdown", reply_markup=markup)
            except Exception as e:
                logging.error(f"Edit message error in mtm_code: {e}")
            await query.answer("✅ Code received!")
        else:
            await query.answer("⏳ No code received yet. Please wait a few seconds and try again.", show_alert=True)
        return

    # ==========================================
    # Venus Server 1 & 2 Get Code Callback (Max 2 codes, unified UI)
    # ==========================================
    if action.startswith("get_code_venus_"):
        req_id = action.replace("get_code_venus_", "")
        session_key = f"venus_{req_id}"
        item_data = mail_tokens_db.get(session_key)

        if not item_data:
            await query.answer("❌ Email session expired or not found.", show_alert=True)
            return

        if item_data.get("user_id") and item_data.get("user_id") != user_id:
            await query.answer("⛔ Unauthorized.", show_alert=True)
            return

        attempts = item_data.get("attempts", 0)
        if attempts >= 2:
            await query.answer("⚠️ Maximum code checks (2) reached for this email.", show_alert=True)
            return

        api_key = config_db.get("email_token", DEFAULT_VENUS_API_KEY)
        base_url = config_db.get("email_api_url", DEFAULT_VENUS_BASE_URL)
        if not base_url.endswith("/"):
            base_url += "/"

        res = None
        try:
            url = f"{base_url}getCode/?key={api_key}&id={req_id}"
            resp = await http_request_with_retry("GET", url, retries=1, timeout=10.0)
            res = resp.json()
        except Exception as e:
            logging.error(f"Venus getCode error: {e}")
            res = None

        code = None
        if res and isinstance(res, dict):
            raw_code = str(res.get("code") or (res.get("result", {}).get("code") if isinstance(res.get("result"), dict) else ""))
            match_code = re.search(r'\b\d{5,6}\b', raw_code)
            if match_code:
                code = match_code.group(0)

        if code:
            email_addr = item_data.get("email", "N/A")
            prev_codes = item_data.get("codes", [])

            if attempts == 1 and prev_codes and code == prev_codes[-1]:
                await query.answer("⏳ No new code arrived yet. Please wait and try again.", show_alert=True)
                return

            attempts += 1
            prev_codes.append(code)
            mail_tokens_db[session_key]["attempts"] = attempts
            mail_tokens_db[session_key]["codes"] = prev_codes
            await save_db_async("mail_tokens", mail_tokens_db)

            if attempts == 1:
                new_text = (
                    f"📧 **Temporary Email**\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"✉️ **Email:** `{email_addr}`\n"
                    f"🔐 **Code:** `{code}`\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"✅ *Code received! Need a second code on this email? Click below:*"
                )
                markup = InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Get Code Again", callback_data=f"get_code_venus_{req_id}")]
                ])
            else:
                new_text = (
                    f"📧 **Temporary Email**\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"✉️ **Email:** `{email_addr}`\n"
                    f"🔐 **Code 1:** `{prev_codes[0]}`\n"
                    f"🔐 **Code 2:** `{code}`\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"✔️ *Both codes received. This email session is now complete.*"
                )
                markup = None

            try:
                await safe_edit_message_text(query, text=new_text, parse_mode="Markdown", reply_markup=markup)
            except Exception as e:
                logging.error(f"Edit message error in get_code_venus: {e}")
            await query.answer("✅ Code received!")
        else:
            await query.answer("⏳ No code received yet. Please wait a few seconds and try again.", show_alert=True)
        return

    if action == "deposit_bep20":
        admin_states[user_id] = "WAITING_DEPOSIT_AMOUNT"
        await query.answer()
        
        wallet_addr = config_db.get("usdt_bep20_address", "0xYourDefaultUSDT_BEP20_Wallet_Address_Here")
        invoice_msg = (
            f"💎 **BEP20 (USDT) Deposit**\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📥 **Wallet Address (Tap to copy):**\n`{wallet_addr}`\n\n"
            f"⚠️ **Network: BNB Smart Chain (BEP20) only!**\n"
            f"🔢 **Now enter the Deposit Amount in USDT (e.g. 5 or 6.75):**"
        )
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="cancel_deposit_inline")]])
        
        await query.message.delete()
        await context.bot.send_message(chat_id=user_id, text=invoice_msg, parse_mode="Markdown", reply_markup=markup)
        return

    if action == "cancel_deposit_inline":
        admin_states.pop(user_id, None)
        user_deposit_amounts.pop(user_id, None)
        await safe_edit_message_text(query, "❌ **Payment Invoice Canceled.**", parse_mode="Markdown")
        await query.answer("Invoice canceled.")
        await context.bot.send_message(chat_id=user_id, text="🏠 Main Menu:", reply_markup=get_main_keyboard(user_id))
        return

    if action.startswith("dep_approve_") and user_id == ADMIN_ID:
        parts = action.split("_")
        target_id = parts[2]
        amount = float(parts[3])
        
        target_rec = get_user_record(int(target_id))
        target_rec["balance"] = round(target_rec.get("balance", 0.0) + amount, 4)
        now_iran_str = datetime.now(IRAN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        matched_inv = False
        for inv in reversed(invoices_db):
            if str(inv.get("user_id")) == str(target_id) and abs(float(inv.get("amount", 0)) - float(amount)) < 1e-6 and inv.get("status") == "pending":
                inv["status"] = "approved"
                inv["processed_iran"] = now_iran_str
                matched_inv = True
                break
        if not matched_inv:
            invoices_db.append({
                "invoice_id": f"INV_{int(time.time() * 1000)}_{target_id}",
                "user_id": int(target_id),
                "amount": float(amount),
                "status": "approved",
                "processed_iran": now_iran_str
            })
        for dh in reversed(target_rec.get("deposit_history", [])):
            if abs(float(dh.get("amount", 0)) - float(amount)) < 1e-6 and dh.get("status") == "pending":
                dh["status"] = "approved"
                dh["processed_date"] = now_iran_str
                break
        else:
            target_rec["deposit_history"].append({"amount": amount, "status": "approved", "date": now_iran_str})
        await save_db_async("invoices", invoices_db)
        
        config_db["total_deposits"] = round(config_db.get("total_deposits", 0.0) + amount, 4)
        
        if target_rec.get("referred_by"):
            ref_id = str(target_rec["referred_by"])
            if ref_id in users_db and ref_id != str(target_id):
                ref_rec = users_db[ref_id]
                commission = round(amount * 0.03, 4)
                ref_rec["balance"] = round(ref_rec.get("balance", 0.0) + commission, 4)
                ref_rec["ref_earnings"] = round(ref_rec.get("ref_earnings", 0.0) + commission, 4)
                await save_db_async("users", users_db)
                try:
                    await context.bot.send_message(
                        chat_id=int(ref_id),
                        text=f"🎁 **Referral Commission (3%)!**\n\nYour referral deposited `${amount:.2f} USDT` and you earned `${commission:.4f} USDT`!",
                        parse_mode="Markdown"
                    )
                except Exception:
                    pass
        
        await save_db_async("config", config_db)
        await save_db_async("users", users_db)
        
        await safe_edit_message_text(query, f"{query.message.text}\n\n✅ **APPROVED BY ADMIN** (`+${amount:.3f} USD`)", parse_mode="Markdown")
        await query.answer("✅ Approved!")
        
        try:
            await context.bot.send_message(
                chat_id=int(target_id),
                text=f"🎉 **DEPOSIT APPROVED!**\n\n💵 **Amount:** `${amount:.3f} USD`\n💰 **Balance:** `${target_rec['balance']:.3f} USD`",
                parse_mode="Markdown",
                reply_markup=get_main_keyboard(int(target_id))
            )
        except Exception:
            pass
        return

    if action.startswith("dep_reject_") and user_id == ADMIN_ID:
        parts = action.split("_")
        target_id = parts[2]
        rej_amount = float(parts[3]) if len(parts) > 3 else 0.0
        now_iran_str = datetime.now(IRAN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        for inv in reversed(invoices_db):
            if str(inv.get("user_id")) == str(target_id) and abs(float(inv.get("amount", 0)) - rej_amount) < 1e-6 and inv.get("status") == "pending":
                inv["status"] = "rejected"
                inv["processed_iran"] = now_iran_str
                break
        t_rec = get_user_record(int(target_id))
        for dh in reversed(t_rec.get("deposit_history", [])):
            if abs(float(dh.get("amount", 0)) - rej_amount) < 1e-6 and dh.get("status") == "pending":
                dh["status"] = "rejected"
                dh["processed_date"] = now_iran_str
                break
        await save_db_async("invoices", invoices_db)
        await save_db_async("users", users_db)
        await safe_edit_message_text(query, f"{query.message.text}\n\n❌ **REJECTED BY ADMIN**", parse_mode="Markdown")
        await query.answer("❌ Rejected.")
        try:
            await context.bot.send_message(
                chat_id=int(target_id),
                text=f"❌ **DEPOSIT REJECTED**\n\nYour deposit could not be verified. Contact Support.",
                parse_mode="Markdown",
                reply_markup=get_main_keyboard(int(target_id))
            )
        except Exception:
            pass
        return

    if action == "my_referrals":
        refs = u_rec.get("referrals", 0)
        await query.answer(f"🎉 You have invited {refs} users so far!", show_alert=True)
        return
        
    if action == "my_orders":
        orders = []
        for country in get_all_country_keys():
            for item in data.get(country, []):
                if item.get("user_id") == user_id:
                    status_icon = "✅" if item.get("has_code") else "⏳"
                    orders.append(f"{status_icon} {item.get('number')} ({country})")
        
        if not orders:
            await query.answer("You have no orders yet.", show_alert=True)
        else:
            orders_text = "\n".join(orders[-10:])
            await query.answer(f"Your recent orders:\n\n{orders_text}", show_alert=True)
        return

    # ==========================================
    # Proxy Category Navigation & Plan Purchase Callbacks
    # ==========================================
    if action == "proxy_cat_back":
        proxy_intro = (
            f"🌐 **High-Speed Dedicated Proxy Store**\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🚀 *Fast, private, and reliable proxies delivered automatically with your numbers.*\n"
            f"⚡ *Choose between time-based* **Daily** *plans or usage-based* **Quantity** *packages below:*"
        )
        await safe_edit_message_text(query, proxy_intro, parse_mode="Markdown", reply_markup=build_proxy_main_inline_markup())
        await query.answer()
        return

    if action == "proxy_cat_daily":
        daily_msg = (
            f"📅 **Daily Proxy Subscriptions**\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"♾️ *Enjoy unlimited proxy attachments on every number you purchase during your active validity period.*\n"
            f"👇 *Select your preferred duration below:*"
        )
        await safe_edit_message_text(query, daily_msg, parse_mode="Markdown", reply_markup=build_proxy_daily_inline_markup())
        await query.answer()
        return

    if action == "proxy_cat_count":
        count_msg = (
            f"🔢 **Quantity Proxy Packages**\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📦 *Pay only for the exact number of proxy deliveries you need — no expiration timer!*\n"
            f"👇 *Select your proxy package size below:*"
        )
        await safe_edit_message_text(query, count_msg, parse_mode="Markdown", reply_markup=build_proxy_count_inline_markup())
        await query.answer()
        return

    if action.startswith("buy_proxy_plan_"):
        plan_key = action.replace("buy_proxy_plan_", "", 1)
        meta = PROXY_PLAN_META.get(plan_key)
        if not meta:
            await query.answer("❌ Invalid proxy plan.", show_alert=True)
            return

        proxy_list = proxies_db.get("proxies", [])
        if not proxy_list:
            await query.answer("❌ Out of stock! No proxies are currently available.", show_alert=True)
            return

        price = get_proxy_plan_effective_price(plan_key)
        pm_label = f"🌐 Proxy ({meta['title']})"

        if u_rec.get("balance", 0.0) < price:
            await query.answer(
                f"❌ Insufficient balance!\nPrice: ${price:g} USD\nYour Balance: ${u_rec.get('balance', 0.0):.3f} USD",
                show_alert=True
            )
            return

        now_ts = time.time()
        if not str(u_rec.get("active_proxy", "")).strip():
            last_idx = u_rec.get("last_proxy_idx", -1)
            next_idx = (last_idx + 1) % len(proxy_list)
            u_rec["last_proxy_idx"] = next_idx
            u_rec["active_proxy"] = proxy_list[next_idx]

        u_rec["active_proxy_plan"] = pm_label
        u_rec["proxy_subscribed_at"] = now_ts
        u_rec["balance"] = round(u_rec.get("balance", 0.0) - price, 4)
        u_rec["total_purchased"] = u_rec.get("total_purchased", 0) + 1
        u_rec["total_spent"] = round(u_rec.get("total_spent", 0.0) + price, 4)

        if meta["category"] == "daily":
            add_sec = int(meta["days"]) * 24 * 3600
            prev_exp = float(u_rec.get("proxy_expires_at", 0.0) or 0.0)
            base_ts = prev_exp if prev_exp > now_ts else now_ts
            new_exp_ts = base_ts + add_sec
            u_rec["proxy_expires_at"] = new_exp_ts
            exp_str = datetime.fromtimestamp(new_exp_ts, IRAN_TZ).strftime("%Y-%m-%d %H:%M")
            await log_usage_action(user_id, "proxy", detail=u_rec.get("active_proxy", ""), price=price, extra={"plan": pm_label, "expires_at": new_exp_ts})
            confirm_msg = (
                f"✅ **DAILY PROXY PLAN ACTIVATED**\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"📦 **Plan:** {meta['title']} Unlimited\n"
                f"💵 **Price:** `${price:g} USD`\n"
                f"💰 **Remaining Balance:** `${u_rec['balance']:.3f} USD`\n"
                f"📅 **Valid Until:** `{exp_str}` (Iran Time)\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"ℹ️ *Your proxy will be delivered automatically below your assigned numbers while your plan is active.*"
            )
        else:
            add_quota = int(meta["quota"])
            new_quota = int(u_rec.get("proxy_remaining_count", 0) or 0) + add_quota
            u_rec["proxy_remaining_count"] = new_quota
            await log_usage_action(user_id, "proxy", detail=u_rec.get("active_proxy", ""), price=price, extra={"plan": pm_label, "quota_added": add_quota})
            confirm_msg = (
                f"✅ **QUANTITY PROXY PACKAGE ACTIVATED**\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"📦 **Package:** {meta['title']}\n"
                f"💵 **Price:** `${price:g} USD`\n"
                f"💰 **Remaining Balance:** `${u_rec['balance']:.3f} USD`\n"
                f"🔢 **Remaining Proxy Deliveries:** `{new_quota}`\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"ℹ️ *One proxy delivery will be used automatically each time you purchase a number.*"
            )

        await safe_edit_message_text(query, confirm_msg, parse_mode="Markdown")
        await query.answer("✅ Proxy package activated!")
        return

    # ==========================================
    # Buy Number Callback
    # ==========================================
    if action.startswith("buy_country_") or action.startswith("buy_another_"):
        is_buy_another = action.startswith("buy_another_")
        country = action.replace("buy_another_", "") if is_buy_another else action.replace("buy_country_", "")
        free_num_credits = int(u_rec.get("free_number_count", 0) or 0)
        used_free_num_credit = free_num_credits > 0
        price = 0.0 if used_free_num_credit else get_country_effective_price(country)
        
        if price > 0 and u_rec.get("balance", 0.0) < price:
            await query.answer(f"❌ Insufficient balance!\nPrice: ${price:.3f} USD\nYour Balance: ${u_rec.get('balance', 0.0):.3f} USD", show_alert=True)
            return

        free_indices = [
            i for i, n in enumerate(data.get(country, []))
            if n.get("status") == "free" and str(n.get("number", "")) not in used_numbers_set
        ]
        if not free_indices:
            await query.answer(f"❌ Out of stock for {country}!", show_alert=True)
            return

        idx = free_indices[0]
        item = data[country][idx]
        num_str = str(item.get("number", ""))
        if num_str:
            used_numbers_set.add(num_str)
            if num_str not in data["used_numbers"]:
                data["used_numbers"].append(num_str)
        
        if used_free_num_credit:
            u_rec["free_number_count"] = max(0, free_num_credits - 1)
        u_rec["balance"] = round(u_rec["balance"] - price, 4)
        await log_usage_action(user_id, "number", detail=num_str, price=price, extra={"country": country, "free_perk": used_free_num_credit})
        
        item["status"] = "used"
        item["user_id"] = user_id
        item["assigned_at"] = time.time()
        item["has_code"] = False
        item["paid_price"] = price
        item["used_free_credit"] = used_free_num_credit
        d_st = get_daily_stats()
        d_st[country]["assigned"] = d_st[country].get("assigned", 0) + 1
        await save_db_async("config", config_db)
        await save_db_async("data", data)

        # Send one-time low stock alert to admin when total free numbers reach 20
        await check_and_notify_low_stock(context.bot)

        country_display = format_country_with_prefix(country)
        now_ts = time.time()
        proxy_footer = ""
        if has_active_proxy_membership(u_rec, now_ts):
            proxy_list = proxies_db.get("proxies", [])
            user_proxy = str(u_rec.get("active_proxy", "")).strip()
            if not user_proxy and proxy_list:
                last_idx = u_rec.get("last_proxy_idx", -1)
                next_idx = (last_idx + 1) % len(proxy_list)
                user_proxy = proxy_list[next_idx]
                u_rec["last_proxy_idx"] = next_idx
                u_rec["active_proxy"] = user_proxy
            if float(u_rec.get("proxy_expires_at", 0.0) or 0.0) <= now_ts and int(u_rec.get("proxy_remaining_count", 0) or 0) > 0:
                u_rec["proxy_remaining_count"] = max(0, int(u_rec.get("proxy_remaining_count", 0)) - 1)
            await save_db_async("users", users_db)
            if user_proxy:
                proxy_footer = f"\n\n🌐 **Proxy (Tap to copy):**\n`{user_proxy}`"
        
        num_msg = (
            f"📱 **NUMBER ASSIGNED**\n\n"
            f"🌍 **Country :** **{country_display}**\n"
            f"📞 **Number :** `{item['number']}`\n"
            f"💵 **Price :** `${price:.3f} USD`\n\n"
            f"⏳ *You have 10 minutes to receive the OTP.*\n\n"
            f"💡 *Request OTP in Telegram, then click* **Get Code**."
            f"{proxy_footer}"
        )
        
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("📲 Get Code", callback_data=f"check_otp_{country}_{idx}")],
            [InlineKeyboardButton("❌ Cancel Number", callback_data=f"cancel_num_{country}_{idx}")]
        ])
        
        if is_buy_another:
            sent_msg = await context.bot.send_message(chat_id=user_id, text=num_msg, parse_mode="Markdown", reply_markup=markup)
            item["chat_id"] = sent_msg.chat_id
            item["message_id"] = sent_msg.message_id
        else:
            await safe_edit_message_text(query, num_msg, parse_mode="Markdown", reply_markup=markup)
            if query.message:
                item["chat_id"] = query.message.chat_id
                item["message_id"] = query.message.message_id
        await save_db_async("data", data)
        await query.answer("✅ Number assigned!")
        return

    if action.startswith("cancel_num_"):
        parts = action.split("_")
        country = parts[2]
        idx = int(parts[3])
        
        if idx >= len(data.get(country, [])):
            await query.answer("❌ Not found.", show_alert=True)
            return
            
        item = data[country][idx]
        if item.get("user_id") != user_id:
            await query.answer("⛔ Unauthorized.", show_alert=True)
            return
            
        if item.get("has_code", False):
            await query.answer("❌ Cannot cancel, OTP already received.", show_alert=True)
            return

        refund_amount = item.get("paid_price", get_country_effective_price(country))
        if item.get("used_free_credit", False):
            u_rec["free_number_count"] = int(u_rec.get("free_number_count", 0) or 0) + 1
        else:
            u_rec["balance"] = round(u_rec.get("balance", 0.0) + refund_amount, 4)
        u_rec["canceled_count"] = u_rec.get("canceled_count", 0) + 1
        await save_db_async("users", users_db)
        
        num_str = str(item.get("number", ""))
        if num_str:
            used_numbers_set.add(num_str)
            if num_str not in data["used_numbers"]:
                data["used_numbers"].append(num_str)
        data.setdefault("canceled", []).append({
            "country": country,
            "number": num_str,
            "link": item.get("link", ""),
            "user_id": user_id,
            "reason": "user_canceled",
            "ts": time.time()
        })
        item["status"] = "canceled"
        item["cancel_reason"] = "user_canceled"
        item["assigned_at"] = 0
        d_st = get_daily_stats()
        d_st[country]["nocode"] = d_st[country].get("nocode", 0) + 1
        await save_db_async("config", config_db)
        await save_db_async("data", data)
        
        refund_note = "🎁 `1 Free Number` credit restored." if item.get("used_free_credit", False) else f"💰 `${refund_amount:.3f} USD` refunded."
        await safe_edit_message_text(query, f"❌ **CANCELED**\n\n{refund_note}\n💵 Balance: `${u_rec['balance']:.3f} USD`", parse_mode="Markdown")
        await query.answer("✅ Canceled!")
        return

    if action.startswith("check_otp_"):
        parts = action.split("_")
        country = parts[2]
        idx = int(parts[3])
        
        if idx >= len(data.get(country, [])):
            await query.answer("❌ Not found.", show_alert=True)
            return
            
        item = data[country][idx]
        link = item.get("link")
        if not link:
            await query.answer("❌ No API link.", show_alert=True)
            return
            
        target_url = link
        if "/sms/" in link and "/api/sms/" not in link:
            target_url = link.replace("/sms/", "/api/sms/")
            
        try:
            response = await http_request_with_retry("GET", target_url, retries=1, timeout=10.0)
            if response.status_code != 200 and target_url != link:
                response = await http_request_with_retry("GET", link, retries=1, timeout=10.0)
                    
            text_response = str(response.text)
            otp_digits = int(get_country_config(country).get("otp_digits", 6 if country == "China" else 5))
            sms_codes = re.findall(rf'\b\d{{{otp_digits}}}\b', text_response)
            sms_code = sms_codes[-1] if sms_codes else None
            
            if sms_code:
                if not item.get("has_code", False):
                    item["has_code"] = True
                    item["code_received_at"] = time.time()
                    paid = item.get("paid_price", get_country_effective_price(country))
                    u_rec["total_purchased"] = u_rec.get("total_purchased", 0) + 1
                    u_rec["total_spent"] = round(u_rec.get("total_spent", 0.0) + paid, 4)
                    await save_db_async("data", data)
                    await save_db_async("users", users_db)
                
                country_display = format_country_with_prefix(country)
                identity_name = item.get("identity") or await get_unique_name(country)
                
                otp_msg = (
                    f"⚡ **INSTANT OTP NOTIFICATION**\n\n"
                    f"📩 **YOUR OTP RECEIVED**\n\n"
                    f"🌐 **Country :** **{country_display}**\n"
                    f"📱 **Number :** `{item['number']}`\n"
                    f"🔐 **Your TG OTP :** `{sms_code}`\n"
                    f"👤 **Account Name :** `{identity_name}`"
                )
                
                markup = InlineKeyboardMarkup([
                    [InlineKeyboardButton(f"📋 Copy OTP: {sms_code}", copy_text=CopyTextButton(text=str(sms_code)))],
                    [InlineKeyboardButton("🛒 Buy Another", callback_data=f"buy_another_{country}")]
                ])
                
                await safe_edit_message_text(query, text=otp_msg, parse_mode="Markdown", reply_markup=markup)
                await query.answer("✅ OTP Received!")
            else:
                otp_digits = int(get_country_config(country).get("otp_digits", 6 if country == "China" else 5))
                await query.answer(f"⏳ No {otp_digits}-digit OTP yet. Please wait and try again.", show_alert=True)
        except Exception as e:
            await query.answer(f"❌ API Error.", show_alert=True)
        return

# ==========================================
# Background Startup
# ==========================================
async def post_init(application: Application):
    asyncio.create_task(auto_refund_worker(application))
    asyncio.create_task(nightly_report_worker(application))
    asyncio.create_task(prefetch_mail_tm_pool())

    async def hourly_iran_backup():
        while True:
            now_iran = datetime.now(IRAN_TZ)
            next_hour = now_iran.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            sleep_seconds = max(1.0, (next_hour - now_iran).total_seconds())
            await asyncio.sleep(sleep_seconds)

            run_time_iran = datetime.now(IRAN_TZ).strftime('%Y-%m-%d %H:%M')
            for attempt in range(2):
                try:
                    backup_filename = await asyncio.to_thread(create_backup_zip)
                    if os.path.exists(backup_filename):
                        with open(backup_filename, "rb") as f:
                            await application.bot.send_document(
                                chat_id=ADMIN_ID,
                                document=f,
                                filename=backup_filename,
                                caption=(
                                    f"⏰ **Automatic Hourly Database Backup (Iran Time)**\n"
                                    f"🕒 Sent at: `{run_time_iran}`\n"
                                    f"Contains the latest SQLite database snapshot for Render persistence."
                                ),
                                parse_mode="Markdown"
                            )
                    break
                except Exception as e:
                    logging.error(f"Hourly Iran backup error (attempt {attempt + 1}): {e}")
                    if attempt == 0:
                        await asyncio.sleep(5)

    asyncio.create_task(hourly_iran_backup())

def main():
    request = HTTPXRequest(
        connection_pool_size=20,
        connect_timeout=20.0,
        read_timeout=30.0,
        write_timeout=30.0,
        pool_timeout=20.0,
    )
    app = ApplicationBuilder().token(TOKEN).request(request).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(CallbackQueryHandler(handle_callback))
    
    app.add_error_handler(error_handler)

    print("🤖 Bot is running...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
