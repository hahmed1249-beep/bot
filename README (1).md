# 🎓 PDF → MCQ Telegram Bot

بوت تيليجرام بيستقبل ملف PDF (محاضرة) وبيحوّله مباشرة لأسئلة اختيار من متعدد (MCQs).

---

## 🚀 Setup

### 1. متطلبات
- Python 3.10+
- حساب على [Telegram BotFather](https://t.me/BotFather) عشان تجيب توكن للبوت
- مفتاح API من [Anthropic Console](https://console.anthropic.com/)

### 2. التثبيت
```bash
# Clone or copy the files, then:
python -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 3. اضبط البيئة
انسخ `.env.example` لـ `.env` (أو صدّر المتغيرات في الشل):
```bash
export TELEGRAM_BOT_TOKEN="123456:ABC..."
export ANTHROPIC_API_KEY="sk-ant-..."
```

### 4. شغّل البوت
```bash
python bot.py
```

---

## 👤 User Flow

| خطوة | الحدث |
|------|-------|
| 1 | المستخدم يضغط `/start` |
| 2 | البوت يطلب ملف PDF |
| 3 | المستخدم يرفع المحاضرة |
| 4 | البوت يحلّل ويأكد ✅ |
| 5 | البوت يسأل: عدد الأسئلة (قليل / متوسط / كبير) |
| 6 | البوت يرسل MCQs مقسومة على رسائل لو طويلة |

---

## 🧩 شكل السؤال

```
Q1: What is the most common cause of gastric ulcer?
A) H. pylori
B) Stress
C) Alcohol
D) Smoking
Answer: A
```

---

## ⚙️ ملاحظات تقنية

- **PDFs ضخمة جداً** بتتقطع عند `MAX_PDF_CHARS` (default: 120 ألف حرف) عشان تفضل في حدود الـ context.
- **PDFs ممسوحة ضوئياً (صور)** مش هتشتغل لأن `pdfplumber` بيستخرج نص فقط — لو محتاج OCR ضيف `pytesseract` كـ fallback.
- **حد رسالة تيليجرام** = 4096 حرف، فالأسئلة بتتبعت في batches.
- **اللغة:** البوت بيقول لـ Claude يولد الأسئلة بنفس لغة المحتوى (عربي / إنجليزي / مختلط).

---

## 🔧 إعدادات قابلة للتعديل (داخل `bot.py`)

```python
QUESTION_AMOUNTS = {"small": 25, "medium": 45, "large": 65}
MAX_PDF_CHARS    = 120_000
CLAUDE_MODEL     = "claude-sonnet-4-6"   # أو claude-opus-4-7 لجودة أعلى
```

---

## 🧪 اختبار سريع
ابعت أي PDF فيه نص عادي (مش صور) وجرب التدفق كامل.
