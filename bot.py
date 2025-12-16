import os, json, hashlib
from datetime import datetime, time as dtime
import pytz

from telegram import Update
from telegram.ext import (
    Application, CommandHandler, MessageHandler, ContextTypes, filters
)

# ================== ضع التوكن هنا ==================
TOKEN = "8376494561:AAEllf1WhFEQhV5dTLMttGcZ3VlyKh0GMKc"
# ===================================================

DB_FILE = "db.json"

DEFAULT_TZ = "Asia/Aden"
DEFAULT_HOUR = 9
DEFAULT_MINUTE = 0


# ------------------ قاعدة بيانات بسيطة ------------------
def load_db():
    if not os.path.exists(DB_FILE):
        return {"users": {}}
    with open(DB_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_db(db):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)

def get_user(db, user_id: int):
    users = db["users"]
    uid = str(user_id)
    if uid not in users:
        users[uid] = {
            "channel": None,     # @username أو -100xxxxxxxxxx
            "tz": DEFAULT_TZ,
            "hour": DEFAULT_HOUR,
            "minute": DEFAULT_MINUTE,
            "queue": [],
            "hashes": []
        }
    return users[uid]


# ------------------ تجهيز المنشور ------------------
def pack_message(msg) -> dict | None:
    # نص فقط
    if msg.text and not msg.photo and not msg.video and not msg.document:
        return {"type": "text", "text": msg.text}

    # صورة
    if msg.photo:
        return {
            "type": "photo",
            "file_id": msg.photo[-1].file_id,
            "caption": msg.caption or ""
        }

    # فيديو
    if msg.video:
        return {
            "type": "video",
            "file_id": msg.video.file_id,
            "caption": msg.caption or ""
        }

    # ملف
    if msg.document:
        return {
            "type": "document",
            "file_id": msg.document.file_id,
            "caption": msg.caption or ""
        }

    return None

def fingerprint(item: dict) -> str:
    # بصمة لمنع تكرار نفس المنشور لنفس المستخدم
    base = f"{item.get('type','')}|{item.get('file_id','')}|{item.get('text','')}|{item.get('caption','')}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()

def short_preview(item: dict, max_len: int = 60) -> str:
    if item["type"] == "text":
        s = item.get("text", "")
    else:
        s = item.get("caption", "")
    s = (s or "").strip().replace("\n", " ")
    if not s:
        return f"({item['type']})"
    return s[:max_len] + ("…" if len(s) > max_len else "")

async def get_channel_title(bot, channel_ref: str) -> str:
    try:
        chat = await bot.get_chat(channel_ref)
        return getattr(chat, "title", None) or getattr(chat, "username", None) or str(channel_ref)
    except Exception:
        return str(channel_ref)


# ------------------ جدولة لكل مستخدم ------------------
def job_name(user_id: int) -> str:
    return f"daily_post_{user_id}"

async def reschedule_user_job(app: Application, user_id: int):
    db = load_db()
    u = get_user(db, user_id)

    # حذف أي جدولة سابقة
    for j in app.job_queue.get_jobs_by_name(job_name(user_id)):
        j.schedule_removal()

    # إذا ما عنده قناة مربوطة، لا نعمل جدولة
    if not u["channel"]:
        return

    tz = pytz.timezone(u["tz"])
    t = dtime(hour=u["hour"], minute=u["minute"], tzinfo=tz)

    app.job_queue.run_daily(
        callback=send_one_daily,
        time=t,
        name=job_name(user_id),
        data={"user_id": user_id},
    )


# ------------------ أوامر البوت ------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلًا! هذا بوت نشر يومي.\n\n"
        "✅ كل مستخدم يربط قناته بنفسه ثم يرسل منشورات للبوت.\n"
        "وسأنشر منشور واحد يوميًا في قناتك حسب الوقت الذي تختاره.\n\n"
        "الأوامر:\n"
        "/setchannel  ربط القناة (أرسل @username أو chat_id)\n"
        "/settime HH:MM  ضبط وقت النشر اليومي\n"
        "/settz Asia/Aden  ضبط المنطقة الزمنية\n"
        "/status  عرض الإعدادات وعدد المنشورات\n"
        "/count   عدد المنشورات بالطابور\n"
        "/clear   مسح الطابور\n"
        "/pop     حذف أول منشور بالطابور\n\n"
        "بعد الإعدادات: أرسل أي منشور هنا (نص/صورة/فيديو/ملف) لإضافته لطابورك."
    )

