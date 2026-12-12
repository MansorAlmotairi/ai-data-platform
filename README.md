<p align="center"><img src="docs/logo.png" width="220" alt="Mijhar logo"></p>

# مِجهر · Mijhar

منصة تحليل البيانات بوكلاء الذكاء الاصطناعي · AI-agent data analysis platform

[العربية](#العربية) · [English](#english)

## لقطات من المنصة · Screenshots

<p align="center">
  <img src="docs/screenshots/summary-and-forecast.jpg" width="900" alt="الملخص التنفيذي · Executive summary">
  <br><sub>الملخص التنفيذي المكتوب من أرقام محققة · Executive summary written from verified numbers</sub>
</p>

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/alerts.jpg" alt="التنبيهات · Alerts"><br><sub>تنبيهات واضحة بالسبب والتوصية · Alerts with the cause and what to do</sub></td>
    <td width="50%"><img src="docs/screenshots/data-quality.jpg" alt="جودة البيانات · Data quality"><br><sub>أخطاء البيانات مع أمثلة من السجلات · Data errors with example records</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/data-understanding.jpg" alt="فهم البيانات · Data understanding"><br><sub>فهم كل عمود ودوره، ويمكن تصحيحه · The role of every column, open to correction</sub></td>
    <td><img src="docs/screenshots/goals-assistant.jpg" alt="الأهداف · Goals"><br><sub>اكتب هدفك بكلماتك والنظام يحلله · Write a goal in your own words</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/cafe-dashboard.jpg" alt="لوحة مقهى · Café dashboard"><br><sub>نفس المنصة على بيانات مقهى · The same platform on café data</sub></td>
    <td><img src="docs/screenshots/english-hospital-dashboard.jpg" alt="Hospital dashboard in English"><br><sub>لوحة مستشفى بالإنجليزية · A hospital dashboard in English</sub></td>
  </tr>
</table>

<sub>البيانات في اللقطات تجريبية بالكامل · All data in the screenshots is synthetic</sub>

---

<div dir="rtl">

## العربية

موقع خاص يعمل على جهازك. ترفع ملف CSV أو Excel من أي مجال، مثل المبيعات أو مستشفى أو الموارد البشرية، فيقوم النظام بما يلي:

- **يفهم البيانات:** المجال، ومعنى كل عمود، وما يمثله كل سطر. يمكنك مراجعة هذا الفهم وتصحيحه.
- **يكتشف أخطاء البيانات وينبّه إليها:** التكرار، والقيم الناقصة والمستحيلة والشاذة، والتواريخ المستقبلية، وعدم تطابق الحسابات. يستبعد الأخطاء الحرجة من الحسابات، ويُكمل حسابياً فقط ما يُحسب بيقين.
- **يحسب مؤشرات الأداء**، وكل رقم يُحسب مرتين بطريقتين مستقلتين (SQL وpandas) ولا يُعرض إلا إذا تطابقت النتيجتان.
- **يتوقع:** يقارن عدة نماذج إحصائية على الفترات السابقة، ويختار الأدق، ويذكر دقته ونطاقه المرجح.
- **يكتب النتائج والتوصيات** مربوطة بأرقام محققة. النموذج اللغوي لا يكتب أي رقم بنفسه.
- **يعرض لوحة تحكم تفاعلية** مع فلتر للفترة الزمنية، ويمكن تصديرها كملف HTML مستقل.
- **يصدّر تقارير PDF** بالعربية أو الإنجليزية، لكامل البيانات أو لفترة محددة.
- **مساعد محادثة** يجيب بالعربية والإنجليزية من البيانات، ويوضّح افتراضاته وعدد السجلات والاستعلام المستخدم، ويتوقع، ويسأل عند الغموض بدل أن يخمّن.

### التشغيل السريع (Windows)
1. ثبّت [Python 3.13](https://www.python.org/downloads/) و[Node.js](https://nodejs.org/).
2. شغّل `start.bat` بالنقر المزدوج.
   - في المرة الأولى يجهّز البيئة ويبني الموقع، ثم يفتح ملف `.env` لتضع مفتاح OpenRouter في السطر `LLM_API_KEY=`.
   - بعد ذلك شغّل `start.bat` مرة أخرى، فيفتح الموقع على http://127.0.0.1:8000.

### التشغيل اليدوي
```bash
python -m venv .venv
.venv\Scripts\python -m pip install -r backend\requirements.txt
copy .env.example .env            # ثم ضع المفتاح في LLM_API_KEY
cd frontend && npm install && npm run build && cd ..
cd backend && ..\.venv\Scripts\python -m app.main
```

### الخصوصية
- الموقع يعمل على جهازك فقط (127.0.0.1)، بلا تسجيل دخول.
- بياناتك تبقى في مجلد `data/`.
- النموذج اللغوي لا يرى البيانات كاملة أبداً: يرى ملخصات إحصائية وأسماء الأعمدة فقط.
- الأعمدة الشخصية (أسماء الأشخاص وأرقام الهواتف) تُخفى قيمها قبل الإرسال.
- المفتاح يبقى في `.env`، وهذا الملف لا يُرفع إلى GitHub.

تفاصيل المنهجية الكاملة في [METHODOLOGY.md](METHODOLOGY.md).

</div>

---

## English

A private website that runs on your own computer. Upload a CSV or Excel file from any domain (sales, a hospital, HR, …) and the platform:

- **Understands the data:** domain, column meanings, what one row is. You can review and correct it.
- **Detects and flags data errors:** duplicates, missing, impossible and outlier values, future dates, calculation mismatches. Critical errors are excluded; only exactly computable values are filled.
- **Computes KPIs**, each one **twice** with independent engines (DuckDB SQL and pandas). A number is shown only when both agree.
- **Forecasts** with statistical models chosen by backtesting, with stated accuracy and likely range.
- **Writes findings and recommendations** tied to verified numbers. The LLM never types a number itself.
- **Interactive dashboard** with a period filter, exportable as a standalone HTML file.
- **PDF reports** in Arabic or English, for all data or for a chosen period.
- **Chat assistant** (Arabic and English) that answers from the data, states its assumptions, the record count and the query, forecasts, and asks instead of guessing when a question is ambiguous.

### Quick start (Windows)
1. Install [Python 3.13](https://www.python.org/downloads/) and [Node.js](https://nodejs.org/).
2. Double-click `start.bat`.
   - The first run sets everything up and opens `.env`: put your OpenRouter key in `LLM_API_KEY=`.
   - Then run `start.bat` again. The site opens at http://127.0.0.1:8000.

### Manual setup
```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r backend/requirements.txt     # (bin/python on macOS/Linux)
cp .env.example .env                                                # then set LLM_API_KEY
cd frontend && npm install && npm run build && cd ..
cd backend && ../.venv/Scripts/python -m app.main
```
For frontend development, run `npm run dev` in `frontend/` (http://127.0.0.1:5173, with `/api` proxied to the server on port 8000).

### Configuration (`.env`)
| Variable | Meaning |
|---|---|
| `LLM_API_KEY` | OpenRouter API key (required) |
| `LLM_BASE_URL` | OpenAI-compatible endpoint (default OpenRouter) |
| `LLM_MODEL` | default model, e.g. `~deepseek/deepseek-flash-latest` (can be changed in Settings) |
| `LLM_FALLBACK_MODELS` | comma-separated models tried if the main one fails |
| `DATA_DIR` | where projects are stored (default `data/`) |

### How accuracy is guaranteed
1. **The LLM thinks, the code computes.** The LLM produces plans: column roles, KPI specifications in a small declarative grammar, and chat query plans. DuckDB and pandas compute every number.
2. **Double computation.** Every KPI and chat answer is computed by SQL and by an independent pandas implementation; record counts are compared too. If they disagree, no number is shown.
3. **Number guard.** Texts cite facts as `{F12}` placeholders that are replaced by verified values; a typed digit makes the text fail validation.
4. **Safe SQL.** LLM-written SQL (rare fallback) must be a single SELECT on read-only, sandboxed DuckDB connections, and is verified by a second, independently written query.
5. **Stated assumptions.** Relative periods ("last month") are resolved in code against the end of the data and stated in the answer. Unknown category values are never guessed.

### Architecture
```
React (Vite, TypeScript, ECharts, i18next, RTL/LTR)
        │  REST + WebSocket (progress)
FastAPI ── SQLite (projects, chats, jobs, reports)
   │
   ├─ ① understanding  ② quality  ③ analyst  ④ forecaster  ⑤ insights   ⑥ chat
   │        └──── verification layer (SQL vs pandas) on every number ────┘
   │
DuckDB file per project (raw → typed → clean views)      LLM via OpenRouter (summaries only)
```

### Project layout
```
backend/app/agents/        the six agents + period views
backend/app/engine/        ingestion, type inference, profiling, KPI spec engine, safe DuckDB access
backend/app/verification/  double-computation checks
backend/app/kpi_library/   KPI templates per domain (retail, healthcare, hr; YAML)
backend/app/reports/       PDF and HTML export (Jinja2 + headless Edge/Chrome)
backend/app/api/           REST/WebSocket API, SQLite store, background jobs
backend/tests/             automated tests (no network)
backend/scripts/           evaluations, sample data, large-file test, secret scan
frontend/                  the website
sample_data/               three demo datasets with deliberate errors (Arabic and English)
```

### Tests and evaluations
```bash
cd backend
python -m pytest -q                       # automated tests, no LLM calls
python scripts/run_eval.py --fresh        # full pipeline on the 3 sample datasets vs ground truth (uses the LLM)
python scripts/chat_eval.py               # 53 Arabic/English chat questions vs independent pandas answers
python scripts/large_file_test.py 3000000 # millions of rows: time, memory and correctness
python scripts/check_secrets.py           # no keys in files that would be committed
```

### Third-party assets
Apache ECharts (Apache-2.0) and the Noto Sans Arabic and Inter fonts (SIL Open Font License) are vendored in `backend/app/reports/vendor/`, with their licenses.
