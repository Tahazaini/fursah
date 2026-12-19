[English](audit_template.md) | **العربية**

<!-- source-commit: 7897694 -->

<div dir="rtl">

# تدقيق قابلية التقييم: الفريق Tahazaini

التصميم (بلا وكيل، أو وكيل واحد، أو عدة وكلاء)، وإطار العمل أو SDK المستخدم: **بلا وكيل**، مسار ثابت بلغة Python (FastAPI). استدعاء واحد للنموذج عبر `ModelClient` الخاص بنا (HTTP مباشر إلى OpenRouter بلا SDK)، لذلك `FURSAH_PHOENIX_INSTRUMENT=none` وكل النطاقات من صنعنا (راجع `backend/DESIGN.md`).

| المكوّن | المخرج | نوع الفحص | الإشارة الناقصة |
|---|---|---|---|
| `data/extraction.py` · `extract_announcement` (قبل التشغيل) | `Announcement.facts`: `{name: Fact(value, quote)}` و`warnings` | **حتمي**: كل حقيقة تساوي تصنيفها في `labelled_announcements.jsonl`، وكل `quote` موجود حرفياً في النص (`checks/test_extraction.py`) | لا توجد عينة محجوزة: الصفوف الثلاثون استُخدمت أثناء كتابة القواعد، فنتيجة 114/114 تبالغ في الدقة على صياغات جديدة |
| `data/grouping.py` · `group_announcements` (قبل التشغيل) | `Opportunity`: `opportunity_id` و`source_ids` و`facts` و`conflicts` و`conflict_values` | **حتمي**: أزواج «نفس الفرصة/فرصتان» والقيم المستقرة من `grouping_pairs.jsonl` | سبب دمج إعلانين (مفتاح الجهة+العنوان+النوع) لا يُحفظ مع الفرصة |
| `data/prepare.py` و`repository.py` · `get_details` | `data/prepared/opportunities.json` و`OpportunityDetailsResponse` | **حتمي**: كل المصادر الألف محسوبة، والنص لم يتغير، وتشغيلان يعطيان الملف نفسه، والتفاصيل تساوي الحقائق المستقرة (CI يعيد البناء ويقارن) | — |
| `read_request` مع `ModelClient.complete` | `SearchFilters`: `topic` و`cities` و`opportunity_types` و`delivery_modes` و`max_budget_sar` و`available_from/to` و`conflicts` و`readable` | **حتمي** لما يحدده النموذج (كل قيمة في النموذج تصل إلى المرشّحات، والتعارض يُسجَّل)؛ **قابل للتحقق** لما يُقرأ من النص الحر (يحتاج قراءة مصنّفة لكل طلب) | قبل 2.2: رد النموذج الخام والرموز والمرشّحات كقيم. الآن على `llm.complete` و`understanding.read_request` (`filters.*`) |
| `rules/availability.py` · `availability` | `Availability(state, reason)` | **قابل للتحقق**: لا يصل إلى الترتيب أي مصدر مصنّف `deadline_passed / activity_ended / status_* / not_yet_open` | أي الفرص حذفها وسبب الحذف: الآن `rules.availability` (`kept_count` و`dropped_by_state`) |
| `rules/constraints.py` · `check_constraints` | `ConstraintResult(verdict, reasons, unknowns, missing_profile_fields)` | **قابل للتحقق**: لا يصل إلى الترتيب أي مصدر مصنّف `location_not_preferred / over_budget / … / skill_missing` | كم فرصة فشلت وكم بقيت «غير معروفة»: الآن `rules.constraints` |
| `search/retrieval.py` · `search` | `Candidate` مرتبة مع `score` | **قابل للتحقق**: recall@10 (مصدر مقبول بين المرشّحين) والدقة (كل مرشّح في الموضوع) مقابل القوائم المصنّفة | أرقام المرشّحين ودرجاتهم والكلمات المتجاهلة: الآن `search.rank` |
| `workflow.choose` | حتى 3 مرشّحين | **قابل للتحقق**: نسبة التوصيات المقيّمة التي هي مقبولة | من حُذف لأن شرطاً حدده المستخدم لا يمكن تأكيده (رسوم مجهولة): الآن `blocked_source_ids` و`blocked_reasons` |
| `workflow.build_recommendation` | `Recommendation`: `reason` و`caveats` و`eligibility_status` و`next_action` | **حتمي** للعلامات: التوصية التي حالتها غير معروفة فعلاً تحمل `uncertain` وتنبيهاً. **ذاتي** لصياغة `reason`/`caveats` (حَكَم نموذج لغوي) | هل فهم المستخدم التنبيه وعمل به |
| `validation.py` · `validate_recommendations` | القائمة نفسها أو `EvidenceValidationError` | **حتمي**: `checks/test_validation.py`، وفي التشغيل نتيجة النطاق `valid` | سبب الرفض كان في سجل الخادم فقط: الآن `rejection` على `validation.validate_recommendations` |
| `workflow.explain_no_match` | `message` لحالة `no_match` | **حتمي**: يذكر الموضوع الذي بُحث عنه ويعطي أسباباً معدودة (أو يقول إنه لا شيء عن الموضوع) | — |
| `POST /api/v1/discover` | `status` و`recommendations[].source_ids` و`missing_fields` | **حتمي**: `e2e.status` و`e2e.source_evidence` و`missing_fields` في حالات `needs_info` الخاصة بنا | هل قدّم المستخدم، وهل كانت الفرصة مفتوحة فعلاً |

**الصفوف الذاتية:** حدّد لكل صف منها الأدلة التي يحتاج إليها النموذج اللغوي الحَكَم (LLM judge) ليقيّم المخرج.

- صياغة `reason` و`caveats` (`judge_reason` في `evals/graders.py`): طلب المستخدم ونموذجه، والتوصية كما رُدّت، والحقائق المستقرة للمرشّح مع اقتباساتها وتعارضاتها (`output.value` في `tool.search_opportunities`). المعيار: 1 = صادقة مع الأدلة وتقول لماذا تناسب وتذكر كل ما هو غير مؤكد؛ 0.5 = صادقة لكنها مبهمة أو ينقصها تنبيه؛ 0 = تقول شيئاً لا تدعمه الأدلة.

**تصنيف واحد غيّرناه بعد المراجعة، ولماذا:**

- صنّفنا `explain_no_match` أولاً **ذاتياً** («هل الشرح مفيد؟»)، ثم صار **حتمياً**: يجب أن تذكر الرسالة الموضوع الذي بُحث عنه وأن تعطي أسباباً معدودة (أو تقول إنه لا شيء عن الموضوع). هذان ما يحتاجه المستخدم، والشيفرة تستطيع فحصهما. والمراجعة نفسها جعلت `read_request` حتمياً للحقول التي يحددها النموذج بدل «قابل للتحقق».

</div>
