# التصميم

[English](DESIGN.md) | **العربية**

<!-- source-commit: 62ee308 -->

<div dir="rtl">

## الشكل

**بلا وكيل.** مسار ثابت في الشيفرة يقرر كل خطوة. يُستدعى النموذج **مرة واحدة** ليقرأ الطلب العربي ويحوّله إلى مرشّحات. كل ما بعد ذلك قاعدة لها اختبارها: التوفر، والشروط، والترتيب، والاختيار، والصياغة، والتحقق.

السبب: البيانات صغيرة (900 فرصة)، وكل قرار في التقييم قاعدة معنى: الرسوم المجهولة ليست مجانية، والموعد المحدد بتاريخ فقط مفتوح طوال اليوم، والتعارض يعني عدم التأكد. القواعد تعطي الجواب نفسه كل مرة، ولا تكلّف شيئاً، ويمكن اختبارها واحدة واحدة. الوكيل يضيف تكلفة وتأخيراً وطريقة جديدة للفشل دون أن يحسّن أياً من هذه القرارات.

## الخطوات

```text
request ─► read_request (model, 1 call) ─► SearchFilters
             │ query and form disagree ──────────────► needs_info (constraint_conflict)
             │ no searchable topic ──────────────────► needs_info (query)
             ▼
         find_candidates (tools.py)
             availability ─► drop closed/full/cancelled/passed/ended/not open yet
             check_constraints ─► drop "fails", keep "fits" and "unknown"
             search (retrieval.py) ─► top 10 by topic coverage
             ▼
         choose (workflow.py)
             drop candidates whose unknowns include a limit the user set
             keep matches within 80% of the best score
             order: effectively open ─► has a deadline ─► deadline not today ─► fits ─► score
             take 3 ─► none left ───────────────────► no_match + the reasons, counted
             ▼
         build_recommendation ─► reason, caveats, next_action, source_ids
             ▼
         validate_recommendations ─► ok (1-3 recommendations)
```

| الخطوة | الوحدة | المدخل | المخرج |
|---|---|---|---|
| القراءة | `understanding/request_reading.py` و`llm/client.py` | الطلب والملف الشخصي والنموذج | `SearchFilters` مع `conflicts` و`readable` |
| البحث | `tools.find_candidates` | المرشّحات والملف و`deps.now` | `Candidate` مرتبة |
| الاختيار | `workflow.choose` | المرشّحون | حتى 3 |
| البناء | `workflow.build_recommendation` | مرشّح | `Recommendation` بالعربية |
| التحقق | `validation.py` | التوصيات والمرشّحون | القائمة نفسها أو `EvidenceValidationError` |

قبل تشغيل الخادم: `extraction.py` (قواعد واقتباسات حرفية) ثم `grouping.py` (الجهة نفسها والعنوان نفسه والنوع نفسه) ثم `prepare.py` الذي يكتب `data/prepared/opportunities.json`.

## الأدوات

لا يوجد وكيل يستدعي الأدوات. يستدعي المسار الدوال نفسها مباشرة: `find_candidates` (ونسختها بصيغة القواميس `search_opportunities`)، وتُبنى التوصية من الحقائق المستقرة للمرشّح. `get_opportunity_details` و`check_deadline` موجودتان لوكيل أو لمقيّم، وكلتاهما ترفض أي رقم خارج مرشّحي الطلب أو خارج المخزن.

## أين يتوقف

- لا توجد حلقة: مرور واحد واستدعاء واحد للنموذج.
- حد الوقت: البحث كله يعمل تحت `asyncio.wait_for(settings.workflow_timeout_seconds)` وإلا `WorkflowTimeoutError`. واستدعاء النموذج الواحد محدود بـ`model_timeout_seconds` وإلا `ModelTimeoutError`.
- إذا فشل النموذج: 401 يعطي `ModelKeyRejectedError` بلا إعادة، و429 يعطي `ModelRateLimitedError`، وخطأ 5xx أو الشبكة يُعاد مرتين ثم `ModelExecutionError`.
- إذا أجاب النموذج إجابة غير صالحة: تُفحص الإجابة مقابل المخطط في العميل، ثم مرة ثانية في `read_request` (الأنواع والتواريخ والمدن من `profile-options.json`)، وإلا `InvalidModelOutputError`. لا تُستخدم إجابة غير مفحوصة أبداً.
- التوصية التي لا تدعمها البيانات لا تُصلَح: `validate_recommendations` ترفضها والخادم يرد برمز خطأ.

## ما أتتبّعه

سطر تتبع واحد (`deps.tracer`) ونطاق Phoenix واحد (`start_span`) لكل خطوة، مع `outcome` و`elapsed_ms` و`evidence_ids`:

| النطاق | السمات |
|---|---|
| `understanding.read_request` | `input.value` (الطلب) و`output.value` و`filters.*` (المدن والأنواع والطرق والميزانية والتواريخ والتعارضات) |
| `llm.complete` (LLM) | `llm.model_name` والرسائل والإجابة و`llm.token_count.prompt/completion/total` و`llm.attempts` |
| `tool.search_opportunities` (TOOL) | `tool.name` و`input.value` (المعاملات) و`output.value` (لكل مرشّح: التوفر والحكم والمجهولات والدرجة) |
| `rules.availability` | `kept_count` و`dropped_by_state` |
| `rules.constraints` | `kept_count` و`failed_count` و`unknown_count` |
| `search.rank` | `candidate_source_ids` و`scores` و`ignored_words` و`availability_states` و`constraint_verdicts` |
| `workflow.choose` | `chosen_ids` و`blocked_source_ids` و`blocked_reasons` |
| `validation.validate_recommendations` | `recommendation_ids` و`eligibility` و`caveat_counts` و`rejection` |
| `workflow.explain_no_match` | `output.value` (الرسالة) |

المقيّمات في `evals/graders.py` تقرأ هذه السمات (اليوم الرابع: `day4/RESULTS.md`).

يمكن تتبّع أي إجابة خاطئة من أثرها: ماذا قرأ النموذج، وأي المرشّحين أبقتهم القواعد ولماذا، وأيهم اختير.

</div>
