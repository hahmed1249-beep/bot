"""
Telegram MCQ Bot
----------------
Receives a PDF lecture and turns it into multiple-choice questions (MCQs)
using the Anthropic Claude API.
"""

import os
import re
import json
import logging
from io import BytesIO

import pdfplumber
from anthropic import AsyncAnthropic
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
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-4-6")

QUESTION_AMOUNTS = {
    "small":  25,
    "medium": 45,
    "large":  65,
}

MAX_PDF_CHARS    = 120_000   # safety cap for very long PDFs
MAX_TG_MSG_CHARS = 4000      # Telegram limit is 4096; leave a little headroom

# ---------- Logging ----------
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

client = AsyncAnthropic(api_key=ANTHROPIC_API_KEY)


# ============================================================
# Handlers
# ============================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً بيك 👋\n"
        "ابعت ملف الـ PDF 📄 وأنا هحوّله لأسئلة MCQ."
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

    # ---- download + extract text ----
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

    # ---- ask user for question count ----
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

    await send_mcqs(query.message.chat, mcqs)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Catch-all for plain text messages."""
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
    """Ask Claude to generate MCQs and parse the JSON response."""
    prompt = f"""You are an expert medical/academic exam writer.

From the LECTURE CONTENT below, write EXACTLY {n_questions} high-quality
multiple-choice questions (MCQs).

Strict rules:
- Each question has 4 options labeled A, B, C, D.
- Exactly ONE option is correct.
- Distractors must be plausible (not obvious throwaways).
- Cover different topics throughout the lecture; do NOT repeat questions.
- Match the language of the source: Arabic content -> Arabic questions,
  English content -> English questions, mixed -> use the dominant language.
- Return ONLY a valid JSON array. No preamble, no explanation, no markdown fences.

Each item must follow this exact shape:
{{"q": "question text", "a": "option A", "b": "option B",
  "c": "option C", "d": "option D", "answer": "A"}}

The "answer" field must be one of: "A", "B", "C", "D".

LECTURE CONTENT:
\"\"\"
{text}
\"\"\"

Return JSON now:"""

    response = await client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=16000,
        messages=[{"role": "user", "content": prompt}],
    )

    raw = response.content[0].text.strip()
    # strip possible markdown fences
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()

    # find the JSON array
    start = raw.find("[")
    end   = raw.rfind("]")
    if start == -1 or end == -1:
        logger.error("No JSON array found in model response: %s", raw[:300])
        return []

    try:
        data = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as e:
        logger.error("JSON parse failed: %s | snippet: %s", e, raw[:300])
        return []

    # basic validation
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


def format_mcq(i: int, q: dict) -> str:
    return (
        f"Q{i}: {q['q']}\n"
        f"A) {q['a']}\n"
        f"B) {q['b']}\n"
        f"C) {q['c']}\n"
        f"D) {q['d']}\n"
        f"Answer: {str(q['answer']).upper()}"
    )


async def send_mcqs(chat, mcqs: list[dict]):
    """Send MCQs in chunks that fit Telegram's message limit."""
    chunks, current = [], ""
    for i, q in enumerate(mcqs, 1):
        block = format_mcq(i, q)
        if current and len(current) + len(block) + 2 > MAX_TG_MSG_CHARS:
            chunks.append(current)
            current = block
        else:
            current = f"{current}\n\n{block}" if current else block
    if current:
        chunks.append(current)

    for ch in chunks:
        await chat.send_message(ch)


# ============================================================
# Entry point
# ============================================================

def main():
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN env var is not set")
    if not ANTHROPIC_API_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY env var is not set")

    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(CallbackQueryHandler(handle_choice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("Bot starting with model=%s …", CLAUDE_MODEL)
    app.run_polling()


if __name__ == "__main__":
    main()


$env:TELEGRAM_BOT_TOKEN="8655597817:AAHN9qQ8bOyuv5EscqofwXi07qsRRRgocco"
$env:GEMINI_API_KEY="AIzaSyDE1klmskPyRzpuSYZj40F7Nf00klLe1JQ"