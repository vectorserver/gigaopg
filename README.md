# GigaCode ⇄ OpenCode — переносимый комплект

Этот комплект позволяет на **другом ПК под Windows** одной командой поднять
локальный OpenAI-совместимый прокси к **GigaCode** и запустить **OpenCode**
с моделью GigaCode.

Весь код — Python. Секреты не хранятся в файлах: устройство авторизуется
через браузер при первом запуске, токен минтится динамически.

> **Совсем не разбираетесь в терминале?** Откройте **[QUICKSTART.md](QUICKSTART.md)** —
> там пошаговая инструкция «для чайников».

---

## Требования

| Компонент | Где взять |
|-----------|-----------|
| **Python 3.10+** | https://www.python.org/downloads/ (при установке отметьте *Add Python to PATH*) |
| **GigaCode** | Установите GigaCode CLI/Desktop и войдите в него — иначе устройство не авторизуется |
| **OpenCode** | Обычно ставится вместе с SourceCraft: бинарь `opencode.exe` в `%APPDATA%\sourcecraft\bin\` |

Если OpenCode/SourceCraft ещё не установлен — запустите `src code` (или
установите SourceCraft), чтобы появился `opencode.exe`.

---

## Запуск «в один клик»

1. Скопируйте всю эту папку на другой ПК (например, в
   `C:\Users\<user>\Desktop\gigacode`).
2. Двойной клик по **`start.bat`**.

Скрипт сам:
1. создаст виртуальное окружение `.venv` и установит зависимости (один раз);
2. поднимет Python-прокси GigaCode (`127.0.0.1:8788`);
3. поднимет **приватный** сервер OpenCode (`127.0.0.1:61999`, не конфликтует
   с общим сервисом других агентов), **внедрив провайдера `gigacode` напрямую**
   через переменную окружения — поэтому путь к конфигу OpenCode знать не нужно
   и на любом ПК модель доступна;
4. запустит OpenCode с моделью `gigacode/gigacode`.

> **Первый вход.** Если устройство ещё не авторизовано, скрипт откроет ссылку
> GitVerse в браузере — войдите и подтвердите. Токен после этого будет
> обновляться автоматически.

Остановить фоновые сервисы: **`stop.bat`**.

---

## Если автозапуск не сработал

Запустите вручную в PowerShell из этой папки:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe gigacode_login.py      # первый вход (браузер)
.\.venv\Scripts\python.exe proxy.py               # прокси (отдельное окно)
.\.venv\Scripts\python.exe configure_opencode.py  # конфиг OpenCode
```

Затем запустите OpenCode (см. `start.bat`).

---

## Проверка

```powershell
.\.venv\Scripts\python.exe test_proxy.py
```

Должны пройти 4 теста: `/health`, `/v1/models`, обычный чат, стриминг (SSE).

---

## Настройки (необязательно)

Скопируйте `.env.example` в `.env` и правьте:

| Переменная | По умолчанию | Описание |
|-----------|--------------|----------|
| `PROXY_HOST` / `PROXY_PORT` | `127.0.0.1` / `8788` | адрес прокси |
| `OC_PORT` | `61999` | порт приватного сервера OpenCode |
| `OC_PASSWORD` | `gigacode-local-secret` | пароль приватного сервера |
| `GIGACODE_BASE_URL` | `https://gigacode.ru` | backend GigaCode |
| `GIGACODE_MODEL_ID` | `gigacode` | id модели для OpenCode |

Порты можно переопределить и без `.env`:

```bat
set OC_PORT=62001
start.bat
```

---

## Состав папки

```
to_git\
├── start.bat                  # one-click запуск (Windows)
├── stop.bat                   # остановка фоновых сервисов
├── gigaopg.cmd                # команда gigaopg (портативный лаунчер)
├── run_stack.py               # логика запуска (Python): прокси + сервер + TUI
├── install_path.bat           # добавить команду gigaopg в PATH
├── gigacode_login.bat         # первый вход в GigaCode (браузер)
├── gigacode_login.py          # первый интерактивный вход (браузер)
├── requirements.txt
├── .env.example
├── .gitignore
├── gigacode_client.py         # клиент GigaCode (токен, config, чат, стрим)
├── proxy.py                   # локальный OpenAI-совместимый прокси (FastAPI)
├── configure_opencode.py      # (опц.) патч конфига OpenCode (+ .bak)
├── test_proxy.py              # тесты прокси
├── QUICKSTART.md              # инструкция «для чайников»
├── LICENSE                    # MIT
└── README.md
```

---

## Как это работает

```
OpenCode ──HTTP──▶ приватный сервер OpenCode (:61999) ──OpenAI API──▶ proxy.py (:8788)
   │                          │                                          │
   │  --server :61999         │  изолирован от общего сервиса :60961      │  mint/refresh JWT
   └──────────────────────────┴──────────────────────────────────────────┴──▶ gigacode.ru
                                    SSE / JSON, UTF-8 (кириллица)
```

* GigaCode использует **device-code** авторизацию (`POST /api/v2/auth/plugin`)
  и отдаёт короткоживущий JWT (~600 с).
* Прокси минтит и обновляет токен автоматически, тянет `/api/v2/config` и
  проксирует `/api/v2/chat/completions` (OpenAI-совместимый, включая SSE).
* Конфиг OpenCode правится идемпотентно и только в части провайдера `gigacode`;
  существующие провайдеры и дефолтная модель не меняются (делается `.bak`).
