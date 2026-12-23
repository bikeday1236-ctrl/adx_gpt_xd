# ADHGPT

Telegram-бот на aiogram 3 з моделлю UncensoredLabs.

## Секрети
Settings → Secrets and variables → Actions → New repository secret:
- `BOT_TOKEN` (від @BotFather)
- `UNCENSOREDLABS_KEY_1`
- `UNCENSOREDLABS_KEY_2`

Два ключі — це резерв. Чи збільшують вони квоту, залежить від провайдера.

Необов'язково, у вкладці Variables: `MODEL`, `TEMPERATURE`, `MAX_TOKENS`, `TIMEOUT`.

## Групи
У @BotFather: `/setprivacy` → вибери бота → Disable. Потім видали бота з групи й додай знову.
Інакше команда `/адхгпт` кирилицею може не доходити.

## Запуск і перезапуск
Actions → ADHGPT bot → Run workflow. Крок «Перевірка API» показує, чи працює підключення.

Бот працює приблизно 5 год 45 хв і зупиняється. Далі запусти його знову вручну.

## Обмеження
GitHub Actions не є хостингом, а його умови не призначені для постійної роботи ботів:
GitHub може вимкнути workflow. Для постійної роботи перенеси бота на VPS або інший хостинг.ок
