# MC Club Nazoratchi Boti (v2)

MC Club Telegram guruhi uchun bot. U **vazifalarni e'lon qiladi**, a'zolardan **topshiriqlarni qabul qiladi**, mentorlar **daraja beradi**, dedlayn tugagach **topshirmaganlarga jarima** yozadi va har hafta **reyting** e'lon qiladi. **Testlar** va **rejalar** vazifalardan alohida.

## Qanday ishlaydi

```
Admin vazifa e'lon qiladi ──► A'zo #vazifa bilan topshiradi ──► Mentor daraja beradi
                                                                      │
Dushanba 00:00: reyting e'lon, jarimalar tozalanadi ◄── Dedlayn: topshirmaganga jarima
```

| Nima | Qoida |
| --- | --- |
| **Vazifa** | Majburiy. Topshirmaganga **jarima** (strike) yoziladi. |
| **Test** | Majburiy, lekin **jarima yo'q**. Natija reytingga ball bo'lib qo'shiladi. |
| **Reja** | Oldindan xabar berish: e'lon + 1 kun va 1 soat oldin eslatma. |
| **Jarima** | Standart: **1 hafta ichida 3 ta** jarima olgan a'zo guruhdan chiqariladi. Admin panelda o'zgartiradi. Faqat vazifalar uchun. |
| **Chiqarilgan a'zo** | Guruhda **ban** bo'lib qoladi va admin bilan bog'lanadi. Admin vazifa beradi; tenglashgach panelda **«Qaytarish»** tugmasini bosadi. |
| **Jarimalar tozalanishi** | Har **dushanba 00:00** (O'zbekiston vaqti). |

### Darajalar va reyting

| Daraja | Ball |
| --- | --- |
| 🌟 A'lo | 3 |
| 👍 Yaxshi | 2 |
| 🆗 Qoniqarli | 1 |
| ❌ Talabga javob bermaydi / topshirmagan | 0 |

- Reyting **haftalik jami ball** bo'yicha tuziladi (dushanba–yakshanba, shu haftada dedlayni tushgan vazifa va testlar).
- **Ball teng bo'lsa — bir o'rin** (bir o'rinda bir nechta kishi bo'lishi mumkin). O'rin ichida ballga avval yetgan kishi yuqorida turadi.
- Har dushanba 00:00 da o'tgan hafta reytingi guruh va kanalga e'lon qilinadi. Joriy hafta: `/reyting`.

### Testlar (admin turini tanlaydi)

| Tur | Qanday o'tadi | Daraja kim beradi |
| --- | --- | --- |
| 🔗 Tashqi havola | Google Form va h.k. A'zo natijasini `#test` bilan yuboradi. | Mentor tugma bilan |
| 🤖 Bot ichida | E'londagi tugma → bot savollarni shaxsiy chatda beradi. | Bot, foiz bo'yicha |
| 📊 Guruhda quiz | Bot guruhga Telegram quiz yuboradi (quiz kanalga yuborilmaydi). | Bot, dedlaynda foiz bo'yicha |

Foiz chegaralari (standart): A'lo ≥ 90%, Yaxshi ≥ 70%, Qoniqarli ≥ 50%, undan past — talabga javob bermaydi. Panelda o'zgartiriladi.

## Buyruqlar

### A'zolar uchun

| Buyruq | Vazifasi |
| --- | --- |
| `#vazifa 5` | 5-vazifani topshirish (matn, havola yoki fayl; faylda izohga yozing). Faol vazifa bitta bo'lsa raqam shart emas. Guruhga ham, botga ham yuborish mumkin. |
| `#test 3` | Havola orqali testning natijasini topshirish. |
| `/uzr sabab` yoki `/uzr 5 sabab` | Sababli kechikish (dedlayndan kamida 12 soat oldin). Admin qabul qilsa, jarima yozilmaydi. |
| `/reyting` | Joriy hafta reytingi. |
| `/reja` | Kelgusi rejalar. |
| `/qoidalar` | Qoidalar, qo'llanma va faol dedlaynlar. |
| `/reg` | Ro'yxatdan o'tish. |

Qoidalar tugmasini bosmagan yangi a'zo guruhda yoza olmaydi.

### Adminlar uchun

`/panel` (botning shaxsiy chatida) hamma narsani tugmalar bilan ochadi:

| Tugma | Nima qiladi |
| --- | --- |
| 📝 Vazifa e'lon qilish | Matn → qo'llanma havolasi → dedlayn. Guruh va kanalga e'lon. |
| 🧪 Test e'lon qilish | Turini tanlang → savollar yoki havola → dedlayn. |
| 📅 Reja qo'shish / 📋 Rejalar | Reja qo'shish va o'chirish. |
| 🏆 Reyting / 📊 Statistika | Joriy reyting; faol a'zolar va jarimalar. |
| ⚙️ Qoidalar sozlamasi | Jarima soni va haftasi, test foiz chegaralari. |
| 🚫 Chiqarilganlar | Chiqarilganlar ro'yxati va **«Qaytarish»** tugmasi. |
| 👥 Guruh / 📢 Kanal / 📚 Qo'llanma | Ulanishlar va asosiy qo'llanma havolasi. |
| 👮 Admin qo'shish / o'chirish | Faqat bot egasi (`OWNER_ID`). |
| ♻️ A'zo jarimasini tozalash | Bitta a'zoning jarimasini 0 qiladi. |

Qo'shimcha: guruhda `/set_group` (guruhni ulash), `/read` (savolga reply qilib — qo'llanmaga yo'naltiradi), `/new_task`, `/new_test`, `/new_plan` (botning shaxsiy chatida).

Bot test savollarini shu ko'rinishda qabul qiladi (savollar orasida bo'sh qator):

