#!/usr/bin/env python3
# Facebook + Instagram Sell Bot - একটা একটা করে, সীমাহীন
# ফ্লো: কাজ -> Facebook / Instagram -> শুরু করুন -> নাম -> পাসওয়ার্ড -> UID -> কুকিজ
# -> জমা হলে আবার নতুন নাম চাইবে, যত খুশি ততবার, শেষে "শেষ করুন"
# প্রতিটা জমা অ্যাডমিনের Telegram ID-তে আর Google Sheet (CSV) -এ যাবে।
import os, csv, sqlite3, logging, threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = [int(x.strip()) for x in os.getenv("ADMIN_IDS", "8587704793").split(",") if x.strip()]
BKASH = os.getenv("BKASH_NUMBER", "") or "01751029040"
BASE = os.path.dirname(__file__)
DB = os.path.join(BASE, "fb_insta_sell.db")
CSV_FILE = os.path.join(BASE, "submissions.csv")
SHEET_ID = os.getenv("GOOGLE_SHEET_ID", "")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("fb-insta-sell")

_BN = str.maketrans("০১২৩৪৫৬৭৮৯٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
def to_num(s):
    return int(str(s).translate(_BN).replace("৳", "").replace(",", "").replace(" ", "").strip())

def to_money(s):
    return float(str(s).translate(_BN).replace("৳", "").replace(",", "").replace(" ", "").strip())

def fmt(n):
    try: n = float(n)
    except Exception: return str(n)
    return str(int(n)) if n == int(n) else f"{n:.2f}"

def db():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row; return c

def init_db():
    c = db(); cur = c.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT, name TEXT, balance REAL DEFAULT 0, total_submitted INTEGER DEFAULT 0, joined TEXT);
    CREATE TABLE IF NOT EXISTS submissions(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, platform TEXT, name TEXT, password TEXT, uid TEXT, cookies TEXT, price REAL, status TEXT DEFAULT 'pending', reason TEXT DEFAULT '', created TEXT);
    CREATE TABLE IF NOT EXISTS withdraws(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount REAL, method TEXT, number TEXT, status TEXT DEFAULT 'pending', created TEXT);
    CREATE TABLE IF NOT EXISTS work_accounts(id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, name TEXT, password TEXT, status TEXT DEFAULT 'available', assigned_to INTEGER, created TEXT);
    CREATE TABLE IF NOT EXISTS banned_users(user_id INTEGER PRIMARY KEY, reason TEXT, created TEXT);
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
    """)
    cur.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('fb_price','4.50')")
    cur.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('ig_price','4.50')")
    cur.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('min_withdraw','100')")
    cur.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('withdraw_fee','5')")
    try: cur.execute("ALTER TABLE submissions ADD COLUMN reason TEXT DEFAULT ''")
    except Exception: pass
    cur.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('bkash','01751029040')")
    c.commit(); c.close()
    if not os.path.exists(CSV_FILE):
        with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["তারিখ", "ইউজার", "Telegram ID", "Username", "প্ল্যাটফর্ম", "নাম", "পাসওয়ার্ড", "UID", "কুকিজ", "দাম", "স্ট্যাটাস"])

def get_setting(key, default=""):
    c = db(); r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone(); c.close()
    return r[0] if r else default

def set_setting(key, value):
    c = db(); c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value))); c.commit(); c.close()

def fb_price():
    try: return float(get_setting("fb_price", "4.50"))
    except Exception: return 4.50
def ig_price():
    try: return float(get_setting("ig_price", "4.50"))
    except Exception: return 4.50
def withdraw_fee():
    try: return float(get_setting("withdraw_fee", "5"))
    except Exception: return 5.0
def min_withdraw():
    try: return int(get_setting("min_withdraw", "100"))
    except Exception: return 100

def ensure_user(u):
    c = db(); cur = c.cursor()
    if not cur.execute("SELECT * FROM users WHERE id=?", (u.id,)).fetchone():
        cur.execute("INSERT INTO users(id,username,name,joined) VALUES(?,?,?,?)", (u.id, u.username or "", u.full_name, datetime.now().isoformat())); c.commit()
    c.close()

def is_admin(uid): return uid in ADMIN_IDS
def is_banned(uid):
    c = db(); r = c.execute("SELECT * FROM banned_users WHERE user_id=?", (uid,)).fetchone(); c.close()
    return r is not None

def price_for(platform):
    return fb_price() if platform == "Facebook" else ig_price()

def append_sheet(row):
    # 1) সবসময় CSV-তে লেখা হবে - এই CSV-ই Google Sheet-এ Import করা যাবে
    try:
        with open(CSV_FILE, "a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(row)
    except Exception as e:
        log.warning("CSV লেখা যায়নি: %s", e)
    # 2) GOOGLE_SHEET_ID + service_account.json থাকলে সরাসরি Sheet-এও যাবে
    if not SHEET_ID:
        return
    try:
        import gspread
        from google.oauth2.service_account import Credentials
        creds = Credentials.from_service_account_file(os.path.join(BASE, "service_account.json"), scopes=["https://www.googleapis.com/auth/spreadsheets"])
        gc = gspread.authorize(creds)
        gc.open_by_key(SHEET_ID).sheet1.append_row(row)
    except Exception as e:
        log.warning("Google Sheet-এ লেখা যায়নি (CSV-তে আছে): %s", e)

def main_kb(uid=None):
    rows = [
        ["💼 কাজ", "💰 ব্যালেন্স"],
        ["💸 উইথড্র", "📦 আমার জমা"],
        ["👤 প্রোফাইল", "🆘 সাপোর্ট"],
        ["📜 নিয়ম"],
    ]
    if uid is not None and is_admin(uid):
        rows.append(["🛠️ অ্যাডমিন"])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

def admin_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💰 FB দাম বদলান", callback_data="adm_setfb"), InlineKeyboardButton("💰 IG দাম বদলান", callback_data="adm_setig")],
        [InlineKeyboardButton("📋 পেন্ডিং জমা", callback_data="adm_pending"), InlineKeyboardButton("💸 পেন্ডিং উইথড্র", callback_data="adm_pending_wd")],
        [InlineKeyboardButton("➕ কাজের আইডি যোগ করুন", callback_data="adm_addwork"), InlineKeyboardButton("📋 কাজের আইডি দেখুন", callback_data="adm_worklist")],
        [InlineKeyboardButton("🎉 ব্যাচ শেষ জানাও", callback_data="adm_batch"), InlineKeyboardButton("📄 Sheet CSV পান", callback_data="adm_csv")],
        [InlineKeyboardButton("📊 পরিসংখ্যান", callback_data="adm_stats"), InlineKeyboardButton("👥 ইউজার লিস্ট", callback_data="adm_users")],
        [InlineKeyboardButton("💬 ইউজারকে মেসেজ পাঠান", callback_data="adm_msguser"), InlineKeyboardButton("📊 কে কত আইডি খুললো", callback_data="adm_leader")],
        [InlineKeyboardButton("🚫 ইউজার ব্যান করুন", callback_data="adm_ban"), InlineKeyboardButton("✅ ব্যান তুলুন", callback_data="adm_unban")],
        [InlineKeyboardButton("📣 ব্রডকাস্ট", callback_data="adm_broadcast")],
        [InlineKeyboardButton("🏠 হোম", callback_data="home")],
    ])

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user; ensure_user(u)
    if is_banned(u.id):
        await update.message.reply_text("🚫 তুমি ব্যান হয়েছো। প্রতারণার কারণে তোমাকে ব্যান করা হয়েছে।"); return
    txt = (
        "✨ ━━━━━━━━━━━━━━━ ✨\n"
        "👋 আসসালামু আলাইকুম!\n"
        "📘📸 **Facebook + Instagram Sell Bot**\n"
        "✨ ━━━━━━━━━━━━━━━ ✨\n\n"
        "💼 **কাজ** চাপুন, তারপর বেছে নিন:\n"
        "📘 ফেসবুকের কাজ — প্রতি আইডি ৳" + fmt(fb_price()) + "\n"
        "📸 ইনস্টাগ্রামের কাজ — প্রতি আইডি ৳" + fmt(ig_price()) + "\n\n"
        "অ্যাডমিনের দেওয়া নাম-পাসওয়ার্ড দিয়ে মোবাইলে আইডি খোলো, তারপর শুধু UID আর কুকিজ পেস্ট করো — সাথে সাথে অ্যাডমিনের কাছে যাবে।\n"
        "আবার কাজ চাপলে আবার নতুন আইডি — দিনে যত খুশি ততবার।\n\n"
        "⚠️ নিয়ম: কেউ প্রতারণা করলে ব্যান করা হবে।\n\n"
        "💸 ব্যালেন্স ৳১০০-র উপরে হলেই উইথড্র করতে পারবেন। প্রতি বিকাশ উইথড্রে ৳৫ কাটবে।\n\n"
        "👇 নিচ থেকে শুরু করুন 👇"
    )
    await update.message.reply_text(txt, reply_markup=main_kb(u.id), parse_mode="Markdown")

async def admin_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ আপনি অ্যাডমিন নন।"); return
    await update.message.reply_text(f"🛠️ **অ্যাডমিন প্যানেল**\n\n📘 FB প্রতি আইডি: ৳{fmt(fb_price())}\n📸 IG প্রতি আইডি: ৳{fmt(ig_price())}\n💸 সর্বনিম্ন উইথড্র: ৳{min_withdraw()}-র উপরে | প্রতি উইথড্রে ফি ৳{fmt(withdraw_fee())}", parse_mode="Markdown", reply_markup=admin_kb())

async def save_one_submission(ctx, u, platform):
    cur_data = ctx.user_data.get("current", {})
    price = price_for(platform)
    c = db(); cur = c.cursor()
    cur.execute("INSERT INTO submissions(user_id,platform,name,password,uid,cookies,price,status,created) VALUES(?,?,?,?,?,?,?,'pending',?)",
                (u.id, platform, cur_data.get("name",""), cur_data.get("password",""), cur_data.get("uid",""), cur_data.get("cookies",""), price, datetime.now().isoformat()))
    sid = cur.lastrowid
    cur.execute("UPDATE users SET total_submitted=total_submitted+1 WHERE id=?", (u.id,))
    wa_id = ctx.user_data.get("work_account_id")
    if wa_id:
        cur.execute("UPDATE work_accounts SET status='done' WHERE id=?", (wa_id,))
    c.commit(); c.close()
    # UID + কুকিজ পেস্ট করলেই সাথে সাথে অ্যাডমিনের কাছে যাবে + Sheet-এ যাবে
    append_sheet([datetime.now().strftime("%Y-%m-%d %H:%M"), u.full_name, u.id, "@"+(u.username or ""), platform, cur_data.get("name",""), cur_data.get("password",""), cur_data.get("uid",""), cur_data.get("cookies",""), price, "pending"])
    for aid in ADMIN_IDS:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ লাইভ", callback_data=f"sub_ok_{sid}"), InlineKeyboardButton("❌ ব্যান / লাইভ না", callback_data=f"sub_no_{sid}")]])
        try:
            await ctx.bot.send_message(aid,
                f"📥 **নতুন জমা #{sid}**\n\n"
                f"👤 ইউজার: {u.full_name} (@{u.username or '-'}) ID: `{u.id}`\n"
                f"📌 অপশন: **{platform}**\n"
                f"💰 দাম: ৳{fmt(price)}\n\n"
                f"👤 নাম: `{cur_data.get('name','')}`\n"
                f"🔑 পাসওয়ার্ড: `{cur_data.get('password','')}`\n"
                f"🆔 UID: `{cur_data.get('uid','')}`\n"
                f"🍪 কুকিজ:\n`{cur_data.get('cookies','')}`\n\n"
                f"চেক করে লেখো — লাইভ নাকি ব্যান।",
                parse_mode="Markdown", reply_markup=kb)
        except Exception as e:
            log.warning("admin msg failed: %s", e)
    ctx.user_data["work_account_id"] = None
    ctx.user_data["batch"] = []
    return sid, price

async def upload_batch(ctx, u):
    return 0

async def text_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user; ensure_user(u)
    if is_banned(u.id) and not is_admin(u.id):
        await update.message.reply_text("🚫 তুমি ব্যান হয়েছো। প্রতারণার কারণে তোমাকে ব্যান করা হয়েছে।"); return
    t = update.message.text.strip()
    awaiting = ctx.user_data.get("awaiting")

    # ---- একটা একটা করে ধাপ ----
    if awaiting == "work_name":
        ctx.user_data["current"] = {"name": t}
        ctx.user_data["awaiting"] = "work_pass"
        await update.message.reply_text(f"👤 নাম: **{t}**\n\n🔑 এবার এই আইডির **পাসওয়ার্ড** লিখুন।\nযেমন: `ujjal2008@20`", parse_mode="Markdown"); return
    if awaiting == "work_pass":
        ctx.user_data["current"]["password"] = t
        ctx.user_data["awaiting"] = "work_uid"
        await update.message.reply_text("🔑 পাসওয়ার্ড নেওয়া হয়েছে।\n\n🆔 এবার **UID** লিখুন।"); return
    if awaiting == "work_uid":
        # UID শুধু সংখ্যা হতে হবে, যেমন 34649667349 - ভুল হলে বট বলবে
        if not re.fullmatch(r"[0-9]{5,20}", t):
            await update.message.reply_text("❌ **ভুল UID!**\n\nUID শুধু সংখ্যা হয়, যেমন: `34649667349`\nঅক্ষর বা ছোট সংখ্যা দিলে হবে না। আবার ঠিক UID লেখো।", parse_mode="Markdown"); return
        ctx.user_data["current"]["uid"] = t
        ctx.user_data["awaiting"] = "work_cookies"
        await update.message.reply_text("🆔 UID নেওয়া হয়েছে।\n\n🍪 এবার **কুকিজ** কপি করে পেস্ট করুন।\nফেসবুক হলে `c_user` আর `xs` সহ পুরো কুকিজ, ইনস্টাগ্রাম হলে `sessionid` সহ পুরো কুকিজ।"); return
    if awaiting == "work_cookies":
        # কুকিজ ভুল হলে বট বলবে - খুব ছোট হলে, বা = না থাকলে
        if len(t) < 8 or "=" not in t:
            await update.message.reply_text("❌ **ভুল কুকিজ!**\n\nকুকিজ এভাবে হয়, যেমন: `aoshaisi8#8#7` বা `c_user=34649667349; xs=...`\nশুধু ২-৩টা অক্ষর দিলে হবে না। আবার ঠিক কুকিজ কপি করে পেস্ট করো।", parse_mode="Markdown"); return
        ctx.user_data["current"]["cookies"] = t
        platform = ctx.user_data.get("work_platform", "Facebook")
        saved_name = ctx.user_data.get("current", {}).get("name", "")
        ctx.user_data["last_uid"] = ctx.user_data.get("current", {}).get("uid", "")
        sid, price = await save_one_submission(ctx, u, platform)
        # ব্যাচে জমা থাকলো - এখনো অ্যাডমিনের কাছে যায়নি, 📤 আপলোড করুন চাপলেই যাবে
        ctx.user_data["current"] = {}
        ctx.user_data["awaiting"] = None
        batch_n = len(ctx.user_data.get("batch", []))
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ আরেকটা আইডি করুন", callback_data="work_another")],
            [InlineKeyboardButton("📤 আপলোড করুন", callback_data="work_upload")],
        ])
        await update.message.reply_text(
            f"✅ **ব্যাচে জমা হয়েছে! #{sid}**\n\n📌 {platform} | 👤 {saved_name} | 💰 ৳{fmt(price)}\n"
            f"📦 ব্যাচে এখন মোট: {batch_n}টি আইডি\n\n"
            f"⚠️ এটা এখনো অ্যাডমিনের কাছে যায়নি।\n"
            f"🔄 আরেকটা করতে চাইলে **➕ আরেকটা আইডি করুন** চাপো।\n"
            f"সব শেষ হলে **📤 আপলোড করুন** চাপো — তখনই সব একসাথে অ্যাডমিনের কাছে যাবে।",
            parse_mode="Markdown", reply_markup=kb); return

    if awaiting == "withdraw_amount":
        try: amt = to_money(t)
        except Exception:
            await update.message.reply_text("❌ শুধু সংখ্যা লেখো, যেমন: 225"); return
        c = db(); bal = c.execute("SELECT balance FROM users WHERE id=?", (u.id,)).fetchone()[0]; c.close()
        if amt <= min_withdraw():
            await update.message.reply_text(f"❌ ৳{min_withdraw()}-র উপরে হলেই উইথড্র করা যাবে। তুমি লিখেছো ৳{amt}।"); return
        if amt > bal:
            await update.message.reply_text(f"❌ তোমার ব্যালেন্স ৳{fmt(bal)}, এর বেশি উইথড্র করা যাবে না।"); return
        ctx.user_data["wd_amount"] = amt; ctx.user_data["awaiting"] = "withdraw_number"
        await update.message.reply_text(f"💸 ৳{fmt(amt)} উইথড্র করবে।\n📱 এবার তোমার **বিকাশ / নগদ নম্বর** লেখো, যেখানে টাকা নেবে।\n\n⚠️ প্রতি বিকাশ উইথড্রে ৳{fmt(withdraw_fee())} কাটবে, তুমি পাবে ৳{fmt(amt-withdraw_fee())}।"); return
    if awaiting == "withdraw_number":
        amt = ctx.user_data.get("wd_amount", 0)
        c = db(); cur = c.cursor()
        cur.execute("INSERT INTO withdraws(user_id,amount,method,number,created) VALUES(?,?,?,?,?)", (u.id, amt, "bKash/Nagad", t, datetime.now().isoformat()))
        wid = cur.lastrowid; c.commit(); c.close(); ctx.user_data["awaiting"] = None
        await update.message.reply_text(f"✅ উইথড্র জমা হয়েছে!\n💸 চেয়েছো: ৳{fmt(amt)} | ফি ৳{fmt(withdraw_fee())} | পাবে: ৳{fmt(amt-withdraw_fee())}\n📱 নম্বর: {t}\n\nঅ্যাডমিন চেক করে টাকা পাঠিয়ে দেবে।", reply_markup=main_kb())
        for aid in ADMIN_IDS:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ টাকা দিয়ে Approve", callback_data=f"wd_ok_{wid}"), InlineKeyboardButton("❌ Reject", callback_data=f"wd_no_{wid}")]])
            try: await ctx.bot.send_message(aid, f"💸 **নতুন উইথড্র #{wid}**\nUser: {u.full_name} (@{u.username}) ID: `{u.id}`\nAmount: ৳{fmt(amt)} | ফি ৳{fmt(withdraw_fee())} | দিতে হবে: ৳{fmt(amt-withdraw_fee())}\nনম্বর: `{t}`", parse_mode="Markdown", reply_markup=kb)
            except Exception: pass
        return
    if awaiting == "set_fb" and is_admin(u.id):
        try: v = to_money(t)
        except Exception: await update.message.reply_text("❌ সংখ্যা লেখো, যেমন: 4.50"); return
        set_setting("fb_price", v); ctx.user_data["awaiting"] = None
        await update.message.reply_text(f"✅ ফেসবুক প্রতি আইডি এখন ৳{fmt(v)}", reply_markup=main_kb()); return
    if awaiting == "set_ig" and is_admin(u.id):
        try: v = to_money(t)
        except Exception: await update.message.reply_text("❌ সংখ্যা লেখো, যেমন: 4.50"); return
        set_setting("ig_price", v); ctx.user_data["awaiting"] = None
        await update.message.reply_text(f"✅ ইনস্টাগ্রাম প্রতি আইডি এখন ৳{fmt(v)}", reply_markup=main_kb()); return
    if awaiting == "broadcast" and is_admin(u.id):
        c = db(); users = c.execute("SELECT id FROM users").fetchall(); c.close(); sent = 0
        for row in users:
            try: await ctx.bot.send_message(row[0], f"📣 **ঘোষণা**\n\n{t}", parse_mode="Markdown"); sent += 1
            except Exception: pass
        ctx.user_data["awaiting"] = None
        await update.message.reply_text(f"✅ {sent} জনকে পাঠানো হয়েছে।", reply_markup=main_kb()); return

    if awaiting == "reject_reason" and is_admin(u.id):
        sid = ctx.user_data.get("reject_sid")
        reason = t
        c = db(); cur = c.cursor(); srow = cur.execute("SELECT * FROM submissions WHERE id=?", (sid,)).fetchone()
        if not srow or srow["status"] != "pending":
            c.close(); ctx.user_data["awaiting"] = None; await update.message.reply_text("আগেই প্রসেস করা হয়েছে।"); return
        cur.execute("UPDATE submissions SET status='rejected', reason=? WHERE id=?", (reason, sid)); c.commit(); c.close()
        ctx.user_data["awaiting"] = None
        await update.message.reply_text(f"❌ Reject হয়েছে — #{sid} {srow['name']}\nকারণ: {reason}", reply_markup=main_kb())
        try: await ctx.bot.send_message(srow["user_id"], f"❌ তোমার {srow['platform']} আইডি **বাতিল** হয়েছে: {srow['name']}\nকারণ: {reason}\nএই আইডির টাকা পাবে না।")
        except Exception: pass
        return

    if awaiting == "add_work" and is_admin(u.id):
        try:
            parts = [pp.strip() for pp in t.split("|")]
            platform, name, password = parts[0], parts[1], parts[2]
            if platform not in ("Facebook", "Instagram", "ফেসবুক", "ইনস্টাগ্রাম"):
                raise ValueError("প্ল্যাটফর্ম Facebook বা Instagram লেখো")
            if platform in ("ফেসবুক",): platform = "Facebook"
            if platform in ("ইনস্টাগ্রাম",): platform = "Instagram"
        except Exception:
            await update.message.reply_text("❌ এভাবে পাঠাও:\n`Facebook | ujjal | ujjal2008@20`\nবা\n`Instagram | ujjal | ujjal2008@20`", parse_mode="Markdown"); return
        c = db(); c.execute("INSERT INTO work_accounts(platform,name,password,created) VALUES(?,?,?,?)", (platform, name, password, datetime.now().isoformat())); c.commit(); c.close()
        ctx.user_data["awaiting"] = None
        await update.message.reply_text(f"✅ কাজের আইডি যোগ হয়েছে: {platform} — {name}\nইউজাররা কাজে ক্লিক করলে এই নাম-পাসওয়ার্ড দিয়েই মোবাইলে আইডি খুলবে।", reply_markup=main_kb(u.id)); return

    if awaiting == "ban_user" and is_admin(u.id):
        try: target = int(t.strip())
        except Exception: await update.message.reply_text("❌ শুধু Telegram ID সংখ্যা লেখো, যেমন: 123456789"); return
        c = db(); c.execute("INSERT OR REPLACE INTO banned_users(user_id,reason,created) VALUES(?,?,?)", (target, "প্রতারণা", datetime.now().isoformat())); c.commit(); c.close()
        ctx.user_data["awaiting"] = None
        await update.message.reply_text(f"🚫 ইউজার `{target}`-কে ব্যান করা হয়েছে। সে আর কাজ করতে পারবে না।", reply_markup=main_kb(u.id))
        try: await ctx.bot.send_message(target, "🚫 তোমাকে ব্যান করা হয়েছে। প্রতারণার কারণে তোমাকে ব্যান করা হয়েছে।")
        except Exception: pass
        return
    if awaiting == "unban_user" and is_admin(u.id):
        try: target = int(t.strip())
        except Exception: await update.message.reply_text("❌ শুধু Telegram ID সংখ্যা লেখো"); return
        c = db(); c.execute("DELETE FROM banned_users WHERE user_id=?", (target,)); c.commit(); c.close()
        ctx.user_data["awaiting"] = None
        await update.message.reply_text(f"✅ ইউজার `{target}`-এর ব্যান তুলে দেওয়া হয়েছে।", reply_markup=main_kb(u.id)); return

    if awaiting == "msg_id" and is_admin(u.id):
        target = t.strip().lstrip("@")
        c = db()
        row = None
        try:
            tid = int(target)
            row = c.execute("SELECT * FROM users WHERE id=?", (tid,)).fetchone()
            if row: target_id = tid
            else: target_id = tid
        except Exception:
            row = c.execute("SELECT * FROM users WHERE username=?", (target,)).fetchone()
            c.close()
            if not row:
                await update.message.reply_text("❌ এই ইউজারনেম / ID পাওয়া যায়নি। সে আগে বটে /start না দিলে মেসেজ যাবে না। আবার ঠিক ID বা ইউজারনেম লেখো।"); return
            target_id = row["id"]
        c.close()
        ctx.user_data["msg_target"] = target_id
        ctx.user_data["awaiting"] = "msg_text"
        await update.message.reply_text(f"💬 User `{target_id}`-কে কী মেসেজ পাঠাবে, লেখো:"); return
    if awaiting == "msg_text" and is_admin(u.id):
        target_id = ctx.user_data.get("msg_target")
        ctx.user_data["awaiting"] = None
        try:
            await ctx.bot.send_message(target_id, f"💬 **অ্যাডমিনের মেসেজ**\n\n{t}", parse_mode="Markdown")
            await update.message.reply_text(f"✅ মেসেজ পাঠানো হয়েছে User `{target_id}`-কে।", reply_markup=main_kb(u.id))
        except Exception as e:
            await update.message.reply_text(f"❌ পাঠানো যায়নি: {e}\nসে হয়তো বট Block করেছে, বা /start দেয়নি।", reply_markup=main_kb(u.id))
        return

    # ---- মেনু ----
    if t == "🛠️ অ্যাডমিন" and is_admin(u.id):
        await update.message.reply_text(f"🛠️ **অ্যাডমিন প্যানেল — শুধু তুমিই দেখতে পাও**\n\n📘 FB প্রতি আইডি: ৳{fmt(fb_price())}\n📸 IG প্রতি আইডি: ৳{fmt(ig_price())}\n💸 সর্বনিম্ন উইথড্র: ৳{min_withdraw()}-র উপরে | ফি ৳{fmt(withdraw_fee())}\n\nএখান থেকে সব দাম, সেটিংস বদলাতে পারবে।", parse_mode="Markdown", reply_markup=admin_kb()); return
    if t == "💼 কাজ":
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"📘 ফেসবুকের কাজ — প্রতি আইডি ৳{fmt(fb_price())}", callback_data="work_fb")],
            [InlineKeyboardButton(f"📸 ইনস্টাগ্রামের কাজ — প্রতি আইডি ৳{fmt(ig_price())}", callback_data="work_ig")],
            [InlineKeyboardButton("🏠 হোম", callback_data="home")]])
        await update.message.reply_text("💼 **কাজ**\n\nকোন কাজ করবে, বেছে নাও:", parse_mode="Markdown", reply_markup=kb)
    elif t == "💰 ব্যালেন্স":
        c = db(); r = c.execute("SELECT * FROM users WHERE id=?", (u.id,)).fetchone(); c.close()
        await update.message.reply_text(f"💰 **ব্যালেন্স: ৳{fmt(r['balance'])}**\n\n📦 মোট জমা দিয়েছো: {r['total_submitted']}টি আইডি\n💸 ৳{min_withdraw()}-র উপরে হলেই উইথড্র করতে পারবে।", parse_mode="Markdown")
    elif t == "💸 উইথড্র":
        c = db(); bal = c.execute("SELECT balance FROM users WHERE id=?", (u.id,)).fetchone()[0]; c.close()
        if bal <= min_withdraw():
            await update.message.reply_text(f"❌ তোমার ব্যালেন্স ৳{fmt(bal)}। ৳{min_withdraw()}-র উপরে হলেই উইথড্র করা যাবে। আগে আরও কাজ করো।"); return
        ctx.user_data["awaiting"] = "withdraw_amount"
        await update.message.reply_text(f"💸 **উইথড্র**\nব্যালেন্স: ৳{fmt(bal)}\n\nকত টাকা উইথড্র করবে? সংখ্যা লেখো (৳{min_withdraw()}-র বেশি হতে হবে)।")
    elif t == "📦 আমার জমা":
        c = db(); rows = c.execute("SELECT * FROM submissions WHERE user_id=? ORDER BY id DESC LIMIT 10", (u.id,)).fetchall(); c.close()
        if not rows: await update.message.reply_text("📦 এখনো কোনো আইডি জমা দাওনি। 💼 কাজ থেকে শুরু করো।")
        else: await update.message.reply_text("📦 **তোমার জমা:**\n\n" + "\n".join(f"• #{r['id']} {r['platform']} — {r['name']} — ৳{fmt(r['price'])} ({r['status']})" for r in rows), parse_mode="Markdown")
    elif t == "👤 প্রোফাইল":
        c = db(); r = c.execute("SELECT * FROM users WHERE id=?", (u.id,)).fetchone(); c.close()
        await update.message.reply_text(f"👤 **প্রোফাইল**\nনাম: {r['name']}\nID: `{u.id}`\nব্যালেন্স: ৳{fmt(r['balance'])}\nমোট জমা: {r['total_submitted']}টি", parse_mode="Markdown")
    elif t == "🆘 সাপোর্ট":
        await update.message.reply_text(f"🆘 সমস্যা হলে অ্যাডমিনকে মেসেজ করো। বিকাশ: {get_setting('bkash', BKASH)}")
    elif t == "📜 নিয়ম":
        await update.message.reply_text(f"📜 **নিয়ম**\n\n1. 💼 কাজ থেকে Facebook / Instagram বেছে নাও\n2. ▶️ শুরু করুন চাপো — বট অ্যাডমিনের দেওয়া নাম-পাসওয়ার্ড দেখাবে\n3. ওই নাম-পাসওয়ার্ড দিয়ে নিজের মোবাইলে আইডি খোলো\n4. খোলা শেষ হলে বটে ফিরে শুধু UID দাও, তারপর কুকিজ দাও — যেমন UID: 34649667349, কুকিজ: aoshaisi8#8#7\n5. পেস্ট করলেই সাথে সাথে অ্যাডমিনের কাছে যাবে\n6. আবার কাজ চাপলে আবার নতুন আইডি — দিনে যত খুশি ততবার\n7. অ্যাডমিন চেক করে জানাবে কোনটা লাইভ, কোনটা ব্যান\n8. ⚠️ কেউ প্রতারণা করলে ব্যান করা হবে\n9. ব্যালেন্স ৳{min_withdraw()}-র উপরে হলেই উইথড্র, প্রতি বিকাশ উইথড্রে ৳{fmt(withdraw_fee())} কাটবে", parse_mode="Markdown")
    else:
        await update.message.reply_text("নিচের মেনু থেকে বেছে নাও 👇", reply_markup=main_kb())

async def callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer(); u = q.from_user; ensure_user(u); d = q.data
    if d == "home":
        await q.edit_message_text(f"📘📸 **Facebook + Instagram Sell Bot**\n\n📘 ফেসবুক — প্রতি আইডি ৳{fb_price()}\n📸 ইনস্টাগ্রাম — প্রতি আইডি ৳{ig_price()}\n\n💼 কাজ থেকে শুরু করো 👇", parse_mode="Markdown"); return
    if d in ("work_fb", "work_ig"):
        platform = "Facebook" if d == "work_fb" else "Instagram"
        emoji = "📘" if platform == "Facebook" else "📸"
        ctx.user_data["work_platform"] = platform
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("▶️ শুরু করুন", callback_data=f"work_start_{platform}")],
            [InlineKeyboardButton("⬅️ পিছনে", callback_data="work_back"), InlineKeyboardButton("🏠 হোম", callback_data="home")]])
        await q.edit_message_text(f"{emoji} **{platform}ের কাজ**\n\n💰 প্রতি আইডি: **৳{fmt(price_for(platform))}**\n\n▶️ শুরু করুন চাপলে বট অ্যাডমিনের দেওয়া নাম-পাসওয়ার্ড দেখাবে — ওইটা দিয়ে মোবাইলে আইডি খোলো, তারপর UID আর কুকিজ দাও।\n\nএকটা হলে ➕ আরেকটা আইডি করুন চাপো, সব শেষ হলে 📤 আপলোড করুন চাপো — তখনই সব একসাথে অ্যাডমিনের কাছে যাবে।", parse_mode="Markdown", reply_markup=kb); return
    if d == "work_back":
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"📘 ফেসবুকের কাজ — ৳{fmt(fb_price())}", callback_data="work_fb")],
            [InlineKeyboardButton(f"📸 ইনস্টাগ্রামের কাজ — ৳{fmt(ig_price())}", callback_data="work_ig")]])
        await q.edit_message_text("💼 **কাজ** — কোনটা করবে?", parse_mode="Markdown", reply_markup=kb); return
    if d.startswith("work_start_"):
        platform = d.replace("work_start_", "")
        ctx.user_data["work_platform"] = platform
        ctx.user_data["current"] = {}
        # অ্যাডমিনের দেওয়া আইডি থাকলে সেটাই দাও - ইউজার ওই নাম-পাসওয়ার্ড দিয়ে মোবাইলে খুলবে
        c = db(); wa = c.execute("SELECT * FROM work_accounts WHERE platform=? AND status='available' ORDER BY id LIMIT 1", (platform,)).fetchone(); c.close()
        if wa:
            c2 = db(); c2.execute("UPDATE work_accounts SET status='in_use', assigned_to=? WHERE id=?", (u.id, wa["id"])); c2.commit(); c2.close()
            ctx.user_data["work_account_id"] = wa["id"]
            ctx.user_data["current"] = {"name": wa["name"], "password": wa["password"]}
            ctx.user_data["awaiting"] = "work_uid"
            await q.edit_message_text(
                f"▶️ **{platform}ের কাজ শুরু!**\n\n"
                f"👤 নাম: `{wa['name']}`\n🔑 পাসওয়ার্ড: `{wa['password']}`\n\n"
                f"📱 এই নাম-পাসওয়ার্ড দিয়ে তোমার মোবাইলে {platform} আইডি খোলো।\n"
                f"খোলা শেষ হলে এখানে ফিরে এসে **UID** লেখো।",
                parse_mode="Markdown"); return
        ctx.user_data["awaiting"] = "work_name"
        await q.edit_message_text(f"▶️ **{platform}ের কাজ শুরু!**\n\n👤 প্রথম আইডির **নাম** লিখুন।\nযেমন: `ujjal`", parse_mode="Markdown"); return
    if d == "work_another":
        platform = ctx.user_data.get("work_platform", "Facebook")
        # আবার শুরু - অ্যাডমিনের পরের আইডি থাকলে সেটা, না থাকলে নাম লিখতে বলো
        c = db(); wa = c.execute("SELECT * FROM work_accounts WHERE platform=? AND status='available' ORDER BY id LIMIT 1", (platform,)).fetchone(); c.close()
        ctx.user_data["current"] = {}
        if wa:
            c2 = db(); c2.execute("UPDATE work_accounts SET status='in_use', assigned_to=? WHERE id=?", (u.id, wa["id"])); c2.commit(); c2.close()
            ctx.user_data["work_account_id"] = wa["id"]
            ctx.user_data["current"] = {"name": wa["name"], "password": wa["password"]}
            ctx.user_data["awaiting"] = "work_uid"
            await q.edit_message_text(f"🔄 **পরের আইডি**\n\n👤 নাম: `{wa['name']}`\n🔑 পাসওয়ার্ড: `{wa['password']}`\n\n📱 এই নাম-পাসওয়ার্ড দিয়ে মোবাইলে {platform} খোলো, খোলা শেষ হলে **UID** লেখো।", parse_mode="Markdown"); return
        ctx.user_data["awaiting"] = "work_name"
        await q.edit_message_text(f"🔄 **পরের আইডি**\n\n👤 নাম লিখুন।\nযেমন: `ujjal`", parse_mode="Markdown"); return
    if d == "work_upload":
        await q.edit_message_text("✅ তোমার UID আর কুকিজ আগেই অ্যাডমিনের কাছে চলে গেছে — আলাদা করে আপলোড করতে হবে না। আবার করতে চাইলে 💼 কাজ চাপো।"); return
    if d == "work_done":
        # সেফটি: ব্যাচে কিছু থেকে গেলে আগে আপলোড করে দাও, যাতে কিছু হারিয়ে না যায়
        sent = await upload_batch(ctx, u)
        ctx.user_data["awaiting"] = None; ctx.user_data["current"] = {}
        c = db(); rows = c.execute("SELECT * FROM submissions WHERE user_id=? ORDER BY id DESC LIMIT 5", (u.id,)).fetchall(); bal = c.execute("SELECT balance FROM users WHERE id=?", (u.id,)).fetchone()[0]; c.close()
        up = f"📤 {sent}টি আইডি অ্যাডমিনের কাছে পাঠানো হয়েছে।\n\n" if sent else ""
        await q.edit_message_text(f"✅ **শেষ হয়েছে!**\n\n{up}তোমার শেষ জমাগুলো:\n" + "\n".join(f"• #{r['id']} {r['platform']} — {r['name']} — ৳{fmt(r['price'])} ({r['status']})" for r in rows) + f"\n\n💰 বর্তমান ব্যালেন্স: ৳{fmt(bal)}\nঅ্যাডমিন Approve করলেই বাকি টাকা যোগ হবে।", parse_mode="Markdown"); return
    # ---- অ্যাডমিন: জমা Approve / Reject (Reject-এ কারণ লিখতে হবে) ----
    if d.startswith("sub_ok_"):
        if not is_admin(u.id): return
        sid = int(d.split("_")[-1])
        c = db(); cur = c.cursor(); s = cur.execute("SELECT * FROM submissions WHERE id=?", (sid,)).fetchone()
        if not s or s["status"] != "pending": c.close(); await q.edit_message_text("আগেই প্রসেস করা হয়েছে।"); return
        cur.execute("UPDATE submissions SET status='approved' WHERE id=?", (sid,))
        cur.execute("UPDATE users SET balance=balance+? WHERE id=?", (s["price"], s["user_id"]))
        c.commit(); c.close()
        await q.edit_message_text(f"✅ Approve — #{sid} {s['platform']} {s['name']} ৳{fmt(s['price'])}")
        try: await ctx.bot.send_message(s["user_id"], f"✅ **লাইভ!** তোমার {s['platform']} আইডি লাইভ আছে: **{s['name']} — ৳{fmt(s['price'])}** ব্যালেন্সে যোগ হয়েছে।")
        except Exception: pass
        return
    if d.startswith("sub_no_"):
        if not is_admin(u.id): return
        sid = int(d.split("_")[-1])
        ctx.user_data["reject_sid"] = sid; ctx.user_data["awaiting"] = "reject_reason"
        await q.edit_message_text(f"❌ #{sid} বাতিল করছো।\n\nবাতিলের **কারণ** লিখে পাঠাও — যেমন: ব্যান, লাইভ না, লগইন হয় না।\nএই কারণটাই ইউজারকে জানানো হবে।")
        return
    # ---- অ্যাডমিন: উইথড্র ----
    if d.startswith("wd_ok_") or d.startswith("wd_no_"):
        if not is_admin(u.id): return
        wid = int(d.split("_")[-1]); ok = d.startswith("wd_ok_")
        c = db(); cur = c.cursor(); w = cur.execute("SELECT * FROM withdraws WHERE id=?", (wid,)).fetchone()
        if not w or w["status"] != "pending": c.close(); await q.edit_message_text("আগেই প্রসেস করা হয়েছে।"); return
        cur.execute("UPDATE withdraws SET status=? WHERE id=?", ("approved" if ok else "rejected", wid))
        if ok: cur.execute("UPDATE users SET balance=balance-? WHERE id=?", (w["amount"], w["user_id"]))
        c.commit(); c.close()
        await q.edit_message_text(f"{'✅ উইথড্র Approve — টাকা পাঠিয়ে দাও' if ok else '❌ Reject'} — #{wid} ৳{fmt(w['amount'])}" + (f" (দিতে হবে ৳{fmt(w['amount']-withdraw_fee())}, ফি ৳{fmt(withdraw_fee())})" if ok else ""))
        try: await ctx.bot.send_message(w["user_id"], f"✅ তোমার ৳{fmt(w['amount'])} উইথড্র Approve হয়েছে! ফি ৳{fmt(withdraw_fee())} কেটে ৳{fmt(w['amount']-withdraw_fee())} পাঠানো হচ্ছে।" if ok else "❌ তোমার উইথড্র Reject হয়েছে।")
        except Exception: pass
        return
    # ---- অ্যাডমিন প্যানেল ----
    if d == "adm_setfb" and is_admin(u.id):
        ctx.user_data["awaiting"] = "set_fb"; await q.edit_message_text("💰 ফেসবুক প্রতি আইডি কত টাকা রাখবে? সংখ্যা লেখো, যেমন: 50"); return
    if d == "adm_setig" and is_admin(u.id):
        ctx.user_data["awaiting"] = "set_ig"; await q.edit_message_text("💰 ইনস্টাগ্রাম প্রতি আইডি কত টাকা রাখবে? সংখ্যা লেখো, যেমন: 50"); return
    if d == "adm_pending" and is_admin(u.id):
        c = db(); rows = c.execute("SELECT * FROM submissions WHERE status='pending' ORDER BY id DESC LIMIT 10").fetchall(); c.close()
        if not rows: await q.edit_message_text("✅ কোনো পেন্ডিং জমা নেই।"); return
        for r in rows:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Approve", callback_data=f"sub_ok_{r['id']}"), InlineKeyboardButton("❌ Reject", callback_data=f"sub_no_{r['id']}")]])
            await ctx.bot.send_message(u.id, f"📥 #{r['id']} | {r['platform']} | {r['name']} | ৳{fmt(r['price'])} | User `{r['user_id']}`\nUID: `{r['uid']}`", parse_mode="Markdown", reply_markup=kb)
        await q.edit_message_text(f"{len(rows)}টি পেন্ডিং জমা উপরে পাঠানো হয়েছে।"); return
    if d == "adm_pending_wd" and is_admin(u.id):
        c = db(); rows = c.execute("SELECT * FROM withdraws WHERE status='pending'").fetchall(); c.close()
        if not rows: await q.edit_message_text("✅ কোনো পেন্ডিং উইথড্র নেই।"); return
        for r in rows:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Approve", callback_data=f"wd_ok_{r['id']}"), InlineKeyboardButton("❌ Reject", callback_data=f"wd_no_{r['id']}")]])
            await ctx.bot.send_message(u.id, f"💸 #{r['id']} | User `{r['user_id']}` | ৳{fmt(r['amount'])} | নম্বর: `{r['number']}`", parse_mode="Markdown", reply_markup=kb)
        await q.edit_message_text(f"{len(rows)}টি পেন্ডিং উইথড্র উপরে পাঠানো হয়েছে।"); return
    if d == "adm_batch" and is_admin(u.id):
        c = db(); rows = c.execute("SELECT DISTINCT user_id FROM submissions WHERE status IN ('approved','rejected') ORDER BY id DESC LIMIT 10").fetchall(); c.close()
        if not rows: await q.edit_message_text("এখনো কোনো যাচাই করা জমা নেই। আগে Approve/Reject করো, তারপর এখানে এসে ব্যাচ শেষ জানাও।"); return
        kb = [[InlineKeyboardButton(f"User {r['user_id']}", callback_data=f"batch_{r['user_id']}")] for r in rows]
        kb.append([InlineKeyboardButton("🏠 হোম", callback_data="home")])
        await q.edit_message_text("🎉 **ব্যাচ শেষ জানাও**\n\nকোন ইউজারকে জানাবে, বেছে নাও:", parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(kb)); return
    if d.startswith("batch_") and is_admin(u.id):
        uid = int(d.split("_")[1])
        c = db()
        ok_n = c.execute("SELECT COUNT(*) FROM submissions WHERE user_id=? AND status='approved'", (uid,)).fetchone()[0]
        no_n = c.execute("SELECT COUNT(*) FROM submissions WHERE user_id=? AND status='rejected'", (uid,)).fetchone()[0]
        total = c.execute("SELECT COALESCE(SUM(price),0) FROM submissions WHERE user_id=? AND status='approved'", (uid,)).fetchone()[0]
        bal = c.execute("SELECT balance FROM users WHERE id=?", (uid,)).fetchone()
        reasons = c.execute("SELECT name, reason FROM submissions WHERE user_id=? AND status='rejected' AND reason!='' ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
        c.close()
        bal_v = bal[0] if bal else 0
        msg = f"🎉 **অভিনন্দন!**\n\n✅ সফল: **{ok_n}টি** আইডি\n❌ বাতিল: **{no_n}টি** আইডি\n💰 এই ব্যাচে পেয়েছো: **৳{fmt(total)}**\n💰 তোমার মোট ব্যালেন্স: **৳{fmt(bal_v)}**"
        if reasons:
            msg += "\n\n❌ বাতিলের কারণগুলো:\n" + "\n".join(f"• {r['name']}: {r['reason']}" for r in reasons)
        msg += f"\n\n💸 ব্যালেন্স ৳{min_withdraw()}-র উপরে হলেই উইথড্র করতে পারবে।"
        try: await ctx.bot.send_message(uid, msg, parse_mode="Markdown")
        except Exception as e: await q.edit_message_text(f"ইউজারকে পাঠানো যায়নি: {e}"); return
        await q.edit_message_text(f"✅ User {uid}-কে ব্যাচের হিসাব পাঠানো হয়েছে।\n✅ সফল {ok_n}টি | ❌ বাতিল {no_n}টি | 💰 ৳{fmt(total)}"); return
    if d == "adm_addwork" and is_admin(u.id):
        ctx.user_data["awaiting"] = "add_work"
        await q.edit_message_text("➕ **কাজের আইডি যোগ করুন**\n\nএভাবে পাঠান:\n`Facebook | ujjal | ujjal2008@20`\nবা\n`Instagram | ujjal | ujjal2008@20`\n\nইউজাররা কাজে ক্লিক করলে এই নাম-পাসওয়ার্ডই পাবে, ওইটা দিয়ে মোবাইলে আইডি খুলবে।", parse_mode="Markdown"); return
    if d == "adm_worklist" and is_admin(u.id):
        c = db(); rows = c.execute("SELECT * FROM work_accounts ORDER BY id DESC LIMIT 20").fetchall(); c.close()
        if not rows: await q.edit_message_text("📋 এখনো কোনো কাজের আইডি যোগ করা হয়নি। ➕ কাজের আইডি যোগ করুন চাপো।"); return
        await q.edit_message_text("📋 **কাজের আইডি:**\n\n" + "\n".join(f"• #{r['id']} {r['platform']} — {r['name']} ({r['status']})" for r in rows), parse_mode="Markdown"); return
    if d == "adm_ban" and is_admin(u.id):
        ctx.user_data["awaiting"] = "ban_user"; await q.edit_message_text("🚫 কোন ইউজারকে ব্যান করবে? তার **Telegram ID** সংখ্যাটা লেখো।\nপ্রতারণা করলে এভাবেই ব্যান করা হবে।"); return
    if d == "adm_unban" and is_admin(u.id):
        ctx.user_data["awaiting"] = "unban_user"; await q.edit_message_text("✅ কোন ইউজারের ব্যান তুলবে? তার **Telegram ID** লেখো।"); return
    if d == "adm_msguser" and is_admin(u.id):
        ctx.user_data["awaiting"] = "msg_id"
        await q.edit_message_text("💬 **ইউজারকে মেসেজ পাঠান**\n\nকোন ইউজারকে পাঠাবে? তার **Telegram ID** বা **ইউজারনেম** লেখো।\nযেমন: `8587704793` বা `ujjal123`\n\nকেউ ভুল কাজ করলে এখান থেকে তাকে সরাসরি মেসেজ দিতে পারবে।"); return
    if d == "adm_leader" and is_admin(u.id):
        c = db()
        rows = c.execute("SELECT u.id, u.name, u.username, COUNT(s.id) as total, SUM(CASE WHEN s.status='approved' THEN 1 ELSE 0 END) as ok_n, SUM(CASE WHEN s.status='rejected' THEN 1 ELSE 0 END) as no_n FROM users u LEFT JOIN submissions s ON s.user_id=u.id GROUP BY u.id ORDER BY total DESC LIMIT 20").fetchall()
        c.close()
        if not rows: await q.edit_message_text("📊 এখনো কেউ আইডি খোলেনি।"); return
        lines = []
        for r in rows:
            lines.append(f"• {r['name']} (@{r['username'] or '-'}) ID `{r['id']}` — মোট {r['total']}টি | ✅ লাইভ {r['ok_n'] or 0}টি | ❌ ব্যান {r['no_n'] or 0}টি")
        await q.edit_message_text("📊 **কে কত আইডি খুলছে:**\n\n" + "\n".join(lines) + "\n\n📄 সব আইডির UID-কুকিজ Google Sheet / CSV-তে আছে — /admin থেকে 📄 Sheet CSV পান চাপলে পাবে।", parse_mode="Markdown"); return
    if d == "adm_stats" and is_admin(u.id):
        c = db()
        users = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        subs = c.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
        appr = c.execute("SELECT COUNT(*) FROM submissions WHERE status='approved'").fetchone()[0]
        rev = c.execute("SELECT COALESCE(SUM(price),0) FROM submissions WHERE status='approved'").fetchone()[0]
        c.close()
        await q.edit_message_text(f"📊 **পরিসংখ্যান**\n\n👥 ইউজার: {users}\n📥 মোট জমা: {subs}\n✅ Approve: {appr}\n💰 মোট: ৳{rev}", parse_mode="Markdown"); return
    if d == "adm_csv" and is_admin(u.id):
        try: await ctx.bot.send_document(u.id, open(CSV_FILE, "rb"), filename="submissions.csv", caption="📄 Google Sheet-এর CSV — এটা Google Sheet-এ Import করলেই সব জমা দেখাবে।")
        except Exception as e: await q.edit_message_text(f"CSV পাঠানো যায়নি: {e}")
        return
    if d == "adm_users" and is_admin(u.id):
        c = db(); rows = c.execute("SELECT * FROM users ORDER BY id DESC LIMIT 15").fetchall(); c.close()
        await q.edit_message_text("👥 **ইউজার:**\n\n" + "\n".join(f"• {r['name']} (@{r['username']}) — ৳{fmt(r['balance'])} | জমা {r['total_submitted']}টি" for r in rows), parse_mode="Markdown"); return
    if d == "adm_broadcast" and is_admin(u.id):
        ctx.user_data["awaiting"] = "broadcast"; await q.edit_message_text("📣 সবাইকে পাঠাতে চান এমন মেসেজ লিখুন:"); return

def start_keepalive():
    # Render Web Service-এর জন্য - UptimeRobot এই লিংকে ডাক দিলে বট জেগে থাকবে
    port = int(os.getenv("PORT", "10000"))
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Type","text/plain"); self.end_headers()
            self.wfile.write(b"FB+IG Sell Bot is running")
        def log_message(self, *a): pass
    try:
        threading.Thread(target=HTTPServer(("0.0.0.0", port), H).serve_forever, daemon=True).start()
        print(f"🌐 keep-alive চলছে, port {port}")
    except Exception as e:
        print(f"keep-alive চালু হয়নি: {e}")

def main():
    start_keepalive()
    init_db()
    if not BOT_TOKEN:
        print("❌ BOT_TOKEN নেই! .env-এ BOT_TOKEN বসান।"); return
    print(f"✅ FB+IG Sell Bot চালু হচ্ছে... Admin: {ADMIN_IDS} | FB ৳{fmt(fb_price())} IG ৳{fmt(ig_price())} | Fee ৳{fmt(withdraw_fee())}")
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CallbackQueryHandler(callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.run_polling()

if __name__ == "__main__":
    main()
