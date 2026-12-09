# MC Club Nazoratchi Boti

MC Club Telegram guruhini boshqarish, aʼzolarni roʻyxatga olish va topshiriqlarni kuzatish uchun Python’da yozilgan bot. Bot vazifalarni eʼlon qiladi, aʼzolardan topshiriqlarni qabul qiladi, mentorlar tekshiruviga yuboradi va dedlayn tugagach bajarilmagan ishlarni tekshiradi.

## Imkoniyatlari

- Yangi aʼzolarni qoidalar bilan tanishtirish va qoidalarni qabul qilmaguncha guruhda yozishni cheklash.
- Aʼzolarni roʻyxatga olish va faol aʼzolar statistikasini yuritish.
- Guruh va kanalni bot ichidagi boshqaruv panelidan ulash.
- Topshiriq, qoʻllanma havolasi va dedlaynni eʼlon qilish.
- `#vazifa` xeshtegi bilan yuborilgan matn, havola yoki fayllarni mentorlar tekshiruviga yuborish.
- Mentorlar topshiriqni qabul qilishi yoki qayta ishlash uchun qaytarishi.
- Dedlayn tugaganda topshirmagan aʼzolarga strike berish; 3 ta strike toʻplanganda guruhdan chetlatish.
- Sababli kechikish soʻrovlarini qabul qilish va admin tasdigʻiga yuborish.
- SQLite maʼlumotlar bazasida bot sozlamalari, foydalanuvchilar, topshiriqlar va natijalarni saqlash.
- Render kabi hostinglarda health-check uchun `/` va `/health` endpointlarini taqdim etish.

## Talablar

- Python 3.10 yoki undan yangi versiyasi.
- Telegram bot tokeni. Uni [@BotFather](https://t.me/BotFather) orqali oling.
- Botni guruhda administrator qilish. Aʼzolarni cheklash/chetlatish uchun botga tegishli administrator huquqlarini bering.

## Oʻrnatish va sozlash

1. Repozitoriyani klonlab, loyiha katalogiga oʻting:

   ```bash
   git clone https://github.com/sole-3117/mc_kulub.git
   cd mc_kulub
   ```

2. Virtual muhit yarating va faollashtiring:

   ```bash
   python -m venv .venv
   ```

   Linux/macOS:

   ```bash
   source .venv/bin/activate
   ```

   Windows PowerShell:

   ```powershell
   .venv\Scripts\Activate.ps1
   ```

3. Bogʻliqliklarni oʻrnating:

   ```bash
   python -m pip install -r requirements.txt
   ```

4. Loyiha katalogida `.env` faylini yarating:

   ```env
   BOT_TOKEN=bu_yerga_bot_tokeni
   OWNER_ID=6887251996
   # Ixtiyoriy: SQLite fayli nomi yoki yoʻli
   # DB_PATH=mc_club.db
   # Ixtiyoriy: web-server porti (hosting tomonidan berilishi mumkin)
   # PORT=10000
   ```

   `OWNER_ID` — bot egasining Telegram raqamli ID-si. Kod aynan `OWNER_ID` parametrini oʻqiydi; `MAIN_ADMIN` nomi ishlatilmaydi. `BOT_TOKEN` va ID-ni ommaviy repozitoriyaga joylamang. Agar haqiqiy token repozitoriyaga chiqib ketgan boʻlsa, uni BotFather orqali bekor qilib, yangisini oling.

5. Botni ishga tushiring:

   ```bash
   python bot.py
   ```

Birinchi ishga tushishda `mc_club.db` maʼlumotlar bazasi va `bot.log` log fayli yaratiladi (agar `DB_PATH` boshqa qiymatga oʻrnatilmagan boʻlsa).

## Botdan foydalanish

### Dastlabki sozlash

1. Botni guruhga qoʻshib, administrator qiling.
2. Bot egasi yoki admin guruh ichida `/set_group` buyrugʻini yuborib guruhni ulang.
3. Bot bilan shaxsiy chatda `/panel` buyrugʻini yuboring. Panel orqali kanalni, qoʻllanma havolasini va adminlarni sozlash mumkin.
4. Paneldagi **Yangi vazifa eʼlon qilish** tugmasi yoki `/new_task` buyrugʻi orqali vazifa yarating. Vazifa matni, qoʻllanma havolasi va dedlayn `YYYY-MM-DD HH:MM` formatida kiritiladi. Vaqt mintaqasi — Oʻzbekiston (`Asia/Tashkent`).

### Aʼzolar uchun buyruqlar

| Buyruq yoki format | Vazifasi |
| --- | --- |
| `/start` | Botni boshlash; adminlar uchun boshqaruv panelini ochadi. |
| `/qoidalar`, `/shartlar`, `/help` | Qoidalar, joriy qoʻllanma va faol vazifa dedlaynini koʻrsatadi. |
| `/reg` | Foydalanuvchini bot bazasiga roʻyxatdan oʻtkazadi. |
| `#vazifa` | Xabarga qoʻshilganda faol vazifa topshirigʻini tekshiruvga yuboradi. Fayl yoki rasm yuborilsa, xeshtegni caption ichida yozish mumkin. |
| `/uzr sabab` | Dedlayndan kamida 12 soat oldin sababli kechikish soʻrovini adminga yuboradi. |

### Admin buyruqlari

| Buyruq | Vazifasi |
| --- | --- |
| `/panel` | Bot sozlamalari va boshqaruv paneli. |
| `/set_group` | Guruh ichida yuborilganda shu guruhni botga ulaydi. |
| `/new_task` | Yangi topshiriq yaratish jarayonini boshlaydi. |
| `/read` yoki `/doc` | Xabarga reply qilib ishlatilganda qoʻllanma havolasini javob sifatida yuboradi. |

Panelda guruh/kanalni sozlash, qoʻllanma havolasini almashtirish, admin qoʻshish yoki oʻchirish, statistika koʻrish va strike’larni tozalash imkoniyatlari mavjud. Adminlarni qoʻshish va oʻchirish faqat bot egasiga ruxsat etiladi.

## Hosting va health-check

Bot polling bilan ishlaydi va qoʻshimcha web-serverni `0.0.0.0` manzilida ishga tushiradi. Port `PORT` muhit oʻzgaruvchisidan olinadi; u berilmasa `10000` ishlatiladi. Monitoring uchun `/` yoki `/health` manziliga soʻrov yuborish mumkin.

Hostingda `BOT_TOKEN` va `OWNER_ID` ni maxfiy environment variables sifatida sozlang. SQLite maʼlumotlar bazasi fayli saqlanib qolishi uchun doimiy disk (persistent storage) ulang; aks holda hosting qayta ishga tushganda lokal maʼlumotlar yoʻqolishi mumkin.

## Loyiha fayllari

- `bot.py` — Telegram bot, buyruqlar, topshiriq/strike logikasi va web health-check.
- `requirements.txt` — Python bogʻliqliklari (`aiogram`, `apscheduler`, `python-dotenv`).
- `.env` — maxfiy sozlamalar; uni repozitoriyaga yuklamang.
- `mc_club.db` — ish vaqtida yaratiladigan SQLite bazasi.
- `bot.log` — ish vaqtida yaratiladigan log fayli.

## Xavfsizlik eslatmasi

Bot tokeni parol kabi maxfiy hisoblanadi. Uni README, kod, commit yoki ommaviy issue’larda saqlamang. Token tasodifan oshkor boʻlsa, BotFather orqali darhol yangilang.
