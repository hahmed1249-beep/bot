"""
Telegram MCQ Bot — Gemini Edition (Quiz Polls)
----------------------------------------------
Receives a PDF lecture and turns it into interactive multiple-choice
quizzes using Telegram's native quiz polls.
"""

import os
import json
import asyncio
import logging
from io import BytesIO

import pdfplumber
from google import genai
from google.genai import types
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# ---------- Configuration ----------
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
GEMINI_MODEL   = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

QUESTION_AMOUNTS = {
    "small":  25,
    "medium": 45,
    "large":  65,
}

MAX_PDF_CHARS = 120_000

# Telegram quiz poll limits
MAX_QUESTION_LEN = 300   # quiz question text limit
MAX_OPTION_LEN   = 100   # each option text limit

# ---------- Logging ----------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None


# ============================================================
# Handlers
# ============================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً بيك 👋\n"
        "ابعت ملف الـ PDF 📄 وأنا هحوّله لأسئلة MCQ تفاعلية."
    )


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = update.message.document
    is_pdf = (
        (doc.mime_type and doc.mime_type == "application/pdf")
        or (doc.file_name and doc.file_name.lower().endswith(".pdf"))
    )
    if not is_pdf:
        await update.message.reply_text("الملف لازم يكون PDF فقط ❌")
        return

    await update.message.chat.send_action(ChatAction.TYPING)
    status = await update.message.reply_text("جاري تحليل الملف… ⏳")

    try:
        tg_file = await doc.get_file()
        pdf_bytes = await tg_file.download_as_bytearray()
        text = extract_pdf_text(BytesIO(bytes(pdf_bytes)))
    except Exception:
        logger.exception("PDF extraction failed")
        await status.edit_text("حصل خطأ في قراءة الملف ❌")
        return

    if not text or len(text.strip()) < 200:
        await status.edit_text(
            "معرفتش أستخرج نص كافي من الـ PDF ❌\n"
            "ممكن يكون الملف صور (scanned). جرب ملف فيه نص."
        )
        return

    if len(text) > MAX_PDF_CHARS:
        text = text[:MAX_PDF_CHARS]
        logger.info("Truncated PDF text to %d chars", MAX_PDF_CHARS)

    context.user_data["pdf_text"] = text
    await status.edit_text("تم تحليل الملف بنجاح ✅")

    keyboard = [
        [InlineKeyboardButton("قليل (≈ 25 سؤال)",   callback_data="small")],
        [InlineKeyboardButton("متوسط (≈ 45 سؤال)", callback_data="medium")],
        [InlineKeyboardButton("كبير (≈ 60+ سؤال)", callback_data="large")],
    ]
    await update.message.reply_text(
        "عايز كام سؤال؟",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def handle_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    text = context.user_data.get("pdf_text")
    if not text:
        await query.edit_message_text("ابعت ملف PDF الأول 📄")
        return

    choice = query.data
    n_questions = QUESTION_AMOUNTS.get(choice, 25)

    await query.edit_message_text(f"جاري توليد {n_questions} سؤال… ⏳")

    try:
        mcqs = await generate_mcqs(text, n_questions)
    except Exception:
        logger.exception("MCQ generation failed")
        await query.message.reply_text("حصل خطأ في توليد الأسئلة ❌")
        return

    if not mcqs:
        await query.message.reply_text("معرفتش أولّد أسئلة من المحتوى ده ❌")
        return

    await query.message.reply_text(
        f"تمام ✅ هبعتلك {len(mcqs)} سؤال على شكل Quiz تفاعلي 🎯"
    )
    await send_quizzes(query.message.chat, mcqs)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("ابعت ملف PDF 📄 عشان أبدأ.")


# ============================================================
# Helpers
# ============================================================

def extract_pdf_text(pdf_stream) -> str:
    parts = []
    with pdfplumber.open(pdf_stream) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                parts.append(page_text)
    return "\n".join(parts)


async def generate_mcqs(text: str, n_questions: int) -> list[dict]:
    """Ask Gemini to generate MCQs. Forces JSON output via response_mime_type."""
    prompt = f"""You are an expert academic exam writer.

From the LECTURE CONTENT below, write EXACTLY {n_questions} high-quality
multiple-choice questions (MCQs).

Strict rules:
- Each question has 4 options labeled A, B, C, D.
- Exactly ONE option is correct.
- Distractors must be plausible (not obvious throwaways).
- Cover different topics throughout the lecture; do NOT repeat questions.
- Match the language of the source: Arabic content -> Arabic questions,
  English content -> English questions, mixed -> use the dominant language.
- IMPORTANT: Keep each question under 280 characters and each option under 95 characters
  (Telegram quiz polls have strict length limits). Be concise.

Return a JSON array. Each item must have these exact fields:
  "q":      the question text (string, <= 280 chars)
  "a":      option A (string, <= 95 chars)
  "b":      option B (string, <= 95 chars)
  "c":      option C (string, <= 95 chars)
  "d":      option D (string, <= 95 chars)
  "answer": one of "A", "B", "C", "D"

LECTURE CONTENT:
\"\"\"
{text}
\"\"\"
"""

    response = await client.aio.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.7,
            max_output_tokens=16000,
        ),
    )

    raw = (response.text or "").strip()
    if not raw:
        logger.error("Empty response from Gemini")
        return []

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.error("JSON parse failed: %s | snippet: %s", e, raw[:300])
        return []

    if not isinstance(data, list):
        logger.error("Expected list, got %s", type(data))
        return []

    cleaned = []
    for item in data:
        if not isinstance(item, dict):
            continue
        if not all(k in item for k in ("q", "a", "b", "c", "d", "answer")):
            continue
        if str(item["answer"]).upper() not in {"A", "B", "C", "D"}:
            continue
        cleaned.append(item)
    return cleaned


