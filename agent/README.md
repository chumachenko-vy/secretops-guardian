# Прототип

Коду ще немає. Планована структура:

| Модуль | Складова |
|---|---|
| `inbox.py` | Прийом і дедуплікація подій |
| `workflows.py` | `InboxWorkflow`, `IncidentWorkflow`, таймери |
| `memory.py` | SQLite |
| `diagnosis.py` | Адаптер моделі та записані відповіді |
| `policy.py` | Правила з `decision_model.md` |
| `executor.py` | Allowlist, ідемпотентність, облікові дані |
| `outbox.py` | Telegram і консоль |
| `replay.py` | Програвання сценаріїв |

Порядок: `policy.py` з тестами, потім `inbox.py` і `memory.py`, потім Temporal, наприкінці Telegram.
