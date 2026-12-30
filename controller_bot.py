# -*- coding: utf-8 -*-
import os
import io
import base64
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

from receiver_bridge import init_db, kv_get, kv_set, decrypt_session
from bot_patch_helpers import (
    list_accounts_filtered,
    delete_accounts_by_filter,
    get_delivery_mode,
    build_delivery_artifacts,
)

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

DEFAULT_CONFIG: Dict[str, Any] = {
    "active": True,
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


def get_avatars_list() -> List[Dict[str, Any]]:
    av = kv_get("avatars_list", [])
    return av if isinstance(av, list) else []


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


def get_main_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["🚀 ساخت اکانت", "🛠 مدیریت اکانت ها"],
        ["📊 آمار اکانت ها"],
        ["⚙️ تنظیمات"],
    ], resize_keyboard=True)


def get_creation_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["▶️ شروع", "⏹ توقف"],
        ["🔙 بازگشت به منوی اصلی"],
    ], resize_keyboard=True)


def get_management_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["📋 لیست اکانت‌ها", "⚙️ تنظیمات اکانت"],
        ["🔙 بازگشت به منوی اصلی"],
    ], resize_keyboard=True)


def get_logout_choice_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["همه 🗑️", "شماره 📱"],
        ["🔙 بازگشت به مدیریت اکانت ها"],
    ], resize_keyboard=True)


def get_target_selection_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["همه 🗑️", "شماره 📱"],
        ["🔙 بازگشت به تنظیمات اکانت"],
    ], resize_keyboard=True)


def get_anti_login_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["فعال ✅", "غیر فعال ❌"],
        ["🔙 بازگشت به تنظیمات اکانت"],
    ], resize_keyboard=True)


def get_account_settings_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["خروج از حساب ها ❌", "🛡️ آنتی لاگین"],
        ["📝 تنظیم رمز دو مرحله‌ای", "🔐 رمز دو مرحله‌ای"],
        ["🗑️ حذف رمز دو مرحله‌ای", "👁️ نمایش رمز دو مرحله‌ای"],
        ["🔎 بررسی حساب ها"],
        ["🔙 بازگشت به مدیریت اکانت ها"],
    ], resize_keyboard=True)


def get_settings_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["📁 ارسال فایل شماره‌ها", "🌍 تغییر کشور"],
        ["پروکسی 🌐", "ایمیل 📧"],
        ["عکس‌ها 🖼️", "رمز دو مرحله‌ای 🔐"],
        ["حذف 🗑️", "خروجی 📥"],
        ["تحویل اکانت 📦", "آمار 📊"],
        ["🔙 بازگشت به منوی اصلی"],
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


def get_photos_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["ارسال عکس 🖼️", "حذف عکس‌ها ❌"],
        ["🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_tfa_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["فعال ✅", "غیر فعال ❌"],
        ["🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_delete_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["همه 🗑️", "کد گرفته ها 📄"],
        ["🔙 بازگشت به تنظیمات"],
    ], resize_keyboard=True)


