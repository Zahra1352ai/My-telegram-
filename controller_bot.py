# -*- coding: utf-8 -*-
import os
import io
import json
import datetime
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Dict, Any, List

from telegram import (
    Update, ReplyKeyboardMarkup, InlineKeyboardButton, InlineKeyboardMarkup
)
from telegram.ext import (
    ApplicationBuilder, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes
)
from telegram.request import HTTPXRequest

from receiver_bridge import (
    init_db, kv_get, kv_set,
    enqueue_phones, get_queue_count, clear_phone_queue, get_recent_errors,
    clear_worker_errors, get_db_snapshot, get_worker_status_summary,
)
from bot_patch_helpers import (
    list_accounts_filtered,
    delete_accounts_by_filter,
    get_delivery_mode,
    build_delivery_artifacts,
    get_phone_stats_by_country,
    export_phones_txt_by_status,
    get_next_undelivered_account,
    mark_account_manual_handoff,
)
from account_worker import fetch_latest_login_code, logout_single_session

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("controller_bot")

TOKEN = os.getenv("CONTROLLER_BOT_TOKEN", "8380472678:AAHWi79071QJ1mrmuPi8nyFdAHeBasdj9o4")
ADMIN_ID = int(os.getenv("ADMIN_ID", "8093069505"))
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "@Z_Cipher")
PORT = int(os.getenv("PORT", "10000"))

DEFAULT_VENUS_API_KEY = os.getenv("VENUS_API_KEY", "7587257111:KxJDbyeLJqhnGSTEdKhV")
DEFAULT_VENUS_BASE_URL = os.getenv("VENUS_BASE_URL", "https://venusads.ir/api/V1/email/")
DEFAULT_MEOWMAIL_API_KEY = os.getenv("MEOWMAIL_API_KEY", "")
DEFAULT_CATCHMAIL_API_KEY = os.getenv("CATCHMAIL_API_KEY", "")

init_db()
admin_states: Dict[int, str] = {}
admin_selected_phone: Dict[int, str] = {}

DEFAULT_CONFIG: Dict[str, Any] = {
    "active": True,
    "worker_autostart": True,
    "country": "USA",
    "use_2fa": False,
    "password_2fa": "",
    "delivery_mode": "session",
    "delivery_method": "سشن (Session) 📁",
    "anti_login": True,
    "prices": {"MailTM": 0.01},
    "email_server": "meowmail",
    "email_token": DEFAULT_VENUS_API_KEY,
    "email_api_url": DEFAULT_VENUS_BASE_URL,
    "meowmail_api_key": DEFAULT_MEOWMAIL_API_KEY,
    "meowmail_domain": "",
    "catchmail_api_key": DEFAULT_CATCHMAIL_API_KEY,
    "catchmail_domain": "",
    "proxy_token": "",
    "proxy_api_url": "",
    "receiver_api_enabled": False,
    "receiver_api_url": "",
    "receiver_api_key": "",
}


def get_config() -> Dict[str, Any]:
    cfg = kv_get("config", DEFAULT_CONFIG.copy())
    if not isinstance(cfg, dict):
        cfg = DEFAULT_CONFIG.copy()
    for k, v in DEFAULT_CONFIG.items():
        cfg.setdefault(k, v)
    cfg["delivery_mode"] = get_delivery_mode(cfg)
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    cfg["delivery_mode"] = get_delivery_mode(cfg)
    kv_set("config", cfg)


def get_proxies_list() -> List[str]:
    plist = kv_get("proxies_list", [])
    if not isinstance(plist, list):
        return []
    return [str(p).strip() for p in plist if str(p).strip()]


def save_proxies_list(plist: List[str]) -> None:
    kv_set("proxies_list", [str(p).strip() for p in plist if str(p).strip()])


class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Controller Bot is running!")

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()

    def log_message(self, format, *args):
        pass


def start_keep_alive() -> None:
    def _run():
        server = HTTPServer(("0.0.0.0", PORT), KeepAliveHandler)
        server.serve_forever()
    threading.Thread(target=_run, daemon=True).start()


def _is_admin(user_id: int) -> bool:
    return int(user_id) == int(ADMIN_ID)


async def _deny_non_admin(update: Update) -> bool:
    user = update.effective_user
    uid = user.id if user else 0
    if _is_admin(uid):
        return False
    logger.warning("Unauthorized access attempt to controller_bot by user_id=%s", uid)
    if update.message:
        await update.message.reply_text("⛔ دسترسی غیرمجاز است. این ربات فقط برای ادمین قابل استفاده است.")
    elif update.callback_query:
        await update.callback_query.answer("⛔ دسترسی غیرمجاز است.", show_alert=True)
    return True


def get_main_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["🚀 ساخت اکانت", "🛠 مدیریت اکانت ها"],
        ["📊 آمار اکانت ها"],
        ["⚙️ تنظیمات"],
    ], resize_keyboard=True)


def get_settings_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["📁 ارسال فایل شماره‌ها", "🌍 تغییر کشور"],
        ["پروکسی 🌐", "ایمیل 📧"],
        ["API رسیور 🔗", "تحویل اکانت 📦"],
        ["📊 آمار شماره", "📤 خروجی شماره"],
        ["🗑️ حذف", "لاگ و عیب‌یابی 📋"],
        ["مدیریت Workerها ⚙️", "بکاپ و خروجی 💾"],
        ["وضعیت پل 🔌", "🔙 بازگشت به منوی اصلی"],
    ], resize_keyboard=True)


def get_receiver_api_keyboard(enabled: bool = False) -> ReplyKeyboardMarkup:
    status_row = ["✅ فعال" if enabled else "فعال", "❌ غیرفعال" if not enabled else "غیرفعال"]
    return ReplyKeyboardMarkup([
        status_row,
        ["🔗 تنظیم API رسیور", "🔑 تنظیم کلید API رسیور"],
        ["📋 وضعیت API رسیور", "🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_creation_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["▶️ شروع", "⏹ توقف"],
        ["🔙 بازگشت به منوی اصلی"],
    ], resize_keyboard=True)


def get_management_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["📋 لیست اکانت‌ها", "📤 تحویل دستی به رسیور"],
        ["⚙️ تنظیمات اکانت", "🔙 بازگشت به منوی اصلی"],
    ], resize_keyboard=True)


