## etf_pullback_alert

`etf_pullback_alert` is a small, production-style Python 3.11+ project that monitors a configurable list of ETFs and sends alerts when an ETF is in a long‑term uptrend but experiences a short‑term pullback. It also includes an “alert quality evaluation” backtesting framework to study how those alerts behave historically.

The project is designed to be configuration‑driven, modular, and easy to extend or plug into dashboards.

---

### Features

- **Config‑driven watchlist and strategy**: Tickers, moving‑average windows, drawdown thresholds, and alert levels are all defined in `config.yaml`.
- **Long‑term uptrend filter**: Optional filter based on moving average relationships and long MA slope.
- **Pullback alert levels**: Multiple named alert levels (e.g. `mild`, `deep`, `severe`) with independent rules and priorities.
- **Live alerts**:
  - Periodic polling via `APScheduler`.
  - Cooldown per `(ticker, level)` using a JSON state file.
  - Console, email, Telegram, and generic webhook notifications.
  - Per‑alert matplotlib chart (price, MAs, recent high, trigger marker).
- **Backtest framework**:
  - Reuses the same signal logic as live mode.
  - Computes forward returns after alerts to evaluate “alert quality”.
  - Produces event tables, summary statistics, and per‑ticker charts.
- **Parameter sweep**:
  - Simple grid search over moving‑average and threshold ranges.
  - Ranks parameter sets by a configurable metric.

---

### How the strategy works

At a high level, for each ETF:

1. **Fetch daily OHLCV history** from Yahoo Finance using `yfinance`.
2. **Compute indicators** using `pandas`:
   - Short, medium, and long simple moving averages (MAs) on close.
   - Rolling recent high over a configurable lookback window.
   - Drawdown from the recent high: \((\mathrm{close} / \mathrm{recent\_high} - 1)\).
   - Optional rolling standard deviation and z‑score of price vs medium MA.
   - Approximate slope of the long MA over a configurable lookback (percentage change).
3. **Apply uptrend filter**:
   - Checks relationships like short MA above medium, medium above long, price above long, and positive long‑MA slope if enabled.
4. **Apply pullback rules**:
   - For each named alert level (e.g. `mild`, `deep`), check:
     - Drawdown below a threshold (e.g. \(-5\%\) or \(-10\%\)).
     - Price below short/medium MA.
     - Z‑score below a threshold (if enabled).
     - Optional volatility‑adjusted drawdown condition.
   - If multiple levels trigger, the highest‑priority level is chosen.
5. **Cooldown & deduplication**:
   - Each `(ticker, level)` pair has a last‑alert timestamp stored in a JSON state file.
   - New alerts are suppressed for that key until the configured cooldown hours have elapsed.

Backtesting uses the same logic on every bar in history, with optional “cooldown in bars” instead of hours.

---

### Configuration (config.yaml)

All important behavior is controlled from `config.yaml`. A sample file is included and matches the shape requested:

```yaml
app:
  polling_interval_minutes: 15
  timezone: "America/New_York"
  log_level: "INFO"
  state_file: "state.json"
  history_period: "2y"
  history_interval: "1d"
  cooldown_hours: 24
  dry_run: true

watchlist:
  tickers:
    - VTV
    - VOO
    - ARKK
    - QQQ
    - IWM

trend:
  short_ma_window: 10
  medium_ma_window: 20
  long_ma_window: 60
  high_lookback_window: 20
  volatility_window: 20

uptrend_filter:
  enabled: true
  require_short_above_medium: false
  require_medium_above_long: true
  require_price_above_long: true
  require_positive_long_slope: false
  long_slope_lookback: 5

alerts:
  levels:
    mild:
      enabled: true
      drawdown_threshold_pct: -0.05
      require_price_below_short_ma: true
      require_price_below_medium_ma: false
      require_zscore_below: null
      require_volatility_adjusted_drawdown: false
      volatility_multiplier: null
      priority: 1
    deep:
      enabled: true
      drawdown_threshold_pct: -0.10
      require_price_below_short_ma: true
      require_price_below_medium_ma: true
      require_zscore_below: -1.5
      require_volatility_adjusted_drawdown: false
      volatility_multiplier: null
      priority: 2
```

… plus the notification, market hours, live alert chart, and backtest sections as in the provided example. You can:

