# SW2 Store catalog

الكتالوج الرسمي لتطبيق **SW2 Store** على Switch 2 + kaiHEN. التطبيق يقرأ
`catalog.json` من هذا المستودع عند كل تشغيل، ويعرض زر **Install / Update** لكل
برنامج، ويتحقق من SHA-256 قبل التثبيت.

## كيف يعمل

- `curated/*.json` — مدخلات موثّقة منا نحن.
- `community/*.json` — إضافات المجتمع عبر Pull Request.
- `scripts/build_catalog.py` — يدمج المجلدين وينتج `catalog.json`.
- `scripts/auto_update.py` — يبحث كل ٦ ساعات في GitHub Releases عن إصدارات
  أحدث، ويتحقق من مباشر `.nro` وSHA-256، ثم يحدّث الكتالوج تلقائياً.
- التطبيق يفضّل هذا الكتالوج على النسخة المحلية، ويبقى `packages.json` المحلي
  كاحتياطي عند انقطاع الشبكة.

## قواعد صارمة

- روابط مباشرة HTTPS لملف `.nro` واحد فقط.
- SHA-256 حقيقي بـ64 hexadecimal صغيرة.
- لا ألعاب ولا ROM/NSP/NCA/XCI ولا dumps، ولا `prod.keys`، ولا BIOS، ولا NAND.
- لا يوجد رابط لمستودع أو صفحة إصدار كبديل عن ملف التطبيق.

## الاستخدام من الجهاز

افتح SW2 Store، ثم **R** أو **X → Sync GitHub catalog** لتحديث القائمة فوراً.
بدون إعادة تثبيت NRO. في `repos.json` استخدم العنوان
`https://raw.githubusercontent.com/theeteempire/sw2store-catalog/refs/heads/main/catalog.json`
لأن العنوان المختصر `/main/` أعاد نسخة قديمة مؤقتاً من CDN الخاص بـ GitHub.

اللغة الإنجليزية مفضّلة في أسماء الملفات؛ الشرح بالعربية مقبول في الوصف.