def get_manual_handoff_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["📱 دریافت شماره بعدی"],
        ["🔑 دریافت کد", "🚪 خروج از اکانت (فقط همین نشست)"],
        ["✅ ثبت تحویل دستی شد", "🔙 بازگشت به مدیریت اکانت ها"],
    ], resize_keyboard=True)


def get_account_settings_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["🛡️ آنتی لاگین"],
        ["🔙 بازگشت به مدیریت اکانت ها"],
    ], resize_keyboard=True)


def get_phones_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["🧹 پاک‌سازی صف", "🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_country_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["USA", "UK", "DE", "CA"],
        ["IR", "RU", "ID", "BR"],
        ["🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_proxy_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["➕ Add Proxy", "🗑 Delete All Proxies"],
        ["📋 View Proxies", "🔑 Set Proxy Token"],
        ["⚡ Set Proxy API URL", "🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_email_menu_keyboard(current_server: str = "meowmail") -> ReplyKeyboardMarkup:
    srv = str(current_server or "meowmail")
    s1 = "✅ Venus Server 1 (Active)" if srv == "1" else "1️⃣ Venus Server 1"
    s2 = "✅ Venus Server 2 (Active)" if srv == "2" else "2️⃣ Venus Server 2"
    s3 = "✅ MeowMail Server (Active)" if srv in ("mail_tm", "meowmail", "vookmail") else "🐱 MeowMail Server"
    s4 = "✅ Catchmail.io Server (Active)" if srv == "catchmail" else "📨 Catchmail.io Server"
    return ReplyKeyboardMarkup([
        [s1, s2],
        [s3, s4],
        ["🔑 Set Venus API Key", "🔗 Set Venus API URL"],
        ["🔑 Set MeowMail API Key", "🌐 Set MeowMail Domain"],
        ["🔑 Set Catchmail API Key", "🌐 Set Catchmail Domain"],
        ["🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_tfa_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["فعال ✅", "غیر فعال ❌"],
        ["🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_delete_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["همه", "کد گرفته"],
        ["🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_export_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["کد گرفته", "کد نگرفته"],
        ["دریافت نشده", "🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_delivery_menu_keyboard(current_mode: str = "session") -> ReplyKeyboardMarkup:
    m = get_delivery_mode({"delivery_mode": current_mode})
    d_session = "✅ سشن (Session) 📁" if m == "session" else "سشن (Session) 📁"
    d_zip = "✅ زیپ (Zip) 🗜️" if m == "zip" else "زیپ (Zip) 🗜️"
    d_jsonl = "✅ JSONL 📄" if m == "jsonl" else "JSONL 📄"
    return ReplyKeyboardMarkup([
        [d_session, d_zip],
        [d_jsonl, "🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_logs_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["📜 نمایش آخرین خطاها", "🧹 پاک‌سازی لاگ خطاها"],
        ["🩺 بررسی سلامت (Health Check)", "📥 دانلود لاگ JSON"],
        ["🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_workers_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["📊 وضعیت زنده Worker", "▶️ فعال‌سازی Worker"],
        ["⏹ توقف امن Worker", "🔄 ریستارت منطقی Worker"],
        ["🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_backup_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["💾 دریافت بکاپ کامل (JSON)", "📤 خروجی صف شماره‌ها (TXT)"],
        ["📊 آمار دیتابیس", "🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def _format_receiver_api_text(cfg: Dict[str, Any]) -> str:
    enabled = bool(cfg.get("receiver_api_enabled", False))
    url = str(cfg.get("receiver_api_url") or "").strip() or "تنظیم نشده"
    has_key = "تنظیم شده ✅" if str(cfg.get("receiver_api_key") or "").strip() else "تنظیم نشده"
    return "\n".join([
        "🔗 تنظیمات API رسیور",
        "",
        f"🚦 وضعیت ارسال مستقیم به رسیور: {'فعال ✅' if enabled else 'غیرفعال ❌'}",
        f"🌐 آدرس API: {url}",
        f"🔑 کلید/امضای API: {has_key}",
        "📁 ارسال فایل سشن به ادمین: همیشه فعال ✅",
    ])


def _format_phone_stats_table() -> str:
    stats = get_phone_stats_by_country()
    if not stats:
        return "📊 آمار شماره‌ها\n\nهنوز هیچ شماره‌ای برای هیچ کشوری ثبت نشده است."

    lines = [
        "📊 جدول کامل آمار شماره‌ها به تفکیک کشور",
        "",
        "کشور | کل | کدگرفته | کدنگرفته | دریافت‌نشده | صف",
        "--------------------------------------------------",
    ]
    t_total = t_with = t_no = t_undel = t_del = t_q = 0
    for country, st in stats.items():
        lines.append(
            f"{country:<5} | {st['total']:<3} | {st['with_code']:<7} | "
            f"{st['no_code']:<8} | {st['undelivered']:<10} | {st['queued']}"
        )
        t_total += st["total"]
        t_with += st["with_code"]
        t_no += st["no_code"]
        t_undel += st["undelivered"]
        t_del += st["delivered"]
        t_q += st["queued"]

    lines.append("--------------------------------------------------")
    lines.append(f"جمع  | {t_total:<3} | {t_with:<7} | {t_no:<8} | {t_undel:<10} | {t_q}")
    lines.append("")
    lines.append(f"✅ دریافت‌شده (تحویل‌شده): {t_del}")
    return "\n".join(lines)


def _format_accounts_stats_text() -> str:
    st = get_worker_status_summary()
    all_acc = list_accounts_filtered("all")
    with_code = sum(1 for a in all_acc if a.get("code_received"))
    no_code = len(all_acc) - with_code
    delivered = sum(1 for a in all_acc if a.get("delivered"))
    undelivered = len(all_acc) - delivered
    return "\n".join([
        "📊 آمار اکانت‌ها",
        "",
        f"👤 کل اکانت‌های ثبت‌شده: {len(all_acc)}",
        f"✅ کد گرفته: {with_code}",
        f"⏳ کد نگرفته: {no_code}",
        f"📦 تحویل‌شده: {delivered}",
        f"🆓 تحویل‌نشده: {undelivered}",
        f"📥 شماره‌های در صف: {st['queue_count']}",
        f"🌍 کشور فعال: {st['country']}",
    ])


def _format_email_settings_text(cfg: Dict[str, Any]) -> str:
    srv = str(cfg.get("email_server", "meowmail"))
    if srv in ("mail_tm", "meowmail", "vookmail"):
        server_display = "MeowMail Server"
    elif srv == "catchmail":
        server_display = "Catchmail.io Server"
    else:
        server_display = f"Venus Server {srv}"
    e_price = float((cfg.get("prices") or {}).get("MailTM", 0.01))
    vm_key = bool(str(cfg.get("meowmail_api_key") or DEFAULT_MEOWMAIL_API_KEY or "").strip())
    vm_dom = str(cfg.get("meowmail_domain") or "").strip() or "meowmail.in"
    cm_key = bool(str(cfg.get("catchmail_api_key") or DEFAULT_CATCHMAIL_API_KEY or "").strip())
    cm_dom = str(cfg.get("catchmail_domain") or "").strip() or "catchmail.io"
    venus_key = bool(str(cfg.get("email_token") or DEFAULT_VENUS_API_KEY or "").strip())
    venus_url = str(cfg.get("email_api_url") or DEFAULT_VENUS_BASE_URL or "").strip()
    return "\n".join([
        "📧 تنظیمات سرور ایمیل",
        "",
        f"🟢 سرور فعال: {server_display}",
        f"💵 قیمت ایمیل: ${e_price:.3f} USD",
        f"🔑 Venus API Key: {'Configured' if venus_key else 'Not Set'}",
        f"🔗 Venus API URL: {venus_url}",
        f"🔑 MeowMail API Key: {'Configured' if vm_key else 'Not Set'}",
        f"🌐 MeowMail Domain: {vm_dom}",
        f"🔑 Catchmail API Key: {'Configured' if cm_key else 'Not Set'}",
        f"🌐 Catchmail Domain: {cm_dom}",
    ])


def _format_proxy_settings_text(cfg: Dict[str, Any]) -> str:
    plist = get_proxies_list()
    p_tok = bool(str(cfg.get("proxy_token") or "").strip())
    p_url = str(cfg.get("proxy_api_url") or "").strip()
    return "\n".join([
        "🌐 مدیریت پروکسی (اجباری برای ضد فریز)",
        "",
        f"📦 تعداد پروکسی‌ها: {len(plist)}",
        f"🔑 Proxy Token: {'Configured' if p_tok else 'Not Set'}",
        f"⚡ Proxy API URL: {p_url or 'Not Set'}",
    ])


def _format_bridge_status_text(cfg: Dict[str, Any]) -> str:
    active = bool(cfg.get("active", True))
    country = str(cfg.get("country", "USA"))
    srv = str(cfg.get("email_server", "meowmail"))
    plist = get_proxies_list()
    q_cnt = get_queue_count()
    errs = get_recent_errors(5)
    vm_key = bool(str(cfg.get("meowmail_api_key") or DEFAULT_MEOWMAIL_API_KEY or "").strip())
    cm_key = bool(str(cfg.get("catchmail_api_key") or DEFAULT_CATCHMAIL_API_KEY or "").strip())
    venus_key = bool(str(cfg.get("email_token") or DEFAULT_VENUS_API_KEY or "").strip())
    rec_api = "فعال ✅" if cfg.get("receiver_api_enabled") else "غیرفعال ❌"
    err_block = "\n".join(f"• {e}" for e in errs) if errs else "• خطای اخیر ثبت نشده است."
    return "\n".join([
        "🔌 وضعیت پل و کنترل",
        "",
        f"🚦 وضعیت ساخت اکانت: {'فعال (Running)' if active else 'متوقف (Stopped)'}",
        f"🌍 کشور مقصد: {country}",
        f"📥 شماره‌های مانده در صف: {q_cnt}",
        f"📧 سرور ایمیل فعال: {srv}",
        f"🔗 API رسیور: {rec_api}",
        f"🌐 تعداد پروکسی‌ها: {len(plist)}",
        f"🔐 کلیدها: Venus={venus_key} | MeowMail={vm_key} | Catchmail={cm_key}",
        "",
        "⚠️ خطاهای اخیر:",
        err_block,
    ])


def _format_health_check_text(cfg: Dict[str, Any]) -> str:
    st = get_worker_status_summary()
    plist = get_proxies_list()
    srv = str(cfg.get("email_server", "meowmail"))
    db_ok = os.path.exists(os.getenv("DB_PATH", "bot_database.db"))
    return "\n".join([
        "🩺 نتیجه بررسی سلامت (Health Check)",
        "",
        f"🗄 وضعیت فایل دیتابیس: {'موجود و سالم ✅' if db_ok else 'یافت نشد ⚠️'}",
        f"🚦 وضعیت ساخت اکانت: {'فعال ✅' if st['active'] else 'متوقف ⏹'}",
        f"⚙️ وضعیت Worker Autostart: {'فعال ✅' if st['worker_autostart'] else 'غیرفعال ⏹'}",
        f"📥 صف شماره‌ها: {st['queue_count']}",
        f"👤 اکانت‌های ثبت‌شده: {st['accounts_count']}",
        f"⚠️ خطاهای ثبت‌شده: {st['errors_count']}",
        f"📧 سرور ایمیل فعال: {srv}",
        f"🌐 تعداد پروکسی‌ها: {len(plist)}",
        f"🌍 کشور مقصد: {st['country']}",
    ])


def _format_worker_status_text() -> str:
    st = get_worker_status_summary()
    errs = get_recent_errors(3)
    err_block = "\n".join(f"• {e}" for e in errs) if errs else "• خطای فعالی ثبت نشده است."
    return "\n".join([
        "⚙️ وضعیت زنده Workerها",
        "",
        f"🚦 اجرای ساخت اکانت (active): {'بله ✅' if st['active'] else 'خیر ⏹'}",
        f"🤖 اجرای خودکار (worker_autostart): {'بله ✅' if st['worker_autostart'] else 'خیر ⏹'}",
        f"📥 شماره‌های منتظر در صف: {st['queue_count']}",
        f"👤 کل اکانت‌های داخل استخر: {st['accounts_count']}",
        f"🌍 کشور جاری: {st['country']}",
        "",
        "⚠️ آخرین خطاها:",
        err_block,
    ])


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _deny_non_admin(update):
        return
    admin_states.pop(update.effective_user.id, None)
    await update.message.reply_text("پنل کنترل آماده است.", reply_markup=get_main_keyboard())


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _deny_non_admin(update):
        return
    if not update.message or not update.message.document:
        return
    cfg = get_config()
    country = str(cfg.get("country", "USA"))
    doc = update.message.document
    raw = await doc.get_file()
    data = await raw.download_as_bytearray()
    text = bytes(data).decode("utf-8", errors="ignore")
    phones = [ln.strip() for ln in text.splitlines() if ln.strip()]
    added = enqueue_phones(phones, country=country)
    await update.message.reply_text(
        f"✅ {added} شماره برای کشور {country} به صف اضافه شد. کل صف: {get_queue_count()}",
        reply_markup=get_phones_keyboard(),
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _deny_non_admin(update):
        return
    if not update.message or not update.message.text:
        return

    uid = update.effective_user.id
    text = update.message.text.strip()
    cfg = get_config()
    state = admin_states.get(uid)

    if text == "🔙 بازگشت به منوی اصلی":
        admin_states.pop(uid, None)
        await update.message.reply_text("منوی اصلی کنترل:", reply_markup=get_main_keyboard())
        return
    if text == "🔙 بازگشت به تنظیمات":
        admin_states.pop(uid, None)
        await update.message.reply_text("⚙️ منوی تنظیمات:", reply_markup=get_settings_keyboard())
        return
    if text == "🔙 بازگشت به مدیریت اکانت ها":
        admin_states.pop(uid, None)
        await update.message.reply_text("🛠 مدیریت اکانت‌ها:", reply_markup=get_management_keyboard())
        return

    state_map = {
        "SET_VENUS_KEY": ("email_token", "✅ Venus API Key ذخیره شد.", "email"),
        "SET_VENUS_URL": ("email_api_url", "✅ Venus API URL ذخیره شد.", "email"),
        "SET_MEOWMAIL_KEY": ("meowmail_api_key", "✅ MeowMail API Key ذخیره شد.", "email"),
        "SET_MEOWMAIL_DOMAIN": ("meowmail_domain", "✅ MeowMail Domain ذخیره شد.", "email"),
        "SET_CATCHMAIL_KEY": ("catchmail_api_key", "✅ Catchmail API Key ذخیره شد.", "email"),
        "SET_CATCHMAIL_DOMAIN": ("catchmail_domain", "✅ Catchmail Domain ذخیره شد.", "email"),
        "SET_PROXY_TOKEN": ("proxy_token", "✅ Proxy Token ذخیره شد.", "proxy"),
        "SET_PROXY_URL": ("proxy_api_url", "✅ Proxy API URL ذخیره شد.", "proxy"),
        "SET_RECEIVER_API_URL": ("receiver_api_url", "✅ آدرس API رسیور ذخیره شد.", "receiver"),
        "SET_RECEIVER_API_KEY": ("receiver_api_key", "✅ کلید API رسیور ذخیره شد.", "receiver"),
    }
    if state in state_map:
        field, msg, menu = state_map[state]
        cfg[field] = text
        save_config(cfg)
        admin_states.pop(uid, None)
        if menu == "email":
            kb = get_email_menu_keyboard(cfg.get("email_server"))
        elif menu == "receiver":
            kb = get_receiver_api_keyboard(bool(cfg.get("receiver_api_enabled", False)))
        else:
            kb = get_proxy_menu_keyboard()
        await update.message.reply_text(msg, reply_markup=kb)
        return

    if state == "WAIT_PHONES":
        country = str(cfg.get("country", "USA"))
        phones = [ln.strip() for ln in text.splitlines() if ln.strip()]
        added = enqueue_phones(phones, country=country)
        admin_states.pop(uid, None)
        await update.message.reply_text(
            f"✅ {added} شماره برای کشور {country} به صف اضافه شد. کل صف: {get_queue_count()}",
            reply_markup=get_phones_keyboard(),
        )
        return

    if state == "WAIT_COUNTRY":
        cfg["country"] = text.upper()
        save_config(cfg)
        admin_states.pop(uid, None)
        await update.message.reply_text(
            f"🌍 کشور مقصد روی {cfg['country']} تنظیم شد.",
            reply_markup=get_settings_keyboard(),
        )
        return

    if state == "ADD_PROXY":
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        plist = get_proxies_list()
        plist.extend(lines)
        save_proxies_list(plist)
        admin_states.pop(uid, None)
        await update.message.reply_text(
            f"✅ {len(lines)} پروکسی اضافه شد. کل: {len(get_proxies_list())}",
            reply_markup=get_proxy_menu_keyboard(),
        )
        return

    if state == "SET_2FA_PASSWORD":
        cfg["password_2fa"] = text
        cfg["use_2fa"] = True
        save_config(cfg)
        admin_states.pop(uid, None)
        await update.message.reply_text("✅ رمز دو مرحله‌ای ذخیره و فعال شد.", reply_markup=get_account_settings_keyboard())
        return

    # Manual handoff to receiver bot
    if text == "📤 تحویل دستی به رسیور":
        admin_states[uid] = "MENU_MANUAL_HANDOFF"
        acc = get_next_undelivered_account()
        if acc:
            admin_selected_phone[uid] = str(acc.get("phone", ""))
            msg = (
                "📤 تحویل دستی به رسیور\n\n"
                f"📱 شماره انتخاب‌شده: `{acc.get('phone')}`\n"
                f"🌍 کشور: {acc.get('country', 'UNKNOWN')}\n"
                "برای دریافت کد یا خروج فقط از همین نشست از دکمه‌های زیر استفاده کنید."
            )
        else:
            msg = "📤 تحویل دستی به رسیور\n\nهیچ اکانت تحویل‌نشده‌ای در صف یافت نشد."
        await update.message.reply_text(msg, reply_markup=get_manual_handoff_keyboard())
        return

    if state == "MENU_MANUAL_HANDOFF" or text in (
        "📱 دریافت شماره بعدی",
        "🔑 دریافت کد",
        "🚪 خروج از اکانت (فقط همین نشست)",
        "✅ ثبت تحویل دستی شد",
    ):
        if text == "📱 دریافت شماره بعدی":
            acc = get_next_undelivered_account()
            if not acc:
                await update.message.reply_text("هیچ اکانت تحویل‌نشده‌ای باقی نمانده است.", reply_markup=get_manual_handoff_keyboard())
                return
            phone = str(acc.get("phone", ""))
            admin_selected_phone[uid] = phone
            await update.message.reply_text(
                f"📱 شماره برای ارسال به رسیور:\n{phone}\n🌍 کشور: {acc.get('country', 'UNKNOWN')}",
                reply_markup=get_manual_handoff_keyboard(),
            )
            return
        if text == "🔑 دریافت کد":
            phone = admin_selected_phone.get(uid, "")
            if not phone:
                acc = get_next_undelivered_account()
                phone = str(acc.get("phone", "")) if acc else ""
                if phone:
                    admin_selected_phone[uid] = phone
            if not phone:
                await update.message.reply_text("ابتدا «📱 دریافت شماره بعدی» را بزنید.", reply_markup=get_manual_handoff_keyboard())
                return
            res = await fetch_latest_login_code(phone)
            if res.get("ok"):
                await update.message.reply_text(
                    f"🔑 کد ورود برای {phone}:\n`{res.get('code')}`",
                    reply_markup=get_manual_handoff_keyboard(),
                )
            else:
                await update.message.reply_text(
                    f"⚠️ خطا در دریافت کد ({phone}): {res.get('error')}",
                    reply_markup=get_manual_handoff_keyboard(),
                )
            return
        if text == "🚪 خروج از اکانت (فقط همین نشست)":
            phone = admin_selected_phone.get(uid, "")
            if not phone:
                await update.message.reply_text("ابتدا یک شماره انتخاب کنید.", reply_markup=get_manual_handoff_keyboard())
                return
            res = await logout_single_session(phone)
            if res.get("ok"):
                await update.message.reply_text(
                    f"🚪 خروج فقط از همین نشست برای {phone} انجام شد (سایر نشست‌ها دست‌نخورده باقی ماندند).",
                    reply_markup=get_manual_handoff_keyboard(),
                )
            else:
                await update.message.reply_text(
                    f"⚠️ خطا در خروج از نشست ({phone}): {res.get('error')}",
                    reply_markup=get_manual_handoff_keyboard(),
                )
            return
        if text == "✅ ثبت تحویل دستی شد":
            phone = admin_selected_phone.get(uid, "")
            if not phone:
                await update.message.reply_text("ابتدا یک شماره انتخاب کنید.", reply_markup=get_manual_handoff_keyboard())
                return
            ok = mark_account_manual_handoff(phone, delivered=True)
            msg = f"✅ تحویل دستی {phone} ثبت شد." if ok else "⚠️ اکانت یافت نشد."
            await update.message.reply_text(msg, reply_markup=get_manual_handoff_keyboard())
            return

    # Receiver API menu
    if text == "API رسیور 🔗":
        admin_states[uid] = "MENU_RECEIVER_API"
        await update.message.reply_text(
            _format_receiver_api_text(cfg),
            reply_markup=get_receiver_api_keyboard(bool(cfg.get("receiver_api_enabled", False))),
        )
        return

    if state == "MENU_RECEIVER_API" or text in ("فعال", "✅ فعال", "غیرفعال", "❌ غیرفعال", "🔗 تنظیم API رسیور", "🔑 تنظیم کلید API رسیور", "📋 وضعیت API رسیور"):
        if text in ("فعال", "✅ فعال"):
            cfg["receiver_api_enabled"] = True
            save_config(cfg)
            await update.message.reply_text(
                "✅ اتصال مستقیم به API رسیور فعال شد.\n📁 فایل سشن اکانت‌ها هم‌چنان همیشه برای ادمین ارسال می‌شود.",
                reply_markup=get_receiver_api_keyboard(True),
            )
            return
        if text in ("غیرفعال", "❌ غیرفعال"):
            cfg["receiver_api_enabled"] = False
            save_config(cfg)
            await update.message.reply_text(
                "❌ اتصال مستقیم به API رسیور غیرفعال شد.\n📁 فایل سشن اکانت‌ها هم‌چنان همیشه برای ادمین ارسال می‌شود.",
                reply_markup=get_receiver_api_keyboard(False),
            )
            return
        if text == "🔗 تنظیم API رسیور":
            admin_states[uid] = "SET_RECEIVER_API_URL"
            await update.message.reply_text("آدرس کامل API رسیور را بفرستید (مثلاً https://receiver.example.com/deliver):")
            return
        if text == "🔑 تنظیم کلید API رسیور":
            admin_states[uid] = "SET_RECEIVER_API_KEY"
            await update.message.reply_text("کلید یا Secret مربوط به API رسیور را بفرستید:")
            return
        if text == "📋 وضعیت API رسیور":
            await update.message.reply_text(
                _format_receiver_api_text(cfg),
                reply_markup=get_receiver_api_keyboard(bool(cfg.get("receiver_api_enabled", False))),
            )
            return

    if text == "🚀 ساخت اکانت":
        status_txt = "فعال ✅" if cfg.get("active", True) else "متوقف ⏹"
        await update.message.reply_text(
            f"🚀 کنترل ساخت اکانت\nوضعیت فعلی: {status_txt}\nصف شماره‌ها: {get_queue_count()}",
            reply_markup=get_creation_keyboard(),
        )
        return

    if text == "🛠 مدیریت اکانت ها":
        await update.message.reply_text("🛠 بخش مدیریت اکانت‌ها:", reply_markup=get_management_keyboard())
        return

    if text == "📊 آمار اکانت ها":
        await update.message.reply_text(_format_accounts_stats_text(), reply_markup=get_main_keyboard())
        return

    if text == "⚙️ تنظیمات":
        await update.message.reply_text("⚙️ منوی تنظیمات:", reply_markup=get_settings_keyboard())
        return

    if text == "▶️ شروع":
        cfg["active"] = True
        cfg["worker_autostart"] = True
        save_config(cfg)
        await update.message.reply_text(
            "▶️ ساخت اکانت و Worker خودکار فعال شدند. در صورت فعال بودن API رسیور مستقیم به آن ارسال می‌شود و در هر صورت فایل سشن برای ادمین ارسال می‌گردد.",
            reply_markup=get_creation_keyboard(),
        )
        return

    if text == "⏹ توقف":
        cfg["active"] = False
        cfg["worker_autostart"] = False
        save_config(cfg)
        await update.message.reply_text(
            "⏹ ساخت اکانت متوقف شد (Worker در حالت آماده/توقف قرار گرفت).",
            reply_markup=get_creation_keyboard(),
        )
        return

    if text == "📋 لیست اکانت‌ها":
        accs = list_accounts_filtered("all")
        if not accs:
            await update.message.reply_text("هیچ اکانتی ثبت نشده است.", reply_markup=get_management_keyboard())
            return
        lines = [f"📋 تعداد کل اکانت‌ها: {len(accs)}", ""]
        for idx, a in enumerate(accs[:40], 1):
            st_c = "✅" if a.get("code_received") else "⏳"
            st_d = "📦" if a.get("delivered") else "🆓"
            lines.append(f"{idx}. {a.get('phone')} ({a.get('country')}) {st_c} {st_d}")
        await update.message.reply_text("\n".join(lines)[:3900], reply_markup=get_management_keyboard())
        return

    if text == "⚙️ تنظیمات اکانت":
        await update.message.reply_text("⚙️ تنظیمات اکانت:", reply_markup=get_account_settings_keyboard())
        return

    if text == "🛡️ آنتی لاگین":
        cfg["anti_login"] = not bool(cfg.get("anti_login", True))
        save_config(cfg)
        status = "فعال ✅" if cfg["anti_login"] else "غیرفعال ❌"
        await update.message.reply_text(f"🛡️ آنتی لاگین: {status}", reply_markup=get_account_settings_keyboard())
        return

    if text == "📊 آمار شماره":
        await update.message.reply_text(_format_phone_stats_table()[:3900], reply_markup=get_settings_keyboard())
        return

    if text == "📤 خروجی شماره":
        admin_states[uid] = "MENU_EXPORT_NUMBERS"
        await update.message.reply_text(
            "📤 خروجی شماره\nیکی از دسته‌ها را انتخاب کنید تا فایل متنی (.txt) آن ارسال شود:",
            reply_markup=get_export_menu_keyboard(),
        )
        return

    if text == "🗑️ حذف":
        admin_states[uid] = "MENU_DELETE_NUMBERS"
        await update.message.reply_text(
            "🗑️ منوی حذف شماره‌ها\n"
            "• «همه»: پاک‌سازی کامل همه شماره‌ها و صف\n"
            "• «کد گرفته»: حذف شماره‌های کد گرفته و بازگرداندن شماره‌های کد نگرفته به چرخه اکانت‌سازی",
            reply_markup=get_delete_menu_keyboard(),
        )
        return

    if state == "MENU_EXPORT_NUMBERS" and text in ("کد گرفته", "کد نگرفته", "دریافت نشده"):
        mapping = {
            "کد گرفته": ("with_code", "کد گرفته"),
            "کد نگرفته": ("no_code", "کد نگرفته"),
            "دریافت نشده": ("undelivered", "دریافت نشده"),
        }
        status_key, label = mapping[text]
        fname, content, count = export_phones_txt_by_status(status_key)
        if count == 0:
            await update.message.reply_text(
                f"هیچ شماره‌ای در دسته «{label}» یافت نشد.",
                reply_markup=get_export_menu_keyboard(),
            )
            return
        bio = io.BytesIO(content)
        bio.name = fname
        await update.message.reply_document(
            document=bio,
            caption=f"📤 فایل شماره‌های «{label}» ({count} شماره)",
            reply_markup=get_export_menu_keyboard(),
        )
        return

    if state == "MENU_DELETE_NUMBERS" and text in ("همه", "کد گرفته"):
        if text == "همه":
            deleted, _ = delete_accounts_by_filter("all")
            admin_states.pop(uid, None)
            await update.message.reply_text(
                f"🗑️ همه شماره‌ها و صف پاک شدند. (تعداد اکانت‌های حذف‌شده: {deleted})",
                reply_markup=get_settings_keyboard(),
            )
            return
        if text == "کد گرفته":
            deleted, recycled = delete_accounts_by_filter("with_code")
            admin_states.pop(uid, None)
            await update.message.reply_text(
                f"✅ شماره‌های «کد گرفته» حذف شدند.\n"
                f"🗑 حذف‌شده از سیستم: {deleted}\n"
                f"♻️ شماره‌های کد نگرفته بازگردانده‌شده به چرخه اکانت‌سازی: {recycled}\n"
                f"📥 کل صف فعلی: {get_queue_count()}",
                reply_markup=get_settings_keyboard(),
            )
            return

    if text == "📁 ارسال فایل شماره‌ها":
        admin_states[uid] = "WAIT_PHONES"
        await update.message.reply_text(
            f"فایل .txt شماره‌ها را بفرستید یا شماره‌ها را (هر خط یک شماره) ارسال کنید.\nصف فعلی: {get_queue_count()}",
            reply_markup=get_phones_keyboard(),
        )
        return

    if text == "🧹 پاک‌سازی صف":
        clear_phone_queue()
        await update.message.reply_text("🧹 صف شماره‌های ارسال‌نشده پاک شد.", reply_markup=get_phones_keyboard())
        return

    if text == "🌍 تغییر کشور":
        admin_states[uid] = "WAIT_COUNTRY"
        await update.message.reply_text(
            f"کشور فعلی: {cfg.get('country', 'USA')}. یکی از دکمه‌ها را بزنید یا کد کشور را بفرستید:",
            reply_markup=get_country_keyboard(),
        )
        return

    if text == "ایمیل 📧":
        await update.message.reply_text(
            _format_email_settings_text(cfg),
            reply_markup=get_email_menu_keyboard(cfg.get("email_server")),
        )
        return

    if text == "پروکسی 🌐":
        await update.message.reply_text(
            _format_proxy_settings_text(cfg),
            reply_markup=get_proxy_menu_keyboard(),
        )
        return

    if text == "تحویل اکانت 📦":
        mode = get_delivery_mode(cfg)
        await update.message.reply_text(
            f"📦 روش تحویل اکانت فعلی: {mode}",
            reply_markup=get_delivery_menu_keyboard(mode),
        )
        return

    if "سشن (Session)" in text:
        cfg["delivery_mode"] = "session"
        cfg["delivery_method"] = "سشن (Session) 📁"
        save_config(cfg)
        await update.message.reply_text("✅ روش تحویل روی Session تنظیم شد.", reply_markup=get_delivery_menu_keyboard("session"))
        return
    if "زیپ (Zip)" in text:
        cfg["delivery_mode"] = "zip"
        cfg["delivery_method"] = "زیپ (Zip) 🗜️"
        save_config(cfg)
        await update.message.reply_text("✅ روش تحویل روی Zip تنظیم شد.", reply_markup=get_delivery_menu_keyboard("zip"))
        return
    if "JSONL" in text:
        cfg["delivery_mode"] = "jsonl"
        cfg["delivery_method"] = "JSONL 📄"
        save_config(cfg)
        await update.message.reply_text("✅ روش تحویل روی JSONL تنظیم شد.", reply_markup=get_delivery_menu_keyboard("jsonl"))
        return

    if text == "وضعیت پل 🔌":
        await update.message.reply_text(_format_bridge_status_text(cfg), reply_markup=get_settings_keyboard())
        return

    srv_triggers = [
        (("1️⃣ Venus Server 1", "✅ Venus Server 1"), "1"),
        (("2️⃣ Venus Server 2", "✅ Venus Server 2"), "2"),
        (("🐱 MeowMail Server", "✅ MeowMail Server"), "meowmail"),
        (("📨 Catchmail.io Server", "✅ Catchmail.io Server"), "catchmail"),
    ]
    for prefixes, srv_val in srv_triggers:
        if any(text.startswith(p) for p in prefixes):
            cfg["email_server"] = srv_val
            save_config(cfg)
            await update.message.reply_text(
                _format_email_settings_text(cfg),
                reply_markup=get_email_menu_keyboard(srv_val),
            )
            return

    prompts = {
        "🔑 Set Venus API Key": ("SET_VENUS_KEY", "Venus API Key را ارسال کنید:"),
        "🔗 Set Venus API URL": ("SET_VENUS_URL", "Venus API URL را ارسال کنید:"),
        "🔑 Set MeowMail API Key": ("SET_MEOWMAIL_KEY", "MeowMail API Key را ارسال کنید:"),
        "🌐 Set MeowMail Domain": ("SET_MEOWMAIL_DOMAIN", "MeowMail Domain را ارسال کنید:"),
        "🔑 Set Catchmail API Key": ("SET_CATCHMAIL_KEY", "Catchmail API Key را ارسال کنید:"),
        "🌐 Set Catchmail Domain": ("SET_CATCHMAIL_DOMAIN", "Catchmail Domain را ارسال کنید:"),
        "➕ Add Proxy": ("ADD_PROXY", "پروکسی‌ها را (هر خط یک مورد) ارسال کنید:"),
        "🔑 Set Proxy Token": ("SET_PROXY_TOKEN", "Proxy Token را ارسال کنید:"),
        "⚡ Set Proxy API URL": ("SET_PROXY_URL", "Proxy API URL را ارسال کنید:"),
    }
    if text in prompts:
        st, q = prompts[text]
        admin_states[uid] = st
        await update.message.reply_text(q)
        return

    if text == "🗑 Delete All Proxies":
        save_proxies_list([])
        await update.message.reply_text("🗑 همه پروکسی‌ها حذف شدند.", reply_markup=get_proxy_menu_keyboard())
        return

    if text == "📋 View Proxies":
        plist = get_proxies_list()
        msg = "لیست پروکسی‌ها خالی است." if not plist else f"📋 تعداد: {len(plist)}\n" + "\n".join(plist[:30])
        await update.message.reply_text(msg, reply_markup=get_proxy_menu_keyboard())
        return

    if text == "لاگ و عیب‌یابی 📋":
        errs = get_recent_errors(10)
        body = "\n".join(f"• {e}" for e in errs) if errs else "هیچ خطای جدیدی ثبت نشده است."
        await update.message.reply_text(
            f"📋 لاگ و عیب‌یابی\n\nآخرین خطاها ({len(errs)}):\n{body}",
            reply_markup=get_logs_menu_keyboard(),
        )
        return
    if text == "📜 نمایش آخرین خطاها":
        errs = get_recent_errors(20)
        body = "\n".join(f"• {e}" for e in errs) if errs else "هیچ خطایی ثبت نشده است."
        await update.message.reply_text(
            f"📜 آخرین خطاها ({len(errs)}):\n\n{body}"[:3900],
            reply_markup=get_logs_menu_keyboard(),
        )
        return
    if text == "🧹 پاک‌سازی لاگ خطاها":
        clear_worker_errors()
        await update.message.reply_text("🧹 لیست خطاهای Worker پاک‌سازی شد.", reply_markup=get_logs_menu_keyboard())
        return
    if text == "🩺 بررسی سلامت (Health Check)":
        await update.message.reply_text(_format_health_check_text(cfg), reply_markup=get_logs_menu_keyboard())
        return
    if text == "📥 دانلود لاگ JSON":
        errs = get_recent_errors(50)
        payload = json.dumps(
            {"exported_at": datetime.datetime.now().isoformat(), "errors": errs},
            ensure_ascii=False, indent=2
        ).encode("utf-8")
        bio = io.BytesIO(payload)
        bio.name = f"worker_logs_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        await update.message.reply_document(
            document=bio, caption=f"📥 فایل لاگ خطاها ({len(errs)} مورد)",
            reply_markup=get_logs_menu_keyboard(),
        )
        return

    if text == "مدیریت Workerها ⚙️":
        await update.message.reply_text(_format_worker_status_text(), reply_markup=get_workers_menu_keyboard())
        return
    if text == "📊 وضعیت زنده Worker":
        await update.message.reply_text(_format_worker_status_text(), reply_markup=get_workers_menu_keyboard())
        return
    if text == "▶️ فعال‌سازی Worker":
        cfg["active"] = True
        cfg["worker_autostart"] = True
        save_config(cfg)
        await update.message.reply_text("▶️ Worker و پردازش صف فعال شدند.", reply_markup=get_workers_menu_keyboard())
        return
    if text == "⏹ توقف امن Worker":
        cfg["active"] = False
        cfg["worker_autostart"] = False
        save_config(cfg)
        await update.message.reply_text("⏹ فرمان توقف امن ثبت شد.", reply_markup=get_workers_menu_keyboard())
        return
    if text == "🔄 ریستارت منطقی Worker":
        cfg["active"] = False
        cfg["worker_autostart"] = False
        save_config(cfg)
        cfg["active"] = True
        cfg["worker_autostart"] = True
        save_config(cfg)
        await update.message.reply_text("🔄 ریستارت منطقی Worker انجام شد (Stop → Start).", reply_markup=get_workers_menu_keyboard())
        return

    if text == "بکاپ و خروجی 💾":
        st = get_worker_status_summary()
        await update.message.reply_text(
            f"💾 بکاپ و خروجی\n\n👤 اکانت‌ها: {st['accounts_count']}\n📥 صف شماره‌ها: {st['queue_count']}\n⚠️ خطاها: {st['errors_count']}",
            reply_markup=get_backup_menu_keyboard(),
        )
        return
    if text == "💾 دریافت بکاپ کامل (JSON)":
        snap = get_db_snapshot()
        payload = json.dumps(snap, ensure_ascii=False, indent=2).encode("utf-8")
        bio = io.BytesIO(payload)
        bio.name = f"controller_backup_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        await update.message.reply_document(
            document=bio, caption="💾 بکاپ کامل دیتابیس (kv_store)",
            reply_markup=get_backup_menu_keyboard(),
        )
        return
    if text == "📤 خروجی صف شماره‌ها (TXT)":
        queue = kv_get("pending_phones_queue", [])
        if not isinstance(queue, list) or not queue:
            await update.message.reply_text("صف شماره‌ها در حال حاضر خالی است.", reply_markup=get_backup_menu_keyboard())
            return
        lines_out = []
        for item in queue:
            if isinstance(item, dict):
                lines_out.append(str(item.get("phone", "")))
            else:
                lines_out.append(str(item))
        bio = io.BytesIO("\n".join(lines_out).encode("utf-8"))
        bio.name = f"pending_queue_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        await update.message.reply_document(
            document=bio, caption=f"📤 خروجی صف شماره‌ها ({len(lines_out)} مورد)",
            reply_markup=get_backup_menu_keyboard(),
        )
        return
    if text == "📊 آمار دیتابیس":
        st = get_worker_status_summary()
        await update.message.reply_text(
            f"📊 آمار دیتابیس\n\n👤 اکانت‌های ثبت‌شده: {st['accounts_count']}\n📥 شماره‌های در صف: {st['queue_count']}\n⚠️ خطاهای ثبت‌شده: {st['errors_count']}\n🌐 تعداد پروکسی‌ها: {len(get_proxies_list())}",
            reply_markup=get_backup_menu_keyboard(),
        )
        return

    await update.message.reply_text("گزینه نامعتبر است.", reply_markup=get_main_keyboard())


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _deny_non_admin(update):
        return
    if update.callback_query:
        await update.callback_query.answer()


def main():
    if os.getenv("DISABLE_KEEPALIVE", "0") != "1":
        start_keep_alive()
    request = HTTPXRequest(connect_timeout=30.0, read_timeout=30.0, write_timeout=30.0, pool_timeout=30.0)
    app = ApplicationBuilder().token(TOKEN).request(request).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    logger.info("Controller Bot v9 started (Manual handoff + single-session logout + receiver API).")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
