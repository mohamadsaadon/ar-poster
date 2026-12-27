# بوابة البوستر التفاعلية

## مسح البوسترات ومعرض قطع الحاسوب

يظهر معرض المكونات من القائمة الجانبية في `index.html`. ضع صور PNG الشفافة هنا:

```text
assets/components/cpu.png
assets/components/ram.png
assets/components/rom.png
assets/components/motherboard.png
assets/components/ssd.png
```

يبدأ المسح الرئيسي عبر MindAR، ويتطلب HTTPS أو `localhost` وإذن الكاميرا.
يعتمد تتبع الأهداف على ملفات `.mind` فقط؛ لا يستخدم الماسح تصنيفاً بالذكاء
الاصطناعي. تعرض صور الأهداف مع قناة الشفافية وشروحاتها العربية.

تُدار قائمة البوسترات وترتيب الأهداف في `posters.json`. لكل هدف، يطابق
`targetIndex` ترتيب الصورة داخل ملف `.mind`، ويكون `model: null` عند عدم وجود
مجسم. البوسترات غير الجاهزة تبقى معطلة (`enabled: false`, `targetFile: null`)
ولا تحاول الواجهة طلب ملفاتها. لإضافة بوستر، أضف ملف `.mind` وصوره، ثم حدّث
حقول `targetFile` و`images`؛ يحدّث service worker ملفات `.mind` عند جلبها.
ضع ملفات `.mind` الجديدة بجوار `targets.mind` واكتب مسارها النسبي في `targetFile`.
يبدأ البوستر الوحيد المفعّل تلقائياً؛ وعند تفعيل أكثر من بوستر يظهر اختيار بينها.

يوجد مسار اختبار مستقل **أهداف بوسترات متعددة** لملف `targets-new.mind`
المجمّع، ويعرض الفهارس 0–22؛ سُجّلت المطابقة الأولية للفهرسين 0 و1، وتبقى
الفهارس الأخرى مؤقتة بلا صور. عند رصد الهدف تظهر قيمته واسمه في البطاقة.
بعد إكمال المطابقة، حدّث `name` و`description` و`image` لكل فهرس في
`posters.json` واجعل `mappingComplete` بقيمة `true`. يظل `model: null` حتى
يتوفر مجسم فعلي. يمكن فتح مسار الاختبار مباشرةً بإضافة
`?poster=combined-poster-targets-test` إلى رابط `index.html`. يبقى بوستر
**الرؤية والرسالة والأهداف** ضمن القائمة الأصلية، معطلاً حتى توفير ملفه الخاص.

## ماسح الذكاء الاصطناعي الاختياري (غير مرتبط بزر المسح الرئيسي)

بقي `scanner.html` وملفاته في المشروع، لكن لا يظهر رابط له في القائمة ولا
يُستخدم لمسح البوسترات. عند فتحه مباشرة، يستخدم حزمة `inferencejs` لتشغيل نموذج
`deptnetsoftdataset/computer-parts-zbh2e-ftho1-1-rfdetr-small-t1` على جهاز
المستخدم. معرّف النموذج يحدد نسخة البيانات 1 ومعمارية RF-DETR Small. لا تُرسل
إطارات الكاميرا إلى خادم التطبيق؛ يلزم اتصال إنترنت أول مرة لتحميل النموذج من
Roboflow. يضبط المشرف مفتاح **Publishable** من لوحة الإدارة، ويُحفظ في وثيقة
`site_settings/roboflow` في Firestore؛ يقرأه الماسح مباشرة ولا يضعه في ملف أو
`localStorage`. إعداد Firestore قابل للقراءة العامة، لذلك لا تستخدم المفتاح
السري في هذا الحقل.

1. ثبّت Node.js 22.12 أو أحدث، ثم ابنِ ملفات المتصفح الثابتة:

   ```powershell
   npm install
   npm run build:scanner
   ```

   ينشئ البناء `scanner-build/inferencejs.bundle.js` لاستخدامه مباشرة من
   GitHub Pages.

