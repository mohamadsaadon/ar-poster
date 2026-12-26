# بوابة البوستر التفاعلية

## تشغيل ماسح أجزاء الحاسوب محلياً

يستخدم `scanner.html` الكاميرا ويرسل صورة مصغرة كل 3 ثوانٍ بعد انتهاء الطلب
السابق. حدّ الصورة في المتصفح 512 بكسل وجودة JPEG هي 0.72 لتقليل النقل وعدد
استدعاءات Roboflow. يبقى مفتاح Roboflow في الخادم ولا يوضع في صفحة الويب.

1. ثبّت الاعتماديات:

   ```powershell
   python -m pip install -r requirements.txt
   ```

2. انسخ `.env.example` إلى `.env` وأضف مفتاح Roboflow الحقيقي إلى `ROBOFLOW_API_KEY`.
   لا ترفع `.env` إلى GitHub.

3. شغّل خادم التطوير المحلي:

   ```powershell
   python roboflow_server.py
   ```

4. في نافذة PowerShell ثانية، شغّل خادم ملفات محلياً:

   ```powershell
   python -m http.server 5500 --bind 127.0.0.1
   ```

5. افتح `http://127.0.0.1:5500/scanner.html` واسمح باستخدام الكاميرا.
   يختار الماسح `http://127.0.0.1:5000` محلياً تلقائياً؛ لا توجد خانة لتغيير
   عنوان الخدمة. عنوان الإنتاج ثابت في `scanner.html`.

## نشر API على Google Cloud Run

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

5. بعد نشر الخادم وبموافقتك على تحديث الواجهة، استبدل
   `https://REPLACE_AFTER_CLOUD_RUN_DEPLOY` في `scanner.html` بقيمة `$API_URL`
   ثم حدّث نسخة GitHub Pages. حتى ذلك الحين يعرض الماسح «الخدمة غير مفعلة بعد»
   ولا يفتح الكاميرا أو يرسل طلباً على صفحات الإنتاج. localhost يعمل للتطوير فقط.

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

## تقدير استهلاك Roboflow وتكلفة Cloud Run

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

الإصدار `computer-parts-zbh2e-ftho1/2` الحالي يتعرف على خمس فئات فقط:
`cpu` و`GPU` و`HDD` و`RAM` و`SSD`. دعم `Keyboard` و`Mouse` في الواجهة مستقبلي
ويتطلب إعادة تدريب النموذج.

تشغّل الاختبارات باستخدام:

```powershell
python -m unittest -v test_roboflow_server
```
