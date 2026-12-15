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
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardButton, InlineKeyboardMarkup, InputFile
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes, ApplicationBuilder
from telegram.request import HTTPXRequest
from faker import Faker

# ==========================================
# تنظیمات ثبت خطا (Logging & Error Handler)
# ==========================================
logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logging.error(f"⚠️ خطای پیش‌بینی نشده در ربات: {context.error}", exc_info=context.error)

# ==========================================
# تنظیمات پیش‌فرض
# ==========================================
DEFAULT_VENUS_API_KEY = "7587257111:KxJDbyeLJqhnGSTEdKhV"
DEFAULT_VENUS_BASE_URL = "https://venusads.ir/api/V1/email/"
MAIL_TM_BASE = "https://api.mail.tm"
CATCHMAIL_BASE = "https://api.catchmail.io"
CATCHMAIL_DEFAULT_DOMAIN = "catchmail.io"
IRAN_TZ = timezone(timedelta(hours=3, minutes=30))

# دیکشنری مدیریت تعداد تلاش‌های هر requestID برای ایمیل
email_retry_counts = {}

# صف نگهداری ایمیل‌های پیش‌ساخته برای سرعت بالا
mail_tm_pool = []
catchmail_pool = []

# ==========================================
# سرور وب جهت بیدار نگه داشتن ربات (Fix Sleep)
# ==========================================
class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-type', 'text/plain')
        self.end_headers()
        self.wfile.write(b"Bot is alive and running!")
        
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
# تنظیمات اصلی ربات
# ==========================================
TOKEN = "8380472678:AAHWi79071QJ1mrmuPi8nyFdAHeBasdj9o4"
ADMIN_ID = 8093069505

fake_en = Faker('en_US')
fake_zh = Faker('zh_CN')

# ==========================================
# مدیریت پایگاه داده (SQLite)
# ==========================================
DB_FILE = "bot_database.db"

