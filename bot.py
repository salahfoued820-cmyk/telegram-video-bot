import os
import re
import asyncio
import logging
import requests
import edge_tts
from threading import Thread
from flask import Flask
from PIL import Image
from io import BytesIO
from moviepy.editor import ImageClip, VideoFileClip, concatenate_videoclips, AudioFileClip
from telegram import Update
from telegram.ext import ApplicationBuilder, MessageHandler, filters, ContextTypes, CommandHandler

# ---------------------- Config ----------------------
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
HF_TOKEN = os.getenv("HF_TOKEN")
HF_IMAGE_MODEL = os.getenv("HF_IMAGE_MODEL", "black-forest-labs/FLUX.1-schnell")

MAX_CLIPS = 3
CLIP_DURATION = 4

# ---------------------- Keep Alive Server for Render ----------------------
app_web = Flask('')

@app_web.route('/')
def home():
    return "Bot is alive and running 100% Free!"

def run_web():
    port = int(os.environ.get("PORT", 8080))
    app_web.run(host='0.0.0.0', port=port)

# ---------------------- Core Functions ----------------------
def translate_to_english(text):
    """ترجمة النص العربي للإنجليزية مجاناً"""
    if not re.search(r'[\u0600-\u06FF]', text):
        return text
    try:
        url = "https://translate.googleapis.com/translate_a/single"
        params = {
            "client": "gtx",
            "sl": "ar",
            "tl": "en",
            "dt": "t",
            "q": text,
        }
        headers = {"User-Agent": "Mozilla/5.0"}
        res = requests.get(url, params=params, headers=headers, timeout=10).json()
        return "".join([item[0] for item in res[0] if item and item[0]])
    except Exception as e:
        print(f"Translate error: {e}")
        return text

def split_story(story, max_scenes=MAX_CLIPS):
    """تقسيم القصة إلى مشاهد"""
    sentences = [s.strip() for s in re.split(r'[.\n؟!،]+', story) if len(s.strip()) > 3]
    if not sentences:
        sentences = [story]
    prompts = []
    for s in sentences[:max_scenes]:
        en_scene = translate_to_english(s)
        prompts.append(f"{en_scene}, cinematic lighting, ultra detailed, 8k, dramatic atmosphere, photorealistic")
    return prompts

def generate_animated_scene(prompt, index):
    """توليد صورة عبر Hugging Face وتحويلها لمشهد فيديو متحرك"""
    api_url = f"https://api-inference.huggingface.co/models/{HF_IMAGE_MODEL}"
    headers = {"Authorization": f"Bearer {HF_TOKEN}"}

    try:
        response = requests.post(
            api_url,
            headers=headers,
            json={"inputs": prompt},
            timeout=90,
        )
        if response.status_code == 200:
            img_path = f"temp_img_{index}.jpg"
            img = Image.open(BytesIO(response.content)).convert("RGB")
            img = img.resize((768, 512))
            img.save(img_path)

            clip_path = f"temp_clip_{index}.mp4"
            clip = ImageClip(img_path).set_duration(CLIP_DURATION)
            clip = clip.resize(lambda t: 1 + 0.04 * t)
            clip.write_videofile(clip_path, fps=24, codec="libx264", audio=False, verbose=False, logger=None)
            clip.close()

            if os.path.exists(img_path):
                os.remove(img_path)
            return clip_path
        else:
            print(f"HF API Error ({response.status_code}): {response.text}")
            return None
    except Exception as e:
        print(f"Scene generation error: {e}")
        return None

async def text_to_speech_free(text):
    """تحويل القصة إلى صوت عربي أو إنجليزي مجاناً"""
    try:
        audio_path = "temp_audio.mp3"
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

        if audio.duration > final.duration:
            final = final.loop(duration=audio.duration)
        else:
            final = final.subclip(0, audio.duration)

        final = final.set_audio(audio)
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
        await update.message.reply_text("❗ القصة قصيرة جداً، أرسل فكرة أطول قليلاً.")
        return

    await update.message.reply_text("🔄 جاري تحليل القصة وتوليد المشاهد السينمائية...")
    loop = asyncio.get_running_loop()

    scenes = await loop.run_in_executor(None, split_story, text)
    clip_paths = []

    for i, s in enumerate(scenes):
        await ctx.bot.send_message(chat_id=update.effective_chat.id, text=f"🎨 جاري رسم وتحريك المشهد {i+1}/{len(scenes)}...")
        path = await loop.run_in_executor(None, generate_animated_scene, s, i)
        if path:
            clip_paths.append(path)
        else:
            await ctx.bot.send_message(chat_id=update.effective_chat.id, text=f"⚠️ تعذر توليد المشهد {i+1}، تأكد من صلاحية HF_TOKEN أو توفر النموذج.")
            break

    if not clip_paths:
        await ctx.bot.send_message(chat_id=update.effective_chat.id, text="❌ فشل توليد الفيديو.")
        return

    await ctx.bot.send_message(chat_id=update.effective_chat.id, text="🔊 جاري توليد التعليق الصوتي...")
    audio_path = await text_to_speech_free(text)
    if not audio_path:
        await ctx.bot.send_message(chat_id=update.effective_chat.id, text="❌ تعذر توليد الصوت.")
        return

    await ctx.bot.send_message(chat_id=update.effective_chat.id, text="🎞️ جاري المونتاج ودمج الصوت والصورة...")
    final_path = await loop.run_in_executor(None, merge_clips_with_audio, clip_paths, audio_path)

    if final_path and os.path.exists(final_path):
        with open(final_path, 'rb') as video_file:
            await ctx.bot.send_video(chat_id=update.effective_chat.id, video=video_file, caption="🎬 فيديو قصتك جاهز!")

        for p in clip_paths + [audio_path, final_path]:
            try:
                os.remove(p)
            except OSError:
                pass
    else:
        await ctx.bot.send_message(chat_id=update.effective_chat.id, text="❌ حدث خطأ أثناء دمج الفيديو.")

async def start_command(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 مرحباً! أرسل لي أي قصة بالعربية أو الإنجليزية وسأحولها إلى فيديو ناطق بالصوت والصورة مجاناً."
    )

# ---------------------- Main ----------------------
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    Thread(target=run_web, daemon=True).start()

    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_story))

    print("🤖 Free Bot is running...")
    app.run_polling()
