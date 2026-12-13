# المساهمة في كتالوج SW2 Store

## إضافة برنامج

1. انسخ `community/example.json` إلى `community/<اسم-مختصر>.json`.
2. املأ الحقول التالية ببيانات رسمية قابلة للتحقق:

```json
{
  "name": "my-app",
  "title": "My App",
  "author": "owner",
  "description": "وصف مختصر وواقعي من README الرسمي.",
  "url": "https://github.com/owner/repo",
  "version": "1.2.3",
  "release_tag": "v1.2.3",
  "asset": "my-app.nro",
  "download_url": "https://github.com/owner/repo/releases/download/v1.2.3/my-app.nro",
  "sha256": "64 lowercase hex characters",
  "icon": "https://github.com/owner.png?size=200",
  "target": "sdmc:/switch",
  "category": "system"
}
```

3. شغّل `python scripts/build_catalog.py` محلياً وأضف `catalog.json` المولّد إلى نفس الـ PR.
4. افتح Pull Request. سيفشل الفحص تلقائياً إذا كان الرابط غير مباشر، أو
   SHA-256 غير صالح، أو الاسم مكرراً، أو الملف أرشيفاً بدل `.nro`، أو إذا لم
   يكن `catalog.json` مطابقاً للملفات المصدرية.

القيم المسموحة لـ `category` هي: `system`, `emulator`, `media`, `network`,
`ports`, `other`. لا تضف حقول `downloads` أو `stars` أو `activity_score` يدوياً؛
سيضيفها `auto_update.py` من GitHub فقط عند توفرها.

## تعديل برنامج موجود

عدّل الملف في `curated/` أو `community/` الذي يحتوي الإدخال، ثم افتح PR.
لا تعدّل `catalog.json` يدوياً؛ سيُعاد توليده من الملفات المصدرية.

## ما يُرفض

- ألعاب و dumps و ROM و NSP/NCA/XCI و `prod.keys` و BIOS و NAND.
- روابط صفحات إصدارات أو مستودعات بدل رابط الملف المباشر.
- إصدارات تجريبية (`prerelease`) ما لم يكن هناك سبب موثّق صريح.
- أي برنامج لا يذكر صراحة Switch 2 أو kaiHEN في وصفه أو وثائقه يُعدّ Switch 1 ويُرفض دائمًا؛ وكذلك المعتمد على Atmosphere/Hekate، والجزئي، والإعلامي (`local_only`)، ومجهول المصدر — ولن يُقبل شيء منها عند إعادة اكتشافه.

- ادعاءات توافق أو إحصاءات غير مأخوذة من مصدر رسمي.
