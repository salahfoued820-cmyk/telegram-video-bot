import os
import re
import asyncio
import logging
import requests
import edge_tts
from threading import Thread
from flask import Flask
from moviepy.editor import VideoFileClip, concatenate_videoclips, AudioFileClip
from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, filters, ContextTypes, CommandHandler

# ---------------------- Config ----------------------
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
HF_TOKEN = os.getenv("HF_TOKEN")  # توكن مجاني من موقع Hugging Face

MAX_CLIPS = 3
MAX_VIDEO_DURATION = 15

# ---------------------- Keep Alive Server for Render ----------------------
app_web = Flask('')

@app_web.route('/')
def home():
    return "Bot is alive and running 100% Free!"

def run_web():
    port = int(os.environ.get("PORT", 8080))
    app_web.run(host='0.0.0.0', port=port)

# ---------------------- Core Functions ----------------------
def split_story(story, max_scenes=MAX_CLIPS):
    """تقسيم القصة بناءً على النقطة أو الفاصلة أو السطر الجديد"""
    sentences = [s.strip() for s in re.split(r'[.\n؟!]+', story) if len(s.strip()) > 3]
    prompts = []
    for s in sentences[:max_scenes]:
        prompts.append(f"{s}, cinematic shot, smooth motion, 8k, high quality")
    return prompts

def generate_cloud_clip(prompt, index):
    """توليد الفيديو عبر سحابة Hugging Face المجانية"""
    # تم استخدام رابط نموذج توليد الفيديو المباشر عبر واجهة Hugging Face
    API_URL = "https://huggingface.co"
    headers = {"Authorization": f"Bearer {HF_TOKEN}"}
    
    try:
        response = requests.post(API_URL, headers=headers, json={"inputs": prompt}, timeout=90)
        if response.status_code == 200:
            video_path = f"temp_clip_{index}.mp4"
            with open(video_path, "wb") as f:
                f.write(response.content)
            return video_path
        else:
            print(f"HF API Error ({response.status_code}): {response.text}")
            return None
    except Exception as e:
        print(f"Request error: {e}")
        return None

async def text_to_speech_free(text):
    """تحويل النص إلى صوت مجاناً باستخدام Edge-TTS مع كشف اللغة تلقائياً"""
    try:
        audio_path = "temp_audio.mp3"
        # التحقق مما إذا كان النص يحتوي على حروف عربية لاختيار الصوت المناسب
        is_arabic = bool(re.search(r'[\u0600-\u06FF]', text))
        voice = "ar-SA-HamedNeural" if is_arabic else "en-US-AndrewNeural"
        
        communicate = edge_tts.Communicate(text, voice)
        await communicate.save(audio_path)
        return audio_path
    except Exception as e:
        print(f"Edge-TTS error: {e}")
        return None

def merge_clips_with_audio(clip_paths, audio_path, output_path="output_story.mp4"):
    try:
        clips = [VideoFileClip(c) for c in clip_paths if os.path.exists(c)]
        if not clips:
            return None
            
        final = concatenate_videoclips(clips, method="compose")
        audio = AudioFileClip(audio_path)
        final = final.set_audio(audio)
        
        if final.duration > MAX_VIDEO_DURATION:
            final = final.subclip(0, MAX_VIDEO_DURATION)
            
        final.write_videofile(output_path, fps=24, codec="libx264", audio_codec="aac", verbose=False, logger=None)
        
        for c in clips:
            c.close()
        audio.close()
        final.close()
        
        return output_path
    except Exception as e:
        print(f"Merge error: {e}")
        return None

# ---------------------- Telegram Handlers ----------------------
async def handle_story(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    if len(text) < 10:
        await update.message.reply_text("❗ القصة قصيرة جداً، أرسل فكرة أطول قليلاً (يفضل كتابة وصف المشاهد بالإنجليزية لدقة الفيديو).")
        return

    await update.message.reply_text("🔄 جاري تحليل القصة وتوليد المشاهد مجاناً عبر السحابة...")
    loop = asyncio.get_event_loop()
    
    scenes = await loop.run_in_executor(None, split_story, text)
    clip_paths = []

    for i, s in enumerate(scenes):
        await ctx.bot.send_message(chat_id=update.effective_chat.id, text=f"🎨 جاري توليد المشهد {i+1}/{len(scenes)}...")
        path = await loop.run_in_executor(None, generate_cloud_clip, s, i)
        if path:
            clip_paths.append(path)
        else:
            await ctx.bot.send_message(chat_id=update.effective_chat.id, text=f"⚠️ تعذر توليد المشهد {i+1} (النموذج السحابي قيد الاستيقاظ، أعد المحاولة بعد 30 ثانية).")
            break

    if not clip_paths:
        await ctx.bot.send_message(chat_id=update.effective_chat.id, text="❌ فشل توليد الفيديو.")
        return

    await ctx.bot.send_message(chat_id=update.effective_chat.id, text="🔊 جاري توليد التعليق الصوتي المجاني...")
    # استدعاء دالة الصوت مباشرة لأنها غير متزامنة (async)
    audio_path = await text_to_speech_free(text)
    if not audio_path:
        await ctx.bot.send_message(chat_id=update.effective_chat.id, text="❌ تعذر توليد الصوت.")
        return

    await ctx.bot.send_message(chat_id=update.effective_chat.id, text="🎞️ جاري دمج الصوت والصورة...")
    final_path = await loop.run_in_executor(None, merge_clips_with_audio, clip_paths, audio_path)

    if final_path and os.path.exists(final_path):
        with open(final_path, 'rb') as video_file:
            await ctx.bot.send_video(chat_id=update.effective_chat.id, video=video_file, caption="🎬 فيديو قصتك جاهز!")
        
        for p in clip_paths + [audio_path, final_path]:
            try: os.remove(p)
            except: pass
    else:
        await ctx.bot.send_message(chat_id=update.effective_chat.id, text="❌ حدث خطأ أثناء دمج الفيديو.")

async def start_command(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 مرحباً! أرسل لي قصة قصيرة (يفضل بالإنجليزية لنتائج فيديو أدق) وسأحولها إلى فيديو ناطق مجاناً."
    )

# ---------------------- Main ----------------------
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    Thread(target=run_web).start()
    
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_story))
    
    print("🤖 Free Bot is running...")
    app.run_polling()
      
