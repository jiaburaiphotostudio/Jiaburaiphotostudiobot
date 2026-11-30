import io
import logging
import os
from typing import Optional

from dotenv import load_dotenv
from PIL import Image, ImageEnhance, ImageOps
import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

BOT_USERNAME = "@Jiaburaiphotostudiobot"
BOT_TITLE = "Jiabur AI Photo Studio"

FEATURES = {
    "enhance_4k": "1. 4K Photo Enhancer",
    "remove_bg": "2. Background Remover",
    "passport": "3. Passport Photo Maker",
    "change_bg": "4. AI Background Changer",
    "change_color": "5. Photo Colour Changer",
}


def get_main_menu() -> InlineKeyboardMarkup:
    keyboard = [
        [
            InlineKeyboardButton("✨ 4K Photo Enhancer", callback_data="mode:enhance_4k"),
            InlineKeyboardButton("✂️ Background Remover", callback_data="mode:remove_bg"),
        ],
        [
            InlineKeyboardButton("🪪 Passport Photo Maker", callback_data="mode:passport"),
            InlineKeyboardButton("🌄 AI Background Changer", callback_data="mode:change_bg"),
        ],
        [
            InlineKeyboardButton("🎨 Photo Colour Changer", callback_data="mode:change_color"),
        ],
        [
            InlineKeyboardButton("ℹ️ मदद / Help", callback_data="help"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def remove_background_api(image_bytes: bytes, api_key: str) -> bytes:
    response = requests.post(
        "https://api.remove.bg/v1.0/removebg",
        files={"image_file": ("photo.png", image_bytes, "image/png")},
        data={"size": "auto"},
        headers={"X-Api-Key": api_key},
        timeout=60,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Remove.bg API error ({response.status_code}): {response.text[:200]}")
    return response.content


def upscale_4k_image(image_bytes: bytes, clipdrop_key: str) -> bytes:
    if clipdrop_key:
        try:
            with Image.open(io.BytesIO(image_bytes)) as img:
                w, h = img.size
            scale = min(3840 / max(w, 1), 3840 / max(h, 1), 4.0)
            target_w = max(512, min(3840, int(w * scale)))
            target_h = max(512, min(3840, int(h * scale)))

            response = requests.post(
                "https://clipdrop-api.co/image-upscaling/v1/upscale",
                files={"image_file": ("photo.jpg", image_bytes, "image/jpeg")},
                data={"target_width": str(target_w), "target_height": str(target_h)},
                headers={"x-api-key": clipdrop_key},
                timeout=90,
            )
            if response.status_code == 200:
                return response.content
            logger.warning("Clipdrop upscale fallback to Pillow: %s", response.status_code)
        except Exception as exc:
            logger.warning("Clipdrop upscale error, falling back to Pillow: %s", exc)

    with Image.open(io.BytesIO(image_bytes)) as img:
        rgb = img.convert("RGB")
        w, h = rgb.size
        target_w = min(3840, int(w * 2)) if max(w, h) < 1920 else w
        target_h = min(3840, int(h * 2)) if max(w, h) < 1920 else h
        enhanced = rgb.resize((target_w, target_h), Image.Resampling.LANCZOS)
        enhanced = ImageEnhance.Sharpness(enhanced).enhance(1.35)
        enhanced = ImageEnhance.Contrast(enhanced).enhance(1.08)
        enhanced = ImageEnhance.Color(enhanced).enhance(1.06)

        out = io.BytesIO()
        enhanced.save(out, format="JPEG", quality=95)
        return out.getvalue()


def make_passport_photo(image_bytes: bytes, removebg_key: str) -> bytes:
    cutout_bytes = remove_background_api(image_bytes, removebg_key)

    with Image.open(io.BytesIO(cutout_bytes)).convert("RGBA") as fg:
        white_bg = Image.new("RGBA", fg.size, (255, 255, 255, 255))
        combined = Image.alpha_composite(white_bg, fg).convert("RGB")

        single_w, single_h = 350, 450
        portrait = ImageOps.fit(combined, (single_w, single_h), method=Image.Resampling.LANCZOS)

        margin = 30
        gap = 20
        sheet_w = margin * 2 + single_w * 3 + gap * 2
        sheet_h = margin * 2 + single_h * 2 + gap
        sheet = Image.new("RGB", (sheet_w, sheet_h), (255, 255, 255))

        for row in range(2):
            for col in range(3):
                x = margin + col * (single_w + gap)
                y = margin + row * (single_h + gap)
                sheet.paste(portrait, (x, y))

        out = io.BytesIO()
        sheet.save(out, format="JPEG", quality=95, dpi=(300, 300))
        return out.getvalue()


def change_background(image_bytes: bytes, removebg_key: str, custom_bg_bytes: Optional[bytes]) -> bytes:
    cutout_bytes = remove_background_api(image_bytes, removebg_key)

    with Image.open(io.BytesIO(cutout_bytes)).convert("RGBA") as fg:
        w, h = fg.size
        if custom_bg_bytes:
            with Image.open(io.BytesIO(custom_bg_bytes)).convert("RGBA") as bg_raw:
                bg = ImageOps.fit(bg_raw, (w, h), method=Image.Resampling.LANCZOS)
        else:
            bg = Image.new("RGBA", (w, h), (210, 228, 250, 255))
            pixels = bg.load()
            for y in range(h):
                ratio = y / max(h - 1, 1)
                r = int(225 * (1 - ratio) + 150 * ratio)
                g = int(238 * (1 - ratio) + 190 * ratio)
                b = int(255 * (1 - ratio) + 235 * ratio)
                for x in range(w):
                    pixels[x, y] = (r, g, b, 255)

        final_img = Image.alpha_composite(bg, fg).convert("RGB")
        out = io.BytesIO()
        final_img.save(out, format="JPEG", quality=92)
        return out.getvalue()


def change_photo_color(image_bytes: bytes, style_name: str) -> bytes:
    with Image.open(io.BytesIO(image_bytes)) as img:
        rgb = img.convert("RGB")

        if style_name == "warm":
            result = ImageEnhance.Color(rgb).enhance(1.35)
            r, g, b = result.split()
            r = r.point(lambda p: min(255, int(p * 1.12)))
            b = b.point(lambda p: int(p * 0.88))
            result = Image.merge("RGB", (r, g, b))
        elif style_name == "cool":
            result = ImageEnhance.Color(rgb).enhance(1.15)
            r, g, b = result.split()
            r = r.point(lambda p: int(p * 0.90))
            b = b.point(lambda p: min(255, int(p * 1.14)))
            result = Image.merge("RGB", (r, g, b))
        elif style_name == "vivid":
            result = ImageEnhance.Color(rgb).enhance(1.55)
            result = ImageEnhance.Contrast(result).enhance(1.15)
        elif style_name == "bw":
            result = ImageOps.grayscale(rgb).convert("RGB")
            result = ImageEnhance.Contrast(result).enhance(1.2)
        else:
            result = ImageEnhance.Color(rgb).enhance(1.25)

        out = io.BytesIO()
        result.save(out, format="JPEG", quality=92)
        return out.getvalue()


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    welcome_text = (
        f"नमस्ते! *{BOT_TITLE}* ({BOT_USERNAME}) में आपका स्वागत है।\n\n"
        "नीचे दिए गए बटनों में से कोई एक फ़ीचर चुनें और अपनी फ़ोटो भेजें:"
    )
    await update.message.reply_text(
        welcome_text,
        parse_mode="Markdown",
        reply_markup=get_main_menu(),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    help_text = (
        f"*{BOT_TITLE}* कैसे इस्तेमाल करें:\n\n"
        "1️⃣ मेनू से कोई फ़ीचर चुनें।\n"
        "2️⃣ अपनी फ़ोटो (Photo के रूप में) भेजें।\n"
        "3️⃣ कुछ सेकंड इंतज़ार करें, एडिट की गई फ़ोटो आपको मिल जाएगी।\n\n"
        "कमांड्स: `/start` (मेनू), `/help` (मदद)"
    )
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.reply_text(
            help_text,
            parse_mode="Markdown",
            reply_markup=get_main_menu(),
        )
    elif update.message:
        await update.message.reply_text(
            help_text,
            parse_mode="Markdown",
            reply_markup=get_main_menu(),
        )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()

    data = query.data or ""
    if data == "help":
        await help_command(update, context)
        return

    if data.startswith("mode:"):
        mode = data.split(":", 1)[1]
        context.user_data["mode"] = mode
        context.user_data.pop("pending_main_photo", None)

        if mode == "change_color":
            color_kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("☀️ Warm", callback_data="color:warm"),
                        InlineKeyboardButton("❄️ Cool", callback_data="color:cool"),
                    ],
                    [
                        InlineKeyboardButton("🌈 Vivid", callback_data="color:vivid"),
                        InlineKeyboardButton("⚫ B&W", callback_data="color:bw"),
                    ],
                    [InlineKeyboardButton("⬅️ मुख्य मेनू", callback_data="back_menu")],
                ]
            )
            await query.message.reply_text(
                "🎨 *Photo Colour Changer* चुना गया है।\nपहले रंग का स्टाइल चुनें, फिर फ़ोटो भेजें:",
                parse_mode="Markdown",
                reply_markup=color_kb,
            )
            return

        feature_label = FEATURES.get(mode, mode)
        extra_note = ""
        if mode == "change_bg":
            extra_note = (
                "\n\n💡 *सुझाव:* पहले मुख्य फ़ोटो भेजें। फिर आप चाहें तो नया बैकग्राउंड फ़ोटो भेजें, "
                "या `skip` लिखें (डिफ़ॉल्ट स्टूडियो बैकग्राउंड के लिए)।"
            )

        await query.message.reply_text(
            f"✅ *{feature_label}* चुना गया है।\nकृपया अब अपनी **फ़ोटो** भेजें।{extra_note}",
            parse_mode="Markdown",
        )
        return

    if data.startswith("color:"):
        color_style = data.split(":", 1)[1]
        context.user_data["mode"] = "change_color"
        context.user_data["color_style"] = color_style
        await query.message.reply_text(
            f"🎨 रंग स्टाइल *{color_style.upper()}* सेट हो गया है। अब अपनी **फ़ोटो** भेजें!",
            parse_mode="Markdown",
        )
        return

    if data == "back_menu":
        await query.message.reply_text(
            "मुख्य मेनू:",
            reply_markup=get_main_menu(),
        )


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return

    text_lower = update.message.text.strip().lower()
    if text_lower == "skip" and context.user_data.get("pending_main_photo"):
        main_photo = context.user_data.pop("pending_main_photo")
        removebg_key = os.getenv("REMOVEBG_API_KEY", "").strip()
        if not removebg_key:
            await update.message.reply_text(
                "⚠️ सर्वर पर `REMOVEBG_API_KEY` सेट नहीं है। कृपया Environment Variable जांचें।",
                parse_mode="Markdown",
            )
            return

        status_msg = await update.message.reply_text("⏳ डिफ़ॉल्ट स्टूडियो बैकग्राउंड लगाया जा रहा है...")
        try:
            result_bytes = change_background(main_photo, removebg_key, custom_bg_bytes=None)
            await status_msg.delete()
            await update.message.reply_photo(
                photo=io.BytesIO(result_bytes),
                caption="✅ AI Background Changer पूरा हुआ!",
                reply_markup=get_main_menu(),
            )
        except Exception as exc:
            logger.exception("Error in background skip: %s", exc)
            await status_msg.edit_text("❌ फ़ोटो प्रोसेस करते समय त्रुटि आई। कृपया थोड़ी देर बाद फिर कोशिश करें।")
        return

    await update.message.reply_text(
        "कृपया मेनू से कोई विकल्प चुनें और **फ़ोटो** भेजें।",
        parse_mode="Markdown",
        reply_markup=get_main_menu(),
    )


async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.photo:
        return

    mode = context.user_data.get("mode")
    if not mode:
        await update.message.reply_text(
            "पहले नीचे दिए गए मेनू से कोई फ़ीचर चुनें:",
            reply_markup=get_main_menu(),
        )
        return

    removebg_key = os.getenv("REMOVEBG_API_KEY", "").strip()
    clipdrop_key = os.getenv("CLIPDROP_API_KEY", "").strip()

    try:
        photo_file = await update.message.photo[-1].get_file()
        image_bytes = bytes(await photo_file.download_as_bytearray())
    except Exception as exc:
        logger.exception("Failed to download photo: %s", exc)
        await update.message.reply_text("❌ फ़ोटो डाउनलोड नहीं हो सकी। कृपया दोबारा फ़ोटो भेजें।")
        return

    if mode == "change_bg" and context.user_data.get("pending_main_photo"):
        if not removebg_key:
            await update.message.reply_text(
                "⚠️ `REMOVEBG_API_KEY` सेट नहीं है। कृपया Environment Variable में की जोड़ें।",
                parse_mode="Markdown",
            )
            return
        main_photo = context.user_data.pop("pending_main_photo")
        status_msg = await update.message.reply_text("⏳ कस्टम बैकग्राउंड लगाया जा रहा है...")
        try:
            result_bytes = change_background(main_photo, removebg_key, custom_bg_bytes=image_bytes)
            await status_msg.delete()
            await update.message.reply_photo(
                photo=io.BytesIO(result_bytes),
                caption="✅ नया बैकग्राउंड सफलतापूर्वक लग गया!",
                reply_markup=get_main_menu(),
            )
        except Exception as exc:
            logger.exception("Custom background error: %s", exc)
            await status_msg.edit_text("❌ बैकग्राउंड बदलने में समस्या आई। कृपया फिर से कोशिश करें।")
        return

    if mode == "change_bg":
        context.user_data["pending_main_photo"] = image_bytes
        await update.message.reply_text(
            "👍 मुख्य फ़ोटो सेव हो गई!\n"
            "अब **नया बैकग्राउंड फ़ोटो** भेजें, या डिफ़ॉल्ट बैकग्राउंड के लिए `skip` लिखें।",
            parse_mode="Markdown",
        )
        return

    status_msg = await update.message.reply_text("⏳ आपकी फ़ोटो प्रोसेस हो रही है, कृपया प्रतीक्षा करें...")

    try:
        if mode == "enhance_4k":
            result_bytes = upscale_4k_image(image_bytes, clipdrop_key)
            caption = "✅ 4K Photo Enhancer पूरा हुआ!"
        elif mode == "remove_bg":
            if not removebg_key:
                raise RuntimeError("REMOVEBG_API_KEY missing")
            result_bytes = remove_background_api(image_bytes, removebg_key)
            caption = "✅ बैकग्राउंड सफलतापूर्वक हटा दिया गया!"
        elif mode == "passport":
            if not removebg_key:
                raise RuntimeError("REMOVEBG_API_KEY missing")
            result_bytes = make_passport_photo(image_bytes, removebg_key)
            caption = "✅ 6 फ़ोटो की Passport Photo Sheet तैयार है!"
        elif mode == "change_color":
            style = context.user_data.get("color_style", "vivid")
            result_bytes = change_photo_color(image_bytes, style)
            caption = f"✅ फ़ोटो का रंग ({style.upper()}) बदल दिया गया!"
        else:
            await status_msg.edit_text("❌ अज्ञात मोड। कृपया `/start` दबाकर फिर से चुनें।")
            return

        await status_msg.delete()
        await update.message.reply_photo(
            photo=io.BytesIO(result_bytes),
            caption=caption,
            reply_markup=get_main_menu(),
        )
    except RuntimeError as err:
        if "missing" in str(err).lower():
            await status_msg.edit_text(
                "⚠️ `REMOVEBG_API_KEY` सेट नहीं है। कृपया होस्टिंग के Environment Variables में की डालें।"
            )
        else:
            logger.error("API error: %s", err)
            await status_msg.edit_text("❌ API सेवा में अस्थायी समस्या आई है। कृपया बाद में कोशिश करें।")
    except Exception as exc:
        logger.exception("Unexpected photo processing error: %s", exc)
        await status_msg.edit_text("❌ फ़ोटो एडिट करते समय त्रुटि आई। कृपया दूसरी फ़ोटो या बाद में प्रयास करें।")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Exception while handling update:", exc_info=context.error)


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ValueError(
            "TELEGRAM_BOT_TOKEN Environment Variable नहीं मिला! "
            "कृपया इसे .env या सर्वर की Environment Variables में सेट करें।"
        )

    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.PHOTO, photo_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_error_handler(error_handler)

    logger.info("%s (%s) is running...", BOT_TITLE, BOT_USERNAME)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
              
