![SAAI — تعلم الذكاء الاصطناعي بالتطبيق](https://i.imgur.com/YHRhgqv.png)

[English](ASSIGNMENT.md) | **العربية**

# 2.2 زوّد الوكيل بالتتبع · 25 دقيقة

**اليوم الرابع:** [نظرة عامة](../README.ar.md) · **السابق:** [2.1 الفحص](../2.1-audit/ASSIGNMENT.ar.md)

## الهدف

كل تشغيل ينتج تتبّعًا **واحدًا**. إن كنت تستخدم إطارًا فهو يسجّل خطواته تلقائيًا، وأنت تضيف spans حيث لا يستطيع الإطار الرؤية.

## ما نقدمه لك

**`backend/app/infrastructure/observability.py`**

| الدالة | ماذا تفعل |
|---|---|
| `setup_observability()` | تسجّل موفّر التتبّع (الوجهة التي تُرسل إليها الـ spans: ‏Phoenix) وتشغّل **instrumentor** لما ثبّتّه. تعيد قائمة الـ instrumentors التي شغّلتها. لا تفعل شيئًا ما لم يكن `FURSAH_PHOENIX_ENABLED=true`. |
| `start_span(name, **attributes)` | تفتح span مخصصة تحت span الإطار الجارية. استخدمها في كتلة `with`. |

**ما الـ instrumentor؟** دالة استدعاء داخل إطارك تفتح span عند كل حدث *بداية* وتغلقها عند حدث *النهاية* المقابل: الرسم البياني، وكل عقدة، وكل استدعاء للنموذج، وكل استدعاء لأداة. أما كل ما هو Python عادي ولا يمر عبر إطارك، كقراءة المخزن أو التصفية أو التحقق، فلا يراه. وهنا تضيف spans مخصصة.

**اختر الـ instrumentor بحسب ما يستدعيه كودك**، لا بحسب ما هو مثبّت:

| يستدعي كودك النموذج عبر | اضبط `FURSAH_PHOENIX_INSTRUMENT=` | الـ spans التي تحصل عليها تلقائيًا |
|---|---|---|
| إطار LangChain أو LangGraph | `langchain` | الرسم البياني والعقد واستدعاءات النموذج والأدوات المسجّلة في الإطار |
| إطار PydanticAI | `pydantic_ai` | تشغيل الوكيل واستدعاءات النموذج والأدوات المسجّلة في الوكيل |
| حزمة `openai` مباشرة | `openai` | كل استدعاء للنموذج (دون spans للأدوات أو العقد: يضيفها كودك) |
| شيء آخر (HTTP مباشر أو حزمة أخرى) | `none` | لا شيء: تضيف spans النموذج والأدوات بنفسك (الخطوة 6) |

يخمّن `auto` من الحزم **المثبّتة**؛ ويستخدمه الكود عند غياب المتغير، ويضبط `backend/.env.example` القيمة `none`. الإطار الذي ثبّتّه في اليوم الثاني ولم تعد تستخدمه يفوز في التخمين، فلا تُتتبَّع استدعاءات نموذجك الفعلية. اضبط القيمة صراحةً.

**ونقدم أيضًا:** الملف `backend/requirements-observability.txt` وإعدادات `FURSAH_PHOENIX_*` في `backend/.env.example`.

## ماذا تفعل

### الجزء أ · التزويد التلقائي (10 دقائق)

1. **ثبّت Phoenix وشغّله.** من `fursah-starter/backend/` والبيئة الافتراضية مفعّلة:
   ```bash
   python -m pip install -r requirements-observability.txt
   phoenix serve
   ```
   أبقِ هذه الطرفية مفتوحة؛ يعمل Phoenix على <http://localhost:6006>. اضبط في `backend/.env` هذين السطرين، بالقيمة من الجدول أعلاه؛ يشحن `.env.example` القيمتين `false` و`none`:
   ```dotenv
   FURSAH_PHOENIX_ENABLED=true
   FURSAH_PHOENIX_INSTRUMENT=openai   # or langchain / pydantic_ai / none: from the table
   ```
2. **استدعِ `setup_observability()` مرة واحدة عند بدء التطبيق، قبل أول طلب.** يستدعيها الخادم في هذا المجلد ضمن lifespan في `backend/app/main.py`. إذا كان كود بدء التشغيل عندك في مكان آخر، فحدّد أين هو في كودك.
3. **أضف root span حول `workflow.discover()`.** بدونها تصبح كل خطوة لا تعمل داخل استدعاء واحد للإطار تتبّعًا مستقلًا: استدعاءان للنموذج عبر حزمة `openai` يعطيان تتبّعين، ومع `none` لا يوجد تتبّع إطلاقًا. سجّل `request_id` لتطابق تتبّع Phoenix مع تتبّع JSONL الحالي، وسجّل `deps.evaluation_time`:
   ```python
   from app.infrastructure.observability import start_span

   with start_span("workflow.discover", request_id=request.request_id,
                   evaluation_time=deps.evaluation_time.isoformat()):
       ...  # the existing body of discover()
   ```
   يفتح الخادم في هذا المجلد هذه الـ span أصلًا في `backend/app/workflow.py`؛ اقرأه نموذجًا لك.
4. **أعد تشغيل الخادم، وأجرِ بحثًا واحدًا من الواجهة، وافتح Phoenix.** يجب أن ترى مشروعًا اسمه `fursah` فيه تتبّع **واحد** للبحث، جذره `workflow.discover`. تأكد أن سجل بدء التشغيل طبع `Phoenix tracing -> ...` مع الـ instrumentors التي توقعتها. مع `none` تكون الـ root span هي الوحيدة حتى الآن: وهذا متوقع.
5. **دوّن ما ينقص.** كل ما هو Python عادي ولا يمر عبر إطارك لن يظهر؛ ومع `none` لا تظهر كذلك استدعاءات النموذج والأدوات.

### الجزء ب · spans مخصصة حيث لا يرى الإطار (10 دقائق)

6. **فقط مع `openai` أو `none`: سجّل ما لا يراه أي instrumentor.** مع `openai` غلّف كل استدعاء لأداة. ومع `none` غلّف كل استدعاء للنموذج وكل استدعاء لأداة. استخدم أسماء الخصائص التي يقرؤها Phoenix ومساعد 2.3 المسمى `tool_inputs()`:
   ```python
   with start_span("tool.search_opportunities", **{"openinference.span.kind": "TOOL",
                   "tool.name": "search_opportunities", "input.value": json.dumps(arguments)}):
       results = ...

   with start_span("llm.generate", **{"openinference.span.kind": "LLM", "input.value": prompt}) as span:
       reply = ...  # your model call
       span.set_attribute("output.value", reply_text)
       span.set_attribute("llm.token_count.prompt", prompt_tokens)
       span.set_attribute("llm.token_count.completion", completion_tokens)
   ```
   مع `langchain` أو `pydantic_ai` تخطَّ هذه الخطوة: فالـ instrumentor يسجّلها.
7. **أضف span مخصصتين على الأقل** لعمود **الإشارة الناقصة** في جدول 2.1:
   ```python
   with start_span("repo.search", criteria=criteria.model_dump_json()) as span:
       results = ...
       span.set_attribute("candidate_ids", [r.source_id for r in results])
   ```
8. **أعد التشغيل.** تأكد أن spans تظهر **داخل** الـ root span وحولها spans الإطار، وليست تتبّعات منفصلة.

يجب أن تكون قيم الخصائص من النوع `str` أو `bool` أو `int` أو `float` أو قوائم منها. سجّل المعرّفات والأعداد والقيم القصيرة، لا الكائنات كاملة.

### الجزء ج · التحقق (5 دقائق)

9. **قارن التتبّع النهائي بهذه القائمة.** كل بند يأتي من الـ instrumentor أو، حيث لا يرى شيئًا، من span كتبتها بنفسك (الخطوة 6):
   - [ ] تتبّع واحد لكل بحث، جذره `workflow.discover`
   - [ ] المدخل
   - [ ] المخرج
   - [ ] استدعاءات الأدوات مع معاملاتها
   - [ ] زمن التنفيذ
   - [ ] **سجّل span واحدة من نوع LLM لكل استدعاء للنموذج** يجريه كودك. عدم وجود أي واحدة يعني قيمة خاطئة لـ `FURSAH_PHOENIX_INSTRUMENT`، أو، مع `none`، استدعاء للنموذج دون span الخطوة 6؛ ووجود اثنتين للاستدعاء الواحد يعني أن الاستدعاء يُتتبَّع مرتين
   - [ ] الرموز الداخلة والخارجة (tokens) على spans الـ LLM هذه
   - [ ] الـ spans المخصصة متداخلة بشكل صحيح، وليست تتبّعات منفصلة
10. **سُدّ الفجوات المتبقية من جدول 2.1.**

## ما تسلّمه

تتبّع واحد لكل بحث، جذره `workflow.discover`، مع span من نوع LLM لكل استدعاء للنموذج وspan لكل استدعاء لأداة (من الـ instrumentor، أو من كتابتك مع `none`)، إضافةً إلى **span مخصصتين على الأقل** للإشارات الناقصة، متداخلة بشكل صحيح، مع القائمة مُعلَّمة. سيتحقق المدرّبون منه في Phoenix معك.

## مشكلات شائعة

| العَرَض | السبب والحل |
|---|---|
| لا يظهر مشروع `fursah` في Phoenix | لم يُستدعَ `setup_observability()`، أو `FURSAH_PHOENIX_ENABLED` ليست `true`: ابحث عن السطر `Phoenix tracing ->` عند بدء التشغيل. مع `none` قد يظهر السطر ولا يظهر تتبّع حتى تعمل الـ root span (الخطوة 3). |
| يظهر سطر البدء ولا تظهر تتبّعات | منفذ نقطة النهاية يختلف عن منفذ Phoenix (`FURSAH_PHOENIX_ENDPOINT`)، **أو الواجهة ترسل إلى خادم آخر**: خادم قديم ما زال يعمل على المنفذ 8000. افحص بالأمر `lsof -iTCP:8000 -sTCP:LISTEN` وأوقف العملية القديمة. |
| يظهر بحث واحد كعدة تتبّعات، أو span مخصصة كتتبّع مستقل | عملت خارج الـ root span. تأكد أن الـ root span (الخطوة 3) تغلّف `discover()` كلها. |
| لا توجد spans من نوع LLM رغم أن كودك يستدعي نموذجًا | قيمة `FURSAH_PHOENIX_INSTRUMENT` لا تطابق ما يستدعيه كودك (يعرض سطر البدء ما اختير): اضبطها صراحةً من الجدول أعلاه. ومع `none` أضف span الـ LLM بنفسك (الخطوة 6). |
| لا توجد رموز (tokens) على spans النموذج | يُستدعى النموذج خارج إطار أو SDK مزوَّد بالتتبّع. سجّل أعداد الرموز بنفسك على span الـ LLM (الخطوة 6: ‏`llm.token_count.prompt` و`llm.token_count.completion`). |
| `Unknown FURSAH_PHOENIX_INSTRUMENT value` | استخدم `auto` أو `langchain` أو `pydantic_ai` أو `openai` أو `none`. |
| `FURSAH_PHOENIX_ENABLED=true but the tracing packages are not installed` | شغّل `pip install -r requirements-observability.txt` محليًا. وفي حاوية منشورة اترك `FURSAH_PHOENIX_ENABLED=false`: تبقى استدعاءات `start_span` في الكود ولا تفعل شيئًا. |
