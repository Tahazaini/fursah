![SAAI — تعلم الذكاء الاصطناعي بالتطبيق](https://i.imgur.com/YHRhgqv.png)

[English](README.md) | **العربية**

# فرصة — FURSAH

ابنِ تطبيقًا للبحث عن الفرص اعتمادًا على تصميمك في اليوم الأول والأطر والأدوات التي اخترتها في اليوم الثاني.

يضم هذا المجلد **1,000 إعلان خام خيالي، وواجهة مكتملة، وخادمًا يعمل**. يجهّز الخادم الإعلانات، ويبني فهرسًا مرقمًا بعناوين الفرص المتاحة، ويقرأ كل طلب بحث ويطابق العناوين في استدعاء واحد للنموذج (مع أدوات اختيارية)، ثم يصفّي المرشحين المؤهلين حتميًا مقابل المصادر، ولا يعيد إلا نتائج تدعمها المصادر. يحتاج إلى `OPENROUTER_API_KEY` في `backend/.env`.

## ما نقدمه وما تقرره أنت

| ما يوفره المشروع | قرارات المتدرب |
|---|---|
| الواجهة وصيغ طلبات واستجابات HTTP | السجلات الداخلية ومخطط قاعدة البيانات وتقنية التخزين |
| عناوين المسارات والأخطاء المنظمة | مزود النموذج والمصادقة والإطار أو SDK المباشر |
| تشغيل API والتحقق من الطلبات | التعليمات الموجهة للنموذج والاستخراج والاسترجاع |
| وقت تقييم موحد لكل طلب | الأدوات وتنسيق التنفيذ والترتيب وقواعد الأهلية |
| أدوات قراءة ملف CSV الخام | طريقة تخزين البيانات المجهزة والوصول إليها |

حافظ على توافق عقد API العام مع الواجهة. **هذا لا يفرض مخطط قاعدة بيانات أو تصميم وكيل محددًا.** اختار الخادم في هذا المجلد حلًّا واحدًا لكل صف في عمود «قرارات المتدرب»، ويذكر [دليل الخادم](backend/README.ar.md#what-is-fixed) الملف الذي يضم كل حل. يمكنك دمج هذه الملفات أو تقسيمها أو إعادة تسميتها أو استبدالها، مع تحديث الاستيراد ونقاط اتصال API.

## مسار العمل

| الخطوة | ماذا تفعل؟ | النتيجة التي تراها |
|---|---|---|
| 1. التشغيل | اتبع إعداد [الخادم](backend/README.ar.md) و[الواجهة](frontend/README.ar.md). | تظهر الواجهة، ويعيد `/health` و`/ready` الرمز 200، ويعيد البحث بالمثال الثالث ثلاث نتائج. |
| 2. الفهم | اتبع [دليل البيانات](data/README.ar.md) والدفتر على عشرة إعلانات. | تستطيع شرح المصادر والمعلومات الناقصة والإعلانات المرتبطة. |
| 3. التجهيز والتخزين | أضف للعينة الحقائق التي يحتاجها تطبيقك واختر وسيلة التخزين. | تحتفظ السجلات المحفوظة بمعرفات المصادر والأدلة الأصلية. |
| 4. ربط التفاصيل | نفّذ الوصول إلى التخزين وحوّل سجلًا فعليًا إلى عقد التفاصيل. | يعيد `/api/v1/opportunities/{id}` هذا السجل. |
| 5. ربط البحث | استرجع المرشحين وتعامل مع القيود وأعد نتيجة مدعومة. | يعمل بحث فعلي من خلال الواجهة المقدمة. |
| 6. التوسّع | طبّق التجهيز على جميع الإعلانات الألف وراجع الحالات الصعبة. | يتعامل التطبيق مع المجهول والتحديثات والتعارضات. |

هذا ترتيب للتعلّم، وليس بنية إلزامية للوكيل. العينة الصغيرة مرحلة أولى وليست تقليلًا للمطلوب النهائي. ينفّذ الخادم في هذا المجلد الخطوات من 3 إلى 6 بطريقة واحدة؛ اقرأه مثالًا محلولًا عندما تبني تطبيقك.

### ثبّت المكتبات في البيئة الصحيحة

- **الخادم:** ثبّت `backend/requirements.txt` في بيئة Python.
- **الاختبارات والتقييم:** ثبّت `backend/requirements-dev.txt`، وهو يتضمن متطلبات الخادم.
- **الدفتر:** اختر نواة Python المناسبة، وثبّت Jupyter عند الحاجة، واستخدم خلية المكتبات لتثبيت pandas وIPython.
- **الواجهة:** ثبّت Node.js مع npm، ثم نفّذ `npm ci` داخل `frontend/`.
- **تنفيذك:** أضف فقط مكتبات النموذج والتخزين وإطار العمل التي تختارها. يستدعي الخادم في هذا المجلد النموذج عبر HTTP مباشرة ولا يثبّت إطار وكلاء.

### حجم العمل المتوقع

التمارين التسعة تعلّم تجهيز ملاحظات المصادر، ولا تكمل محرك البحث. أول إنجاز تطبيقي: تحويل نشاط واحد من العينة إلى استجابة تفاصيل فعلية، ثم بحث يعمل من الواجهة. بعد ذلك توسّع إلى جميع الإعلانات. استخدم [ورقة ربط الحقول](data/README.ar.md#mapping) قبل كتابة التنفيذ. لا يلزم ملء كل حقل اختياري لإكمال أول مسار يعمل.

## خريطة المشروع

```text
fursah-starter/
├── README.md
├── Dockerfile                    # Backend container image
├── Run-Instructor.ps1            # Windows launcher used by instructors
├── data/
│   ├── README.md
│   ├── data_exploration_and_preparation.ipynb          # English guided exercises
│   ├── data_exploration_and_preparation.ar.ipynb       # Arabic guided exercises
│   ├── preparation_helpers.py    # Supplied notebook helpers / أدوات الدفتر
│   ├── profile-options.json      # Cities, majors, interests and skills, read by both sides
│   ├── raw/raw_opportunities.csv  # Original evidence; keep unchanged
│   ├── prepared/opportunities.json  # Snapshot the backend reads; rebuilt by python -m prepare
│   └── prepared/embeddings.npz      # One vector per announcement; rebuilt by python -m prepare --embed
├── backend/
│   ├── README.md
│   ├── requirements.txt          # What the API needs
│   ├── requirements-dev.txt      # Adds what the tests and evals need
│   ├── requirements-observability.txt  # Phoenix tracing for Day 4
│   ├── .env.example
│   ├── app/
│   │   ├── main.py               # Settings, routes and the error answers
│   │   ├── schemas.py            # Public HTTP contract
│   │   ├── data.py               # Loads the snapshot; search records and details
│   │   ├── workflow.py           # discover(): the steps of one search
│   │   ├── reading.py            # Reading the request with the model
│   │   ├── interpretation.py     # The reading, the saved profile and the constraints
│   │   ├── grouping.py           # Announcements into opportunities
│   │   ├── availability.py       # Whether registration is open
│   │   ├── eligibility.py        # Whether the user qualifies, and what is still unknown
│   │   ├── search.py             # Available title catalog and deterministic filtering of matched titles
│   │   ├── bm25.py               # Tokenizer and optional keyword ranking helper
│   │   ├── embeddings.py         # Optional vectors file and cosine similarity helper
│   │   ├── cards.py              # The ok, no_match and needs_info responses, Shortlist and the evidence check
│   │   ├── agent.py              # One-call request reading, title matching and the optional tool loop
│   │   ├── tools.py              # The tools the model may call during the reading turn
│   │   ├── llm.py                # Every model request: chat and embeddings
│   │   ├── text.py               # Arabic text helpers
│   │   └── infrastructure/       # Configuration, errors and tracing
│   ├── prepare/                  # python -m prepare: the raw CSV into the prepared files
│   ├── evals/                    # Evaluation cases, graders and runners
│   └── tests/
├── day4/                         # Day 4 evaluation exercises
└── frontend/                     # Provided React interface
```

لكل دليل نسخة عربية بجانبه باسم `README.ar.md`. تصف هذه الملفات مسؤوليات، وليست ترتيب تنفيذ إلزاميًا، ويمكن لتطبيق الفريق أن ينظَّم بطريقة أخرى.

## إضافة أداة أو وكيل

تمس الأداة أو الوكيل هذه الملفات:

- الأداة دالة واحدة في `backend/app/tools.py` تُزيَّن بـ `@tool("متى تُستخدم")`. يضيفها المزخرف إلى `TOOLS`، ويُعرض اسمها على النموذج مع هذا الوصف أثناء استدعاء القراءة الواحد (`read_and_match` في `backend/app/agent.py`) قبل إنشاء أي بطاقة توصية. تتلقى الدالة `argument` من النموذج وكائن `Shortlist` يحوي مدخلات الفهرس المرقّمة التي يستوفي الطالب أهليتها (`shortlist.entries` الذي يربط كل رقم فهرس يبدأ من 1 بسجلات `Opportunity` المؤهلة له، و`shortlist.labels` الذي يربط كل رقم مؤهل بسطر الفهرس المعروض للنموذج)، ويُبنى عند أول استدعاء أداة فقط. تعيد الدالة قاموسًا يُحوَّل إلى JSON (مع تحويل القيم غير القياسية مثل التواريخ عبر `str`) ليراه النموذج في دورته التالية بوصفه بيانات غير موثوقة. فمثلًا تستقبل الأداة المدمجة `get_opportunity_details` رقمًا من الفهرس وتعيد الحقائق والأدلة لكل فرصة مؤهلة ضمن ذلك المدخل. يحصل كل استدعاء على span فيه `tool.name` و`input.value`.
تتحقق الأداة من وسيطها بنفسها وترفع `FursahError(ErrorCode.TOOL)` إن لم يكن صالحًا، فيُرفض دور النموذج بوصفه مخرجًا غير صالح. يحدّ الخادم أدوات البحث الواحد بـ `MAX_TOOL_CALLS` استدعاءً في المجموع (في `agent.py`)، ويُستدعى كل أداة مرة واحدة لكل وسيط.
- الوكيل وحدة جديدة في `backend/app/` تستدعيها من `backend/app/agent.py` (الدالة `read_and_match`، حول دورة القراءة ومطابقة العناوين) أو من `backend/app/workflow.py` (الدالة `_run`، حول `read_and_match` أو قبل استدعاء `search`). لاستدعاء النموذج استخدم `llm.chat` في `backend/app/llm.py`: فهي تطبق المفتاح والمهلة وإعادة المحاولة عنك.
- الإعداد الجديد حقل في `backend/app/infrastructure/config.py` وسطر في `backend/.env.example`.

أضف اختبارًا لكل منها. الاختبارات الحالية تعد استدعاءات النموذج في كل بحث، فتشغيل وكيلك داخل اختبار سيغيّر هذه الأعداد: اجعله معطلًا افتراضيًا.

<a id="after-setup"></a>
## ما الذي يعمل بعد التشغيل؟

شغّل الخادم والواجهة باتباع أدلتهما. يعيد `/health` الرمز 200. مع مفتاح API في `backend/.env` يعيد `/ready` الرمز 200 ويعيد البحث `ok` أو `no_match` أو `needs_info`، ودونه يعيد `/ready` الرمز 503 ويعيد البحث الرمز 503 مع `FURSAH_MODEL_NOT_CONFIGURED`. تفاصيل فرصة معرّفها من نتيجة بحث تعيد الرمز 200، والمعرّف غير الموجود يعيد 404، والطلبات غير الصالحة تعيد 422. يعرض [دليل الخادم](backend/README.ar.md#after-setup) كل حالة.

## وقت التقييم

وقت الصف هو **18 أكتوبر 2026 الساعة 12 ظهرًا بتوقيت الرياض**. يضبطه `backend/.env.example` مسبقًا، وتشرح [سياسة الوقت](backend/README.ar.md#evaluation-time) هذا الإعداد. يمكنك تركه فارغًا لاستخدام وقت الطلب الفعلي. لا تعدّل تواريخ المصادر.

## النشر (اليوم الخامس)

يشرح [DEPLOY.ar.md](DEPLOY.ar.md) تشغيل الخلفية داخل حاوية Docker على جهازك، ثم نشر الخلفية والواجهة على Render، ثم التراجع إلى نسخة سابقة.

<a id="outcome"></a>
## متى يكون التمرين مكتملًا؟

- جهز كامل البيانات الخام بأسلوب قابل لإعادة التشغيل وبالتخزين الذي اخترته.
- اربط تنفيذك بعقد البحث والتفاصيل العام.
- أعد نتائج مدعومة بالمصادر أو طلب معلومات ناقصة أو عدم تطابق أو أخطاء منظمة حسب الحالة.
- احتفظ بالمصادر وعدم اليقين والتعارضات، ولا تخترع تأكيدًا للأهلية.
- اجعل الجاهزية تعكس مكوناتك وإعداداتك الفعلية.
- اعرض التطبيق من البداية للنهاية واشرح قرارات تصميمك.

استخدم أمثلة دليل الخادم و`/docs` لفهم الواجهة البرمجية. يشرح [دليل الخادم](backend/README.ar.md#evaluate) الاختبارات والتقييم، وتمارين اليوم الرابع في [day4](day4/README.ar.md).