- **Change tickers** under `watchlist.tickers`.
- **Tune MAs and high‑lookback** under `trend`.
- **Enable/disable uptrend conditions** under `uptrend_filter`.
- **Define or add alert levels** under `alerts.levels` without touching code.
- **Configure notification channels** under `notifications`.
- **Restrict scans to market hours** under `market_hours`.
- **Control chart output** under `live_alert_chart` and `backtest`.

---

### Project structure

- `main.py`: CLI entrypoint for live alert engine (single run or scheduled).
- `backtest.py`: CLI entrypoint for backtesting and parameter sweeps.
- `config.yaml`: Strategy, watchlist, notification, and backtest configuration.
- `requirements.txt`: Python dependencies.
- `src/data_service.py`: Market‑data access via `yfinance` and forward returns helpers.
- `src/signal_engine.py`: Indicator computation and alert signal logic (shared by live and backtest).
- `src/notifier.py`: Console, email, Telegram, and webhook notifiers.
- `src/state_store.py`: JSON‑based persistent store for cooldown state.
- `src/scheduler_service.py`: APScheduler wrapper for periodic scans.
- `src/backtest_engine.py`: Backtest and parameter sweep logic.
- `src/charting.py`: Matplotlib chart generation (live alerts and backtests).
- `src/models.py`: Core dataclasses for alert events and config shapes.
- `src/utils.py`: Config loading, logging, timezones, retry helper, JSON helpers.

---

### Installation

```bash
cd /path/to/StockAlert
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -r requirements.txt
```

Make sure you’re running **Python 3.11+**.

---

### Live alerts: how it works

`main.py`:

1. Loads configuration from `config.yaml`.
2. Sets up logging and the JSON `StateStore` for cooldown tracking.
3. Builds a `CompositeNotifier` from `notifications` and `live_alert_chart` config.
4. Runs a single scan over `watchlist.tickers`:
   - Downloads enough history to cover all configured windows.
   - Computes indicators and evaluates the uptrend filter and alert levels.
   - If an alert fires and is not in cooldown:
     - Generates a **live alert chart** using `matplotlib`.
     - Sends notifications via the enabled channels.
     - Updates the JSON cooldown state.
5. If `--once` is not specified, starts an `APScheduler` job that repeats the scan every `polling_interval_minutes`, optionally gated by `market_hours`.

Each live alert includes:

- **Ticker, alert timestamp, and alert level**.
- **Current close**, **short/medium/long MAs**, **recent high**, and **drawdown %**.
- **Z‑score** and **long MA slope** if enabled.
- Which **uptrend conditions** passed.
- Which **pullback conditions** passed.
- A **plain‑English explanation** of why the alert fired.
- Whether this is a **new alert vs. suppressed by cooldown**.
- The **path to the generated chart image**, included / linked in notifications.

---

### Running live mode

- **Single scan (no scheduler)**:

```bash
python main.py --config config.yaml --once
```

- **Continuous polling with scheduler**:

```bash
python main.py --config config.yaml
```

Edit `app.polling_interval_minutes`, `app.cooldown_hours`, `market_hours`, and `notifications` in `config.yaml` to tune behavior.

---

### Backtesting: alert quality evaluation

The backtest is intentionally framed as an **alert quality evaluation framework**, not a full trading PnL engine. It tells you:

- How often alerts fire by level.
- What typical drawdowns look like at the moment of alert.
- Whether alerts tend to be followed by **recovery, stabilization, or continued weakness**, via forward returns.

For each ticker and bar:

1. Download historical data for the configured date range.
2. Compute the same indicators used in live mode.
3. Apply the uptrend filter and pullback alert logic.
4. Apply a cooldown in **bars** (`backtest.cooldown_bars_override`) to avoid overcounting clustered alerts.
5. For each cooled‑down alert date, compute:
   - Forward returns over 5/10/20 trading days.

Outputs include:

- **Per‑ticker indicator dataframe** (`*_signals.csv`):
  - Close, OHLCV, MAs, recent high, drawdown, z‑score, long MA slope.
- **Per‑ticker event table** (`*_alerts.csv`):
  - Date, ticker, alert level, close, recent high, drawdown, short/medium/long MAs, z‑score, forward returns, explanation.
- **Summary table** (`summary_by_ticker.csv`):
  - Alerts per level.
  - Average and median drawdown at alert.
  - Average 5/10/20‑day forward returns.
  - Hit rates (fraction of alerts where forward return > 0).
  - Maximum clustering (max number of alerts in any 30‑day window).