async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = load_db()
    u = get_user(db, update.effective_user.id)
    await update.message.reply_text(
        f"📌 القناة: {u['channel']}\n"
        f"🕒 الوقت: {u['hour']:02d}:{u['minute']:02d}\n"
        f"🌍 المنطقة الزمنية: {u['tz']}\n"
        f"📥 بالطابور: {len(u['queue'])}"
    )

async def count_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = load_db()
    u = get_user(db, update.effective_user.id)
    await update.message.reply_text(f"📥 عدد المنشورات بالطابور: {len(u['queue'])}")

async def clear_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = load_db()
    u = get_user(db, update.effective_user.id)
    u["queue"] = []
    u["hashes"] = []
    save_db(db)
    await update.message.reply_text("🗑️ تم مسح طابورك بالكامل.")

async def pop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = load_db()
    u = get_user(db, update.effective_user.id)
    if not u["queue"]:
        await update.message.reply_text("الطابور فارغ.")
        return
    u["queue"].pop(0)
    save_db(db)
    await update.message.reply_text("✅ تم حذف أول منشور من طابورك.")


async def setchannel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # الاستخدام:
    # /setchannel @channelusername
    # /setchannel -1001234567890  (للخاص)
    if not context.args:
        await update.message.reply_text(
            "استخدم:\n"
            "/setchannel @your_channel\n"
            "أو /setchannel -100xxxxxxxxxx\n\n"
            "مهم: لازم تضيف البوت Admin في القناة وتسمح له بالنشر."
        )
        return

    ch = context.args[0].strip()

    # قبول @username أو رقم chat_id يبدأ بـ -100
    ok = (ch.startswith("@") and len(ch) > 1) or ch.startswith("-100")
    if not ok:
        await update.message.reply_text("❌ أدخل @username للقناة أو chat_id يبدأ بـ -100")
        return

    db = load_db()
    u = get_user(db, update.effective_user.id)
    u["channel"] = ch
    save_db(db)

    await reschedule_user_job(context.application, update.effective_user.id)
    await update.message.reply_text(
        f"✅ تم ربط القناة: {ch}\n"
        "الآن اضبط الوقت بـ /settime HH:MM أو اتركه افتراضيًا."
    )


