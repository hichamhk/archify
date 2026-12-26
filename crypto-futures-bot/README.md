# 🤖 بوت تداول العقود الآجلة (Crypto Futures Bot)

بوت يتداول العقود الآجلة (USDT-M Futures) تلقائياً بدلاً منك على Binance (أو أي منصة يدعمها `ccxt`).

> ⚠️ **تحذير مهم:** تداول العقود بالرافعة عالي المخاطر وقد تخسر رأس مالك كاملاً. لا يوجد بوت يضمن الربح.
> ابدأ دائماً بوضع **paper** ثم **demo**، ولا تنتقل إلى **live** إلا بعد أسابيع من النتائج الجيدة وبمبلغ تتحمل خسارته.

## كيف يعمل؟

| الجزء | الوصف |
|---|---|
| **الاستراتيجية** | تقاطع EMA21 / EMA55 مع فلتر الاتجاه EMA200 وفلتر RSI |
| **الدخول** | شراء (Long) عند تقاطع صاعد فوق EMA200 — بيع (Short) عند تقاطع هابط تحت EMA200 |
| **وقف الخسارة** | 2 × ATR من سعر الدخول (يُوضع على المنصة مباشرة) |
| **جني الربح** | 2 × المخاطرة (نسبة عائد/مخاطرة 1:2) |
| **إدارة المخاطر** | 1% مخاطرة لكل صفقة، رافعة 3x، حد أقصى للصفقات، توقف تلقائي عند خسارة 4% يومياً |
| **الأمان** | أوامر SL/TP تبقى على المنصة حتى لو توقف البوت، ويُغلق المركز فوراً إذا فشل وضعها |
| **الإشعارات** | رسائل تيليغرام عند فتح أو إغلاق صفقة وعند الأخطاء (اختياري) |

## التثبيت

```bash
cd crypto-futures-bot
python -m venv venv
source venv/bin/activate          # في ويندوز: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

## الخطوة 1: اختبار الاستراتيجية على بيانات تاريخية (Backtest)

```bash
python main.py backtest --days 180
python main.py backtest --days 365 --symbol "SOL/USDT:USDT"
```
يعرض: عدد الصفقات، نسبة الربح، العائد، أقصى تراجع (Drawdown) و Profit Factor.

## الخطوة 2: تداول وهمي (paper) — بدون مفاتيح وبدون مال

في `config.yaml` اترك `mode: paper` ثم شغّل:
```bash
python main.py run
```
البوت يستخدم الأسعار الحقيقية ويحفظ الصفقات الوهمية في `state.json`.

## الخطوة 3: حساب تجريبي (demo)

1. ادخل إلى Binance Demo Trading وأنشئ مفاتيح API.
2. ضع المفاتيح في `.env`.
3. غيّر الإعداد إلى `mode: demo` ثم شغّل `python main.py run`.
4. تأكد أن أوامر وقف الخسارة وجني الربح تظهر فعلاً على المنصة بعد أول صفقة.

## الخطوة 4: مال حقيقي (live) — على مسؤوليتك

1. أنشئ مفتاح API بصلاحية **Futures فقط**، وعطّل **السحب (Withdraw)**، وقيّد المفتاح بعنوان IP الخادم.
2. غيّر الإعداد إلى `mode: live` ثم شغّل:
```bash
python main.py run --i-understand-the-risk
```

## التشغيل 24/7 على خادم (VPS)

```bash
docker build -t futures-bot .
docker run -d --name bot --restart unless-stopped --env-file .env \
  -v $(pwd)/config.yaml:/app/config.yaml futures-bot
docker logs -f bot
```
أو بدون Docker: `nohup python main.py run &` أو خدمة systemd.

## إشعارات تيليغرام

1. أنشئ بوتاً عبر `@BotFather` وخذ الـ token.
2. احصل على chat id عبر `@userinfobot`.
3. ضعهما في `.env` (`TELEGRAM_BOT_TOKEN` و `TELEGRAM_CHAT_ID`).

## تخصيص الإعدادات

كل الإعدادات موجودة في `config.yaml`: العملات، الإطار الزمني، فترات المؤشرات، الرافعة ونسبة المخاطرة.
**نصيحة:** بعد أي تغيير، أعِد الـ backtest قبل التشغيل.

## هيكل المشروع

```
main.py            ← نقطة التشغيل (run / backtest)
config.yaml        ← الإعدادات
bot/strategy.py    ← منطق الإشارات
bot/indicators.py  ← EMA, RSI, ATR
bot/risk.py        ← حجم الصفقة وحدود الخسارة
bot/exchange.py    ← الاتصال بالمنصة + الوسيط الوهمي والحقيقي
bot/trader.py      ← الحلقة الرئيسية
bot/backtest.py    ← الاختبار التاريخي
tests/             ← الاختبارات (python -m pytest tests)
```