- **All‑events table** (`all_alert_events.csv`), combining all tickers.
- **Charts** for each ticker showing price, MAs, recent high, and alert markers.

---

### Running backtests

Basic backtest using `config.yaml`:

```bash
python backtest.py --config config.yaml
```

Override tickers:

```bash
python backtest.py --config config.yaml --tickers VTV VOO ARKK QQQ IWM
```

Override date range:

```bash
python backtest.py --config config.yaml --start 2020-01-01 --end 2025-01-01
```

Override output directory:

```bash
python backtest.py --config config.yaml --output-dir backtest_results
```

All outputs (CSVs and charts) will be saved in the configured `backtest.output_dir`.

---

### Backtest parameter sweeps

You can enable a simple parameter sweep in `config.yaml` under `backtest.parameter_sweep`:

```yaml
backtest:
  parameter_sweep:
    enabled: false
    short_ma_window_values: [5, 10, 15]
    medium_ma_window_values: [20, 30]
    long_ma_window_values: [60, 100]
    high_lookback_window_values: [20, 30, 60]
    drawdown_threshold_values: [-0.03, -0.05, -0.08, -0.10]
    zscore_threshold_values: [-1.0, -1.5, -2.0]
    max_combinations: 100
    ranking_metric: "avg_forward_return_10d"
```

To run a sweep:

```bash
python backtest.py --config config.yaml --run-sweep
```

The sweep:

- Iterates over combinations of selected MA windows and thresholds.
- Runs a full backtest per combination.
- Computes a **score** for each combination based on `ranking_metric` (typically some average forward return column).
- Writes `parameter_sweep_ranking.csv` in the backtest output directory.

This is intentionally kept simple and readable, and you can customize the ranking metric later (e.g. alert frequency per year, hit rate, or a custom composite score).

---

### Capital deployment backtest (buy-on-dip)

A separate **capital-deployment** backtest evaluates a long-only, staged buy-on-dip framework on VOO (or another ticker). It is not a short-term trading strategy: it assumes you rarely sell, have cash available, and deploy fixed dollar amounts when specific deep-pullback signals fire.

**Signals (configurable in code):**

- **Signal A**: z-score (20d) ≤ -2, drawdown from 60d high ≤ -8%, and medium MA (20) > long MA (120). Deploy **$10,000** per emission.
- **Signal B**: Drawdown from 120d high ≤ -15%. Deploy **$50,000** per emission.

If both fire on the same day, both amounts are deployed that day ($60,000 total). Each signal type has its own **cooldown** (default 20 trading bars) so the same signal does not emit again until the cooldown has passed. Cooldowns are independent (A does not block B).

**Data and scope:**

- Uses **adjusted close** from Yahoo Finance.
- Runs over multiple start dates by default: 2015-01-01, 2018-01-01, 2020-01-01, 2025-01-01 (end date = latest).
- For each start date, the engine builds a trade log (date, signal type, close, dollars invested, shares, cumulative dollars/shares), computes capital required (total invested, max 3‑month and 12‑month deployment), and mark-to-market PnL and return using the latest close.

**Outputs (in `capital_backtest_results/`):**