2. شغّل خادم ملفات محلياً من مجلد `Downloads` حتى يكون المشروع تحت المسار
   `/ar-poster/`:

   ```powershell
   python -m http.server 5500 --bind 127.0.0.1
   ```

3. سجّل الدخول إلى لوحة إدارة الموقع، وافتح قسم **المشرفون وقواعد Firestore**،
   ثم أضف مفتاح Publishable واحفظه. افتح بعدها
   `http://127.0.0.1:5500/ar-poster/scanner.html` واسمح بالكاميرا. تعرض الواجهة
   زمن تهيئة النموذج ومتوسط زمن الكشف؛ قِس نقل أوزان النموذج من تبويب Network
   في أدوات المطور أثناء التحميل الأول.

## نشر خدمة API القديمة على Google Cloud Run (اختياري)

الماسح الحالي لا يستخدم هذه الخدمة؛ يعمل نموذج الإصدار 1 داخل المتصفح. الخطوات
التالية تخص `roboflow_server.py` فقط.

لم يُنفّذ أي نشر. الأوامر أدناه إرشادات للنشر بعد موافقتك:

1. أنشئ مشروع Google Cloud، فعّل الفوترة، وثبّت Google Cloud CLI وسجّل الدخول.
   اختر أقرب منطقة للطلاب؛ المثال يستخدم `me-central2`.

2. في Google Cloud Console، افتح **Secret Manager** وأنشئ سراً باسم
   `roboflow-api-key`، ثم أضف قيمة مفتاح Roboflow فيه. لا تضع المفتاح في
   `.env` داخل صورة النشر أو في أوامر محفوظة أو ملفات Git.

3. من PowerShell، حدّد مشروعك والمنطقة وفعّل الخدمات اللازمة:

   ```powershell
   $PROJECT_ID = "YOUR_GCP_PROJECT_ID"
   $REGION = "me-central2"
   gcloud config set project $PROJECT_ID
   gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com secretmanager.googleapis.com
   gcloud artifacts repositories create roboflow --repository-format=docker --location=$REGION
   ```

   أنشئ مستودع Artifact Registry مرة واحدة فقط. امنح هوية تشغيل Cloud Run
   صلاحية قراءة السر:

   ```powershell
   $PROJECT_NUMBER = gcloud projects describe $PROJECT_ID --format="value(projectNumber)"
   $RUNTIME_SA = "$PROJECT_NUMBER-compute@developer.gserviceaccount.com"
   gcloud secrets add-iam-policy-binding roboflow-api-key --member="serviceAccount:$RUNTIME_SA" --role="roles/secretmanager.secretAccessor"
   ```

