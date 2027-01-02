# Прототип

Готово: `policy.py`. Решта модулів у плані:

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

Тести:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
```

Порядок: `policy.py` з тестами (готово), потім `inbox.py` і `memory.py`, потім Temporal, наприкінці Telegram.