def get_export_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([
        ["دریافتی ها ✅", "دریافت نشده ها 🆓"],
        ["کد نگرفته ها ⏳", "🔙 بازگشت به تنظیمات"],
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


def _country_inline_keyboard(prefix: str) -> InlineKeyboardMarkup:
    by_country = kv_get("accounts_by_country", {})
    if not isinstance(by_country, dict) or not by_country:
        return InlineKeyboardMarkup([[InlineKeyboardButton("Empty", callback_data="noop")]])
    buttons = []
    for country, phones in sorted(by_country.items()):
        count = len(phones) if isinstance(phones, list) else 0
        if count > 0:
            buttons.append([InlineKeyboardButton(f"{country} ({count})", callback_data=f"{prefix}:{country}")])
    if not buttons:
        buttons.append([InlineKeyboardButton("Empty", callback_data="noop")])
    return InlineKeyboardMarkup(buttons)


def _format_email_settings_text(cfg: Dict[str, Any]) -> str:
    srv = str(cfg.get("email_server", "meowmail"))
    if srv in ("mail_tm", "meowmail", "vookmail"):
        server_display = "MeowMail Server"
    elif srv == "catchmail":
        server_display = "Catchmail.io Server"
    else:
        server_display = f"Venus Server {srv}"
    e_price = float((cfg.get("prices") or {}).get("MailTM", 0.01))
    vm_key = str(cfg.get("meowmail_api_key") or DEFAULT_MEOWMAIL_API_KEY or "").strip()
    vm_dom = str(cfg.get("meowmail_domain") or "").strip() or "meowmail.in"
    cm_key = str(cfg.get("catchmail_api_key") or DEFAULT_CATCHMAIL_API_KEY or "").strip()
    cm_dom = str(cfg.get("catchmail_domain") or "").strip() or "catchmail.io"
    venus_key = str(cfg.get("email_token") or DEFAULT_VENUS_API_KEY or "").strip()
    venus_url = str(cfg.get("email_api_url") or DEFAULT_VENUS_BASE_URL or "").strip()
    return (
        "📧 **تنظیمات سرور ایمیل**\n\n"
        f"🟢 **سرور فعال:** `{server_display}`\n"
        f"💵 **قیمت ایمیل:** `${e_price:.3f} USD`\n"
        f"🔑 **Venus API Key:** `{'Configured' if venus_key else 'Not Set'}`\n"
        f"🔗 **Venus API URL:** `{venus_url}`\n"
        f"🔑 **MeowMail API Key:** `{'Configured' if vm_key else 'Not Set'}`\n"
        f"🌐 **MeowMail Domain:** `{vm_dom}`\n"
        f"🔑 **Catchmail API Key:** `{'Configured' if cm_key else 'Not Set'}`\n"
        f"🌐 **Catchmail Domain:** `{cm_dom}`\n\n"
        "سرور مورد نظر را انتخاب کنید:"
    )


def _format_proxy_settings_text(cfg: Dict[str, Any]) -> str:
    plist = get_proxies_list()
    p_tok = str(cfg.get("proxy_token") or "").strip()
    p_url = str(cfg.get("proxy_api_url") or "").strip()
    return (
        "🌐 **مدیریت پروکسی**\n\n"
        f"📦 **تعداد پروکسی‌ها:** `{len(plist)}`\n"
        f"🔑 **Proxy Token:** `{'Configured' if p_tok else 'Not Set'}`\n"
        f"⚡ **Proxy API URL:** `{p_url or 'Not Set'}`"
    )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    admin_states.pop(user.id, None)
    await update.message.reply_text(
        f"سلام {user.first_name}! به پنل کنترل و مدیریت خوش آمدید:",
        reply_markup=get_main_keyboard(user.id),
    )


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id != ADMIN_ID:
        return
    if admin_states.get(user_id) != "WAITING_AVATAR":
        return
    photos = update.message.photo or []
    if not photos:
        return
    photo = photos[-1]
    raw_bytes = bytes(await (await photo.get_file()).download_as_bytearray())
    avatars = get_avatars_list()
    avatars.append({
        "file_id": photo.file_id,
        "b64": base64.b64encode(raw_bytes).decode("ascii"),
    })
    kv_set("avatars_list", avatars)
    admin_states.pop(user_id, None)
    await update.message.reply_text(
        f"✅ عکس پروفایل ذخیره شد (تعداد کل عکس‌ها: {len(avatars)}).",
        reply_markup=get_photos_menu_keyboard(),
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    user_id = update.effective_user.id
    state = admin_states.get(user_id)
    cfg = get_config()

    if text in ("🔙 بازگشت به منوی اصلی", "🔙 User Menu"):
        admin_states.pop(user_id, None)
        await update.message.reply_text("به منوی اصلی برگشتید:", reply_markup=get_main_keyboard(user_id))
        return

    if text == "🔙 بازگشت به تنظیمات":
        admin_states.pop(user_id, None)
        await update.message.reply_text("⚙️ منوی مدیریت و تنظیمات:", reply_markup=get_settings_keyboard())
        return

    if text == "🔙 بازگشت به مدیریت اکانت ها":
        admin_states.pop(user_id, None)
        await update.message.reply_text("بخش مدیریت اکانت‌ها:", reply_markup=get_management_keyboard())
        return

    if text == "📊 آمار اکانت ها":
        accounts = kv_get("accounts_pool", {})
        by_country = kv_get("accounts_by_country", {})
        proxies = get_proxies_list()
        avatars = get_avatars_list()
        pending_nums = kv_get("uploaded_numbers_lines", [])
        lines = [
            "📊 **آمار جامع سیستم:**",
            f"• کل اکانت‌ها: `{len(accounts)}`",
            f"• شماره‌های صف انتظار: `{len(pending_nums) if isinstance(pending_nums, list) else 0}`",
            f"• تعداد کشورها: `{len(by_country)}`",
            f"• پروکسی‌های ذخیره‌شده: `{len(proxies)}`",
            f"• عکس‌های پروفایل: `{len(avatars)}`",
            f"• نوع تحویل فعال: `{get_delivery_mode(cfg)}`",
            f"• سرور ایمیل فعال: `{cfg.get('email_server')}`",
            f"• وضعیت سیستم: `{'ONLINE 🟢' if cfg.get('active') else 'OFFLINE 🔴'}`",
        ]
        if by_country:
            lines.append("\n🌍 تفکیک کشوری:")
            for c, phones in sorted(by_country.items()):
                lines.append(f"  - `{c}`: {len(phones) if isinstance(phones, list) else 0}")
        await update.message.reply_text("\n".join(lines), parse_mode="Markdown")
        return

    if user_id != ADMIN_ID:
        return

    if text == "⚙️ Admin Panel":
        admin_states.pop(user_id, None)
        await update.message.reply_text("⚙️ پنل ادمین:", reply_markup=get_admin_keyboard())
        return

    if text == "🚀 ساخت اکانت":
        status_text = "🟢 فعال" if cfg.get("active", True) else "🔴 متوقف"
        await update.message.reply_text(
            f"بخش ساخت اکانت (وضعیت: {status_text}):",
            reply_markup=get_creation_keyboard(),
        )
        return

    if text == "▶️ شروع":
        cfg["active"] = True
        save_config(cfg)
        await update.message.reply_text("▶️ وضعیت ساخت اکانت روی **فعال 🟢** تنظیم شد.", parse_mode="Markdown", reply_markup=get_creation_keyboard())
        return

    if text == "⏹ توقف":
        cfg["active"] = False
        save_config(cfg)
        await update.message.reply_text("⏹ وضعیت ساخت اکانت روی **متوقف 🔴** تنظیم شد.", parse_mode="Markdown", reply_markup=get_creation_keyboard())
        return

    if text == "🛠 مدیریت اکانت ها":
        await update.message.reply_text("بخش مدیریت اکانت‌ها:", reply_markup=get_management_keyboard())
        return

    if text == "📋 لیست اکانت‌ها":
        accounts = kv_get("accounts_pool", {})
        if not accounts:
            await update.message.reply_text("❌ هیچ اکانتی ثبت نشده است.")
            return
        lines = [f"📋 **لیست اکانت‌ها ({len(accounts)}):**"]
        for p in list(accounts.keys())[:40]:
            lines.append(f"• `{p}`")
        await update.message.reply_text("\n".join(lines), parse_mode="Markdown")
        return

    if text == "⚙️ تنظیمات اکانت":
        anti_status = "روشن 🟢" if cfg.get("anti_login", True) else "خاموش 🔴"
        tfa_pass = cfg.get("password_2fa") or "تنظیم نشده"
        await update.message.reply_text(
            f"⚙️ **تنظیمات اکانت**\n• رمز دو مرحله‌ای: `{cfg.get('use_2fa', False)}`\n• رمز ثبت‌شده: `{tfa_pass}`\n• آنتی لاگین: {anti_status}",
            parse_mode="Markdown",
            reply_markup=get_account_settings_keyboard(),
        )
        return

    if text == "🛡️ آنتی لاگین":
        cfg["anti_login"] = not cfg.get("anti_login", True)
        save_config(cfg)
        await update.message.reply_text(
            f"🛡️ آنتی لاگین: `{'روشن 🟢' if cfg['anti_login'] else 'خاموش 🔴'}`",
            parse_mode="Markdown",
            reply_markup=get_account_settings_keyboard(),
        )
        return

    if text == "📝 تنظیم رمز دو مرحله‌ای":
        admin_states[user_id] = "WAITING_2FA_PASS"
        await update.message.reply_text("رمز عبور جدید دو مرحله‌ای را ارسال کنید:")
        return

    if state == "WAITING_2FA_PASS":
        cfg["password_2fa"] = text
        cfg["use_2fa"] = True
        save_config(cfg)
        admin_states.pop(user_id, None)
        await update.message.reply_text("✅ رمز دو مرحله‌ای ذخیره شد.", reply_markup=get_account_settings_keyboard())
        return

    if text == "🗑️ حذف رمز دو مرحله‌ای":
        cfg["password_2fa"] = ""
        cfg["use_2fa"] = False
        save_config(cfg)
        await update.message.reply_text("✅ رمز دو مرحله‌ای حذف شد.", reply_markup=get_account_settings_keyboard())
        return

    if text == "👁️ نمایش رمز دو مرحله‌ای":
        await update.message.reply_text(f"🔐 رمز دو مرحله‌ای فعلی: `{cfg.get('password_2fa') or 'تنظیم نشده'}`", parse_mode="Markdown")
        return

    if text == "⚙️ تنظیمات":
        admin_states.pop(user_id, None)
        await update.message.reply_text("⚙️ منوی مدیریت و تنظیمات:", reply_markup=get_settings_keyboard())
        return

    if text == "📁 ارسال فایل شماره‌ها":
        admin_states[user_id] = "WAITING_NUMBERS_TXT"
        await update.message.reply_text("فایل `numbers.txt` را ارسال کنید:")
        return

    if text == "🌍 تغییر کشور":
        admin_states[user_id] = "WAITING_COUNTRY"
        await update.message.reply_text("نام کشور جدید را وارد کنید:")
        return

    if state == "WAITING_COUNTRY":
        cfg["country"] = text.upper()
        save_config(cfg)
        admin_states.pop(user_id, None)
        await update.message.reply_text(f"✅ کشور به `{cfg['country']}` تغییر یافت.", parse_mode="Markdown", reply_markup=get_settings_keyboard())
        return

    # پروکسی
    if text == "پروکسی 🌐":
        proxies = get_proxies_list()
        await update.message.reply_text(
            f"🌐 **منوی مدیریت پروکسی‌ها**\n• تعداد پروکسی‌ها: `{len(proxies)}`",
            parse_mode="Markdown",
            reply_markup=get_proxy_menu_keyboard(),
        )
        return

    if text == "➕ Add Proxy":
        admin_states[user_id] = "WAITING_PROXIES"
        await update.message.reply_text(
            "پروکسی‌ها را (هر خط یک پروکسی، مثلاً `socks5://user:pass@host:port`) ارسال کنید یا `clear` بفرستید:",
            parse_mode="Markdown",
            reply_markup=ReplyKeyboardMarkup([["🔙 بازگشت به تنظیمات"]], resize_keyboard=True),
        )
        return

    if state == "WAITING_PROXIES":
        if text.lower() == "clear":
            save_proxies_list([])
            admin_states.pop(user_id, None)
            await update.message.reply_text("✅ همه پروکسی‌ها پاک شدند.", reply_markup=get_proxy_menu_keyboard())
            return
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        existing = get_proxies_list()
        existing.extend(lines)
        save_proxies_list(existing)
        admin_states.pop(user_id, None)
        await update.message.reply_text(f"✅ {len(lines)} پروکسی اضافه شد (مجموع: {len(existing)}).", reply_markup=get_proxy_menu_keyboard())
        return

    if text == "🗑 Delete All Proxies":
        save_proxies_list([])
        kv_set("proxy_cursor", 0)
        await update.message.reply_text("🗑️ فایل/لیست پروکسی‌ها پاک شد.", reply_markup=get_proxy_menu_keyboard())
        return

    if text == "📋 View Proxies":
        proxies = get_proxies_list()
        if not proxies:
            await update.message.reply_text("❌ هیچ پروکسی‌ای ثبت نشده است.", reply_markup=get_proxy_menu_keyboard())
            return
        preview = "\n".join(f"{i+1}. `{p}`" for i, p in enumerate(proxies[:30]))
        await update.message.reply_text(f"📋 **پروکسی‌ها ({len(proxies)}):**\n\n{preview}", parse_mode="Markdown", reply_markup=get_proxy_menu_keyboard())
        return

    if text == "🔑 Set Proxy Token":
        admin_states[user_id] = "WAITING_PROXY_TOKEN"
        curr = cfg.get("proxy_token") or "تنظیم نشده"
        await update.message.reply_text(f"🔑 توکن فعلی: `{curr}`\nتوکن جدید را ارسال کنید:", parse_mode="Markdown", reply_markup=ReplyKeyboardMarkup([["🔙 بازگشت به تنظیمات"]], resize_keyboard=True))
        return

    if state == "WAITING_PROXY_TOKEN":
        cfg["proxy_token"] = "" if text.lower() in ("clear", "none") else text
        save_config(cfg)
        admin_states.pop(user_id, None)
        await update.message.reply_text("✅ توکن پروکسی ذخیره شد.", reply_markup=get_proxy_menu_keyboard())
        return

    if text == "⚡ Set Proxy API URL":
        admin_states[user_id] = "WAITING_PROXY_API"
        curr = cfg.get("proxy_api_url") or "تنظیم نشده"
        await update.message.reply_text(f"⚡ API فعلی: `{curr}`\nآدرس API جدید را ارسال کنید:", parse_mode="Markdown", reply_markup=ReplyKeyboardMarkup([["🔙 بازگشت به تنظیمات"]], resize_keyboard=True))
        return

    if state == "WAITING_PROXY_API":
        cfg["proxy_api_url"] = "" if text.lower() in ("clear", "none") else text
        save_config(cfg)
        admin_states.pop(user_id, None)
        await update.message.reply_text("✅ آدرس API پروکسی ذخیره شد.", reply_markup=get_proxy_menu_keyboard())
        return

    # ایمیل
    if text == "ایمیل 📧":
        curr = str(cfg.get("email_server", "meowmail"))
        await update.message.reply_text(
            _format_email_settings_text(cfg),
            parse_mode="Markdown",
            reply_markup=get_email_menu_keyboard(curr),
        )
        return

    if text in (
        "1️⃣ Venus Server 1", "2️⃣ Venus Server 2", "🐱 MeowMail Server", "📨 Catchmail.io Server",
        "✅ Venus Server 1 (Active)", "✅ Venus Server 2 (Active)", "✅ MeowMail Server (Active)", "✅ Catchmail.io Server (Active)",
    ):
        if "Catchmail.io" in text:
            selected = "catchmail"
        elif "MeowMail" in text:
            selected = "meowmail"
        elif "Server 2" in text:
            selected = "2"
        else:
            selected = "1"
        cfg["email_server"] = selected
        save_config(cfg)
        await update.message.reply_text(
            f"✅ سرور ایمیل فعال به `{selected}` تغییر یافت.\n\n" + _format_email_settings_text(cfg),
            parse_mode="Markdown",
            reply_markup=get_email_menu_keyboard(selected),
        )
        return

    email_prompts = {
        "🔑 Set Venus API Key": "WAITING_VENUS_KEY",
        "🔗 Set Venus API URL": "WAITING_VENUS_URL",
        "🔑 Set MeowMail API Key": "WAITING_MEOW_KEY",
        "🌐 Set MeowMail Domain": "WAITING_MEOW_DOM",
        "🔑 Set Catchmail API Key": "WAITING_CM_KEY",
        "🌐 Set Catchmail Domain": "WAITING_CM_DOM",
    }
    if text in email_prompts:
        admin_states[user_id] = email_prompts[text]
        await update.message.reply_text(
            f"مقدار جدید برای **{text}** را ارسال کنید (یا `clear`):",
            parse_mode="Markdown",
            reply_markup=ReplyKeyboardMarkup([["🔙 بازگشت به تنظیمات"]], resize_keyboard=True),
        )
        return

    email_key_map = {
        "WAITING_VENUS_KEY": "email_token",
        "WAITING_VENUS_URL": "email_api_url",
        "WAITING_MEOW_KEY": "meowmail_api_key",
        "WAITING_MEOW_DOM": "meowmail_domain",
        "WAITING_CM_KEY": "catchmail_api_key",
        "WAITING_CM_DOM": "catchmail_domain",
    }
    if state in email_key_map:
        val = "" if text.lower() in ("clear", "none", "default") else text
        cfg[email_key_map[state]] = val
        save_config(cfg)
        admin_states.pop(user_id, None)
        await update.message.reply_text(
            "✅ ذخیره شد!\n\n" + _format_email_settings_text(cfg),
            parse_mode="Markdown",
            reply_markup=get_email_menu_keyboard(str(cfg.get("email_server", "meowmail"))),
        )
        return

    # عکس‌ها
    if text == "عکس‌ها 🖼️":
        avatars = get_avatars_list()
        await update.message.reply_text(
            f"🖼️ مدیریت عکس‌ها (تعداد فعلی: {len(avatars)}):",
            reply_markup=get_photos_menu_keyboard(),
        )
        return
    if text == "ارسال عکس 🖼️":
        admin_states[user_id] = "WAITING_AVATAR"
        await update.message.reply_text("عکس مورد نظر را ارسال کنید.")
        return
    if text == "حذف عکس‌ها ❌":
        kv_set("avatars_list", [])
        await update.message.reply_text("🗑️ عکس‌ها حذف شدند.", reply_markup=get_photos_menu_keyboard())
        return

    # رمز دو مرحله‌ای
    if text == "رمز دو مرحله‌ای 🔐":
        await update.message.reply_text("🔐 تنظیمات رمز دو مرحله‌ای:", reply_markup=get_tfa_menu_keyboard())
        return
    if text == "فعال ✅":
        cfg["use_2fa"] = True
        save_config(cfg)
        await update.message.reply_text("✅ رمز دو مرحله‌ای فعال شد.", reply_markup=get_tfa_menu_keyboard())
        return
    if text == "غیر فعال ❌":
        cfg["use_2fa"] = False
        save_config(cfg)
        await update.message.reply_text("❌ رمز دو مرحله‌ای غیرفعال شد.", reply_markup=get_tfa_menu_keyboard())
        return

    # حذف واقعی
    if text == "حذف 🗑️":
        await update.message.reply_text("🗑️ بخش حذف اطلاعات:", reply_markup=get_delete_menu_keyboard())
        return
    if text == "همه 🗑️":
        deleted = delete_accounts_by_filter("all")
        await update.message.reply_text(f"✅ {deleted} اکانت حذف شد.", reply_markup=get_delete_menu_keyboard())
        return
    if text == "کد گرفته ها 📄":
        deleted = delete_accounts_by_filter("with_code")
        await update.message.reply_text(f"✅ {deleted} اکانت کدگرفته حذف شد.", reply_markup=get_delete_menu_keyboard())
        return

    # خروجی واقعی با رعایت نوع تحویل فعال (پیش‌فرض: session)
    if text == "خروجی 📥":
        await update.message.reply_text("📥 انتخاب بخش خروجی:", reply_markup=get_export_menu_keyboard())
        return
    if text in ("دریافتی ها ✅", "دریافت نشده ها 🆓", "کد نگرفته ها ⏳"):
        mode_map = {
            "دریافتی ها ✅": "delivered",
            "دریافت نشده ها 🆓": "undelivered",
            "کد نگرفته ها ⏳": "no_code",
        }
        mode_key = mode_map[text]
        items = list_accounts_filtered(mode_key)
        delivery_mode = get_delivery_mode(cfg)
        artifacts = build_delivery_artifacts(items, mode=delivery_mode, prefix=f"export_{mode_key}")
        for filename, content, caption in artifacts[:20]:
            buf = io.BytesIO(content)
            buf.name = filename
            await update.message.reply_document(document=buf, caption=caption)
        if len(artifacts) > 20:
            await update.message.reply_text(f"ℹ️ {len(artifacts) - 20} فایل سشن دیگر نیز آماده است؛ برای خروجی یک‌جا نوع تحویل را روی Zip بگذارید.")
        return

    # تحویل اکانت (پیش‌فرض: session)
    if text == "تحویل اکانت 📦":
        curr_mode = get_delivery_mode(cfg)
        await update.message.reply_text(
            f"📦 نحوه تحویل اکانت به ادمین\n• حالت فعال: `{curr_mode}` (پیش‌فرض: `session`)",
            parse_mode="Markdown",
            reply_markup=get_delivery_menu_keyboard(curr_mode),
        )
        return
    if text in (
        "سشن (Session) 📁", "✅ سشن (Session) 📁",
        "زیپ (Zip) 🗜️", "✅ زیپ (Zip) 🗜️",
        "JSONL 📄", "✅ JSONL 📄",
    ):
        if "زیپ" in text or "Zip" in text:
            selected_mode = "zip"
            label = "زیپ (Zip) 🗜️"
        elif "JSONL" in text:
            selected_mode = "jsonl"
            label = "JSONL 📄"
        else:
            selected_mode = "session"
            label = "سشن (Session) 📁"
        cfg["delivery_mode"] = selected_mode
        cfg["delivery_method"] = label
        save_config(cfg)
        await update.message.reply_text(
            f"✅ نوع تحویل به ادمین روی «{label}» تنظیم شد.",
            reply_markup=get_delivery_menu_keyboard(selected_mode),
        )
        return

    if text == "آمار 📊":
        accounts = kv_get("accounts_pool", {})
        by_country = kv_get("accounts_by_country", {})
        await update.message.reply_text(
            f"🔢 **آمار شماره‌ها**\n• کل: `{len(accounts)}`\n• کشورها: `{len(by_country)}`\n• تحویل فعال: `{get_delivery_mode(cfg)}`",
            parse_mode="Markdown",
            reply_markup=get_settings_keyboard(),
        )
        return

    if text == "⚙️ System Toggle":
        cfg["active"] = not cfg.get("active", True)
        save_config(cfg)
        await update.message.reply_text(f"Status: {'ONLINE 🟢' if cfg['active'] else 'OFFLINE 🔴'}")
        return

    if text == "🗑️ Delete by Country":
        await update.message.reply_text(
            "Select a country to **DELETE** its numbers from the database:",
            parse_mode="Markdown",
            reply_markup=_country_inline_keyboard("del_country"),
        )
        return

    if text == "📤 Export by Country":
        await update.message.reply_text(
            "Select a country to **EXPORT** its numbers & sessions:",
            parse_mode="Markdown",
            reply_markup=_country_inline_keyboard("exp_country"),
        )
        return

    if text == "💵 Set Email Price":
        admin_states[user_id] = "WAITING_PRICE"
        await update.message.reply_text("Enter new price (USD):", reply_markup=ReplyKeyboardMarkup([["🔙 بازگشت به منوی اصلی"]], resize_keyboard=True))
        return

    if state == "WAITING_PRICE":
        try:
            cfg.setdefault("prices", {})["MailTM"] = round(max(0.0, float(text)), 4)
            save_config(cfg)
            admin_states.pop(user_id, None)
            await update.message.reply_text("✅ Price updated.", reply_markup=get_admin_keyboard())
        except ValueError:
            await update.message.reply_text("❌ Invalid number.")


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id != ADMIN_ID:
        return
    state = admin_states.get(user_id)
    doc = update.message.document
    if not doc:
        return
    raw_bytes = bytes(await (await doc.get_file()).download_as_bytearray())
    content = raw_bytes.decode("utf-8", errors="ignore")

    if state == "WAITING_PROXIES":
        lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
        existing = get_proxies_list()
        existing.extend(lines)
        save_proxies_list(existing)
        admin_states.pop(user_id, None)
        await update.message.reply_text(f"✅ {len(lines)} پروکسی از فایل ذخیره شد.", reply_markup=get_proxy_menu_keyboard())
        return

    if state == "WAITING_NUMBERS_TXT":
        lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
        kv_set("uploaded_numbers_lines", lines)
        admin_states.pop(user_id, None)
        await update.message.reply_text(f"✅ فایل شماره‌ها ({len(lines)} خط) ذخیره شد.", reply_markup=get_settings_keyboard())


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data or ""
    await query.answer()

    if query.from_user.id != ADMIN_ID:
        return

    if data.startswith("del_country:"):
        country = data.split(":", 1)[1]
        by_country = kv_get("accounts_by_country", {})
        accounts = kv_get("accounts_pool", {})
        phones = by_country.pop(country, [])
        for p in phones:
            accounts.pop(p, None)
        kv_set("accounts_by_country", by_country)
        kv_set("accounts_pool", accounts)
        await query.edit_message_text(f"🗑️ Deleted `{len(phones)}` accounts for country `{country}`.", parse_mode="Markdown")
        return

    if data.startswith("exp_country:"):
        country = data.split(":", 1)[1]
        by_country = kv_get("accounts_by_country", {})
        accounts = kv_get("accounts_pool", {})
        phones = by_country.get(country, [])
        records = []
        for p in phones:
            rec = accounts.get(p, {})
            if isinstance(rec, dict):
                item = dict(rec)
                item["phone"] = p
                item["string_session_plain"] = decrypt_session(rec.get("string_session", ""))
                records.append(item)
        delivery_mode = get_delivery_mode(get_config())
        artifacts = build_delivery_artifacts(records, mode=delivery_mode, prefix=f"accounts_{country}")
        for filename, content, caption in artifacts[:20]:
            buf = io.BytesIO(content)
            buf.name = filename
            await query.message.reply_document(document=buf, caption=caption)
        return


def main():
    if os.getenv("DISABLE_KEEPALIVE", "0") != "1":
        start_keep_alive()
    request = HTTPXRequest(connection_pool_size=20, connect_timeout=20.0, read_timeout=30.0)
    app = ApplicationBuilder().token(TOKEN).request(request).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(handle_callback))
    logger.info("Controller Bot is running...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