4. ابنِ صورة الخادم وانشرها. يضبط هذا الإعداد حداً أقصى عادياً قدره **instance
   واحدة**، و40 طلباً متزامناً، و1 vCPU و1 GiB RAM، ويترك الحد الأدنى صفراً
   لتجنب تكلفة خمول دائمة:

   ```powershell
   $IMAGE = "$REGION-docker.pkg.dev/$PROJECT_ID/roboflow/roboflow-server:1"
   gcloud builds submit --tag $IMAGE
   gcloud run deploy roboflow-scanner `
     --image $IMAGE `
     --region $REGION `
     --allow-unauthenticated `
     --max 1 `
     --min 0 `
     --concurrency 40 `
     --cpu 1 `
     --memory 1Gi `
     --timeout 30 `
     --set-env-vars "SCANNER_ALLOWED_ORIGINS=https://mohamadsaadon.github.io,ROBOFLOW_MODEL_ID=computer-parts-zbh2e-ftho1/2" `
     --set-secrets "ROBOFLOW_API_KEY=roboflow-api-key:latest"
   ```

   استخرج الرابط الذي أنشأه Cloud Run:

   ```powershell
   $API_URL = gcloud run services describe roboflow-scanner --region $REGION --format="value(status.url)"
   Write-Output $API_URL
   ```

5. لا يحتاج الماسح الحالي إلى تعديل عنوان خدمة أو نشر API؛ يحتفظ هذا القسم
   بإرشادات الخادم القديم فقط.

Cloud Run يوفّر HTTPS تلقائياً. حدّ الخدمة على instance واحدة مقصود لأن محدِّد
الطلبات في الذاكرة مشترك بين الطلاب عبر instance واحدة، ولا يفرض حدّاً ضيقاً
لكل IP مشترك. يسمح المحدِّد بـ12 طلب كشف/ثانية وباندفاع أولي قدره 30 طلباً.
إذا زاد الحمل عن سعة النسخة، قد تتأخر بعض الطلبات أو تنتهي مهلتها؛ لا ترفع عدد
instances قبل إضافة محدِّد معدل بتخزين مشترك. قد يتجاوز Cloud Run حدّ instances
لفترة وجيزة أثناء بعض طفرات الحركة.

## تثبيت الموقع وتحديث نسخة PWA

يُقدَّم التطبيق من GitHub Pages تحت المسار `/ar-poster/`، ويستخدم manifest
والأيقونات ومسارات نسبية لتعمل ضمن هذا المسار. يخزّن service worker ملفات
الواجهة الثابتة المحددة في `service-worker.js` فقط؛ الطلبات إلى Firebase أو
أي API لا تدخل في التخزين المؤقت.

عند توفر الإنترنت، يجلب service worker أحدث نسخة من ملفات الواجهة أولاً ثم
يحدّث النسخة المخزنة. عند انقطاع الإنترنت يستخدم آخر نسخة محفوظة. يُفحص ملف
service worker دون HTTP cache، ويُفعّل العامل الجديد فور تثبيته. بعد نشر تحديث
على GitHub Pages، افتح التطبيق أو أعد تحميله مع اتصال الإنترنت لتظهر الملفات
الجديدة؛ الصفحة المفتوحة حالياً لا يتغير محتواها قبل إعادة تحميلها.

## تقدير استهلاك خدمة API القديمة وتكلفة Cloud Run

- مع 30 مستخدماً، وفاصل 3 ثوانٍ بعد اكتمال كل كشف، وزمن استجابة تقريبي ثانية،
  التقدير نحو **27,000 طلب كشف لكل ساعة استخدام متزامن** (حد أعلى تقريبي
  36,000 إذا كان الفاصل محسوباً بين بدايات الطلبات). هذا أقل من إرسال الإطارات
  كل 1.2 ثانية؛ كل طلب كشف مقبول يستهلك استدلالاً واحداً لدى Roboflow.
- لا يمكن تحديد تكلفة Roboflow من المستودع؛ فهي تعتمد على خطة الحساب والرصيد
  الحالي. راجع لوحة Roboflow قبل الاستخدام المكثف.
- تقدير Cloud Run أدناه تقريبي لخطة الطلبات في `us-central1`، بمورد 1 vCPU و
  1 GiB وزمن خدمة ثانية واحدة لكل طلب. حصة الشهر المجانية المنشورة هي
  180,000 vCPU-second و360,000 GiB-second ومليونا طلب، وتُجمع على مستوى حساب
  الفوترة. عند 10 ساعات استخدام متزامن شهرياً (نحو 270,000–360,000 طلب)،
  يكون تقدير موارد Cloud Run حوالي **2.16–4.32 دولار شهرياً** بعد الحصة
  المجانية، قبل النقل والسجلات وأي رسوم أخرى. عند ساعة واحدة شهرياً، يُتوقع
  أن يبقى استهلاك هذه الخدمة ضمن حصتي CPU والطلبات المجانيتين في هذا الافتراض.
  زمن استجابة أطول أو منطقة مختلفة يغيّر التكلفة؛ ضع تنبيه ميزانية في Google
  Cloud، فالتنبيه لا يوقف الإنفاق تلقائياً.

## الفئات والاختبارات

يظل خادم `roboflow_server.py` مضبوطاً على الإصدار
`computer-parts-zbh2e-ftho1/2` ويتعرف على خمس فئات فقط:
`cpu` و`GPU` و`HDD` و`RAM` و`SSD`. دعم `Keyboard` و`Mouse` في الواجهة مستقبلي
ويتطلب إعادة تدريب النموذج.

تشغّل الاختبارات باستخدام:

```powershell
python -m unittest -v test_roboflow_server
```