def truncate(text: str, limit: int) -> str:
    text = str(text).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


async def send_quizzes(chat, mcqs: list[dict]):
    """Send each MCQ as a native Telegram quiz poll."""
    answer_index = {"A": 0, "B": 1, "C": 2, "D": 3}
    sent = 0
    skipped = 0

    for i, q in enumerate(mcqs, 1):
        question_text = truncate(f"Q{i}: {q['q']}", MAX_QUESTION_LEN)
        options = [
            truncate(q["a"], MAX_OPTION_LEN),
            truncate(q["b"], MAX_OPTION_LEN),
            truncate(q["c"], MAX_OPTION_LEN),
            truncate(q["d"], MAX_OPTION_LEN),
        ]
        correct = answer_index[str(q["answer"]).upper()]

        # quiz polls require >= 2 non-empty options
        if any(not opt for opt in options):
            skipped += 1
            continue

        try:
            await chat.send_poll(
                question=question_text,
                options=options,
                type="quiz",
                correct_option_id=correct,
                is_anonymous=True,
                explanation=f"الإجابة الصحيحة: {q['answer'].upper()}",
            )
            sent += 1
        except Exception as e:
            logger.warning("Failed to send quiz #%d: %s", i, e)
            skipped += 1
            continue

        # avoid hitting Telegram rate limits (~30 msg/sec, but polls are heavier)
        await asyncio.sleep(0.3)

    summary = f"✅ تم إرسال {sent} سؤال"
    if skipped:
        summary += f"\n⚠️ تم تخطي {skipped} سؤال (طويل أو فيه مشكلة)"
    await chat.send_message(summary)


# ============================================================
# Entry point
# ============================================================

def main():
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN env var is not set")
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY env var is not set")

    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(CallbackQueryHandler(handle_choice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("Bot starting with model=%s …", GEMINI_MODEL)
    app.run_polling()


if __name__ == "__main__":
    main()
