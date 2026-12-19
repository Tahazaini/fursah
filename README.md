# FURSAH — فرصة

تحدي معسكر هندسة الذكاء الاصطناعي المتكامل (SAAI): وكيل ذكاء اصطناعي يبحث في إعلانات الدورات والورش والتدريب والفعاليات، ويقترح الفرص المناسبة للمستخدم مع سبب كل اقتراح ومصادره وما يحتاج إلى تحقق.

An AI agent that searches Arabic opportunity announcements and recommends the ones that fit a user, with reasons, sources and caveats.

| | |
|---|---|
| المشروع | [`fursah-starter/`](fursah-starter/README.ar.md) |
| دليل البناء | [`fursah-starter/GUIDE.ar.md`](fursah-starter/GUIDE.ar.md) · [English](fursah-starter/GUIDE.md) |
| التصميم | [`fursah-starter/backend/DESIGN.md`](fursah-starter/backend/DESIGN.md) |
| النشر | [`fursah-starter/DEPLOY.ar.md`](fursah-starter/DEPLOY.ar.md) |

## التشغيل السريع

```bash
cd fursah-starter/backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # ضع OPENROUTER_API_KEY هنا
python -m pytest checks       # اختبارات كل جزء
uvicorn app.main:app --reload
```
