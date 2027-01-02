# Прототип

| Модуль | Складова | Стан |
|---|---|---|
| `policy.py` | Правила з `decision_model.md` | Готово |
| `workflows.py` | `IncidentWorkflow`: таймери, схвалення, перевірка результату | Готово |
| `activities.py` | Кроки, що торкаються зовнішнього світу | Готово |
| `ports.py` | Контракти пам'яті, executor, outbox і збору фактів | Готово |
| `stubs.py` | Заглушки для тестів і демо | Тимчасово |
| `inbox.py` | `InboxWorkflow`, дедуплікація, групування | У плані |
| `memory.py` | SQLite | У плані |
| `executor.py` | Allowlist, облікові дані | У плані |
| `outbox.py` | Telegram і консоль | У плані |
| `diagnosis.py` | Збір фактів, адаптер моделі | У плані |

## Як під'єднати свій модуль

Реалізуйте потрібний клас із `ports.py` і передайте його в `Activities(...)`.
Workflow при цьому не змінюється. Усі методи мають витримувати повторний виклик.

## Тести

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
```

Під час першого запуску SDK завантажує сервер Temporal для тестів.
Щоб узяти вже встановлений, задайте шлях у `TEMPORAL_CLI`.

## Демо

Потрібен Temporal на `localhost:7233`:

```bash
docker run --rm -p 7233:7233 -p 8233:8233 temporalio/temporal:latest server start-dev --ip 0.0.0.0
.venv/bin/python -m agent.demo
```

Це сценарій 2 на заглушках. Демо навмисно ламає крок після видалення Order:
дія виконується один раз, хоча крок запускається двічі.