async def settz(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("استخدم مثلًا:\n/settz Asia/Aden\n/settz Africa/Cairo")
        return

    tzname = context.args[0].strip()
    try:
        pytz.timezone(tzname)
    except Exception:
        await update.message.reply_text("❌ اسم المنطقة الزمنية غير صحيح. مثال: Asia/Aden")
        return

    db = load_db()
    u = get_user(db, update.effective_user.id)
    u["tz"] = tzname
    save_db(db)

    await reschedule_user_job(context.application, update.effective_user.id)
    await update.message.reply_text(f"✅ تم ضبط المنطقة الزمنية إلى: {tzname}")


async def settime(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("استخدم:\n/settime 09:00")
        return

    s = context.args[0].strip()
    try:
        hh, mm = s.split(":")
        hh = int(hh)
        mm = int(mm)
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError
    except Exception:
        await update.message.reply_text("❌ صيغة الوقت غير صحيحة. مثال: /settime 09:00")
        return

    db = load_db()
    u = get_user(db, update.effective_user.id)
    u["hour"], u["minute"] = hh, mm
    save_db(db)

    await reschedule_user_job(context.application, update.effective_user.id)
    await update.message.reply_text(f"✅ تم ضبط وقت النشر اليومي إلى {hh:02d}:{mm:02d}")


# ------------------ استقبال المنشورات (أي مستخدم) ------------------
async def enqueue(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = load_db()
    u = get_user(db, update.effective_user.id)

    if not u["channel"]:
        await update.message.reply_text(
            "❗ أولًا اربط قناتك:\n"
            "/setchannel @your_channel\n"
            "ولا تنسَ إضافة البوت Admin في القناة مع صلاحية النشر."
        )
        return

    item = pack_message(update.message)
    if not item:
        await update.message.reply_text("❌ النوع غير مدعوم. أرسل نص/صورة/فيديو/ملف.")
        return

    fp = fingerprint(item)
    if fp in u["hashes"]:
        await update.message.reply_text("⚠️ هذا المنشور مكرر لديك، لم يتم إضافته.")
        return

    u["queue"].append(item)
    u["hashes"].append(fp)
    save_db(db)

    await update.message.reply_text(f"✅ تم إضافة المنشور لطابورك. العدد الآن: {len(u['queue'])}")


# ------------------ النشر اليومي: منشور واحد فقط لكل مستخدم ------------------
async def send_one_daily(context: ContextTypes.DEFAULT_TYPE):
    user_id = context.job.data["user_id"]
    db = load_db()
    u = get_user(db, user_id)

    if not u["channel"] or not u["queue"]:
        return

    item = u["queue"][0]
    ch = u["channel"]

    try:
        # 1) إرسال المنشور للقناة
        if item["type"] == "text":
            await context.bot.send_message(chat_id=ch, text=item["text"])
        elif item["type"] == "photo":
            await context.bot.send_photo(chat_id=ch, photo=item["file_id"], caption=item.get("caption", ""))
        elif item["type"] == "video":
            await context.bot.send_video(chat_id=ch, video=item["file_id"], caption=item.get("caption", ""))
        elif item["type"] == "document":
            await context.bot.send_document(chat_id=ch, document=item["file_id"], caption=item.get("caption", ""))

        # 2) نجاح => احذف من الطابور
        u["queue"].pop(0)
        save_db(db)

        # 3) إشعار المستخدم بالنجاح
        channel_title = await get_channel_title(context.bot, ch)
        preview = short_preview(item)
        await context.bot.send_message(
            chat_id=user_id,
            text=f"✅ تم إرسال منشور اليوم إلى قناتك: {channel_title}\n📝 المنشور: {preview}"
        )

        # 4) إذا خلصت المنشورات => تحذير
        if len(u["queue"]) == 0:
            await context.bot.send_message(
                chat_id=user_id,
                text="⚠️ تنبيه: انتهت منشوراتك في الطابور.\nأرسل منشورات جديدة هنا ليتم نشرها يوميًا."
            )

    except Exception as e:
        # فشل الإرسال => لا نحذف المنشور
        print(f"[send failed user={user_id} channel={ch}] {e}")
        channel_title = await get_channel_title(context.bot, ch)
        await context.bot.send_message(
            chat_id=user_id,
            text=f"❌ لم أستطع النشر في قناتك: {channel_title}\n"
                 "تأكد أن البوت Admin ولديه صلاحية النشر."
        )


# ------------------ عند تشغيل البوت: جدولة كل المستخدمين ------------------
async def on_startup(app: Application):
    db = load_db()
    for uid in list(db.get("users", {}).keys()):
        try:
            await reschedule_user_job(app, int(uid))
        except Exception as e:
            print("startup schedule error:", uid, e)


def main():
    app = Application.builder().token(TOKEN).post_init(on_startup).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("count", count_cmd))
    app.add_handler(CommandHandler("clear", clear_cmd))
    app.add_handler(CommandHandler("pop", pop_cmd))
    app.add_handler(CommandHandler("setchannel", setchannel))
    app.add_handler(CommandHandler("settime", settime))
    app.add_handler(CommandHandler("settz", settz))

    # أي رسالة أخرى تعتبر “منشور” تُضاف لطابور المستخدم
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, enqueue))

    print("Bot running...")
    app.run_polling()


if __name__ == "__main__":
    main()