def init_sqlite_db():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS kv_store (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    ''')
    conn.commit()
    conn.close()

init_sqlite_db()

def load_db(name, default):
    conn = sqlite3.connect(DB_FILE)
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
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    val_str = json.dumps(data_obj, ensure_ascii=False)
    cursor.execute("INSERT OR REPLACE INTO kv_store (key, value) VALUES (?, ?)", (name, val_str))
    conn.commit()
    conn.close()

async def save_db_async(name, data_obj):
    await asyncio.to_thread(save_db, name, data_obj)

data = load_db("data", {"USA": [], "China": [], "used_names": []})
emails_db = load_db("emails", {"emails": []})
proxies_db = load_db("proxies", {"proxies": []})
users_db = load_db("users", {})
history_db = load_db("history", [])
config_db = load_db("config", {"active": True, "email_token": DEFAULT_VENUS_API_KEY, "email_api_url": DEFAULT_VENUS_BASE_URL, "email_server": "mail_tm"})
mail_tokens_db = load_db("mail_tokens", {})

admin_states = {}

# ==========================================
# تابع ایجاد فایل فشرده پشتیبان دیتابیس
# ==========================================
def create_backup_zip():
    backup_filename = "database_backup.zip"
    db_files = [DB_FILE]
    with zipfile.ZipFile(backup_filename, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for filename in db_files:
            if os.path.exists(filename):
                zipf.write(filename)
    return backup_filename

async def send_database_backup(bot, chat_id, caption_text, reply_markup=None):
    backup_filename = await asyncio.to_thread(create_backup_zip)
    if not os.path.exists(backup_filename):
        raise FileNotFoundError(f"فایل پشتیبان {backup_filename} یافت نشد.")
    with open(backup_filename, "rb") as f:
        await bot.send_document(
            chat_id=chat_id,
            document=f,
            filename=backup_filename,
            caption=caption_text,
            parse_mode="Markdown",
            reply_markup=reply_markup
        )

# ==========================================
# توابع مربوط به Mail.tm (بهینه‌سازی شده و آنی)
# ==========================================
async def create_mail_tm_account():
    client_kwargs = {"timeout": 15.0}
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            domains_res = await client.get(f"{MAIL_TM_BASE}/domains")
            if domains_res.status_code != 200:
                return None, None
                
            domains = domains_res.json().get("hydra:member", [])
            if not domains:
                return None, None
            domain = domains[0]["domain"]

            username = f"user_{int(time.time())}_{random.randint(1000, 9999)}"
            password = "SecurePassword123!"
            address = f"{username}@{domain}"

            reg_res = await client.post(f"{MAIL_TM_BASE}/accounts", json={
                "address": address,
                "password": password
            })
            
            if reg_res.status_code in [200, 201]:
                token_res = await client.post(f"{MAIL_TM_BASE}/token", json={
                    "address": address,
                    "password": password
                })
                if token_res.status_code in [200, 201]:
                    token = token_res.json().get("token")
                    if token:
                        return address, token
    except Exception as e:
        print(f"Exception in create_mail_tm_account: {e}")
    return None, None

# ==========================================
# توابع مربوط به Catchmail (مطابق مستندات رسمی API)
# ==========================================
catchmail_last_request_ts = 0.0
catchmail_lock = asyncio.Lock()

def generate_catchmail_address(domain="catchmail.io"):
    clean_domain = domain.strip().lstrip("@")
    username = f"tg{int(time.time())}{random.randint(1000, 9999)}"
    return f"{username}@{clean_domain}"

def extract_otp_from_text(raw_text):
    if not raw_text:
        return None
    clean_text = re.sub(r'<[^>]+>', ' ', str(raw_text))
    clean_text = re.sub(r'\s+', ' ', clean_text)
    codes = re.findall(r'\b\d{5,6}\b', clean_text)
    if codes:
        return codes[-1]
    return None

def get_catchmail_headers():
    headers = {"Accept": "application/json"}
    api_key = (config_db.get("catchmail_api_key") or os.environ.get("CATCHMAIL_API_KEY") or "").strip()
    if api_key:
        headers["X-API-Key"] = api_key
    return headers

async def catchmail_get(client, url, params):
    global catchmail_last_request_ts
    headers = get_catchmail_headers()
    has_api_key = "X-API-Key" in headers

    async with catchmail_lock:
        if not has_api_key:
            elapsed = time.monotonic() - catchmail_last_request_ts
            if catchmail_last_request_ts > 0 and elapsed < 20.5:
                await asyncio.sleep(20.5 - elapsed)

        res = await client.get(url, params=params, headers=headers)
        catchmail_last_request_ts = time.monotonic()

        if res.status_code == 429:
            retry_after = res.headers.get("Retry-After")
            try:
                wait_sec = float(retry_after) if retry_after else 20.5
            except ValueError:
                wait_sec = 20.5
            await asyncio.sleep(min(max(wait_sec, 1.0), 30.0))
            res = await client.get(url, params=params, headers=headers)
            catchmail_last_request_ts = time.monotonic()

        return res

async def check_catchmail_code(email_address):
    if not email_address:
        return {"status": "error", "error": "آدرس ایمیل نامعتبر است."}

    client_kwargs = {"timeout": 25.0}
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            mailbox_res = await catchmail_get(
                client,
                f"{CATCHMAIL_BASE}/api/v1/mailbox",
                {"address": email_address}
            )
            if mailbox_res.status_code == 429:
                retry_after = mailbox_res.headers.get("Retry-After", "20")
                return {"status": "rate_limit", "retry_after": retry_after}

            if mailbox_res.status_code != 200:
                logging.error(f"Catchmail mailbox error ({email_address}): HTTP {mailbox_res.status_code} - {mailbox_res.text[:200]}")
                return {"status": "error", "error": f"HTTP {mailbox_res.status_code}"}

            mailbox_data = mailbox_res.json()
            messages = mailbox_data.get("messages", [])
            if not messages:
                return {"status": "empty"}

            for msg in messages[:3]:
                msg_id = msg.get("id")
                if not msg_id:
                    continue

                # ابتدا موضوع پیام در لیست بررسی می‌شود تا در صورت وجود کد، درخواست اضافه ارسال نشود
                subject_code = extract_otp_from_text(msg.get("subject") or "")
                if subject_code:
                    return {"status": "ok", "code": subject_code}

                msg_res = await catchmail_get(
                    client,
                    f"{CATCHMAIL_BASE}/api/v1/message/{msg_id}",
                    {"mailbox": email_address}
                )
                if msg_res.status_code == 429:
                    retry_after = msg_res.headers.get("Retry-After", "20")
                    return {"status": "rate_limit", "retry_after": retry_after}

                if msg_res.status_code == 200:
                    msg_data = msg_res.json()
                    body = msg_data.get("body")
                    body_text = ""
                    body_html = ""
                    if isinstance(body, dict):
                        body_text = body.get("text") or ""
                        body_html = body.get("html") or ""
                    elif isinstance(body, str):
                        body_text = body

                    combined = " ".join([
                        str(msg_data.get("subject") or ""),
                        str(body_html),
                        str(body_text),
                    ])
                    code = extract_otp_from_text(combined)
                    if code:
                        return {"status": "ok", "code": code}

            return {"status": "empty"}
    except Exception as e:
        logging.error(f"Exception in check_catchmail_code ({email_address}): {e}")
        return {"status": "error", "error": str(e)}

# پس‌زمینه برای ساخت ایمیل‌های آماده در صف (Mail.tm)
async def prefetch_mail_tm_pool():
    global mail_tm_pool
    while True:
        try:
            if len(mail_tm_pool) < 5:  # همیشه تا ۵ ایمیل آماده در صف نگه دار
                addr, token = await create_mail_tm_account()
                if addr and token:
                    mail_tm_pool.append({"address": addr, "token": token})
                await asyncio.sleep(3)
            else:
                await asyncio.sleep(20)
        except Exception as e:
            print(f"Error in prefetch pool: {e}")
            await asyncio.sleep(10)

# پس‌زمینه برای آماده‌سازی آدرس‌های Catchmail در صف
async def prefetch_catchmail_pool():
    global catchmail_pool
    while True:
        try:
            if len(catchmail_pool) < 5:
                domain = config_db.get("catchmail_domain", CATCHMAIL_DEFAULT_DOMAIN)
                addr = generate_catchmail_address(domain)
                if addr and addr not in catchmail_pool:
                    catchmail_pool.append(addr)
                await asyncio.sleep(2)
            else:
                await asyncio.sleep(20)
        except Exception as e:
            print(f"Error in prefetch catchmail pool: {e}")
            await asyncio.sleep(10)

async def check_mail_tm_code(token):
    client_kwargs = {"timeout": 15.0}

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            headers = {"Authorization": f"Bearer {token}"}
            messages_res = await client.get(f"{MAIL_TM_BASE}/messages", headers=headers)
            
            if messages_res.status_code != 200:
                return None
                
            messages = messages_res.json().get("hydra:member", [])
            
            if messages:
                msg_id = messages[0]["id"]
                msg_res = await client.get(f"{MAIL_TM_BASE}/messages/{msg_id}", headers=headers)
                if msg_res.status_code == 200:
                    msg_data = msg_res.json()
                    content = msg_data.get("text", "") or msg_data.get("intro", "")
                    
                    codes = re.findall(r'\b\d{5,6}\b', content)
                    if codes:
                        return codes[-1]
    except Exception as e:
        print(f"Exception in check_mail_tm_code: {e}")
    return None

# ==========================================
# توابع کمکی زمان و مصرف روزانه
# ==========================================
def get_today_str():
    return datetime.now(IRAN_TZ).strftime('%Y-%m-%d')

def get_today_usage(user_id, item_type):
    today_str = get_today_str()
    count = 0
    for h in history_db:
        record_date = h.get("date")
        if not record_date:
            record_date = datetime.fromtimestamp(h["ts"], IRAN_TZ).strftime('%Y-%m-%d')
        
        record_type = h.get("type", "number")
        if str(h["user_id"]) == str(user_id) and record_type == item_type and record_date == today_str:
            count += 1
    return count

async def get_unique_name(country):
    while True:
        if country == "China":
            name = f"{fake_zh.first_name()} {fake_zh.last_name()}"
        else:
            name = f"{fake_en.first_name()} {fake_en.last_name()}"
            
        if name not in data["used_names"]:
            data["used_names"].append(name)
            await save_db_async("data", data)
            return name

async def log_action(user_id, item_type):
    global history_db
    user_str = str(user_id)
    if user_str not in users_db:
        users_db[user_str] = {"limit": 0, "total_used_numbers": 0, "total_used_emails": 0, "total_used": 0, "banned": False, "approved": True, "last_proxy_idx": -1}
    
    if item_type == "number":
        users_db[user_str]["total_used_numbers"] = users_db[user_str].get("total_used_numbers", users_db[user_str].get("total_used", 0)) + 1
    elif item_type == "email":
        users_db[user_str]["total_used_emails"] = users_db[user_str].get("total_used_emails", 0) + 1

    await save_db_async("users", users_db)
    
    today_str = get_today_str()
    history_db.append({"user_id": user_id, "type": item_type, "ts": time.time(), "date": today_str})
    
    history_db = [h for h in history_db if h.get("date", datetime.fromtimestamp(h["ts"], IRAN_TZ).strftime('%Y-%m-%d')) == today_str]
    
    await save_db_async("history", history_db)

def process_data_line(line, country="USA"):
    line = line.strip()
    if not line:
        return None, None
        
    link_match = re.search(r'(https?://[^\s]+)', line)
    if not link_match:
        return None, None
        
    link = link_match.group(1).strip()
    remainder = line.replace(link, "")
    phone = re.sub(r'\D', '', remainder)
    
    if country == "USA" and phone.startswith('1'):
        phone = phone[1:]
    elif country == "China" and phone.startswith('86'):
        phone = phone[2:]
        
    if not phone:
        return None, None
        
    return link, phone

# ==========================================
# کیبوردها
# ==========================================
def get_main_keyboard(user_id):
    keys = [
        ["🇨🇳 چین", "🇺🇸 آمریکا"],
        ["📩 دریافت ایمیل"],
        ["👤 حساب کاربری"]
    ]
    if user_id == ADMIN_ID:
        keys.append(["⚙️ پنل مدیریت"])
    return ReplyKeyboardMarkup(keys, resize_keyboard=True)

def get_admin_keyboard():
    return ReplyKeyboardMarkup([
        ["➕ افزودن فایل شماره", "📊 آمار"],
        ["🗑 حذف", "📥 خروجی"],
        ["👤 اختصاص سقف روزانه کاربر", "🌐 مدیریت پروکسی و ایمیل"],
        ["⚙️ فعال/غیرفعال سیستم", "📁 ارسال فایل دیتابیس"],
        ["🔙 بازگشت به منوی اصلی"]
    ], resize_keyboard=True)

def get_services_keyboard():
    return ReplyKeyboardMarkup([
        ["🌐 پروکسی", "📧 ایمیل"],
        ["🔙 بازگشت به تنظیمات"]
    ], resize_keyboard=True)

def get_email_admin_keyboard(current_server="1"):
    s1 = "✅ سرور 1 ونوس (فعال)" if str(current_server) == "1" else "1️⃣ سرور 1 ونوس"
    s2 = "✅ سرور 2 ونوس (فعال)" if str(current_server) == "2" else "2️⃣ سرور 2 ونوس"
    s3 = "✅ سایت Mail.tm (فعال)" if str(current_server) == "mail_tm" else "🌐 سایت Mail.tm"
    s4 = "✅ سایت Catchmail (فعال)" if str(current_server) == "catchmail" else "📩 سایت Catchmail"
    return ReplyKeyboardMarkup([
        [s1, s2],
        [s3, s4],
        ["🔑 کلید API Catchmail", "🌐 دامنه Catchmail"],
        ["🔙 بازگشت به تنظیمات"]
    ], resize_keyboard=True)

def get_stats_keyboard():
    return ReplyKeyboardMarkup([["🔢 شماره ها", "👥 کاربران"], ["🔙 بازگشت به تنظیمات"]], resize_keyboard=True)

def get_delete_keyboard():
    return ReplyKeyboardMarkup([["♻️ کد گرفته ها", "🗑 همه"], ["🔙 بازگشت به تنظیمات"]], resize_keyboard=True)

def get_export_keyboard():
    return ReplyKeyboardMarkup([["✅ دریافتی ها", "🆓 دریافت نشده ها"], ["⏳ کد نگرفته ها"], ["🔙 بازگشت به تنظیمات"]], resize_keyboard=True)

def get_target_keyboard():
    return ReplyKeyboardMarkup([["🌐 همه", "👤 فرد خاص"], ["🔙 بازگشت به تنظیمات"]], resize_keyboard=True)
    
def get_limit_target_keyboard():
    return ReplyKeyboardMarkup([["👥 همه کاربران", "👤 فرد خاص"], ["🔙 بازگشت به تنظیمات"]], resize_keyboard=True)

def get_proxy_admin_keyboard():
    return ReplyKeyboardMarkup([
        ["➕ افزودن پروکسی", "🗑 حذف پروکسی"],
        ["🔑 دریافت توکن پروکسی", "⚡ دریافت API پروکسی"],
        ["🔙 بازگشت به تنظیمات"]
    ], resize_keyboard=True)

def get_cancel_keyboard(back_text="🔙 بازگشت به تنظیمات"):
    return ReplyKeyboardMarkup([[back_text]], resize_keyboard=True)

def get_country_upload_keyboard():
    return ReplyKeyboardMarkup([["🇨🇳 چین (آپلود)", "🇺🇸 آمریکا (آپلود)"], ["🔙 بازگشت به تنظیمات"]], resize_keyboard=True)

def get_toggle_keyboard():
    return ReplyKeyboardMarkup([["🤖 کل ربات", "👤 مسدود/آزاد کاربر"], ["🔙 بازگشت به تنظیمات"]], resize_keyboard=True)

# ==========================================
# هندلرهای اصلی
# ==========================================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.message.from_user
    user_id = user.id
    user_str = str(user_id)

    if user_id == ADMIN_ID:
        await update.message.reply_text("👋 سلام مدیر گرامی! به ربات خوش آمدید.", reply_markup=get_main_keyboard(user_id))
        return

    if not config_db.get("active", True):
        await update.message.reply_text("ربات خاموش است")
        return

    if user_str not in users_db:
        users_db[user_str] = {"limit": 0, "total_used_numbers": 0, "total_used_emails": 0, "total_used": 0, "banned": False, "approved": False, "last_proxy_idx": -1}
        await save_db_async("users", users_db)

    user_data = users_db[user_str]

    if user_data.get("banned", False):
        await update.message.reply_text("شما دسترسی به ربات ندارید")
        return

    if user_data.get("approved", False):
        await update.message.reply_text("👋 به ربات دریافت شماره و ایمیل خوش آمدید.", reply_markup=get_main_keyboard(user_id))
        return

    await update.message.reply_text("⏳ درخواست دسترسی شما به ادمین ارسال شد. لطفاً منتظر تایید باشید.")

    username_str = f"@{user.username}" if user.username else "ندارد"
    admin_msg = (
        f"📥 **درخواست دسترسی جدید!**\n\n"
        f"👤 **نام:** {user.first_name}\n"
        f"🆔 **آیدی عددی:** `{user_id}`\n"
        f"🏷 **یوزرنیم:** {username_str}"
    )
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ تایید", callback_data=f"user_approve_{user_id}"),
            InlineKeyboardButton("❌ رد / مسدود", callback_data=f"user_reject_{user_id}")
        ]
    ])
    try:
        await context.bot.send_message(chat_id=ADMIN_ID, text=admin_msg, parse_mode="Markdown", reply_markup=keyboard)
    except Exception as e:
        pass

async def send_export_file(update, export_lines, filename="export.txt"):
    if not export_lines:
        await update.message.reply_text("❌ رکوردی با این مشخصات یافت نشد.", reply_markup=get_admin_keyboard())
        return
    
    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(export_lines))
        
    with open(filename, "rb") as doc_f:
        await update.message.reply_document(
            document=doc_f,
            filename=filename,
            caption=f"📥 **خروجی شماره‌ها**\n\nتعداد کل: `{len(export_lines)}` عدد",
            parse_mode="Markdown",
            reply_markup=get_admin_keyboard()
        )

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    user_id = update.message.from_user.id
    user_str = str(user_id)

    if user_id != ADMIN_ID:
        if not config_db.get("active", True):
            await update.message.reply_text("ربات خاموش است")
            return
            
        user_data = users_db.get(user_str, {})
        if user_data.get("banned", False):
            await update.message.reply_text("شما دسترسی به ربات ندارید")
            return
            
        if not user_data.get("approved", False):
            await update.message.reply_text("⏳ درخواست شما در انتظار تایید ادمین است.")
            return

    state = admin_states.get(user_id)

    if text == "🔙 بازگشت به منوی اصلی":
        admin_states.pop(user_id, None)
        await update.message.reply_text("🏠 منوی اصلی:", reply_markup=get_main_keyboard(user_id))
        return
    elif text == "🔙 بازگشت به تنظیمات" and user_id == ADMIN_ID:
        admin_states.pop(user_id, None)
        await update.message.reply_text("⚙️ پنل مدیریت:", reply_markup=get_admin_keyboard())
        return

    if text == "👤 حساب کاربری":
        user_info = users_db.get(user_str, {})
        limit = user_info.get("limit", 0)
        limit_text = "نامحدود" if limit == 0 else str(limit)
        
        today_numbers = get_today_usage(user_id, "number")
        total_numbers = user_info.get("total_used_numbers", user_info.get("total_used", 0))
        
        info = (f"👤 **اطلاعات حساب شما**\n\n"
                f"🆔 آیدی شما: `{user_id}`\n\n"
                f"🔢 **آمار شماره‌های مجازی:**\n"
                f"▫️ دریافتی در امروز: `{today_numbers}` عدد\n"
                f"▫️ کل دریافتی: `{total_numbers}` عدد\n"
                f"▫️ سقف مجاز روزانه: `{limit_text}`\n")
        await update.message.reply_text(info, parse_mode="Markdown")
        return

    if text in ["🇨🇳 چین", "🇺🇸 آمریکا", "📩 دریافت ایمیل"]:
        user_info = users_db.get(user_str, {})
        limit = user_info.get("limit", 0)
        
        if text == "📩 دریافت ایمیل":
            email_server = config_db.get("email_server", "mail_tm")
            
            if email_server == "mail_tm":
                email_addr, mail_token = None, None
                if mail_tm_pool:
                    item = mail_tm_pool.pop(0)
                    email_addr, mail_token = item["address"], item["token"]
                else:
                    email_addr, mail_token = await create_mail_tm_account()

                if email_addr and mail_token:
                    req_key = f"mailtm_{int(time.time())}_{random.randint(1000, 9999)}"
                    mail_tokens_db[req_key] = mail_token
                    await save_db_async("mail_tokens", mail_tokens_db)

                    await log_action(user_id, "email")
                    msg = f"`{email_addr}`"
                    markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔄 دریافت کد", callback_data=f"get_code_mtm_{req_key}")]])
                    await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=markup)
                else:
                    await update.message.reply_text("❌ خطا در دریافت ایمیل از Mail.tm. لطفاً دوباره تلاش کنید.")
                return

            if email_server == "catchmail":
                domain = config_db.get("catchmail_domain", CATCHMAIL_DEFAULT_DOMAIN)
                email_addr = None
                if catchmail_pool:
                    email_addr = catchmail_pool.pop(0)
                else:
                    email_addr = generate_catchmail_address(domain)

                if email_addr:
                    req_key = f"cm_{int(time.time())}_{random.randint(1000, 9999)}"
                    mail_tokens_db[req_key] = email_addr
                    await save_db_async("mail_tokens", mail_tokens_db)

                    await log_action(user_id, "email")
                    msg = f"`{email_addr}`"
                    markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔄 دریافت کد", callback_data=f"get_code_cm_{req_key}")]])
                    await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=markup)
                else:
                    await update.message.reply_text("❌ خطا در ساخت ایمیل Catchmail. لطفاً دوباره تلاش کنید.")
                return

            api_key = config_db.get("email_token", DEFAULT_VENUS_API_KEY)
            base_url = config_db.get("email_api_url", DEFAULT_VENUS_BASE_URL)
            if not base_url.endswith("/"): base_url += "/"
            
            url = f"{base_url}getEmail/?key={api_key}&server={email_server}"
            
            try:
                async with httpx.AsyncClient() as client:
                    response = await client.get(url, timeout=10.0)
                    try:
                        res = response.json()
                    except Exception:
                        res = response.text
            except Exception as e:
                await update.message.reply_text(f"❌ خطا در اتصال به سرور:\n`{e}`", parse_mode="Markdown")
                return

            email_addr = None
            req_id = None

            if isinstance(res, dict):
                email_addr = res.get("email")
                req_id = res.get("requestID") or res.get("id") or res.get("request_id")

            if email_addr and req_id:
                await log_action(user_id, "email")
                msg = f"`{email_addr}`"
                markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔄 دریافت کد", callback_data=f"get_code_api_{req_id}")]])
                await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=markup)
            else:
                await update.message.reply_text("❌ ایمیل جدیدی موجود نیست یا سرور پاسخی نداد.")
            return

        if "آمریکا" in text or "چین" in text:
            today_numbers = get_today_usage(user_id, "number")
            if limit > 0 and today_numbers >= limit:
                await update.message.reply_text("🚫 سقف مجاز روزانه شما برای دریافت شماره به پایان رسیده است. (این سقف امشب ساعت ۱۲ مجدداً صفر می‌شود)")
                return

            country = "China" if "چین" in text else "USA"
            country_fa = "چین" if country == "China" else "آمریکا"
            flag = "🇨🇳" if country == "China" else "🇺🇸"
            
            free_items = [i for i, n in enumerate(data[country]) if n["status"] == "free"]
            if not free_items:
                await update.message.reply_text("❌ شماره جدیدی در این دسته موجود نیست.")
                return
            
            idx = free_items[0]
            item_val = data[country][idx]["number"]
            identity = data[country][idx].get("identity")
            if not identity:
                identity = await get_unique_name(country)
            
            data[country][idx]["status"] = "used"
            data[country][idx]["user_id"] = user_id
            data[country][idx]["has_code"] = False
            await save_db_async("data", data)
            
            await log_action(user_id, "number")

            if len(free_items) - 1 == 19:
                try:
                    await context.bot.send_message(
                        chat_id=ADMIN_ID,
                        text=f"⚠️ **هشدار اتمام موجودی!**\n\nتعداد شماره‌های آزاد کشور **{country_fa}** به زیر ۲۰ عدد رسیده است. لطفاً فایل جدید آپلود کنید.",
                        parse_mode="Markdown"
                    )
                except:
                    pass
            
            msg = (
                f"🌍 اطلاعات شماره\n\n"
                f"{flag} کشور : {country_fa}\n"
                f"📱 شماره : `{item_val}`\n"
                f"👤 `{identity}`\n"
                f"❤️🌚"
            )
            
            if proxies_db.get("proxies"):
                proxy_list = proxies_db["proxies"]
                last_idx = users_db[user_str].get("last_proxy_idx", -1)
                next_idx = (last_idx + 1) % len(proxy_list)
                
                selected_proxy = proxy_list[next_idx]
                users_db[user_str]["last_proxy_idx"] = next_idx
                await save_db_async("users", users_db)
                
                proxy_btn = InlineKeyboardButton("🔗 دریافت پروکسی", url=selected_proxy)
            else:
                proxy_btn = InlineKeyboardButton("🔗 پروکسی موجود نیست", callback_data="no_proxy")

            markup = InlineKeyboardMarkup([
                [proxy_btn],
                [InlineKeyboardButton("📲 دریافت کد", callback_data=f"get_code_number_{country}_{idx}")]
            ])
            
            await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=markup)
            return

    if user_id != ADMIN_ID:
        return

    if text == "⚙️ پنل مدیریت":
        await update.message.reply_text("به تنظیمات مدیریت خوش آمدید:", reply_markup=get_admin_keyboard())
        return

    if text == "📁 ارسال فایل دیتابیس":
        try:
            await send_database_backup(
                bot=context.bot,
                chat_id=user_id,
                caption_text="📁 **نسخه پشتیبان فعلی دیتابیس ربات**\n\nمی‌توانید این فایل را نزد خود نگه دارید یا در صورت ریستارت یا پرش سرور، آن را مجدداً به ربات ارسال کنید تا اطلاعات بازگردانی شود.",
                reply_markup=get_admin_keyboard()
            )
        except Exception as e:
            await update.message.reply_text(f"❌ خطا در ساخت/ارسال فایل پشتیبان: {e}", reply_markup=get_admin_keyboard())
        return

    if text in ["🌐 مدیریت پروکسی و ایمیل", "🌐 مدیریت پروکسی"]:
        await update.message.reply_text("⚙️ **منوی مدیریت پروکسی و ایمیل:**\n\nلطفاً بخش مورد نظر را انتخاب کنید:", reply_markup=get_services_keyboard(), parse_mode="Markdown")
        return

    if text == "🌐 پروکسی":
        await update.message.reply_text("🌐 **مدیریت پروکسی‌ها:**", reply_markup=get_proxy_admin_keyboard(), parse_mode="Markdown")
        return

    if text == "📧 ایمیل":
        curr_server = config_db.get("email_server", "mail_tm")
        if curr_server == "mail_tm":
            server_display = "سایت Mail.tm"
        elif curr_server == "catchmail":
            server_display = "سایت Catchmail"
        else:
            server_display = f"سرور {curr_server} ونوس"

        await update.message.reply_text(
            f"📧 **تنظیمات سرور دریافت ایمیل**\n\n"
            f"🟢 **سرور فعال فعلی:** `{server_display}`\n\n"
            f"لطفاً سرور یا سایت مورد نظر خود را جهت دریافت ایمیل انتخاب کنید:",
            reply_markup=get_email_admin_keyboard(curr_server),
            parse_mode="Markdown"
        )
        return

    if text == "🔑 کلید API Catchmail":
        admin_states[user_id] = "WAITING_CATCHMAIL_API_KEY"
        await update.message.reply_text(
            "🔑 لطفاً کلید عمومی API سایت Catchmail را ارسال کنید (جهت ارسال در هدر `X-API-Key` و حذف محدودیت ۲۰ ثانیه، یا برای حالت رایگان بدون کلید عدد `0` را بفرستید):",
            parse_mode="Markdown",
            reply_markup=get_cancel_keyboard()
        )
        return

    if state == "WAITING_CATCHMAIL_API_KEY":
        val = text.strip()
        config_db["catchmail_api_key"] = "" if val == "0" else val
        await save_db_async("config", config_db)
        msg_txt = "✅ حالت رایگان بدون API Key فعال شد." if val == "0" else "✅ کلید API سایت Catchmail با موفقیت ثبت شد."
        await update.message.reply_text(msg_txt, reply_markup=get_email_admin_keyboard(config_db.get("email_server", "mail_tm")))
        admin_states.pop(user_id, None)
        return

    if text == "🌐 دامنه Catchmail":
        admin_states[user_id] = "WAITING_CATCHMAIL_DOMAIN"
        curr_dom = config_db.get("catchmail_domain", CATCHMAIL_DEFAULT_DOMAIN)
        await update.message.reply_text(
            f"🌐 دامنه فعلی Catchmail: `{curr_dom}`\n\nلطفاً دامنه جدید (مثلاً `catchmail.io` یا دامنه اختصاصی متصل به `smtp.catchmail.io`) را ارسال کنید:",
            parse_mode="Markdown",
            reply_markup=get_cancel_keyboard()
        )
        return

    if state == "WAITING_CATCHMAIL_DOMAIN":
        new_dom = text.strip().lstrip("@")
        if new_dom:
            config_db["catchmail_domain"] = new_dom
            catchmail_pool.clear()
            await save_db_async("config", config_db)
            await update.message.reply_text(f"✅ دامنه Catchmail به `{new_dom}` تغییر یافت.", parse_mode="Markdown", reply_markup=get_email_admin_keyboard(config_db.get("email_server", "mail_tm")))
        admin_states.pop(user_id, None)
        return

    if text in [
        "1️⃣ سرور 1 ونوس", "2️⃣ سرور 2 ونوس", "🌐 سایت Mail.tm", "📩 سایت Catchmail",
        "✅ سرور 1 ونوس (فعال)", "✅ سرور 2 ونوس (فعال)", "✅ سایت Mail.tm (فعال)", "✅ سایت Catchmail (فعال)"
    ]:
        if "Mail.tm" in text:
            selected_server = "mail_tm"
            server_title = "سایت Mail.tm"
        elif "Catchmail" in text:
            selected_server = "catchmail"
            server_title = "سایت Catchmail"
        elif "سرور 2" in text or "سرور 2 ونوس" in text:
            selected_server = "2"
            server_title = "سرور 2 ونوس"
        else:
            selected_server = "1"
            server_title = "سرور 1 ونوس"

        config_db["email_server"] = selected_server
        await save_db_async("config", config_db)
        await update.message.reply_text(
            f"✅ **سرور دریافت ایمیل تغییر یافت!**\n\n"
            f"از این پس تمام درخواست‌های ایمیل و کد بر روی **{server_title}** انجام می‌شود.",
            reply_markup=get_email_admin_keyboard(selected_server),
            parse_mode="Markdown"
        )
        return

    if text == "📊 آمار":
        admin_states[user_id] = "STATS_MENU"
        await update.message.reply_text("📊 **بخش آمار:** لطفاً یک گزینه را انتخاب کنید:", reply_markup=get_stats_keyboard(), parse_mode="Markdown")
        return
        
    if state == "STATS_MENU":
        if text == "🔢 شماره ها":
            total_nums = 0
            total_used = 0
            total_has_code = 0
            total_no_code = 0
            total_free = 0

            for c in ["USA", "China"]:
                for n in data[c]:
                    total_nums += 1
                    if n.get("status") == "used":
                        total_used += 1
                        if n.get("has_code"): total_has_code += 1
                        else: total_no_code += 1
                    else:
                        total_free += 1
            
            stats_msg = (
                f"🔢 **آمار شماره‌های ربات**\n\n"
                f"🔹 **کل شماره‌های موجود:** `{total_nums}`\n"
                f"🔸 **شماره‌های دریافت شده:** `{total_used}`\n"
                f"   ├ ✅ کد گرفته‌ها: `{total_has_code}`\n"
                f"   └ ⏳ کد نگرفته‌ها: `{total_no_code}`\n\n"
                f"🆓 **شماره‌های آزاد (دریافت نشده):** `{total_free}`"
            )
            await update.message.reply_text(stats_msg, parse_mode="Markdown")
            
        elif text == "👥 کاربران":
            stats = "👥 **آمار اعضای ربات:**\n\n"
            for uid, info in users_db.items():
                status_str = "مسدود 🔴" if info.get('banned') else ("تاییدشده 🟢" if info.get('approved') else "در انتظار ⏳")
                total_n = info.get('total_used_numbers', info.get('total_used', 0))
                today_n = get_today_usage(uid, "number")
                stats += f"👤 آیدی: `{uid}` | وضعیت: {status_str}\n   ├ کل شماره‌ها: `{total_n}`\n   └ دریافت در 24 ساعت: `{today_n}`\n\n"
            await update.message.reply_text(stats if len(users_db) > 0 else "هیچ آماری ثبت نشده است.", parse_mode="Markdown")
        return

    if text == "🗑 حذف":
        admin_states[user_id] = "DELETE_MENU"
        await update.message.reply_text("🗑 **مدیریت حذف:** چه شماره‌هایی حذف شوند؟", reply_markup=get_delete_keyboard(), parse_mode="Markdown")
        return
        
    if state == "DELETE_MENU":
        if text == "♻️ کد گرفته ها":
            for country in ["USA", "China"]:
                new_list = []
                for n in data[country]:
                    if n.get("status") == "used":
                        if n.get("has_code", False):
                            continue
                        else:
                            n["status"] = "free"
                            n["user_id"] = None
                            new_list.append(n)
                    else:
                        new_list.append(n)
                data[country] = new_list
            await save_db_async("data", data)
            await update.message.reply_text("✅ شماره‌های **کد گرفته** پاک شدند و شماره‌های **کد نگرفته** با موفقیت به چرخه شماره‌دهی (آزاد) بازگشتند.", parse_mode="Markdown", reply_markup=get_admin_keyboard())
            admin_states.pop(user_id, None)
            
        elif text == "🗑 همه":
            data["USA"] = []
            data["China"] = []
            await save_db_async("data", data)
            await update.message.reply_text("✅ تمام شماره‌ها (آزاد و دست کاربر) از دیتابیس پاک شدند.", reply_markup=get_admin_keyboard())
            admin_states.pop(user_id, None)
        return

    if text == "📥 خروجی":
        admin_states[user_id] = "EXPORT_MENU"
        await update.message.reply_text("📥 **خروجی شماره‌ها:** از کدام بخش فایل خروجی می‌خواهید؟", reply_markup=get_export_keyboard(), parse_mode="Markdown")
        return
        
    if state == "EXPORT_MENU":
        if text == "✅ دریافتی ها":
            admin_states[user_id] = "EXPORT_USED"
            await update.message.reply_text("از دریافتی‌های کدام کاربران خروجی بگیرم؟", reply_markup=get_target_keyboard())
            
        elif text == "🆓 دریافت نشده ها":
            export_lines = []
            for country in ["USA", "China"]:
                for item in data.get(country, []):
                    if item.get("status") == "free":
                        phone = item.get("number", "")
                        link = item.get("link", "")
                        export_lines.append(f"{phone}:{link}" if link else phone)
            await send_export_file(update, export_lines, "free_numbers.txt")
            admin_states.pop(user_id, None)
            
        elif text == "⏳ کد نگرفته ها":
            admin_states[user_id] = "EXPORT_NOCODE"
            await update.message.reply_text("از کد نگرفته‌های کدام کاربران خروجی بگیرم؟", reply_markup=get_target_keyboard())
        return

    if state in ["EXPORT_USED", "EXPORT_NOCODE"]:
        if text == "🌐 همه":
            export_lines = []
            is_nocode = (state == "EXPORT_NOCODE")
            for country in ["USA", "China"]:
                for item in data.get(country, []):
                    if item.get("status") == "used":
                        if not is_nocode or not item.get("has_code", False):
                            phone = item.get("number", "")
                            link = item.get("link", "")
                            export_lines.append(f"{phone}:{link}" if link else phone)
            
            filename = "all_nocode.txt" if is_nocode else "all_used.txt"
            await send_export_file(update, export_lines, filename)
            admin_states.pop(user_id, None)
            
        elif text == "👤 فرد خاص":
            admin_states[user_id] = f"WAITING_{state}_ID"
            await update.message.reply_text("🆔 لطفاً آیدی عددی کاربر را بفرستید:")
        return

    if state and state.startswith("WAITING_EXPORT_"):
        try:
            target_id = int(text)
            export_lines = []
            is_nocode = ("NOCODE" in state)
            for country in ["USA", "China"]:
                for item in data.get(country, []):
                    if item.get("status") == "used" and item.get("user_id") == target_id:
                        if not is_nocode or not item.get("has_code", False):
                            phone = item.get("number", "")
                            link = item.get("link", "")
                            export_lines.append(f"{phone}:{link}" if link else phone)
            
            filename = f"user_{target_id}_{'nocode' if is_nocode else 'used'}.txt"
            await send_export_file(update, export_lines, filename)
        except ValueError:
            await update.message.reply_text("❌ لطفاً یک آیدی عددی معتبر وارد کنید.")
        
        admin_states.pop(user_id, None)
        return

    if text == "➕ افزودن فایل شماره":
        await update.message.reply_text("برای آپلود فایل، ابتدا کشور را انتخاب کنید:", reply_markup=get_country_upload_keyboard())
        return
        
    if text in ["🇨🇳 چین (آپلود)", "🇺🇸 آمریکا (آپلود)"]:
        admin_states[user_id] = "WAITING_FILE_CHINA" if "چین" in text else "WAITING_FILE_USA"
        await update.message.reply_text("📂 لطفاً فایل متنی (.txt) شماره‌ها و لینک‌ها را ارسال کنید:", reply_markup=get_cancel_keyboard())
        return

    if text == "👤 اختصاص سقف روزانه کاربر":
        admin_states[user_id] = "LIMIT_MENU"
        await update.message.reply_text("محدودیت سقف روزانه را برای چه کسانی اعمال می‌کنید؟", reply_markup=get_limit_target_keyboard())
        return
        
    if state == "LIMIT_MENU":
        if text == "👤 فرد خاص":
            admin_states[user_id] = "WAITING_LIMIT_ID"
            await update.message.reply_text("🆔 لطفاً آیدی عددی کاربر مورد نظر را بفرستید:", reply_markup=get_cancel_keyboard())
        elif text == "👥 همه کاربران":
            admin_states[user_id] = "WAITING_LIMIT_ALL_VAL"
            await update.message.reply_text("🔢 لطفاً تعداد سقف مجاز روزانه را برای تمامی کاربران ارسال کنید:", reply_markup=get_cancel_keyboard())
        return

    if state == "WAITING_LIMIT_ID":
        admin_states[user_id] = f"WAITING_LIMIT_VAL_{text}"
        await update.message.reply_text("🔢 حالا سقف مجاز روزانه را برای این کاربر بفرستید:")
        return
        
    if state and state.startswith("WAITING_LIMIT_VAL_"):
        target_id = state.split("_")[3]
        if target_id not in users_db:
            users_db[target_id] = {"limit": 0, "total_used_numbers": 0, "total_used_emails": 0, "total_used": 0, "banned": False, "approved": True, "last_proxy_idx": -1}
        users_db[target_id]["limit"] = int(text)
        await save_db_async("users", users_db)
        await update.message.reply_text("✅ سقف مجاز روزانه با موفقیت برای کاربر اعمال شد.", reply_markup=get_admin_keyboard())
        admin_states.pop(user_id, None)
        return
        
    if state == "WAITING_LIMIT_ALL_VAL":
        try:
            val = int(text)
            for uid in users_db:
                users_db[uid]["limit"] = val
            await save_db_async("users", users_db)
            await update.message.reply_text("✅ سقف مجاز روزانه با موفقیت برای تمامی کاربران اعمال شد.", reply_markup=get_admin_keyboard())
            admin_states.pop(user_id, None)
        except ValueError:
            await update.message.reply_text("❌ لطفاً یک عدد معتبر ارسال کنید.")
        return

    if text == "⚙️ فعال/غیرفعال سیستم":
        await update.message.reply_text("کدام بخش را می‌خواهید مدیریت کنید؟", reply_markup=get_toggle_keyboard())
        return
        
    if text == "🤖 کل ربات":
        config_db["active"] = not config_db.get("active", True)
        await save_db_async("config", config_db)
        status = "روشن 🟢" if config_db["active"] else "خاموش 🔴"
        await update.message.reply_text(f"وضعیت کل ربات: {status}")
        return
        
    if text == "👤 مسدود/آزاد کاربر":
        admin_states[user_id] = "WAITING_BAN_ID"
        await update.message.reply_text("🆔 آیدی عددی کاربر را جهت مسدودیت ارسال کنید:", reply_markup=get_cancel_keyboard())
        return
        
    if state == "WAITING_BAN_ID":
        target_id = text
        if target_id not in users_db:
            users_db[target_id] = {"limit": 0, "total_used_numbers": 0, "total_used_emails": 0, "total_used": 0, "banned": False, "approved": False, "last_proxy_idx": -1}
        users_db[target_id]["banned"] = not users_db[target_id]["banned"]
        await save_db_async("users", users_db)
        st = "مسدود شد 🔴" if users_db[target_id]["banned"] else "آزاد شد 🟢"
        await update.message.reply_text(f"✅ وضعیت کاربر {target_id}: {st}", reply_markup=get_admin_keyboard())
        admin_states.pop(user_id, None)
        return

    if text == "➕ افزودن پروکسی":
        admin_states[user_id] = "WAITING_PROXY"
        await update.message.reply_text("🔗 لطفاً پروکسی جدید را ارسال کنید (پشتیبانی از چند پروکسی در چند خط):", reply_markup=get_cancel_keyboard())
        return

    if text == "🗑 حذف پروکسی":
        proxies_db["proxies"] = []
        await save_db_async("proxies", proxies_db)
        await update.message.reply_text("✅ تمام پروکسی‌های دیتابیس حذف شدند.", reply_markup=get_proxy_admin_keyboard())
        return

    if text == "🔑 دریافت توکن پروکسی":
        admin_states[user_id] = "WAITING_PROXY_TOKEN"
        await update.message.reply_text("🔑 لطفاً **فایل توکن** یا **متن توکن** جدید پروکسی را ارسال کنید:", reply_markup=get_cancel_keyboard())
        return

    if text == "⚡ دریافت API پروکسی":
        admin_states[user_id] = "WAITING_PROXY_API"
        await update.message.reply_text("⚡ لطفاً **آدرس API جدید** پروکسی را ارسال کنید:", reply_markup=get_cancel_keyboard())
        return

    if state == "WAITING_PROXY":
        new_proxies = [line.strip() for line in text.split("\n") if line.strip()]
        proxies_db["proxies"].extend(new_proxies)
        await save_db_async("proxies", proxies_db)
        await update.message.reply_text(f"✅ تعداد `{len(new_proxies)}` پروکسی به دیتابیس اضافه شد.", parse_mode="Markdown", reply_markup=get_proxy_admin_keyboard())
        admin_states.pop(user_id, None)
        return

    if state == "WAITING_PROXY_TOKEN":
        config_db["proxy_token"] = text.strip()
        await save_db_async("config", config_db)
        await update.message.reply_text("✅ توکن پروکسی با موفقیت به‌روزرسانی شد.", reply_markup=get_proxy_admin_keyboard())
        admin_states.pop(user_id, None)
        return

    if state == "WAITING_PROXY_API":
        config_db["proxy_api_url"] = text.strip()
        await save_db_async("config", config_db)
        await update.message.reply_text("✅ آدرس API پروکسی با موفقیت ثبت شد.", reply_markup=get_proxy_admin_keyboard())
        admin_states.pop(user_id, None)
        return


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    state = admin_states.get(user_id)
    
    if user_id != ADMIN_ID:
        return

    doc_name = update.message.document.file_name
    if doc_name and doc_name.endswith('.zip'):
        status_msg = await update.message.reply_text("⏳ در حال استخراج و بازگردانی دیتابیس SQLite از فایل پشتیبان...", parse_mode="Markdown")
        file = await context.bot.get_file(update.message.document.file_id)
        zip_path = "temp_backup.zip"
        await file.download_to_drive(zip_path)
        
        try:
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                zip_ref.extractall(".")
            if os.path.exists(zip_path):
                os.remove(zip_path)
                
            global data, emails_db, proxies_db, users_db, history_db, config_db, mail_tokens_db
            data = load_db("data", {"USA": [], "China": [], "used_names": []})
            emails_db = load_db("emails", {"emails": []})
            proxies_db = load_db("proxies", {"proxies": []})
            users_db = load_db("users", {})
            history_db = load_db("history", [])
            config_db = load_db("config", {"active": True, "email_token": DEFAULT_VENUS_API_KEY, "email_api_url": DEFAULT_VENUS_BASE_URL, "email_server": "mail_tm"})
            mail_tokens_db = load_db("mail_tokens", {})
            
            await status_msg.edit_text("✅ **دیتابیس SQLite ربات با موفقیت از روی فایل پشتیبان بازگردانی و به‌روزرسانی شد!**", parse_mode="Markdown")
        except Exception as e:
            await status_msg.edit_text(f"❌ خطا در بازگردانی فایل پشتیبان: {e}", parse_mode="Markdown")
        return
        
    if state == "WAITING_PROXY_TOKEN":
        file = await context.bot.get_file(update.message.document.file_id)
        file_path = "temp_token.txt"
        await file.download_to_drive(file_path)
        
        with open(file_path, "r", encoding="utf-8") as f:
            token_content = f.read().strip()
            
        if os.path.exists(file_path):
            os.remove(file_path)

        config_db["proxy_token"] = token_content
        await save_db_async("config", config_db)
        await update.message.reply_text("✅ فایل توکن پروکسی با موفقیت خوانده و تنظیم شد.", reply_markup=get_proxy_admin_keyboard())
            
        admin_states.pop(user_id, None)
        return

    if state in ["WAITING_FILE_CHINA", "WAITING_FILE_USA"]:
        file_name = update.message.document.file_name
        if not file_name or not file_name.lower().endswith('.txt'):
            await update.message.reply_text("❌ لطفاً فقط فایل متنی با فرمت `.txt` ارسال کنید!", parse_mode="Markdown")
            return

        status_msg = await update.message.reply_text("⏳ در حال دریافت و پردازش فایل...", parse_mode="Markdown")

        country = "China" if "CHINA" in state else "USA"
        file = await context.bot.get_file(update.message.document.file_id)
        file_path = f"temp_{country}.txt"
        await file.download_to_drive(file_path)
        
        valid_count = 0
        invalid_count = 0
        
        with open(file_path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
        
        for line in lines:
            if not line.strip():
                continue
            
            link, phone = process_data_line(line, country)
            
            if link and phone:
                unique_name = await get_unique_name(country)
                data[country].append({
                    "number": phone,
                    "link": link,
                    "identity": unique_name,
                    "status": "free", 
                    "user_id": None,
                    "has_code": False
                })
                valid_count += 1
            else:
                invalid_count += 1
                
        await save_db_async("data", data)
        
        if os.path.exists(file_path):
            os.remove(file_path)
        
        report_text = (
            f"✅ **پردازش فایل برای کشور {country} به پایان رسید!**\n\n"
            f"➕ **رکوردهای موفق:** `{valid_count}` عدد\n"
            f"➖ **رکوردهای نامعتبر:** `{invalid_count}` عدد"
        )
        
        await status_msg.edit_text(report_text, parse_mode="Markdown")
        await update.message.reply_text("🏠 بازگشت به پنل:", reply_markup=get_admin_keyboard())
        admin_states.pop(user_id, None)

async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    action = query.data

    if action.startswith("user_approve_"):
        target_id = action.replace("user_approve_", "")
        if target_id not in users_db:
            users_db[target_id] = {"limit": 0, "total_used_numbers": 0, "total_used_emails": 0, "total_used": 0, "banned": False, "approved": True, "last_proxy_idx": -1}
        else:
            users_db[target_id]["approved"] = True
            users_db[target_id]["banned"] = False
        await save_db_async("users", users_db)

        await query.edit_message_text(f"{query.message.text}\n\n✅ **کاربر تایید شد.**", parse_mode="Markdown")
        await query.answer("کاربر با موفقیت تایید شد.")

        try:
            await context.bot.send_message(
                chat_id=int(target_id),
                text="🎉 **درخواست دسترسی شما توسط ادمین تایید شد!**\nاکنون می‌توانید از تمام امکانات ربات استفاده کنید.",
                parse_mode="Markdown",
                reply_markup=get_main_keyboard(int(target_id))
            )
        except Exception:
            pass
        return

    if action.startswith("user_reject_"):
        target_id = action.replace("user_reject_", "")
        if target_id not in users_db:
            users_db[target_id] = {"limit": 0, "total_used_numbers": 0, "total_used_emails": 0, "total_used": 0, "banned": True, "approved": False, "last_proxy_idx": -1}
        else:
            users_db[target_id]["approved"] = False
            users_db[target_id]["banned"] = True
        await save_db_async("users", users_db)

        await query.edit_message_text(f"{query.message.text}\n\n❌ **کاربر رد و مسدود شد.**", parse_mode="Markdown")
        await query.answer("کاربر مسدود شد.")

        try:
            await context.bot.send_message(
                chat_id=int(target_id),
                text="⛔ **درخواست دسترسی شما توسط ادمین رد شد.**",
                parse_mode="Markdown"
            )
        except Exception:
            pass
        return

    if action == "no_proxy":
        await query.answer("❌ در حال حاضر پروکسی در دیتابیس موجود نیست.", show_alert=True)
        return

    if action.startswith("get_code_mtm_"):
        req_key = action.replace("get_code_mtm_", "")
        mail_token = mail_tokens_db.get(req_key)

        if not mail_token:
            await query.answer("❌ نشست این ایمیل منقضی شده است.", show_alert=True)
            return

        code = await check_mail_tm_code(mail_token)
        if code:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=f"Code : `{code}`",
                reply_to_message_id=query.message.message_id,
                parse_mode="Markdown"
            )
            await query.answer("✅ کد دریافت شد.")
        else:
            await query.answer("❌ هنوز کدی دریافت نشده است. لطفاً چند لحظه بعد مجدداً تلاش کنید.", show_alert=True)
        return

    if action.startswith("get_code_cm_"):
        req_key = action.replace("get_code_cm_", "")
        email_addr = mail_tokens_db.get(req_key)

        if not email_addr:
            await query.answer("❌ نشست این ایمیل منقضی شده است.", show_alert=True)
            return

        await query.answer("⏳ در حال بررسی صندوق ایمیل Catchmail...")
        result = await check_catchmail_code(email_addr)
        status = result.get("status")

        if status == "ok" and result.get("code"):
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=f"Code : `{result['code']}`",
                reply_to_message_id=query.message.message_id,
                parse_mode="Markdown"
            )
        elif status == "rate_limit":
            wait_sec = result.get("retry_after", "20")
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=f"⏳ محدودیت درخواست Catchmail (هر ۲۰ ثانیه ۱ درخواست). لطفاً `{wait_sec}` ثانیه صبر کرده و دوباره دکمه دریافت کد را بزنید.",
                reply_to_message_id=query.message.message_id,
                parse_mode="Markdown"
            )
        elif status == "error":
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=f"⚠️ خطا در ارتباط با سرور Catchmail: `{result.get('error', 'نامشخص')}`",
                reply_to_message_id=query.message.message_id,
                parse_mode="Markdown"
            )
        else:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="❌ هنوز کدی دریافت نشده است. لطفاً ۲۰ ثانیه صبر کرده و دوباره دکمه دریافت کد را بزنید.",
                reply_to_message_id=query.message.message_id
            )
        return

    if action.startswith("get_code_api_"):
        req_id = action.replace("get_code_api_", "")
        
        current_attempts = email_retry_counts.get(req_id, 0)
        if current_attempts >= 3:
            await query.answer("❌ به دلیل عدم دریافت کد و برای جلوگیری از کسر اعتبار، درخواست متوقف شد.", show_alert=True)
            return

        api_key = config_db.get("email_token", DEFAULT_VENUS_API_KEY)
        base_url = config_db.get("email_api_url", DEFAULT_VENUS_BASE_URL)
        if not base_url.endswith("/"): base_url += "/"
            
        try:
            await asyncio.sleep(5)
            
            url = f"{base_url}getCode/?key={api_key}&id={req_id}"
            async with httpx.AsyncClient() as client:
                res = (await client.get(url, timeout=10.0)).json()
                
            email_retry_counts[req_id] = current_attempts + 1
        except Exception:
            res = None

        code = None
        if res and isinstance(res, dict):
            raw_code = str(res.get("code") or (res.get("result", {}).get("code") if isinstance(res.get("result"), dict) else ""))
            match_code = re.search(r'\b\d{5,6}\b', raw_code)
            if match_code:
                code = match_code.group(0)

        if code:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=f"Code : `{code}`",
                reply_to_message_id=query.message.message_id,
                parse_mode="Markdown"
            )
            await query.answer("✅ کد جدید دریافت شد.")
            email_retry_counts.pop(req_id, None)
        else:
            attempts_left = 3 - (current_attempts + 1)
            await query.answer(f"❌ هنوز کدی نیامده. فرصت‌های باقی‌مانده: {attempts_left}", show_alert=True)
        return

    if action.startswith("get_code_number_"):
        parts = action.split("_")
        if len(parts) >= 5:
            c_name = parts[3]
            i_idx = int(parts[4])
            if i_idx < len(data[c_name]):
                item = data[c_name][i_idx]
                link = item.get("link")
                
                if not link:
                    await query.answer("❌ لینکی برای این شماره یافت نشد.", show_alert=True)
                    return
                
                target_url = link
                if "/sms/" in link and "/api/sms/" not in link:
                    target_url = link.replace("/sms/", "/api/sms/")
                
                try:
                    async with httpx.AsyncClient() as client:
                        response = await client.get(target_url, timeout=10.0)
                        
                        if response.status_code != 200 and target_url != link:
                            response = await client.get(link, timeout=10.0)
                        
                    text_response = str(response.text)

                    # تعیین طول کد بر اساس کشور (آمریکا = ۵ رقمی | چین = ۶ رقمی)
                    if c_name == "China":
                        sms_codes = re.findall(r'\b\d{6}\b', text_response)
                    else:
                        sms_codes = re.findall(r'\b\d{5}\b', text_response)
                    
                    sms_code = None
                    if sms_codes:
                        sms_code = sms_codes[-1]

                    if sms_code:
                        data[c_name][i_idx]["has_code"] = True
                        await save_db_async("data", data)
                        
                        await context.bot.send_message(
                            chat_id=query.message.chat_id,
                            text=f"Code : `{sms_code}`",
                            reply_to_message_id=query.message.message_id,
                            parse_mode="Markdown"
                        )
                        await query.answer("✅ کد دریافت شد.")
                    else:
                        code_len_str = "۶ رقمی" if c_name == "China" else "۵ رقمی"
                        await query.answer(f"❌ هنوز کدی دریافت نشده است یا کد {code_len_str} معتبری یافت نشد.", show_alert=True)
                except Exception as e:
                    await query.answer(f"❌ خطا در استعلام API: {str(e)}", show_alert=True)
        return

async def post_init(application: Application):
    # راه‌اندازی پس‌زمینه برای ساخت ایمیل‌های آماده
    asyncio.create_task(prefetch_mail_tm_pool())
    asyncio.create_task(prefetch_catchmail_pool())

    async def hourly_iran_backup():
        while True:
            now_iran = datetime.now(IRAN_TZ)
            next_hour = (now_iran.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
            sleep_seconds = max(1.0, (next_hour - now_iran).total_seconds())
            await asyncio.sleep(sleep_seconds)

            run_time_iran = datetime.now(IRAN_TZ).strftime('%Y-%m-%d %H:%M')
            for attempt in range(2):
                try:
                    await send_database_backup(
                        bot=application.bot,
                        chat_id=ADMIN_ID,
                        caption_text=(
                            f"⏰ **پشتیبان‌گیری خودکار ساعتی دیتابیس (به وقت ایران)**\n"
                            f"🕒 زمان ارسال: `{run_time_iran}`\n"
                            f"این فایل حاوی آخرین اطلاعات ربات جهت حفظ پایداری روی رندر است."
                        )
                    )
                    break
                except Exception as e:
                    logging.error(f"Error in hourly Iran backup (attempt {attempt + 1}): {e}")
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

    print("🤖 ربات با موفقیت روشن شد...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