- **trade_log_2015.csv**, **trade_log_2018.csv**, **trade_log_2020.csv**, **trade_log_2025.csv** — per start date.
- **summary_by_start_date.csv** — one row per start date: signal counts, total invested, final value, PnL, return %, max 3m/12m deployment.
- **signal_summary.csv** — same metrics in a compact form.
- **monthly_capital_usage.csv** — deployment by month.
- **forward_return_summary.csv** — average forward returns (1m, 3m, 6m, 12m, to latest) by signal type and start date.
- **charts/** — VOO price with Signal A/B markers, cumulative capital deployed, portfolio value vs invested, portfolio underwater (drawdown from peak).

**Run:**

```bash
python backtest_capital_deployment.py
```

Optional flags:

- `--ticker VOO` — ticker (default VOO).
- `--cooldown 20` — cooldown in trading bars (default 20).
- `--start 2015-01-01` — run only this start date.
- `--output-dir capital_backtest_results` — output directory.

The script prints a summary table (start_date, signal_a_count, signal_b_count, total_invested, final_value, pnl_dollars, return_%), latest close used, and short interpretation (how often each signal fired, capital required, and that crises can cluster Signal B and require large dry powder).

---

### Live VOO dip alert (email + SMS)

When **live_alert** is enabled in `config.yaml`, the app runs in **VOO-only** mode: it evaluates only VOO for **Signal A** and **Signal B** (same definitions as the capital backtest) and sends notifications via **email** and **SMS (Twilio)** when either signal fires.

**Signals**

- **Signal A**: zscore_20 ≤ -2, drawdown_60 ≤ -8%, medium_ma_20 > long_ma_120 → suggest **$5,000** deployment.
- **Signal B**: drawdown_120 ≤ -15% → suggest **$30,000** deployment.
- Independent **cooldown** per signal (default 20 trading bars). If both fire on the same day, the alert shows total **$35,000** and both triggers.

**Config**

- **live_alert**: `enabled`, `ticker` (VOO), `cooldown_bars`, `signal_a_deployment` (5000), `signal_b_deployment` (30000).
- **notifications.email**: `to_emails` (list), SMTP settings. Prefer env **`EMAIL_USERNAME`** / **`EMAIL_PASSWORD`** (used before `config.yaml`); you can still set `username` / `password` in the file for local use if env vars are unset.
- **notifications.sms**: Twilio `account_sid`, `auth_token`, `from_number`, `to_numbers`. Use env `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` to avoid hardcoding secrets.
- **reference_assets**: optional labels and tickers for Gold (GLD), Crude (USO), Bitcoin (BTC-USD) for 60d/120d context in the email.

**Dry-run**

- Set `app.dry_run: true` (default) to **test without sending**: the app still fetches data, evaluates signals, and generates the chart, but only **prints** the email subject/body and SMS body; no actual email or SMS is sent.
- Set `app.dry_run: false` when you want real notifications.

**Run**

With **live_alert.enabled: true**, the script is **cron-friendly**: it runs **one** evaluation and exits (no internal scheduler).

```bash
python main.py --config config.yaml
```

The script **prefers** the **3:00 PM Eastern** intraday price when available. If you run it **after** 3:00 PM ET (e.g. 3:07 PM or 5:00 PM), it uses the **latest available intraday price from today** instead of failing. If there is no intraday data for today (e.g. after market close or on a holiday), it falls back to the **latest daily close**. **Exact 3:00 PM execution is not required**—run once per day at any time during or after market hours and the script will use the best available price.

- **Test mode (no signals, no state):** `python main.py --test-alert` — sends a test email and SMS and exits.
- **Dry-run:** Set `app.dry_run: true` in config to evaluate signals and log messages without sending.

**Cron (daily, weekdays)**

Run once per day on weekdays. You can schedule at 3:00 PM ET or any time after (e.g. 3:05 PM or 4:00 PM); the script will use the 3:00 PM bar if present, otherwise the latest intraday price from that day. Replace `FULL_PATH_TO_PROJECT` and the Python path if needed:

```cron
0 15 * * 1-5 cd /FULL_PATH_TO_PROJECT && /usr/bin/python3 main.py --config config.yaml >> alert.log 2>&1
```

Example with a specific path:

```cron
0 15 * * 1-5 cd /Users/you/StockAlert && /usr/bin/python3 main.py --config config.yaml >> alert.log 2>&1
```

Use the path returned by `which python3` if you use a venv, and point `cd` to your project root so `main.py` and `config.yaml` are found. On weekends and market holidays, when no intraday data exists, the script uses the latest daily close if available, or skips evaluation and logs accordingly.

### GitHub Actions Setup

1. **Secrets** — In the repository: **Settings** → **Secrets and variables** → **Actions** → **New repository secret**. Add **`EMAIL_USERNAME`** (Gmail address) and **`EMAIL_PASSWORD`** (Gmail app password or SMTP secret). The workflow [`.github/workflows/voo-alert.yml`](.github/workflows/voo-alert.yml) injects them as environment variables for the job; do not commit real passwords in `config.yaml` (use `password: ""` and rely on secrets in CI).
2. **Manual run** — **Actions** → **VOO Alert Daily Run** → **Run workflow** → choose the branch (usually `main`) → **Run workflow**. This uses the same steps and secrets as the scheduled job.
3. **Schedule and UTC** — The workflow cron is **`0 19 * * 1-5`** (commented in YAML as ~3:00 PM Eastern during DST). **GitHub’s `schedule` always uses UTC**, not Eastern Time. Adjust the cron if you need a different wall-clock time (e.g. after the US switches to standard time).

### GitHub Actions (scheduled VOO alerts)

The workflow runs **`python main.py --config config.yaml`** on **ubuntu-latest** with **Python 3.11**, installing dependencies from `requirements.txt`.

**Schedule (UTC)**

- GitHub Actions `schedule` cron runs in **UTC**, not Eastern Time. The workflow uses `0 19 * * 1-5` (weekdays at 19:00 UTC), which is approximately **3:00 PM Eastern during US daylight saving time (EDT)**. After the switch to standard time (EST), 3:00 PM ET is **20:00 UTC** — you may need to change the cron to `0 20 * * 1-5` for the same local wall time.

**Secrets (do not commit credentials)**

SMTP login is resolved with **`os.getenv("EMAIL_USERNAME", config username)`** and **`os.getenv("EMAIL_PASSWORD", config password)`** in the email notifier: if the environment variables are set (as in Actions), they are used; otherwise values come from **`notifications.email`** in `config.yaml` (for local runs).

**Manual run**

- Use **Actions** → **VOO Alert Daily Run** → **Run workflow** (requires `workflow_dispatch` in the YAML). Pick the default branch and confirm.

**Ephemeral runners**

- Each workflow run uses a **fresh virtual machine**. Generated artifacts such as **charts** or ad hoc logs under the workspace **do not persist** unless you upload them (e.g. artifacts). **`data/signal_state.json`** is an exception: see **Signal state persistence** below.

### Signal state persistence

- **`data/signal_state.json`** is checked into the repository. It holds **Signal B** engine fields (`last_signal_b_price`, `last_crossed_bucket`, `last_signal_b_date`) and **`last_signal_a_date`** (updated when Signal A or B evaluates as triggered for that run).
- The workflow **pulls** the latest commit before running the script, then **commits and pushes** `data/signal_state.json` after each run (if it changed). That keeps **bucket and spacing state** aligned across scheduled runs on GitHub Actions.
- The commit step uses `|| echo "No changes to commit"` so an unchanged file does not fail the job.

**Other local state on CI**

- **`app.state_file`** (default **`state.json`**) still **does not persist** across GitHub Actions runs unless you add your own sync. It is used for watchlist cooldown / same-day dedup keys separate from `signal_state.json`.

**Output**

- Email: subject like `[VOO Alert] Signal A triggered - Deploy $5,000`, structured body (trigger summary, why it triggered, VOO stats, reference market context, suggested deployment), chart attached.
- SMS: short summary and “Check email for full details.”
- Chart saved under `live_alert_chart.output_dir` (e.g. `live_alert_charts/VOO_dip_alert_YYYYMMDD.png`).

**Heartbeat mode (testing scheduler and email)**

To verify that the scheduler and email delivery are working, you can enable an optional **heartbeat email**. When `heartbeat.enabled` is `true` and `heartbeat.send_when_no_signal` is `true`, the script sends a heartbeat email every time it runs and **no** signal triggers. The email includes a timestamp, ticker, price used, and current metrics (zscore_20, drawdowns, MAs), and states that no signal was triggered. If a signal triggers, only the normal signal alert email is sent (no heartbeat on that run). Heartbeat is **email only** (no SMS). After you have confirmed the system is working, set `heartbeat.enabled: false` in config to send only real alerts.

**Credentials**

- Do **not** hardcode passwords or Twilio tokens in the repo. For email, set **`EMAIL_USERNAME`** and **`EMAIL_PASSWORD`** (or leave them in `config.yaml` for local-only use). For Twilio, use env **`TWILIO_ACCOUNT_SID`**, **`TWILIO_AUTH_TOKEN`**, **`TWILIO_FROM_NUMBER`**, or a secrets manager.

---

### Interpreting backtest outputs (small synthetic example)

Suppose the backtest for `VOO` produces a few `deep` alerts with the following simplified event table:

| date       | ticker | alert_level | close | recent_high | drawdown_pct | fwd_ret_5d | fwd_ret_10d | fwd_ret_20d |
|------------|--------|-------------|-------|-------------|--------------|------------|-------------|-------------|
| 2020-03-16 | VOO    | deep        | 210   | 250         | -0.16        | 0.08       | 0.12        | 0.20        |
| 2022-06-13 | VOO    | deep        | 330   | 400         | -0.18        | -0.02      | 0.03        | 0.07        |

You might interpret this as:

- Alerts tend to fire after **double‑digit drawdowns** from recent highs.
- In these examples, **forward returns 20 days out are positive**, suggesting these pullbacks often lead to at least partial recoveries.
- If many alerts show negative 5‑day returns but positive 20‑day returns, the alerts may identify **ongoing volatility** rather than exact bottoms.

You can adjust MA windows, drawdown thresholds, or z‑score limits and re‑run the backtest / sweep to compare alert quality.

---

### Configuring notifications and chart outputs

- **Console**: Enable/disable via `notifications.console.enabled`.
- **Email**:
  - Configure SMTP host/port, username/password (or env `EMAIL_USERNAME`/`EMAIL_PASSWORD`, which override config), from email.
  - Use `to_email` (single) or `to_emails` (list) for recipients. For live VOO dip alerts, `to_emails` is used.
  - Enable via `notifications.email.enabled`. Charts are attached where possible if `live_alert_chart.attach_chart_to_email_if_possible` is `true`.
- **SMS (Twilio)** (for VOO dip alerts only):
  - Set `notifications.sms.enabled`, `account_sid`, `auth_token`, `from_number`, `to_numbers`. Or use env `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`.
  - If Twilio is not configured, the app logs that SMS is skipped and continues with email.
- **Telegram**:
  - Set `bot_token` and `chat_id`.
  - Enable via `notifications.telegram.enabled`.
  - Optionally include chart path in message via `live_alert_chart.send_chart_url_or_path_for_telegram_and_webhook`.
- **Webhook**:
  - Set `url` and optional `headers`.
  - Payload includes all key alert fields and chart path.

Live alert chart behavior is governed by `live_alert_chart.*` options (lookback days, which series to show, output directory, etc.).

Backtest charts are controlled via `backtest.generate_charts`, `backtest.include_moving_averages_on_chart`, and `backtest.include_recent_high_on_chart`.

---

### Example live alert output (console)

An example log line from the console notifier might look like:

```text
2025-01-15 15:30:00 [INFO] etf_pullback_alert.notifier - ALERT: VOO triggered a deep pullback alert on 2025-01-15 with close 390.25, recent high 430.10, drawdown -9.3%. Uptrend filter passed based on: medium_above_long, price_above_long. Pullback conditions satisfied: drawdown_below_threshold, price_below_short_ma, price_below_medium_ma, zscore_below. Z-score vs medium MA: -1.85. Long MA slope over lookback: 2.10% change.
```

The corresponding email / Telegram / webhook outputs contain the same explanation plus the path to the generated chart.

---

### Example backtest outputs

After running:

```bash
python backtest.py --config config.yaml --tickers VTV VOO ARKK QQQ IWM
```

You should see, under `backtest_results/`:

- `VTV_signals.csv`, `VOO_signals.csv`, … – full indicator tables.
- `VTV_alerts.csv`, `VOO_alerts.csv`, … – event tables with forward returns.
- `summary_by_ticker.csv` – per‑ticker summary statistics.
- `all_alert_events.csv` – combined event table.
- `*_backtest.png` – one chart per ticker with price, MAs, recent high, and alert markers.

---

### Architecture and extension points

- **Signal engine (`src/signal_engine.py`)**:
  - Single source of truth for indicator computation and alert logic.
  - Used both by live scanning (`latest_alert_for_ticker`) and backtests (`historical_alerts_for_ticker`).
  - **Extension point**: add new indicators, uptrend rules, or alert conditions driven by config.
- **Backtest engine (`src/backtest_engine.py`)**:
  - Wraps the signal engine to run over historical data with cooldown logic.
  - Computes forward returns and summary statistics.
  - **Extension point**: add richer metrics, trading rules, or portfolio simulation.
- **Notification layer (`src/notifier.py`)**:
  - Small, composable notifiers for console, email, Telegram, and webhooks.
  - **Extension point**: add Slack, SMS, or other channels without touching core logic.
- **Charting (`src/charting.py`)**:
  - All matplotlib logic isolated here.
  - **Extension point**: richer styling, dashboard integration, or alternative backends.
- **Config and CLI (`config.yaml`, `main.py`, `backtest.py`)**:
  - Glue the system together with clear, config‑driven behavior.
  - **Extension point**: add new CLI commands/flags or integrate into a web UI.

This should give you a solid, honest alert‑focused framework that you can evolve into a more complete trading system or visualization dashboard over time.