```
1. Python'da ro'yxat qaysi qavs bilan yoziladi?
A) ()
B) []
C) {}
Javob: B
```

## O'rnatish

Bot ma'lumotlarni **tashqi PostgreSQL** bazada saqlaydi (Render'da fayl doimiy emas). Jadvallar birinchi ishga tushishda o'zi yaratiladi.

1. **Baza:** [Neon](https://neon.com) da bepul loyiha oching va **Connection string** ni nusxalang (`postgresql://...`). Supabase ishlatsangiz, uning *pooler* havolasini oling.
2. **Bot:** [@BotFather](https://t.me/BotFather) dan token oling. Botni guruhga **administrator** qiling (a'zolarni cheklash va chiqarish huquqi bilan). Guruhda `/set_group` yozing.
3. **Render:** *New → Web Service* → shu repozitoriya.
   - Build: `pip install -r requirements.txt`
   - Start: `python bot.py`
   - Environment: `BOT_TOKEN`, `OWNER_ID`, `DATABASE_URL` (`PORT` ni Render o'zi beradi).
4. **Uxlab qolmasligi uchun:** Render bepul servisi 15 daqiqa so'rov bo'lmasa uxlaydi. [UptimeRobot](https://uptimerobot.com) yoki cron-job.org orqali `https://<ilova>.onrender.com/health` manziliga **har 10 daqiqada** so'rov yuboring. Servis uxlab qolsa ham, dedlayn, eslatma va dushanba ishlari qayta ishga tushganda o'zi bajariladi.

Kompyuterda: `.env.example` ni `.env` ga nusxalab to'ldiring, `pip install -r requirements.txt`, `python bot.py`. Termux'da `asyncpg` o'rnatilmasligi mumkin; u holda sinovni Render'da qiling.

> v1 ning SQLite bazasi (`mc_club.db`) ko'chirilmaydi: v2 yangi bazada noldan boshlanadi.

## Fayllar

| Fayl | Vazifasi |
| --- | --- |
| `bot.py` | Ishga tushirish va health-check |
| `config.py`, `loader.py` | Sozlamalar; bot, dispatcher, scheduler |
| `db.py` | PostgreSQL: jadvallar, so'rovlar, qayta ulanish |
| `rules.py` | Darajalar, ballar, jarima va test chegaralari |
| `jobs.py` | Dedlayn tekshiruvi, eslatmalar, dushanba ishlari |
| `rating.py` | Haftalik reyting |
| `queries.py`, `utils.py` | Umumiy yordamchilar |
| `handlers/tasks.py` | Vazifa e'loni, topshirish, baholash |
| `handlers/tests.py` | Testlar (havola, bot ichida, quiz) |
| `handlers/plans.py` | Rejalar |
| `handlers/members.py` | Kirish, `/uzr`, `/qoidalar`, `/reyting` |
| `handlers/panel.py` | Admin paneli, sozlamalar, chiqarilganlar |

## Xavfsizlik

`BOT_TOKEN` parol kabi maxfiy. `.env` ni GitHub'ga yuklamang (`.gitignore` buni to'sadi). Token ochiq chiqib qolsa, BotFather orqali darhol yangilang.
