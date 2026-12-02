<div align="center">

[🇷🇺 Русский](README.md) · [🇬🇧 English](README.en.md)

# 🎬 Instagram Extractor

**Instagram Reels → библиотека портретных референсов — локально, на вашем Mac.**

Собирает ролики, режет их на кадры, оценивает каждый кадр через Apple Vision
и складывает лучшие в галерею для ручного отбора.
Без облака, без платных API, без генеративного редактирования внешности.

[![macOS 13+](https://img.shields.io/badge/macOS-13%2B-000000?logo=apple&logoColor=white)](https://www.apple.com/macos/)
[![Apple Vision](https://img.shields.io/badge/Apple%20Vision-on--device-0A84FF?logo=swift&logoColor=white)](https://developer.apple.com/documentation/vision)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![No cloud](https://img.shields.io/badge/cloud-none-2ea44f)](#-приватность)
[![License MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

</div>

---

## ✨ Зачем это

Нужны 20–40 живых, разнообразных фотографий человека для сайта, профиля или
презентации — а под рукой только его видео? Ручной перебор тысяч кадров
занимает часы. Этот конвейер делает черновую работу:

- 🎯 **Оставляет только пригодные кадры** — лицо в фокусе, нормальный свет,
  без размытия, пересвета, чужих лиц и текста поверх лица.
- 🧠 **Понимает ракурс и выражение** — анфас, 3/4, профиль, улыбка,
  нейтральное выражение, поясной или ростовой кадр.
- ♻️ **Не боится прерываний** — каждый этап идемпотентен, прогресс пишется
  на диск, повторный запуск продолжает с места остановки.
- 🔒 **Ничего не отправляет наружу** — анализ, дедупликация и кропы
  выполняются на устройстве.

---

## ⚙️ Как это работает

```mermaid
flowchart LR
    A["Instagram<br/>Reels"] --> B["Ссылки<br/><code>sources.json</code>"]
    B --> C["Видео<br/>без аудио, без перекодирования"]
    C --> D["Кадры<br/>2 fps, исходное разрешение"]
    D --> E["Apple Vision<br/>лицо · резкость · свет · поза · текст"]
    E --> F["Фильтры<br/>+ dHash-дедупликация"]
    F --> G["Локальная галерея<br/>ручной отбор"]
    G --> H["<code>output/selected/</code><br/>по категориям"]
```

| Этап | Инструмент | Результат |
|---|---|---|
| Сбор ссылок | Playwriter + авторизованный браузер | `output/sources.json` |
| Загрузка | yt-dlp или браузерный DASH-путь | видео-only MP4, 720×1280 |
| Кадры | FFmpeg `fps=N`, `-q:v 2` | JPEG + точные таймкоды |
| Анализ | Swift + Apple Vision | метрики на каждый кадр |
| Отбор | Python + dHash | кандидаты, категории, кропы |
| Ревью | локальный сервер + HTML | `decisions.json`, экспорт |

---

## 🚀 Быстрый старт

### 1. Зависимости

```bash
brew install ffmpeg yt-dlp
npm i -g playwriter        # + расширение Playwriter в браузере
```

Нужны macOS 13+, Python 3.11+ (встроен в macOS) и Xcode Command Line Tools
для `swiftc`.

### 2. Конфигурация

```bash
git clone https://github.com/KobetsDev/InstagramExtractor.git
cd InstagramExtractor

cp config.example.json config.json
# откройте config.json и укажите profile_url
```

`config.json` и весь `output/` исключены из git — ваши данные и настройки
остаются только на машине.

### 3. Проверка окружения

```bash
python3 src/cli.py doctor
```

```text
Окружение:
  ffmpeg     OK  /opt/homebrew/bin/ffmpeg
  ffprobe    OK  /opt/homebrew/bin/ffprobe
  yt-dlp     OK  /opt/homebrew/bin/yt-dlp
  swiftc     OK  /usr/bin/swiftc
  playwriter OK  ~/.nvm/versions/node/v24/bin/playwriter
  swift      Apple Swift version 6.4.2
  python     3.15.2
```

### 4. Первая партия — обязательно маленькая

```bash
python3 src/cli.py collect              # ссылки на Reels
python3 src/cli.py download --limit 5   # 5 роликов для проверки
python3 src/cli.py frames               # кадры
python3 src/cli.py analyze              # Apple Vision
python3 src/cli.py curate               # фильтры, дубликаты, категории
python3 src/cli.py serve                # галерея в браузере
```

Убедитесь, что качество кадров и пороги вас устраивают, и только потом
запускайте полный профиль:

```bash
python3 src/cli.py run --serve
```

> ⏱ На Apple Silicon анализ идёт со скоростью ~2–3 тыс. кадров в минуту.
> Профиль из 300–350 роликов — это ~40–50 тыс. кадров и несколько гигабайт
> на диске (видео + кадры).

---

## 🖼 Галерея

Открывается на `http://127.0.0.1:8765/`. Никакой авторизации и админки —
только вы и фотографии.

- Сетка с постраничной подгрузкой, сортировка по качеству.
- Фильтры: ракурс, выражение, кадрирование, наличие текста, статус решения.
- Поиск по видео, массовое выделение, экспорт.
- Лайтбокс: оригинальный кадр, портретный кроп, источник, таймкод и метрики.

| Клавиша | Действие |
|---|---|
| `A` | одобрить |
| `R` | отклонить |
| `←` / `→` | предыдущий / следующий кадр |
| `Esc` | закрыть лайтбокс |

Экспорт складывает одобренные фото в `output/selected/`:

```text
selected/
├── frontal/            анфас
├── three-quarter/      3/4
├── profile/            профиль
├── expressions/
│   ├── neutral/        нейтральное выражение
│   └── smile/          улыбка
├── body/
│   ├── bust/           по плечи
│   ├── waist/          по пояс
│   └── full/           полный рост
├── crops/              портретные кропы
└── selected.json       источник и таймкод каждого фото
```

---

## 🧰 Команды

| Команда | Что делает |
|---|---|
| `collect [--limit N]` | прокручивает вкладку Reels и дописывает ссылки в `sources.json` |
| `download [--limit N] [--retry-failed] [--method auto\|browser\|ytdlp]` | качает видео (без аудио) |
| `download --import-dir PATH` | регистрирует локальные видеофайлы |
| `frames [--video ID] [--force]` | извлекает кадры через FFmpeg |
| `analyze [--video ID] [--force]` | считает метрики Apple Vision |
| `curate` | фильтр, дубликаты, категории, кропы, `metadata.json` |
| `gallery` | пересобирает `gallery.html` |
| `serve [--port N] [--no-open]` | локальный сервер галереи |
| `export [--ids a,b]` | копирует одобренные фото в `selected/` |
| `status` | состояние пайплайна |
| `doctor` | проверка окружения |
| `cookies` | экспорт cookies Instagram из браузера для yt-dlp |
| `run [--limit N] [--serve]` | полный цикл одной командой |

Все этапы идемпотентны: уже обработанные видео и кадры пропускаются,
`--force` пересчитывает заново.

---

## 🔬 Что именно измеряется

`src/analyze.swift` на каждый кадр считает:

| Группа | Метрики |
|---|---|
| Лицо | количество, размер, положение, обрезано ли краем кадра |
| Качество | `VNDetectFaceCaptureQuality`, дисперсия лапласиана, контраст |
| Свет | яркость лица, доля пересвета и недосвета, насыщенность |
| Поза | yaw / roll, видимые суставы тела (`VNDetectHumanBodyPose`) |
| Выражение | улыбка и приоткрытый рот по landmarks губ |
| Текст | OCR-боксы, пересечение с лицом, общая площадь надписей |
| Сцена | локальные метки `VNClassifyImageRequest` (в т.ч. медицинские) |
| Дедупликация | 64-битный dHash кадра и лица |

Пороги живут в `config.json → analysis` и подбираются под конкретный профиль.

**Фильтр отбрасывает:** нет лица, несколько лиц, лицо слишком мелкое или
обрезано, низкое качество, размытие, пере/недосвет, сильный наклон или
поворот, текст поверх лица, неполные landmarks, монохромный кадр,
медицинская сцена или текст. Причина отказа пишется в
`output/rejected/manifest.json`.

**Дедупликация** сравнивает dHash и позу: соседние кадры одного видео
удаляются при близких хэшах и одинаковом ракурсе, повторы между видео — при
почти совпадающем хэше. Кадры с другим ракурсом или выражением сохраняются.

---

## ⚡ Почему два пути загрузки

Instagram может быть недоступен из командной строки, хотя в браузере
открывается нормально (VPN, корпоративная сеть, гео-ограничения). Поэтому:

1. **yt-dlp** с cookies из браузера — быстрый путь по умолчанию.
2. **Браузерный режим** — если CLI не может достучаться до Instagram.
   Из HTML страницы берётся подписанный DASH-манифест, выбирается
   representation с максимальным разрешением **без аудиодорожки**, байты
   скачиваются внутри уже авторизованной вкладки.

Это не обход ограничений: используется тот же доступ, что и при обычном
просмотре. Приватные, удалённые и закрытые ролики просто помечаются ошибкой
с причиной — CAPTCHA не решаются.

---

## 📁 Структура

```text
InstagramExtractor/
├── src/
│   ├── cli.py              точка входа и команды
│   ├── common.py           конфиг, пути, логи, Playwriter
│   ├── collect.py          сбор ссылок
│   ├── collect_reels.js    прокрутка вкладки Reels
│   ├── download.py         yt-dlp / браузерная загрузка
│   ├── browser_download.js DASH-манифест и скачивание в странице
│   ├── frames.py           FFmpeg + таймкоды
│   ├── analyze.py          запуск Swift-анализатора
│   ├── analyze.swift       Apple Vision: лица, поза, текст, dHash
│   ├── curate.py           фильтры, дедупликация, категории
│   ├── crop.swift          портретные кропы и превью
│   ├── gallery.py          сборка HTML
│   ├── gallery.html        интерфейс галереи
│   └── serve.py            локальный API и экспорт
├── config.example.json     шаблон настроек
├── config.json             ваши настройки (в .gitignore)
├── .build/                 собранные бинарники (в .gitignore)
└── output/                 все данные (в .gitignore)
    ├── sources.json        ссылки
    ├── videos/             исходные MP4
    ├── frames/             кадры + frames_meta.json
    ├── analysis/           сырые метрики Vision
    ├── candidates/         кадры после фильтра (+ crops/, thumbs/)
    ├── rejected/           отклонённые + manifest.json
    ├── selected/           экспорт по категориям
    ├── metadata.json       кандидаты и метрики
    ├── decisions.json      ручные решения
    ├── gallery.html
    └── logs/run.log
```

`candidates/` и `rejected/` — жёсткие ссылки на файлы в `frames/`, поэтому
диск не дублируется.

---

## 🔒 Приватность

- **Всё локально.** Apple Vision, FFmpeg, dHash, галерея — на вашем Mac.
  Наружу уходят только запросы к Instagram за видео, как при обычном просмотре.
- **Личность не распознаётся.** Инструмент не знает, кто изображён на кадре;
  соответствие человеку подтверждает человек в галерее.
- **Данные не коммитятся.** `config.json`, `output/`, cookies, видео, кадры
  и решения исключены через `.gitignore`. В репозитории только код.
- **Без генеративного редактирования.** Кадры не улучшаются, не перерисовываются
  и не меняют внешность — только вырезаются кропы без изменения пропорций.

Используйте только те материалы, на которые у вас есть право. Ответственность
за соблюдение авторских прав и законов о персональных данных лежит на вас.

---

## ❓ Частые вопросы

<details>
<summary><b>Галерея пустая</b></summary>

Сначала выполните `curate`. Проверьте, что `output/metadata.json` не пуст
и в `output/analyzed` есть результаты анализа.
</details>

<details>
<summary><b>yt-dlp: Connection timed out</b></summary>

Прямой доступ к Instagram заблокирован. Поставьте `download.mode = "browser"`
в `config.json` — загрузка пойдёт через авторизованную вкладку.
</details>

<details>
<summary><b>«Нет новых видео»</b></summary>

Все ссылки уже скачаны или помечены ошибкой. Для повтора:
`python3 src/cli.py download --retry-failed`.
</details>

<details>
<summary><b>Мало ракурсов или ростовых кадров</b></summary>

Это свойство исходных роликов. Добавьте свои видео:
`python3 src/cli.py download --import-dir ~/Movies/refs`, затем
`frames && analyze && curate`. Либо ослабьте пороги в `config.json`.
</details>

<details>
<summary><b>Хочу другой fps или качество JPEG</b></summary>

`frames.fps` и `frames.jpeg_quality` в `config.json`. После изменения
удалите `output/frames/` и выполните `frames` заново.
</details>

<details>
<summary><b>Где взять Playwriter</b></summary>

`npm i -g playwriter`, затем установите расширение в браузер и войдите
в Instagram. Проверка: `python3 src/cli.py doctor`.
</details>

---

## 🛠 Технологии

`Python 3` (только stdlib) · `Swift 6` · `Apple Vision` · `FFmpeg` · `yt-dlp` ·
`Playwriter` · `HTML/CSS/JS` без фреймворков.

---

## 📄 Лицензия

[MIT](LICENSE). Проект предоставляется как есть, без гарантий.

---

<details>
<summary><b>English TL;DR</b></summary>

A local macOS pipeline that turns a person's Instagram Reels into a curated
portrait reference library. It collects reel links, downloads video-only
streams, extracts frames with FFmpeg, scores them with Apple Vision (face
quality, sharpness, exposure, pose, smile, text overlap, body pose),
deduplicates with dHash, categorises by pose/expression/framing and provides
a local gallery for manual review and export.

Everything runs on-device: no cloud APIs, no generative editing, no identity
recognition. `config.json` and all collected media are gitignored.

```bash
brew install ffmpeg yt-dlp && npm i -g playwriter
cp config.example.json config.json   # set profile_url
python3 src/cli.py doctor
python3 src/cli.py run --limit 5 --serve
```

</details>
