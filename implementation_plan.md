# 🛡️ Implementation Plan v3.7 (FINAL): AegisCent v1.3 — AI Trading Agent

> **Sistem Perdagangan Kuantuangan Kuantitatif Otomatis XAU/USD M15**  
> Dokumen ini merupakan PRD & Implementation Plan **final** untuk mewujudkan proyek AegisCent v1.3 secara matang, stabil, dan siap produksi.  
> **Total Celah Tertangani: 36** (20 tersembunyi kritis + 7 reguler + 3 infrastruktur + 6 optimasi mikro)

---

## 1. Ringkasan Eksekutif

AegisCent v1.3 adalah bot trading otomatis penuh (fully autonomous) yang mengintegrasikan ML berbasis XGBoost Classifier dengan MetaTrader 5 via Python. Sistem ini dirancang untuk menghadapi volatilitas emas (XAU/USD) pada timeframe M15 dengan modal mikro mulai dari $10 (1.000 USC).

### Target Utama
- Implementasi 4 modul inti + 1 modul notifikasi (Data Engine, Brain Model, Risk Guard, Telemetry, Notifier)
- Orkestrator loop utama dengan 5 lapis proteksi (Double-Entry, Connection Guard, Drawdown Amnesia Guard, Trading Hours, Dry Run)
- Pipeline retraining model XGBoost (`train.py`) dengan temporal split — anti look-ahead leakage
- Deployment siap produksi di VPS Windows dengan watchdog self-healing
- Notifikasi Telegram wajib dengan anti rate-limit state flag

### Keputusan Teknis Final

| Parameter | Keputusan | Alasan |
|---|---|---|
| **Python Version** | **3.11** | Performa signifikan, semua dependensi stabil di Windows |
| **Telegram Notifikasi** | **Wajib** + state flag anti rate-limit | Monitoring kritis VPS pasif, deduplicate alert per status change |
| **Simbol Broker** | **Dinamis via `config.yaml`** | Agnostik broker — tidak di-hardcode di modul manapun |
| **Akun Awal** | **Demo 14 hari** → Real Cent | Validasi FOK/IOC, spread widening, **`contract_size` presisi** |
| **VPS Spec** | **Win Server 2019/2022, 2 vCPU, 4GB RAM** | MT5 butuh Windows DLL native. Lokasi: London/Frankfurt/Singapore |
| **Model Pipeline** | **`train.py` wajib** — Temporal Split | Retrain 30 hari, cegah concept drift & look-ahead leakage |
| **Feature Naming** | **Column renaming di `data_engine.py`** | Isolasi perubahan parameter indikator dari skema ML |

---

## 2. Arsitektur Sistem

```mermaid
graph TB
    subgraph Orchestrator["🎯 main.py — Orkestrator"]
        LOOP["Main Loop<br/>60s interval"]
        CONN["Connection Health<br/>Guard"]
        AMNESIA["Drawdown Amnesia<br/>Guard"]
        CB["Circuit Breaker<br/>Check"]
        HOURS["Trading Hours<br/>Filter"]
        CANDLE["Candle Time<br/>Guard"]
    end

    subgraph ModA["📊 Modul A — Data Engine"]
        MT5_DATA["MT5 OHLCV<br/>copy_rates_from_pos"]
        FEAT["Feature Engineering<br/>EMA, MACD, ATR, ADX, RSI"]
        RENAME["Column Renaming<br/>→ Standar Schema"]
        TRUNC["Unclosed Bar<br/>Truncation"]
    end

    subgraph ModB["🧠 Modul B — Brain Model"]
        SCHEMA["Feature Schema<br/>Validation"]
        XGB["XGBoost Classifier<br/>xgb_xauusd.pkl"]
        FILTER["Triple Filter<br/>ADX + RSI + Volume"]
        CONF["Confidence<br/>Threshold ≥ 0.75"]
    end

    subgraph ModC["🛡️ Modul C — Risk Guard"]
        LOT["Dynamic Lot Sizing<br/>+ Floor Rounding"]
        EXEC["Order Execution<br/>+ Re-Quote Safe Retry"]
        SLP["SL+ Management<br/>BE + Trailing Stop"]
    end

    subgraph ModD["📡 Modul D — Telemetry"]
        NEWS["JBlanked API<br/>timeout=3s strict"]
        CACHE["Local JSON Cache<br/>Instant Fallback"]
        EPOCH["Epoch-Based<br/>Time Normalization"]
        BLACKOUT["News Blackout<br/>Window"]
        DD["Daily Drawdown<br/>Monitor"]
    end

    subgraph ModE["📲 Modul E — Notifier"]
        TG["Telegram Bot<br/>State Flag Dedup"]
    end

    subgraph Training["🔬 Offline Training"]
        TRAIN["train.py<br/>Temporal Split"]
    end

    LOOP --> CONN
    CONN --> AMNESIA
    AMNESIA --> CB
    CB --> HOURS
    HOURS --> SL_PLUS2["SL+ Monitor"]
    SL_PLUS2 --> CANDLE
    CANDLE --> ModA
    FEAT --> RENAME
    RENAME --> SCHEMA
    SCHEMA --> XGB
    XGB --> FILTER
    FILTER --> ModC
    NEWS --> CACHE
    CANDLE --> EPOCH
    EPOCH --> BLACKOUT

    CB -.->|"Circuit Breaker"| TG
    EXEC -.->|"Order Executed"| TG
    DD -.->|"Drawdown Alert"| TG
    CONN -.->|"Status Change Only"| TG
    
    TRAIN -.->|"Export .pkl"| XGB
```

---

## 3. Analisis Celah (Gap Analysis) & Solusi

### 3.1 Celah Tersembunyi Kritis — Batch 2 (v3.0 BARU)

> [!CAUTION]
> Keempat celah baru ini ditemukan melalui analisis mendalam terhadap skenario edge-case produksi. Masing-masing bisa menyebabkan kerugian finansial langsung tanpa menghasilkan error yang terlihat di log.

#### ⚠️ H5: Bug Amnesia Ekuitas Harian (State Reset Vulnerability)

| Aspek | Detail |
|---|---|
| **Masalah** | Jika `main.py` crash/restart oleh watchdog di tengah hari (misal 14:00), fungsi `dapatkan_equity_awal_harian()` langsung menulis ekuitas saat itu ke `daily_start_equity.txt`. Data ekuitas pagi hari **terhapus**. Baseline drawdown reset ke nol. Bot tidak sadar sudah merugi 10% sebelum crash → bisa menembus batas 15% total |
| **Risiko** | **Circuit Breaker BYPASS total** — bot terus trading melebihi batas drawdown harian |
| **Dampak** | Kerugian ekuitas melebihi 15% tanpa trigger shutdown otomatis |
| **Solusi** | Cek **file modification date** sebelum overwrite: |

```python
import os
from datetime import datetime, timezone

def dapatkan_equity_awal_harian(equity_sekarang):
    """
    AMNESIA GUARD: Jangan timpa file jika sudah ditulis hari ini.
    Mencegah reset baseline drawdown saat mid-day restart.
    """
    path_file = os.path.join("logs", "daily_start_equity.txt")
    hari_ini = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    
    if os.path.exists(path_file):
        # CEK TANGGAL MODIFIKASI FILE (bukan isi file)
        file_mtime = os.path.getmtime(path_file)
        file_date = datetime.fromtimestamp(file_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
        
        if file_date == hari_ini:
            # File sudah ditulis hari ini — BACA saja, jangan timpa
            with open(path_file, "r") as f:
                baris = f.read().strip().split(",")
                if len(baris) == 2:
                    logger.debug(f"[AMNESIA GUARD] Menggunakan ekuitas awal dari file: {baris[1]}")
                    return float(baris[1])
    
    # Hari baru atau file tidak ada — tulis baru
    with open(path_file, "w") as f:
        f.write(f"{hari_ini},{equity_sekarang}")
    logger.info(f"Ekuitas awal hari baru ({hari_ini}) dicatat: {equity_sekarang:.2f} USC")
    return equity_sekarang
```

> [!WARNING]
> Kode asli di Project.md membandingkan tanggal dari **isi file** (`baris[0] == hari_ini`), bukan dari **file modification time**. Jika konten file korup (partial write saat crash), perbandingan gagal → baseline terhapus. Solusi ini menggunakan `os.path.getmtime()` sebagai source of truth yang lebih andal.

---

#### ⚠️ H6: Desinkronisasi Config vs Feature Names (Dynamic Parameter Drift)

| Aspek | Detail |
|---|---|
| **Masalah** | `FEATURE_COLUMNS` di `brain_model.py` berisi string hardcoded `['ema50', 'ema200', ...]`. Jika user mengubah parameter indikator di `config.yaml` (misal EMA 50 → EMA 20), `pandas_ta` akan menghasilkan kolom `EMA_20` bukan `ema50`. Feature schema validation langsung `raise ValueError` → **bot berhenti total** |
| **Risiko** | Bot mati total setelah perubahan parameter yang terlihat sepele |
| **Dampak** | Downtime operasional — tidak bisa trading sampai dev memperbaiki kode |
| **Solusi** | Column renaming di `data_engine.py` — isolasi perubahan parameter dari skema ML: |

```python
# Di data_engine.py — setelah kalkulasi indikator
# Selalu rename ke format standar yang diharapkan brain_model.py

def _rename_kolom_standar(df, config):
    """
    Normalisasi nama kolom indikator ke format standar.
    Ini mengisolasi perubahan parameter di config.yaml dari skema model ML.
    """
    ema_fast = config['indicators']['ema_fast_period']   # misal: 50 atau 20
    ema_slow = config['indicators']['ema_slow_period']   # misal: 200 atau 100
    
    # pandas_ta menghasilkan: EMA_{period} — kita rename ke standar
    # Tapi karena kita pakai ta.ema() langsung, hasilnya sudah di-assign manual:
    # df['ema50'] = ta.ema(df['close'], length=ema_fast)
    # Jadi SELALU assign ke nama kolom 'ema50' dan 'ema200' 
    # terlepas dari nilai period sebenarnya.
    
    # Kunci: nama kolom = PERAN, bukan nilai parameter
    # ema50  → "EMA cepat"  (bisa period 20, 50, atau 34)
    # ema200 → "EMA lambat" (bisa period 100, 200, atau 144)
    return df

# Contoh implementasi di dapatkan_dan_proses_data():
ema_fast = config.get('indicators', {}).get('ema_fast_period', 50)
ema_slow = config.get('indicators', {}).get('ema_slow_period', 200)

df['ema50'] = ta.ema(df['close'], length=ema_fast)    # Nama kolom TETAP 'ema50'
df['ema200'] = ta.ema(df['close'], length=ema_slow)   # Nama kolom TETAP 'ema200'
```

> [!IMPORTANT]
> Prinsip desain: **nama kolom merepresentasikan PERAN fungsional** (fast EMA, slow EMA), bukan nilai parameter literal. Ini memungkinkan tuning parameter di `config.yaml` tanpa menyentuh skema model ML.

---

#### 🛑 H7: Synchronous API Blocking (Main Loop Stall)

| Aspek | Detail |
|---|---|
| **Masalah** | `requests.get()` ke JBlanked API bisa hang 30+ detik jika server mengalami masalah jaringan. Exponential backoff loop di main thread akan memblokir seluruh loop 60 detik. Bot terlambat membaca candle M15 close → sinyal terlewat |
| **Risiko** | Missed trading signals, SL+ monitoring terlambat |
| **Dampak** | Kehilangan peluang trading yang valid |
| **Solusi** | Timeout 3 detik ketat + **instant fallback** ke local cache tanpa backoff di main loop: |

```python
# Di telemetry.py — BUKAN di main loop
def dapatkan_jadwal_berita_aman():
    """
    Timeout 3 detik ketat. Jika gagal → langsung pakai cache lokal.
    TIDAK ADA backoff/retry di dalam fungsi ini (non-blocking).
    """
    cache_path = os.path.join("logs", "news_cache.json")
    
    try:
        respon = requests.get(API_URL, timeout=3)  # STRICT 3 detik
        if respon.status_code == 200:
            kalender = respon.json()
            berita_usd = [e for e in kalender 
                         if e.get('currency') == 'USD' and e.get('impact') == 'High']
            # Simpan ke cache lokal untuk fallback
            with open(cache_path, 'w') as f:
                json.dump(berita_usd, f)
            logger.info(f"News calendar updated: {len(berita_usd)} USD High events cached.")
            return berita_usd
    except (requests.Timeout, requests.ConnectionError, requests.RequestException) as e:
        logger.warning(f"News API timeout/error: {e}. Menggunakan cache lokal.")
    
    # INSTANT FALLBACK ke cache lokal
    if os.path.exists(cache_path):
        with open(cache_path, 'r') as f:
            cached = json.load(f)
        logger.info(f"Menggunakan {len(cached)} events dari cache lokal.")
        return cached
    
    return None  # Safety default: is_in_news_blackout() return True jika None
```

> [!WARNING]
> Exponential backoff **hanya boleh** dilakukan pada **background refresh thread/timer**, BUKAN di dalam main trading loop. Main loop harus tetap responsif ≤ 3 detik untuk setiap external call.

---

#### 📉 H8: Re-Quote Stale Price pada Retry (Volatility Rejection Loop)

| Aspek | Detail |
|---|---|
| **Masalah** | Saat volatilitas tinggi, retry logic mengirim ulang order dengan harga lama. Harga sudah bergeser melampaui `deviation` → order ditolak berulang kali. 2 retry sia-sia |
| **Risiko** | Sinyal valid gagal dieksekusi pada momen krusial (mis. saat NFP) |
| **Solusi** | Re-fetch `symbol_info_tick()` sebelum SETIAP retry attempt: |

```python
# Di risk_guard.py — execute_order()
for attempt in range(1, max_retries + 1):
    # RE-FETCH harga terbaru SEBELUM setiap percobaan
    fresh_tick = mt5.symbol_info_tick(symbol)
    if fresh_tick is None:
        logger.error("[EXECUTION] Gagal mendapatkan tick terbaru.")
        break
    
    request["price"] = fresh_tick.ask if order_type == mt5.ORDER_TYPE_BUY else fresh_tick.bid
    
    logger.info(f"[EXECUTION] Mengirim order {symbol} | Lot: {lot} | "
                f"Price: {request['price']} (Percobaan {attempt}/{max_retries})")
    result = mt5.order_send(request)
    
    if result.retcode == mt5.TRADE_RETCODE_DONE:
        # Log slippage
        slippage = abs(result.price - request["price"])
        logger.info(f"[ORDER SUCCESS] Tiket #{result.order} | "
                    f"Price: {result.price} | Slippage: {slippage:.2f}")
        return True
    else:
        logger.warning(f"[RETRY {attempt}] Gagal: {result.comment} ({result.retcode})")
        if result.retcode not in [mt5.TRADE_RETCODE_REQUOTE, 
                                   mt5.TRADE_RETCODE_PRICE_OFF,
                                   mt5.TRADE_RETCODE_CONNECTION]:
            break  # Non-retryable error
        time.sleep(1)  # Cooldown singkat sebelum retry
```

> [!NOTE]
> Kode asli di Project.md sudah melakukan re-fetch tick pada blok `if result.retcode in [REQUOTE, ...]`, tetapi hanya untuk kasus tertentu. Solusi v3 melakukan re-fetch di **awal setiap attempt** secara universal — lebih defensif dan mencakup semua skenario.

---

#### ⚠️ H9: Candle Amnesia — Duplikat Trade Setelah Crash Restart (v3.2 BARU)

| Aspek | Detail |
|---|---|
| **Masalah** | `last_processed_candle_time` disimpan di **RAM saja**. Saat crash + watchdog restart di 14:05, variabel reset ke `None`. Jika posisi dari lilin 14:00 sudah ter-SL dalam 3 menit, `positions_get()` return kosong. Bot menganggap lilin 14:00 belum diproses → **duplikat trade pada lilin yang sama** |
| **Risiko** | Double entry pada lilin yang sama — melanggar aturan max_positions dan melipatgandakan eksposur risiko |
| **Dampak** | 2x risiko yang direncanakan pada satu candle, berpotensi menembus batas drawdown |
| **Solusi** | Persist `last_processed_candle_time` ke file lokal, baca saat init: |

```python
import os

# Membaca instance_name dari args/env untuk mencegah tabrakan multi-instance
CANDLE_STATE_FILE = os.path.join("logs", f"last_candle_{instance_name}.txt")

def simpan_candle_state(candle_epoch):
    """Persist candle timestamp ke disk untuk survive crash/restart."""
    try:
        with open(CANDLE_STATE_FILE, "w") as f:
            f.write(str(candle_epoch))
    except Exception as e:
        logger.warning(f"[H9] Gagal simpan candle state: {e}")

def muat_candle_state():
    """Baca candle timestamp terakhir dari disk saat init."""
    if os.path.exists(CANDLE_STATE_FILE):
        try:
            with open(CANDLE_STATE_FILE, "r") as f:
                return int(f.read().strip())
        except (ValueError, Exception) as e:
            logger.warning(f"[H9] Gagal baca candle state: {e}")
    return None

# Di main():
last_processed_candle_time = muat_candle_state()  # Survive restart

# Setelah proses candle baru:
last_processed_candle_time = current_candle_time
simpan_candle_state(current_candle_time)  # Persist ke disk
```

> [!WARNING]
> Tanpa fix ini, **setiap crash + restart pada pertengahan candle M15 berpotensi menghasilkan duplikat trade**. Ini adalah celah logika yang sangat sulit dideteksi karena hanya muncul pada skenario crash → restart → posisi sudah tertutup → lilin masih sama.

---

#### ⚠️ H10: Kebocoran Filter Spread pada Loop Retry (Modul C)

| Aspek | Detail |
|---|---|
| **Masalah** | Di dalam `risk_guard.py`, bot memeriksa `max_spread` sebelum eksekusi pertama. Jika order pertama ditolak karena re-quote, bot masuk ke loop retry (2 kali) dan mengambil tick baru. Namun, di dalam loop retry tersebut, bot tidak memeriksa kembali batasan spread. Jika spread melebar ekstrem saat jeda 1 detik (cooldown), bot akan tetap mengirimkan order. |
| **Risiko** | Eksekusi transaksi dengan spread sangat lebar (slippage ekstrem) yang merugikan akun modal mikro. |
| **Dampak** | Kerugian finansial tidak terduga akibat spread widening (terutama saat rilis berita). |
| **Solusi** | Hitung spread instan di setiap iterasi loop retry, batalkan retry attempt jika melebihi batas spread: |

```python
# Di risk_guard.py — execute_order() retry loop
for attempt in range(1, max_retries + 1):
    fresh_tick = mt5.symbol_info_tick(symbol)
    if fresh_tick is None:
        logger.error("[EXECUTION] Gagal mendapatkan tick terbaru.")
        break
        
    # VALIDASI ULANG SPREAD SEBELUM RETRY
    # max_spread di config.yaml wajib ditulis dalam nilai riil (misal 3.0 USD), bukan integer pips (30 atau 300)
    current_spread_val = fresh_tick.ask - fresh_tick.bid
    if current_spread_val > config['risk']['max_spread']:
        logger.warning(f"[SPREAD FILTER - RETRY] Retry {attempt} dibatalkan. Spread melebar: {current_spread_val:.2f} > {config['risk']['max_spread']:.2f}")
        break
```

---

#### ⚠️ H11: Sifat Sinkron (Synchronous Blocking) Telegram Notifier (Modul E)

| Aspek | Detail |
|---|---|
| **Masalah** | Fungsi `TelegramNotifier.send()` menggunakan `requests.post(..., timeout=5)`. requests Python bersifat sinkron (blocking). Jika server Telegram melambat atau koneksi VPS terganggu selama 4 detik, loop utama trading 60 detik akan ikut membeku selama 4 detik, menunda pembacaan candle closure dan aksi trailing/BE. |
| **Risiko** | Latensi pembacaan candle dan trailing stop terhambat, melompati candle closure M15. |
| **Dampak** | Keterlambatan eksekusi sinyal trading atau penyesuaian pengaman risiko. |
| **Solusi** | Jalankan pengiriman HTTP Telegram di dalam background thread agar non-blocking total menggunakan `threading`: |

```python
import threading

def send(self, message, silent=False):
    """Jalankan pengiriman di background thread agar non-blocking total."""
    if not self.enabled:
        return
    
    def _execute_send():
        try:
            requests.post(self.api_url, json={
                "chat_id": self.chat_id,
                "text": f"🛡️ AegisCent v1.3\n\n{message}",
                "parse_mode": "HTML",
                "disable_notification": silent
            }, timeout=5)
        except Exception as e:
            logger.warning(f"Telegram send failed (non-fatal): {e}")

    threading.Thread(target=_execute_send, daemon=True).start()
```

---

#### ⚠️ H12: Potensi Konflik Multi-Terminal MT5 di VPS

| Aspek | Detail |
|---|---|
| **Masalah** | Jika VPS menjalankan lebih dari satu terminal MT5 (misal untuk akun demo dan real, atau bot lain), `mt5.initialize()` tanpa argumen path spesifik akan secara acak terhubung ke terminal pertama yang ditemukannya atau terminal default. |
| **Risiko** | Python mengeksekusi order pada akun atau broker yang salah. |
| **Dampak** | Kesalahan transaksi fatal, melanggar batas risiko, atau kegagalan total. |
| **Solusi** | Sediakan parameter `path` dan `server` opsional di `config.yaml` dan teruskan ke `mt5.initialize()`: |

```python
# Di main.py / config.yaml
# config.yaml:
# mt5:
#   terminal_path: "C:\\Program Files\\MetaTrader 5\\terminal64.exe"
#   server: "Broker-Server"

def hubungkan_mt5(symbol, path=None, login=None, password=None, server=None):
    init_params = {}
    if path: init_params["path"] = path
    if login: init_params["login"] = int(login)
    if password: init_params["password"] = password
    if server: init_params["server"] = server
    
    if not mt5.initialize(**init_params):
        logger.error(f"Inisialisasi MT5 GAGAL: {mt5.last_error()}")
        return False
```

---

#### ⚠️ H13: Kerentanan Hang / Freezing Terminal MT5 (Windows Process Lock)

| Aspek | Detail |
|---|---|
| **Masalah** | Terminal MT5 GUI terkadang membeku (hang) atau mengalami status "Not Responding" di VPS karena konsumsi resource atau kendala grafis. Dalam status ini, proses `terminal64.exe` tetap berjalan (sehingga tasklist watchdog menganggapnya sehat), namun Named Pipes IPC tidak merespons tick. Panggilan API Python akan membeku atau mengembalikan data usang. |
| **Risiko** | Watchdog `watchdog.bat` tidak mendeteksi kegagalan karena terminal64.exe masih ada di tasklist. |
| **Dampak** | Bot berhenti trading tanpa disadari operator. |
| **Solusi** | Tambahkan validasi responsivitas MT5 di dalam watchdog dengan mendeteksi perubahan tick terakhir atau kegagalan update heartbeat dari python. Jika python mendeteksi MT5 hang, python akan berhenti menulis heartbeat, memicu restart otomatis oleh watchdog. |

---

#### ⚠️ H14: Konflik Multi-Instance (State Directory Clash)

| Aspek | Detail |
|---|---|
| **Masalah** | Jika menjalankan dua instance `main.py` secara bersamaan di satu VPS (misal: instance Demo dan instance Real Cent), kedua instance tersebut akan berebut dan saling menimpa file state lokal di `logs/` seperti `heartbeat.txt`, `last_candle.txt`, `daily_start_equity.txt`, dan `daily_pnl.csv` karena jalurnya di-hardcode. Selain itu, watchdog command `taskkill /FI "WINDOWTITLE eq *AegisCent*"` akan membunuh semua proses Python AegisCent secara massal tanpa membedakan instance mana yang sedang hang. |
| **Risiko** | Data Amnesia Guard antar akun bercampur aduk, logging P&L rusak, watchdog salah membunuh instance yang sehat, atau restart gagal dilakukan untuk instance yang hang. |
| **Dampak** | Kerugian finansial akibat kegagalan fungsi drawdown safety (Amnesia Guard bypass) dan ketidakstabilan server VPS. |
| **Solusi** | Terapkan suffix/identifier nama instance (`INSTANCE_NAME`) dinamis yang dibaca dari argumen terminal `--instance` atau config.yaml. Suffix ini digunakan untuk memisahkan file logs/state dan menetapkan judul jendela CMD secara unik: |

*   File heartbeat: `logs/heartbeat_{instance_name}.txt`
*   File candle: `logs/last_candle_{instance_name}.txt`
*   File equity: `logs/daily_start_equity_{instance_name}.txt`
*   File P&L: `logs/daily_pnl_{instance_name}.csv`
*   File startup log: `logs/startup_{instance_name}.log`
*   Window Title di CMD: `%INSTANCE_NAME%` (digunakan watchdog untuk targeting presisi)

---

#### ⚠️ H15: The MT5 Terminal Crash Blindspot (Zombi Loop pada Watchdog)

| Aspek | Detail |
|---|---|
| **Masalah** | Jika terminal MT5 (`terminal64.exe`) ditutup paksa (*force closed*) karena VPS kehabisan memori atau kendala eksternal, Python script akan gagal saat memanggil `mt5.initialize()`. Heartbeat Python akan terhenti. Watchdog yang mendeteksi heartbeat stale hanya membunuh dan me-restart Python `main.py`, tanpa mendeteksi bahwa terminal MT5-nya sendiri sudah mati. Bot akan masuk ke dalam loop restart zombi (*infinite restart loop*). |
| **Risiko** | Bot berhenti trading permanen dan membebani server VPS dengan restart loop tak terbatas. |
| **Dampak** | Peluang trading hilang sepenuhnya dan crash log membengkak. |
| **Solusi** | Pada `watchdog.bat`, sebelum me-restart Python, lakukan pengecekan apakah proses `terminal64.exe` masih eksis di Windows Tasklist. Jika mati, buka kembali MT5 menggunakan mode `/portable` sebelum me-restart Python: |

```batch
REM [H15 RECOVERY GUARD] Periksa apakah terminal MT5 juga mati
tasklist /FI "IMAGENAME eq terminal64.exe" | find /I "terminal64.exe" >nul
if errorlevel 1 (
    echo [%date% %time%] [WATCHDOG] Terminal MT5 terdeteksi mati! Membuka ulang MT5...
    start "" %MT5_PATH% /portable
    timeout /t 60 /nobreak
)
```

---

#### 🧠 H16: Spread-Blind & Multi-Class Labeling Trap pada Pipeline Training

| Aspek | Detail |
|---|---|
| **Masalah** | Fungsi labeling target biner sederhana `(df['close'].shift(-1) > df['close']).astype(int)` melabeli setiap gerakan naik sebagai BUY (1). Namun, pada XAU/USD Cent, spread retail berkisar 2.0 - 4.0 pips (20-40 poin). Kenaikan tipis di bawah spread akan dihitung sebagai BUY (1) secara matematis tetapi riilnya rugi. Selain itu, jika menggunakan Binary Classifier, Kelas 0 akan menampung pergerakan turun (SELL) DAN pergerakan mendatar (sideways/HOLD). Model akan bingung dan melakukan SELL di area sideways yang merugikan. |
| **Risiko** | Model memprediksi sinyal palsu di pasar sideways/neutral yang memicu loss beruntun tergerus spread. |
| **Dampak** | *Win rate* rendah di live account dan penurunan ekuitas yang cepat akibat biaya spread. |
| **Solusi** | Terapkan *3-Class Labeling* (1 = BUY, 2 = SELL, 0 = HOLD/Neutral) pada pipeline `train.py` dengan *spread buffer* (misal 2.5 pips / 25 points): |

```python
# Di train.py — 3-Class Labeling yang aman dari noise pasar sideways
point_size = symbol_info.point
spread_buffer = 25 * point_size 

df['target'] = 0  # Default: Neutral/HOLD (0)

# Kondisi BUY (1)
df.loc[df['close'].shift(-1) - df['close'] > spread_buffer, 'target'] = 1

# Kondisi SELL (2)
df.loc[df['close'] - df['close'].shift(-1) > spread_buffer, 'target'] = 2
```

---

#### ⚠️ H17: Kegagalan Recovery Terminal Multi-Terminal (Depresiasi WMIC pada Windows Server)

| Aspek | Detail |
|---|---|
| **Masalah** | `tasklist /FI "IMAGENAME eq terminal64.exe"` tidak membedakan instance MT5. Jika terminal Demo mati tapi terminal Real hidup, `tasklist` menganggap terminal64.exe ada (Demo tidak pernah di-restart). Selain itu, penggunaan perintah `wmic` di `watchdog.bat` berisiko gagal karena Microsoft telah mendepresiasi dan menonaktifkan WMIC secara bawaan (*disabled by default*) pada Windows Server versi terbaru. |
| **Risiko** | Terminal MT5 salah satu akun mati selamanya tanpa pemulihan otomatis, atau skrip watchdog crash akibat *command not found*. |
| **Dampak** | Downtime trading akun yang mati dan kegagalan pemulihan mandiri VPS. |
| **Solusi** | Ganti baris pemeriksaan `wmic` menggunakan panggilan PowerShell inline bawaan Windows Server yang modern dan terjamin kinerjanya: |

```batch
REM [H17 RECOVERY GUARD] Deteksi path terminal menggunakan PowerShell (Lebih aman dari depresiasi WMIC)
REM Hilangkan tanda kutip ganda dari variabel untuk ekspansi PowerShell yang aman
SET CLEAN_MT5_PATH=%MT5_PATH:"=%
powershell -Command "$p = Get-Process terminal64 -ErrorAction SilentlyContinue; if ($p -and ($p.Path -like '*%CLEAN_MT5_PATH:\=\\%*')) { exit 0 } else { exit 1 }"
if errorlevel 1 (
    echo [%date% %time%] [WATCHDOG] Terminal MT5 untuk %INSTANCE_NAME% terdeteksi mati! Membuka ulang...
    start "" %MT5_PATH% /portable
    timeout /t 60 /nobreak
)
```

---

#### ⚠️ H18: Pergeseran Batasan Risiko (Stale SL/TP pada Re-Quote Retry)

| Aspek | Detail |
|---|---|
| **Masalah** | Pada retry loop re-quote di `risk_guard.py`, bot memperbarui `request["price"]` dengan harga tick baru (`fresh_tick.ask` atau `fresh_tick.bid`). Namun, nilai absolut `request["sl"]` dan `request["tp"]` tidak dihitung ulang. Jika harga emas bergerak cepat saat re-quote, jarak entri baru ke SL/TP absolut lama menyusut di bawah Stops Level broker, memicu penolakan order `TRADE_RETCODE_INVALID_STOPS`. |
| **Risiko** | Retry order ditolak total oleh broker pada momen volatilitas tinggi. |
| **Dampak** | Kegagalan mengeksekusi sinyal trading di momen krusial. |
| **Solusi** | Hitung ulang nilai SL dan TP absolut berdasarkan harga entri baru di setiap iterasi loop retry menggunakan parameter `distance_sl`: |

```python
# Di risk_guard.py — loop retry execute_order()
point_size = mt5.symbol_info(symbol).point

for attempt in range(1, max_retries + 1):
    fresh_tick = mt5.symbol_info_tick(symbol)
    if fresh_tick is None:
        break
        
    # 1. Update harga entri fresh
    harga_entri = fresh_tick.ask if order_type == mt5.ORDER_TYPE_BUY else fresh_tick.bid
    request["price"] = harga_entri
    
    # 2. HITUNG ULANG SL/TP ABSOLUT SECARA DINAMIS (Mengatasi Stale SL/TP)
    # Jarak poin wajib dikalikan dengan point_size broker sebelum penambahan/pengurangan absolut
    if order_type == mt5.ORDER_TYPE_BUY:
        request["sl"] = harga_entri - (sl_distance_points * point_size)
        request["tp"] = harga_entri + (tp_distance_points * point_size)
    else:
        request["sl"] = harga_entri + (sl_distance_points * point_size)
        request["tp"] = harga_entri - (tp_distance_points * point_size)
        
    result = mt5.order_send(request)
```

---

#### ⚠️ H19: Kerentanan Metadata Tampering pada Amnesia Guard (H5)

| Aspek | Detail |
|---|---|
| **Masalah** | Amnesia Guard pada `main.py` menggunakan `os.path.getmtime()` untuk memeriksa modifikasi tanggal file. Namun di Windows Server, metadata modified-time file logs sering kali diperbarui oleh program eksternal seperti antivirus scan, VPS backup, atau OneDrive sync tanpa memodifikasi konten aslinya. Jika file terganggu saat dibaca, bot berisiko salah membaca data. |
| **Risiko** | Salah mendeteksi baseline drawdown harian (CB Bypass atau CB False Trigger). |
| **Dampak** | Kegagalan pembatasan risiko harian. |
| **Solusi** | Terapkan pertahanan dua lapis (hybrid): baca string tanggal dari dalam isi file terlebih dahulu, dan gunakan `os.path.getmtime()` hanya sebagai validasi sekunder jika parsing isi file gagal/korup: |

```python
def dapatkan_equity_awal_harian(equity_sekarang):
    path_file = os.path.join("logs", f"daily_start_equity_{instance_name}.txt")
    hari_ini = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    
    if os.path.exists(path_file):
        try:
            with open(path_file, "r") as f:
                baris = f.read().strip().split(",")
                if len(baris) == 2 and baris[0] == hari_ini:
                    # Lapis 1: Isi file valid dan cocok dengan hari ini
                    return float(baris[1])
        except Exception as e:
            logger.warning(f"[H19] Gagal membaca isi file equity, beralih ke lapis 2: {e}")
            
        # Lapis 2: Validasi sekunder menggunakan os.path.getmtime jika file korup
        try:
            file_mtime = os.path.getmtime(path_file)
            file_date = datetime.fromtimestamp(file_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
            if file_date == hari_ini:
                with open(path_file, "r") as f:
                    baris = f.read().strip().split(",")
                    if len(baris) == 2:
                        return float(baris[1])
        except Exception as e:
            logger.error(f"[H19] Validasi sekunder mtime gagal: {e}")
            
    # Tulis file baru jika hari baru atau file rusak total
    # ...
```

---

#### ⚠️ H20: Absennya Isolasi Magic Number pada Multi-Instance

| Aspek | Detail |
|---|---|
| **Masalah** | Jika menjalankan dua instance bot (misal: `AegisCent_Demo` dan `AegisCent_Real`) pada satu akun broker dan simbol (XAU/USD) yang sama, panggilan `mt5.positions_get(symbol=symbol)` akan membaca posisi aktif secara massal tanpa filter. Instance B akan mengira ia sudah punya posisi aktif jika Instance A sedang trading (sehingga melewatkan sinyalnya), dan modul SL+ (Breakeven/Trailing) dari satu instance akan salah mengubah/menutup posisi milik instance lainnya. |
| **Risiko** | Sinyal terlewat pada salah satu instance, dan modifikasi paksa SL/TP antar transaksi instance yang berbeda. |
| **Dampak** | Kerugian finansial akibat kekacauan modifikasi SL/TP dan kegagalan eksekusi trading. |
| **Solusi** | Tetapkan parameter `magic_number` unik untuk setiap instance di dalam `config.yaml`. Kirim order dengan menyertakan `magic_number` dan filter posisi aktif secara ketat berdasarkan `magic_number` tersebut: |

```python
# Di main.py / risk_guard.py
magic_number = config['risk']['magic_number']

# Pengecekan posisi aktif yang aman (terisolasi per instance)
posisi = mt5.positions_get(symbol=symbol)
posisi_instance = [p for p in posisi if p.magic == magic_number] if posisi else []
```

---

### 3.2 Celah Tersembunyi Kritis — Batch 1 (dari v2.0)

#### ⚠️ H1: Feature Schema Alignment — Keselarasan Urutan Kolom ML

| Aspek | Detail |
|---|---|
| **Masalah** | XGBoost sensitif terhadap urutan kolom. `pandas_ta` bisa menghasilkan urutan dinamis → prediksi kacau TANPA error |
| **Solusi** | `FEATURE_COLUMNS` statis + re-order eksplisit `df[FEATURE_COLUMNS].iloc[[-1]]` + missing check |
| **Interaksi dgn H6** | H6 memastikan nama kolom selalu konsisten dari `data_engine.py`, H1 memvalidasi di `brain_model.py` |

#### ⚠️ H2: Timezone Broker vs UTC — Sinkronisasi News Blackout

| Aspek | Detail |
|---|---|
| **Masalah** | MT5 server time (GMT+2/3) vs JBlanked API (UTC) → blackout bergeser 2-3 jam |
| **Solusi** | Konversi semua waktu ke **epoch timestamp** sebelum perbandingan |

#### 🛑 H3: Lot Step Size Floor Rounding

| Aspek | Detail |
|---|---|
| **Masalah** | `round()` bisa membulatkan ke atas → lot melebihi risk budget |
| **Solusi** | `math.floor(lot / volume_step) * volume_step` + floating point precision fix |

#### 📉 H4: Connection State Drop

| Aspek | Detail |
|---|---|
| **Masalah** | `copy_rates_from_pos()` return `None` atau data stale saat broker disconnect |
| **Solusi** | Cek `terminal_info().connected` setiap iterasi loop |

---

### 3.3 Celah Keamanan & Stabilitas

| # | Celah | Solusi |
|---|---|---|
| G1 | Tidak ada validasi integritas model `.pkl` | SHA256 checksum validation |
| G2 | Password plaintext di `config.yaml` | `.env` file + `.gitignore` |
| G3 | Tidak ada health-check / watchdog | `watchdog.bat` + heartbeat |
| G4 | Single point of failure JBlanked API | Local JSON cache (instant fallback) — **diperkuat H7** |
| G5 | Tidak ada rate-limiting API calls | Caching 4 jam + `timeout=3` — **diperkuat H7** |
| G6 | Log file tumbuh tanpa batas | Log rotation (7 hari × 50MB) |
| G7 | Tidak ada notifikasi eksternal | Telegram Bot **wajib** + state flag dedup — **diperkuat H8-TG** |

### 3.4 Celah Logika Trading

| # | Celah | Solusi |
|---|---|---|
| T1 | `posisi_aktif` belum di-refresh | Re-fetch `positions_get()` sebelum evaluasi sinyal |
| T2 | Tidak ada validasi `min_sl_pips` | `max(ATR * multiplier, min_sl_pips * point)` |
| T3 | Tidak ada pembatasan jam operasi | `trading_hours` filter (07:00-20:00 UTC) |
| T4 | Model offline — concept drift | `train.py` pipeline **temporal split** — **diperkuat Q1** |
| T5 | Tidak ada equity curve tracking | Daily P&L logging ke CSV |

### 3.5 Celah Infrastruktur

| # | Celah | Solusi |
|---|---|---|
| I1 | `startup.bat` tidak handle kegagalan MT5 | Health check loop di batch script |
| I2 | Tidak ada monitoring uptime VPS | UptimeRobot / external ping |
| I3 | Tidak ada backup konfigurasi | Git-based versioning |

### 3.6 Optimasi Mikro — Ultra Edge-Cases (v3.1 BARU)

> [!NOTE]
> Ketiga optimasi ini menangani perilaku spesifik Windows Server dan broker Cent yang hanya muncul di lingkungan produksi nyata.

#### 🔧 E1: File Lock pada `daily_pnl.csv` (Windows Behavior)

| Aspek | Detail |
|---|---|
| **Masalah** | Di Windows Server, jika operator membuka `daily_pnl.csv` dengan Excel/Notepad saat bot berjalan, Windows mengunci file. `open("a")` melempar `PermissionError` → **loop utama crash** jika tidak di-handle |
| **Risiko** | Bot berhenti hanya karena operator mengecek performa |
| **Solusi** | Wrap SEMUA penulisan file log opsional dengan `try/except PermissionError`: |

```python
def catat_pnl_harian(equity):
    """File-lock-safe CSV append — TIDAK PERNAH crash bot."""
    try:
        with open("logs/daily_pnl.csv", "a", newline='') as f:
            writer = csv.writer(f)
            writer.writerow([datetime.utcnow().isoformat(), equity])
    except PermissionError:
        logger.warning("[E1] Gagal menulis daily_pnl.csv — file sedang dibuka program lain.")
    except Exception as e:
        logger.warning(f"[E1] Gagal menulis daily_pnl.csv: {e}")
```

> [!WARNING]
> Prinsip kritis: **Kegagalan menulis file log opsional TIDAK BOLEH menghentikan loop trading.** Hanya kegagalan operasi inti (MT5 connection, order execution) yang boleh mempengaruhi alur program.

---

#### 🔧 E2: Sinkronisasi Window Title — `startup.bat` ↔ `watchdog.bat`

| Aspek | Detail |
|---|---|
| **Masalah** | `watchdog.bat` menggunakan filter `WINDOWTITLE eq *AegisCent*` untuk mendeteksi proses. Jika `startup.bat` menjalankan Python tanpa menetapkan judul jendela → watchdog **tidak akan pernah mendeteksi** proses yang berjalan, dan akan terus melakukan restart palsu |
| **Risiko** | Multiple instance Python berjalan bersamaan → double order, resource conflict |
| **Solusi** | Gunakan `start` dengan judul eksplisit di `startup.bat`: |

```batch
REM BENAR — Judul jendela sinkron dengan watchdog
start "AegisCent" cmd /c "title AegisCent && python main.py >> logs\startup.log 2>&1"

REM SALAH — Watchdog tidak bisa mendeteksi
python main.py >> logs\startup.log 2>&1
```

---

#### 🔧 E3: `contract_size` Fraksi Akun Cent pada Floor Rounding

| Aspek | Detail |
|---|---|
| **Masalah** | Pada beberapa broker, akun Cent Emas memiliki `contract_size` = 10 (bukan 100). Jika `math.floor()` diterapkan SEBELUM penyesuaian fraksi denominasi cent → lot yang dihasilkan bisa terlalu besar atau terlalu kecil |
| **Risiko** | Lot sizing salah kalkulasi → risiko per trade tidak sesuai |
| **Solusi** | Pastikan `math.floor()` dijalankan SETELAH kalkulasi lot penuh termasuk `contract_size` dari broker: |

```python
# Urutan operasi yang BENAR:
# 1. Hitung lot mentah (sudah include contract_size dari broker)
contract_size = symbol_info.trade_contract_size  # Bisa 100, 10, atau 1
risk_per_full_lot = stop_loss_distance * contract_size
calculated_lot = allowed_risk_usc / risk_per_full_lot

# 2. BARU floor rounding setelah kalkulasi lengkap
volume_step = symbol_info.volume_step
final_lot = math.floor(calculated_lot / volume_step) * volume_step

# 3. Log contract_size untuk audit
logger.info(f"Contract Size: {contract_size} | Raw Lot: {calculated_lot:.6f} | Final: {final_lot}")
```

> [!IMPORTANT]
> Selama **14 hari demo**, wajib log dan verifikasi bahwa `trade_contract_size` yang dibaca skrip Python menghasilkan lot sizing yang **sesuai kapasitas margin akun Cent Anda**. Nilai ini bervariasi antar broker.

---

#### 🔧 E4: Kegagalan Redireksi Output Watchdog (Spawning Glitch)

| Aspek | Detail |
|---|---|
| **Masalah** | Di `watchdog.bat`, perintah `start "AegisCent" python main.py >> logs\startup.log 2>&1` — operator `>>` meredirect output dari perintah `start` **itu sendiri**, BUKAN dari proses Python yang di-spawn. Python berjalan tanpa log runtime → debugging mustahil saat error |
| **Risiko** | Tidak ada log saat crash terjadi dari proses restart watchdog |
| **Solusi** | Bungkus dengan `cmd /c` agar redireksi bekerja di dalam proses baru: |

```batch
REM BENAR — Log redireksi bekerja di dalam shell baru
start "AegisCent" cmd /c "title AegisCent && python main.py >> logs\startup.log 2>&1"

REM SALAH — Log TIDAK akan merekam output Python
start "AegisCent" python main.py >> logs\startup.log 2>&1
```

---

#### 🔧 E5: Cold Start Race Condition (Watchdog vs Startup.bat)

| Aspek | Detail |
|---|---|
| **Masalah** | Saat VPS boot, `startup.bat` delay 10 menit (`timeout /t 600`) agar MT5 stabil. Jika `watchdog.bat` jalan bersamaan, pada menit ke-5 ia cek `heartbeat.txt` — file belum ada karena Python belum jalan. Watchdog trigger `taskkill` prematur dan paksa Python jalan tanpa MT5 siap |
| **Risiko** | Bot jalan tanpa koneksi MT5 → cascade error → multiple restart loop |
| **Solusi** | Tambahkan `if not exist` guard sebelum staleness check: |

```batch
REM Proteksi Cold Start
if not exist "logs\heartbeat.txt" (
    echo [WATCHDOG] Heartbeat belum terbentuk, menunggu inisialisasi...
    timeout /t 300 /nobreak
    goto WATCHDOG
)
```

> [!WARNING]
> Tanpa guard ini, **setiap VPS reboot berpotensi memicu cascade restart** karena watchdog dan startup.bat saling bertabrakan di menit-menit awal.

---

#### 🔧 E6: Derau Presisi Floating-Point pada Lot (Precision Noise)

| Aspek | Detail |
|---|---|
| **Masalah** | `math.floor(lot / volume_step) * volume_step` bisa menghasilkan `0.10000000000000001` bukan `0.1` karena representasi biner float Python. Broker MT5 yang ketat langsung tolak dengan `Invalid Volume` |
| **Risiko** | Order ditolak pada broker tertentu meski kalkulasi secara matematis benar |
| **Solusi** | Wrap dengan `round()` dinamis berdasarkan decimal places dari `volume_step`: |

```python
import math

# Hitung jumlah desimal dari volume_step broker
volume_step = symbol_info.volume_step  # misal: 0.01
desimal_places = len(str(volume_step).split('.')[1]) if '.' in str(volume_step) else 0

# Floor rounding + precision cleanup
final_lot = round(
    math.floor(calculated_lot / volume_step) * volume_step,
    desimal_places  # misal: 2 desimal untuk volume_step=0.01
)

# Hasil: 0.10 (bukan 0.10000000000000001)
```

> [!NOTE]
> Ini adalah **lapis terakhir** dari pipeline lot sizing: Kalkulasi (H3) → Contract Size (E3) → Floor Rounding (H3) → **Precision Cleanup (E6)** → Under-Lot Check → `order_send()`.

---

## 4. Roadmap Implementasi (4 Fase)

### Fase 1: Foundation & Environment Setup (Hari 1-2)

> [!IMPORTANT]
> **Python 3.11** — Setup di Windows. MT5 library butuh Windows DLL native.

#### [NEW] [requirements.txt](file:///d:/Trade/agent-trade/requirements.txt)

```
MetaTrader5==5.0.4424
pandas==2.2.3
pandas_ta==0.3.14b1
xgboost==2.1.4
scikit-learn==1.6.1
joblib==1.4.2
PyYAML==6.0.2
requests==2.32.3
python-dotenv==1.1.0
python-telegram-bot==22.0
pytest==8.3.4
pytest-cov==6.0.0
```

#### [NEW] [.env.example](file:///d:/Trade/agent-trade/.env.example)

```env
MT5_LOGIN=your_mt5_account_number
MT5_PASSWORD=your_mt5_password
MT5_SERVER=your_broker_server_name
TELEGRAM_BOT_TOKEN=your_telegram_bot_token
TELEGRAM_CHAT_ID=your_telegram_chat_id
```

#### [NEW] [.gitignore](file:///d:/Trade/agent-trade/.gitignore)

```
.env
model/*.pkl
logs/
__pycache__/
*.pyc
venv/
```

#### [NEW] [config.yaml](file:///d:/Trade/agent-trade/config.yaml)

```yaml
agent:
  instance_name: "AegisCent_Real" # [NEW] Dinamis — ditimpa oleh argumen --instance (H14)
  symbol: "XAUUSDc"              # Dinamis — sesuaikan broker
  timeframe: "M15"
  loop_interval_seconds: 60
  dry_run: true                  # Mode validasi tanpa eksekusi
  trading_hours:
    enabled: true
    start_utc: 7                 # Mulai sesi London
    end_utc: 20                  # Akhir sesi New York

indicators:                      # [NEW] Parameter indikator configurable
  ema_fast_period: 50            # Bisa diubah tanpa pecahkan model (H6)
  ema_slow_period: 200
  macd_fast: 12
  macd_slow: 26
  macd_signal: 9
  atr_period: 14
  adx_period: 14
  rsi_period: 14
  volume_ma_period: 20

model:
  path: "model/xgb_xauusd.pkl"
  confidence_threshold: 0.75
  checksum: ""                   # SHA256 — diisi setelah training

risk:
  magic_number: 202601           # [NEW] Isolasi transaksi antar instance pada akun yang sama (H20)
  risk_per_trade_pct: 0.01       # 1% konservatif
  max_risk_per_trade_pct: 0.03   # 3% sandbox adaptation
  atr_sl_multiplier: 2.5
  tp_sl_ratio: 1.5
  min_sl_pips: 50
  max_spread: 3.0
  max_positions: 1
  order_deviation: 50
  max_order_retries: 2
  sl_plus:
    enable_breakeven: true
    be_trigger_atr_multiplier: 1.0
    be_lock_profit_points: 15
    enable_trailing_stop: false
    ts_trigger_atr_multiplier: 1.5
    ts_distance_atr_multiplier: 2.0
    min_sl_modification_points: 20

safety:
  daily_drawdown_limit_pct: 15.0
  news_blackout_minutes_before: 60
  news_blackout_minutes_after: 30

news:
  refresh_interval_hours: 4
  api_timeout_seconds: 3         # [NEW] Strict timeout (H7)

telegram:
  enabled: true
  notify_on:
    - circuit_breaker
    - order_executed
    - sl_plus_shifted
    - news_blackout
    - agent_startup
    - agent_shutdown
    - under_lot_abort
    - fatal_error
    - connection_lost
```

#### Setup Virtual Environment
```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

---

### Fase 2: Core Modules Development (Hari 3-8)

#### [NEW] [modules/__init__.py](file:///d:/Trade/agent-trade/modules/__init__.py)

---

#### Modul A — Data Engine

#### [NEW] [modules/data_engine.py](file:///d:/Trade/agent-trade/modules/data_engine.py)

| Fitur | Detail | Celah Ditangani |
|---|---|---|
| Data Pull | `mt5.copy_rates_from_pos()` — 500 bar OHLCV | — |
| Truncation | Buang unclosed candle (index 0) saat live | — |
| Indikator Utama | EMA, MACD, ATR — period dari `config.yaml` | — |
| Filter Sinyal | ADX, RSI, Volume MA — period dari `config.yaml` | — |
| Fitur Derivatif | `ema_cross`, `ema_diff_p`, session flags | — |
| **[CRITICAL] Column Renaming** | `ta.ema(length=ema_fast)` → selalu assign ke `df['ema50']` | **H6** |
| **[CRITICAL] Configurable Parameters** | Semua period dibaca dari `config.yaml`, bukan hardcoded | **H6** |
| **[ENHANCEMENT]** Data Integrity | Cek NaN, monotonicity timestamp | — |
| **[ENHANCEMENT]** Valid Bar Logging | Log jumlah bar setelah `dropna` | — |

**Prinsip Column Renaming (H6):**
```python
# Nama kolom = PERAN FUNGSIONAL, bukan nilai parameter literal
# 'ema50'  → selalu berarti "EMA cepat"  (period bisa 20/34/50)
# 'ema200' → selalu berarti "EMA lambat" (period bisa 100/144/200)

ema_fast = config['indicators']['ema_fast_period']   # dari config.yaml
ema_slow = config['indicators']['ema_slow_period']   # dari config.yaml
df['ema50'] = ta.ema(df['close'], length=ema_fast)   # NAMA TETAP
df['ema200'] = ta.ema(df['close'], length=ema_slow)  # NAMA TETAP
```

---

#### Modul B — Brain Model

#### [NEW] [modules/brain_model.py](file:///d:/Trade/agent-trade/modules/brain_model.py)

| Fitur | Detail | Celah Ditangani |
|---|---|---|
| **[CRITICAL] Feature Schema Validation** | `FEATURE_COLUMNS` statis + re-order `df[FEATURE_COLUMNS]` | **H1** |
| **[CRITICAL] Missing Feature Check** | `raise ValueError` jika kolom hilang | **H1** |
| Model Loading | `joblib.load()` + SHA256 verify | G1 |
| Inference | `predict_proba()` → probabilitas BUY vs SELL vs HOLD (3-Class) | **H16** |
| Confidence Gate | Threshold ≥ 0.75 (configurable) | — |
| ADX Filter | ADX ≥ 20.0 — reject sideways | — |
| RSI Filter | Anti-fomo: no BUY if RSI ≥ 70, no SELL if RSI ≤ 30 | — |
| Volume Filter | `tick_volume > volume_ma` | — |

> [!IMPORTANT]
> **H1 + H6 bekerja bersama sebagai sistem pertahanan 2 lapis:**  
> Lapis 1 (H6): `data_engine.py` selalu menghasilkan kolom dengan nama standar, apapun parameter indikatornya.  
> Lapis 2 (H1): `brain_model.py` memvalidasi dan me-reorder kolom sebelum inference.

---

#### Modul C — Risk Guard

#### [NEW] [modules/risk_guard.py](file:///d:/Trade/agent-trade/modules/risk_guard.py)

| Fitur | Detail | Celah Ditangani |
|---|---|---|
| Dynamic Lot | `Lot = (Equity × Risk%) / (SL_Distance × Contract_Size)` | — |
| **[CRITICAL] Floor Rounding + Precision Cleanup** | `round(math.floor(lot / step) * step, decimals)` — anti float noise | **H3, E3, E6** |
| **[CRITICAL] Re-Quote Safe Retry** | Re-fetch `symbol_info_tick()` **sebelum SETIAP attempt** | **H8** |
| **[CRITICAL] Slippage Logging** | Log `abs(result.price - request.price)` per order | **H8** |
| **[CRITICAL] Contract Size Logging** | Log `trade_contract_size` (100/10/1) per kalkulasi untuk audit | **E3** |
| Sandbox Adaptation | Auto risk 3% jika equity < 5000 USC | — |
| Under-Lot Abort | Batalkan jika lot < `volume_min` | — |
| Filling Detection | Auto-detect FOK/IOC/RETURN | — |
| SL+ Breakeven | Direksional fix — 1.0x ATR trigger, 15pt lock | — |
| Trailing Stop | Default OFF ($10 akun — whipsaw) | — |
| Spread Filter | Reject jika spread > 3.0 USD | — |
| Min SL Enforcement | `max(ATR * mult, min_sl_pips * point)` | T2 |

---

#### Modul D — Telemetry

#### [NEW] [modules/telemetry.py](file:///d:/Trade/agent-trade/modules/telemetry.py)

| Fitur | Detail | Celah Ditangani |
|---|---|---|
| **[CRITICAL] Strict Timeout** | `requests.get(url, timeout=3)` — TIDAK ADA backoff di main thread | **H7** |
| **[CRITICAL] Instant Cache Fallback** | Jika timeout → langsung baca `news_cache.json` lokal | **H7** |
| **[CRITICAL] Epoch Comparison** | Semua waktu → epoch seconds sebelum perbandingan | **H2** |
| **[CRITICAL] Broker Offset Detection** | `hitung_broker_utc_offset()` via tick timestamp | **H2** |
| News API | JBlanked USD High Impact events | — |
| News Blackout | -60 min s/d +30 min dari event time | — |
| Circuit Breaker | Auto-shutdown jika drawdown ≥ 15% | — |
| Cache Write | Simpan hasil API ke `news_cache.json` setiap fetch berhasil | G4 |

---

#### Modul E — Notifier (WAJIB)

#### [NEW] [modules/notifier.py](file:///d:/Trade/agent-trade/modules/notifier.py)

| Fitur | Detail | Celah Ditangani |
|---|---|---|
| Telegram Bot | Non-blocking send via `requests.post(timeout=5)` | G7 |
| **[CRITICAL] State Flag Dedup** | Kirim alert **hanya saat status berubah**, bukan setiap loop | **Rate-limit protection** |
| **[CRITICAL] Never Crash Bot** | `try/except` wrap — gagal kirim TIDAK boleh menghentikan trading | — |
| 9 Event Types | circuit_breaker, order, sl+, news, startup, shutdown, under_lot, error, connection | — |

```python
class TelegramNotifier:
    def __init__(self, bot_token, chat_id, enabled=True):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.enabled = enabled
        self.api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        
        # STATE FLAGS — mencegah spam saat cascade errors
        self._last_connection_state = True   # True = connected
        self._last_error_type = None         # Track jenis error terakhir
    
    def send(self, message, silent=False):
        """Non-blocking. Gagal kirim TIDAK boleh crash bot."""
        if not self.enabled:
            return
        try:
            requests.post(self.api_url, json={
                "chat_id": self.chat_id,
                "text": f"🛡️ AegisCent v1.3\n\n{message}",
                "parse_mode": "HTML",
                "disable_notification": silent
            }, timeout=5)
        except Exception as e:
            logger.warning(f"Telegram send failed (non-fatal): {e}")
    
    def notify_connection_change(self, is_connected):
        """Kirim notifikasi HANYA saat status berubah (dedup)."""
        if is_connected == self._last_connection_state:
            return  # Status sama — jangan kirim
        self._last_connection_state = is_connected
        if is_connected:
            self.send("✅ Koneksi ke server broker PULIH.")
        else:
            self.send("⚠️ Koneksi ke server broker TERPUTUS!")
    
    def notify_error(self, error_type, detail):
        """Kirim error alert hanya jika jenis error berbeda dari sebelumnya."""
        if error_type == self._last_error_type:
            return  # Error sama berulang — jangan spam
        self._last_error_type = error_type
        self.send(f"💀 Error: {error_type}\n{detail}")
```

---

#### Training Pipeline (WAJIB)

#### [NEW] [train.py](file:///d:/Trade/agent-trade/train.py)

```mermaid
flowchart LR
    A["📊 Export Data MT5<br/>5000+ bar historis"] --> B["🔧 Feature Engineering<br/>dapatkan_dan_proses_data()"]
    B --> C["🏷️ Labeling<br/>next bar direction"]
    C --> D["✂️ TEMPORAL Split<br/>80/20 kronologis"]
    D --> E["🧠 XGBoost Training"]
    E --> F["📈 Evaluation<br/>Acc, Prec, Recall, F1"]
    F --> G["💾 Export .pkl<br/>+ SHA256 hash"]
```

| Fitur | Detail | Celah Ditangani |
|---|---|---|
| Data Source | `dapatkan_dan_proses_data(live_inference=False)` | **H1/H6** (fitur identik) |
| **[CRITICAL] Temporal Split** | 80% data awal → train, 20% data akhir → test | **Anti look-ahead leakage** |
| **NO Random Shuffle** | `shuffle=False` — DILARANG mengacak data time-series | **Anti look-ahead leakage** |
| Label Generation | `(df['close'].shift(-1) - df['close'] > spread_buffer).astype(int)` | **H16** (Spread-blind target guard) |
| Model | `XGBClassifier(n_estimators=200, max_depth=5, lr=0.05)` | — |
| Evaluation | Accuracy, Precision, Recall, F1, Confusion Matrix | — |
| Export | `joblib.dump()` → `model/xgb_xauusd.pkl` | — |
| Checksum | SHA256 hash → simpan ke `config.yaml` field `model.checksum` | G1 |
| **Contract Size Logging** | Log `symbol_info.trade_contract_size` saat export untuk validasi | **Q3-Contract** |

> [!CAUTION]
> **DILARANG KERAS** menggunakan `train_test_split(shuffle=True)` dari sklearn. Pengacakan data time-series menyebabkan **kebocoran data masa depan (look-ahead leakage)** yang menghasilkan akurasi palsu yang tinggi saat validasi namun gagal total di live trading.

```python
# BENAR — Temporal Split
split_idx = int(len(df) * 0.8)
train_df = df.iloc[:split_idx]
test_df = df.iloc[split_idx:]

# SALAH — Look-Ahead Leakage!
# from sklearn.model_selection import train_test_split
# train_df, test_df = train_test_split(df, test_size=0.2, shuffle=True)  # DILARANG!
```

---

### Fase 3: Integration, Safety & Orchestrator (Hari 9-13)

#### [NEW] [main.py](file:///d:/Trade/agent-trade/main.py)

Orkestrator dengan **5 lapis proteksi** yang telah diperkuat:

```mermaid
flowchart TD
    START["🚀 Start Agent"] --> INIT["Initialize MT5 + .env + Config"]
    INIT --> VERIFY["SHA256 Verify Model"]
    VERIFY --> CONTRACT["Log contract_size untuk validasi"]
    CONTRACT --> FETCH_NEWS["Fetch News<br/>timeout=3s | cache fallback"]
    FETCH_NEWS --> TG_START["📲 Telegram: Agent Started"]
    
    TG_START --> LOOP_START["⏳ Main Loop Start"]
    
    LOOP_START --> CONN_CHECK["🔌 Lapis 1: Connection Guard<br/>terminal_info().connected"]
    CONN_CHECK -->|"Disconnected"| TG_CONN["📲 notify_connection_change()"]
    TG_CONN --> SLEEP_RECON["Sleep 30s → Retry"]
    SLEEP_RECON --> LOOP_START
    
    CONN_CHECK -->|"Connected"| EQUITY["Get Account Equity"]
    EQUITY --> AMNESIA["🛡️ Lapis 2: Amnesia Guard<br/>Cek file mtime sebelum overwrite"]
    AMNESIA --> CIRCUIT["🔴 Lapis 3: Circuit Breaker<br/>Drawdown ≥ 15%?"]
    
    CIRCUIT -->|"TRIGGERED"| TG_CB["📲 Circuit Breaker Alert"]
    TG_CB --> SHUTDOWN["🔴 SHUTDOWN"]
    
    CIRCUIT -->|"OK"| HOURS["⏰ Lapis 4: Trading Hours<br/>07:00-20:00 UTC"]
    HOURS -->|"Outside"| SLEEP["Sleep 60s → Loop"]
    HOURS -->|"Within"| SL_PLUS["Monitor SL+ Positions"]
    
    SL_PLUS --> CANDLE["🕯️ Lapis 5: Candle Guard<br/>Double-Entry Prevention"]
    CANDLE -->|"Same Candle"| SLEEP
    CANDLE -->|"New Candle"| DATA["Fetch Features<br/>+ Column Renaming"]
    
    DATA --> REFETCH["Re-fetch positions_get()"]
    REFETCH -->|"Has Position"| MARK["Mark Processed"]
    REFETCH -->|"No Position"| NEWS["News Blackout<br/>Epoch-Based"]
    
    NEWS -->|"Blackout"| MARK
    NEWS -->|"Clear"| SCHEMA["Feature Schema<br/>Validation"]
    
    SCHEMA --> PREDICT["🧠 Predict Signal"]
    PREDICT -->|"HOLD"| MARK
    PREDICT -->|"BUY/SELL"| LOT["Calc Lot<br/>Floor Rounding"]
    
    LOT -->|"lot = 0"| TG_ABORT["📲 Under-Lot Abort"]
    TG_ABORT --> MARK
    LOT -->|"lot > 0"| DRY{"Dry Run?"}
    
    DRY -->|"Yes"| LOG["Log Signal Only"]
    DRY -->|"No"| EXEC["⚡ Execute Order<br/>Re-Quote Safe Retry"]
    
    EXEC --> TG_ORDER["📲 Order Executed"]
    TG_ORDER --> MARK
    LOG --> MARK
    MARK --> HEARTBEAT["Write Heartbeat"]
    HEARTBEAT --> PNL["Update daily_pnl.csv"]
    PNL --> SLEEP
    SLEEP --> LOOP_START
```

**6 Lapis Proteksi Orkestrator:**

| Lapis | Guard | Celah Ditangani |
|---|---|---|
| 1 | **Connection Health Guard** | H4 — skip loop jika broker disconnected |
| 2 | **Amnesia Guard (Ekuitas)** | H5 — cek file mtime sebelum overwrite ekuitas harian |
| 3 | **Circuit Breaker** | Drawdown ≥ 15% → shutdown + Telegram alert |
| 4 | **Trading Hours Filter** | T3 — skip di luar 07:00-20:00 UTC |
| 5 | **Candle Time Guard (Persistent)** | H9 — `last_candle.txt` — survive crash/restart |
| 6 | **Position Re-fetch** | T1 — re-query `positions_get()` sebelum evaluasi |

**Enhancement Tambahan:**

| Enhancement | Detail |
|---|---|
| Heartbeat File | Epoch timestamp ke `logs/heartbeat.txt` setiap iterasi |
| **Candle State Persistence** | Simpan `last_processed_candle_time` ke `logs/last_candle.txt` — **H9** |
| News Refresh | Re-fetch setiap 4 jam — `timeout=3`, instant cache fallback |
| Contract Size Log | Log `trade_contract_size` (100/10/1) saat startup untuk validasi — **E3** |
| Dry Run Mode | `--dry-run` atau `config.dry_run` — log sinyal tanpa eksekusi |
| **File-Lock-Safe P&L** | Append equity ke `daily_pnl.csv` — wrapped `try/except PermissionError` — **E1** |
| Graceful Shutdown | Handle SIGTERM + SIGINT → clean MT5 disconnect + Telegram notify |
| Log Rotation | `RotatingFileHandler` — 7 file × 50MB |

---

### Fase 4: Hardening, Testing & Deployment (Hari 14-18)

#### [NEW] [startup.bat](file:///d:/Trade/agent-trade/startup.bat)

```batch
@echo off
REM AegisCent v1.3 — Startup with MT5 Health Check
REM Target: Windows Server 2019/2022, 2 vCPU, 4GB RAM
REM Usage: startup.bat [INSTANCE_NAME] [MT5_PATH] (e.g. startup.bat AegisCent_Real "C:\MT5_Real\terminal64.exe")

SET INSTANCE_NAME=%1
SET MT5_PATH=%2
IF "%INSTANCE_NAME%"=="" SET INSTANCE_NAME=AegisCent
IF "%MT5_PATH%"=="" SET MT5_PATH="C:\Program Files\MetaTrader 5\terminal64.exe"

timeout /t 60 /nobreak

REM Membuka MT5 dengan mode /portable agar memiliki direktori data terisolasi (anti-tabrakan multi-instance)
start "" %MT5_PATH% /portable
timeout /t 600 /nobreak

:CHECK_MT5
tasklist /FI "IMAGENAME eq terminal64.exe" | find /I "terminal64.exe" >nul
if errorlevel 1 (
    echo [%date% %time%] MT5 belum siap. Retry 30s...
    timeout /t 30 /nobreak
    goto CHECK_MT5
)

echo [%date% %time%] MT5 OK. Launching %INSTANCE_NAME%...
cd /d C:\ai_trading_agent
call venv\Scripts\activate.bat
REM [E2/H14] Judul jendela CMD & argument target sinkron dengan watchdog.bat spesifik instance
start "%INSTANCE_NAME%" cmd /c "title %INSTANCE_NAME% && python main.py --instance %INSTANCE_NAME% >> logs\startup_%INSTANCE_NAME%.log 2>&1"
```

> [!NOTE]
> **E2 Sync**: Perintah `start "%INSTANCE_NAME%"` menetapkan judul jendela CMD yang akan digunakan `watchdog.bat` untuk mendeteksi proses via `tasklist /FI "WINDOWTITLE eq *%INSTANCE_NAME%*"`. Tanpa ini, watchdog tidak bisa membedakan proses bot dari proses Python lain.

#### [NEW] [watchdog.bat](file:///d:/Trade/agent-trade/watchdog.bat) — Production-Ready v3.7

```batch
@echo off
REM AegisCent Watchdog v3.7 — Production-Ready dengan MT5 Recovery Guard
REM Usage: watchdog.bat [INSTANCE_NAME] [MT5_PATH] (e.g. watchdog.bat AegisCent_Real "C:\MT5_Real\terminal64.exe")

SET INSTANCE_NAME=%1
SET MT5_PATH=%2
IF "%INSTANCE_NAME%"=="" SET INSTANCE_NAME=AegisCent
IF "%MT5_PATH%"=="" SET MT5_PATH="C:\Program Files\MetaTrader 5\terminal64.exe"

echo [WATCHDOG] Monitoring %INSTANCE_NAME% heartbeat — interval 5 menit

:WATCHDOG
REM [E5/H14] COLD START GUARD: Jika heartbeat instance belum pernah terbentuk, jangan trigger restart
if not exist "logs\heartbeat_%INSTANCE_NAME%.txt" (
    echo [%date% %time%] [WATCHDOG] Heartbeat %INSTANCE_NAME% belum terbentuk, menunggu inisialisasi...
    timeout /t 300 /nobreak
    goto WATCHDOG
)

REM [H14] Verifikasi staleness file heartbeat spesifik instance (>10 menit = unresponsive)
python -c "import os,time,sys;path='logs/heartbeat_'+sys.argv[1]+'.txt';exit(0 if os.path.exists(path) and (time.time()-os.path.getmtime(path))<600 else 1)" "%INSTANCE_NAME%" 2>nul
if errorlevel 1 (
    echo [%date% %time%] [WATCHDOG] Agent %INSTANCE_NAME% unresponsive. Memulai prosedur pemulihan...
    
    REM 1. [H14] Bunuh sisa proses Python pada instance ini
    taskkill /F /IM python.exe /FI "WINDOWTITLE eq *%INSTANCE_NAME%*" 2>nul
    timeout /t 5 /nobreak
    
    REM 2. [H17 RECOVERY GUARD] Deteksi path terminal menggunakan PowerShell (Lebih aman dari depresiasi WMIC)
    powershell -Command "$p = Get-Process terminal64 -ErrorAction SilentlyContinue; if ($p -and ($p.Path -like '*%MT5_PATH:\=\\%*')) { exit 0 } else { exit 1 }"
    if errorlevel 1 (
        echo [%date% %time%] [WATCHDOG] Terminal MT5 untuk %INSTANCE_NAME% terdeteksi mati! Membuka ulang...
        start "" %MT5_PATH% /portable
        timeout /t 60 /nobreak
    )
    
    REM 3. Jalankan kembali Agent Python
    cd /d C:\ai_trading_agent
    call venv\Scripts\activate.bat
    REM [E4/H14] cmd /c wrapper agar log redirection bekerja dengan log unik
    start "%INSTANCE_NAME%" cmd /c "title %INSTANCE_NAME% && python main.py --instance %INSTANCE_NAME% >> logs\startup_%INSTANCE_NAME%.log 2>&1"
)
timeout /t 300 /nobreak
goto WATCHDOG
```

> [!NOTE]
> **3 proteksi pada watchdog.bat:**  
> 1. **E5 Cold Start Guard** — `if not exist` mencegah trigger prematur saat heartbeat belum terbentuk  
> 2. **E4 Log Redirect Fix** — `cmd /c` wrapper memastikan output Python terekam di `startup.log`  
> 3. **E2 Window Title Sync** — `start "AegisCent"` + `title AegisCent` sinkron dengan filter `taskkill`

#### [NEW] [tests/](file:///d:/Trade/agent-trade/tests/) — Unit Test Suite

| Test File | Cakupan | Celah Diverifikasi |
|---|---|---|
| `test_data_engine.py` | Feature engineering, NaN, truncation, **column renaming** | **H6** |
| `test_brain_model.py` | **Feature schema validation**, filter cascade, confidence | **H1** |
| `test_risk_guard.py` | **Floor rounding**, **precision cleanup**, **re-quote retry**, SL+, **contract_size** | **H3, H8, E3, E6** |
| `test_telemetry.py` | **Epoch blackout**, **strict timeout**, cache fallback, circuit breaker | **H2, H7** |
| `test_notifier.py` | **State flag dedup**, non-blocking failure, all event types | **TG rate-limit** |
| `test_main.py` | **Amnesia guard (equity+candle)**, connection, hours, dry run, **file lock CSV** | **H5, H9, H4, E1** |
| `test_train.py` | **Temporal split validation** (no shuffle), feature identity | **Leakage** |

---

## 5. Struktur Direktori Final

```
ai_trading_agent/
│
├── main.py                          # Orkestrator & 6 Lapis Proteksi
├── train.py                         # Pipeline Retraining — Temporal Split
├── config.yaml                      # Konfigurasi Global + Indicator Params
├── .env                             # Kredensial (TIDAK di-commit)
├── .env.example                     # Template kredensial
├── .gitignore                       # Exclusion rules
├── requirements.txt                 # Python 3.11 Dependencies (pinned)
├── startup.bat                      # Auto-Start VPS + MT5 Health Check
├── watchdog.bat                     # Self-Healing + Cold Start Guard (E5)
│
├── modules/
│   ├── __init__.py
│   ├── data_engine.py               # Modul A: Data + Column Renaming (H6)
│   ├── brain_model.py               # Modul B: ML + Feature Schema Validation (H1)
│   ├── risk_guard.py                # Modul C: Floor Rounding (H3) + Re-Quote Safe (H8)
│   ├── telemetry.py                 # Modul D: Epoch-Based (H2) + Strict Timeout (H7)
│   └── notifier.py                  # Modul E: Telegram + State Flag Dedup
│
├── model/
│   └── xgb_xauusd.pkl              # Trained XGBoost (retrain setiap 30 hari)
│
├── logs/
│   ├── agent_YYYY-MM-DD_{instance_name}.log # Daily Log (rotated 7×50MB)
│   ├── daily_start_equity_{instance_name}.txt # Amnesia-Guarded Equity Anchor (H5/H14)
│   ├── last_candle_{instance_name}.txt     # Persistent Candle State (H9/H14)
│   ├── heartbeat_{instance_name}.txt       # Watchdog Heartbeat (epoch timestamp) (H14)
│   ├── news_cache.json                    # Shared News Cache (instant fallback) (H7)
│   └── daily_pnl_{instance_name}.csv      # Equity Curve Tracker (file-lock-safe) (E1/H14)
│
└── tests/
    ├── test_data_engine.py          # Column renaming (H6)
    ├── test_brain_model.py          # Feature schema (H1)
    ├── test_risk_guard.py           # Floor rounding (H3), re-quote (H8)
    ├── test_telemetry.py            # Epoch blackout (H2), timeout (H7)
    ├── test_notifier.py             # State flag dedup
    ├── test_main.py                 # Amnesia guard (H5), connection (H4)
    └── test_train.py                # Temporal split validation
```

---

## 6. Verification Plan

### 6.1 Automated Tests

```bash
# Full suite
python -m pytest tests/ -v --tb=short

# Coverage — target ≥ 85%
python -m pytest tests/ --cov=modules --cov-report=term-missing

# Critical gap-specific tests
python -m pytest tests/test_brain_model.py::test_feature_schema_alignment -v     # H1
python -m pytest tests/test_telemetry.py::test_epoch_blackout_comparison -v       # H2
python -m pytest tests/test_risk_guard.py::test_floor_rounding_lot -v             # H3
python -m pytest tests/test_main.py::test_connection_drop_recovery -v             # H4
python -m pytest tests/test_main.py::test_amnesia_guard_midday_restart -v         # H5
python -m pytest tests/test_data_engine.py::test_column_renaming_consistency -v   # H6
python -m pytest tests/test_telemetry.py::test_api_timeout_3s_fallback -v         # H7
python -m pytest tests/test_risk_guard.py::test_requote_fresh_tick_retry -v       # H8
python -m pytest tests/test_train.py::test_temporal_split_no_shuffle -v           # Leakage
```

### 6.2 Sandbox Testing Protocol

| Fase | Durasi | Mode | Tujuan | Kriteria Kelulusan |
|---|---|---|---|---|
| **Dry Run** | 3 hari | `dry_run: true` | Validasi pipeline tanpa eksekusi | Zero crash, Telegram works, all guards fire |
| **Demo Account** | **14 hari** | Demo $10 USC | Validasi filling, spread, **`contract_size`**, SL+ | FOK/IOC confirmed, lot sizing presisi |
| **Live Micro** | 14 hari | Real Cent $10 | Produksi penuh | DD < 15%, positive expectancy, no fatal error |

> [!IMPORTANT]
> **Selama 14 hari demo, wajib validasi:**
> 1. Tipe filling order broker (FOK vs IOC) — log dari `deteksi_filling_mode_broker()`
> 2. Ketahanan saat spread widening di pergantian sesi (NY close → Asia open)
> 3. **Nilai `mt5.symbol_info(symbol).trade_contract_size`** — bisa 100, 10, atau 1 tergantung broker. Pastikan lot sizing sesuai kapasitas margin
> 4. Amnesia guard berfungsi setelah manual restart mid-day

### 6.3 Checklist Pre-Production

- [ ] All unit tests PASS (coverage ≥ 85%)
- [ ] **H1** — Feature schema reorder tervalidasi
- [ ] **H2** — Epoch-based blackout tervalidasi (cek offset broker)
- [ ] **H3** — Floor rounding menghasilkan lot valid
- [ ] **H4** — Connection drop → skip loop + Telegram 1x
- [ ] **H5** — Mid-day restart TIDAK menimpa ekuitas awal
- [ ] **H6** — Ubah EMA period di config → bot tetap jalan
- [ ] **H7** — API timeout 3s → instant cache fallback
- [ ] **H8** — Re-quote retry menggunakan harga fresh
- [ ] Model SHA256 checksum match
- [ ] `.env` credential terisi, bukan plaintext di config
- [ ] Broker symbol confirmed & disimpan di config.yaml
- [ ] `contract_size` logged & validated saat demo
- [ ] Log rotation berfungsi (simulasi 7 hari)
- [ ] Telegram dedup — connection alert dikirim 1x saja per state change
- [ ] Telegram error dedup — error sama tidak dikirim berulang
- [ ] `--dry-run` mode berjalan 72 jam tanpa crash
- [ ] `train.py` temporal split — TIDAK ada shuffle
- [ ] `train.py` model accuracy > 55% pada test set (temporal)
- [ ] Watchdog restart via heartbeat staleness tested
- [ ] VPS auto-logon & startup.bat tested
- [ ] **H9** — Crash mid-candle + restart → TIDAK duplikat trade (baca `last_candle.txt`)
- [ ] **E1** — `daily_pnl.csv` write gagal saat file dibuka Excel → bot TETAP jalan
- [ ] **E2** — Window title `AegisCent` sinkron antara `startup.bat` & `watchdog.bat`
- [ ] **E3** — `contract_size` (100/10/1) logged & lot sizing sesuai kapasitas margin
- [ ] **E4** — Watchdog restart → log Python terekam di `startup.log` (cmd /c wrapper)
- [ ] **E5** — Cold start VPS → watchdog TIDAK trigger prematur (tunggu heartbeat terbentuk)
- [ ] **E6** — Lot final TIDAK mengandung float noise (round dynamic decimals)
- [ ] **H10** — Spread dihitung ulang dan dibatasi di dalam loop retry order
- [ ] **H11** — Pengiriman notifikasi Telegram non-blocking (background threading)
- [ ] **H12** — Validasi multi-terminal dengan argumen login/server dinamis
- [ ] **H13** — Watchdog mendeteksi hang/freeze terminal MT5 via status heartbeat python
- [ ] **H14** — Multi-instance isolation (sufiks nama instance pada file log, state, dan CMD title)
- [ ] **H15** — Watchdog mendeteksi terminal MT5 mati dan membuka ulang terminal MT5 (/portable)
- [ ] **H16** — Target labeling di train.py menggunakan spread_buffer (anti-noise)
- [ ] **H17** — Watchdog multi-terminal recovery mencocokkan path instalasi spesifik terminal MT5
- [ ] **H18** — Rekalkulasi SL/TP secara dinamis di dalam loop retry order saat re-quote
- [ ] **H19** — Hybrid Amnesia Guard menggunakan validasi isi file dan metadata modification date
- [ ] **H20** — Magic number isolation (isolasi transaksi dan filtering posisi aktif per instance)

---

## 7. Strategi Jangka Panjang (Roadmap v2.0+)

### Fase Pendek (1-3 Bulan)

| Item | Deskripsi |
|---|---|
| **Automated Retraining Cron** | Windows Task Scheduler → `train.py` setiap 30 hari |
| **Model Accuracy Monitor** | Rolling win rate alert jika < 50% selama 2 minggu |
| **Multi-Symbol Support** | Config per-symbol → EURUSD, GBPUSD |
| **Web Dashboard** | Flask/FastAPI monitoring real-time |
| **Equity Curve Analytics** | Auto-generate weekly/monthly report dari `daily_pnl.csv` |

### Fase Menengah (3-6 Bulan)

| Item | Deskripsi |
|---|---|
| **Ensemble Model** | XGBoost + LightGBM + CatBoost voting |
| **Adaptive Confidence** | Dynamic threshold berdasarkan recent win rate |
| **Multi-Timeframe** | Filter M15 + konfirmasi H1/H4 |
| **Risk Parity** | Volatility-adjusted position sizing |

### Fase Panjang (6-12 Bulan)

| Item | Deskripsi |
|---|---|
| **Deep Learning** | LSTM/Transformer time-series |
| **Sentiment Analysis** | NLP berita ekonomi |
| **Docker + Cloud** | Containerized deployment |

---

## 8. Analisis Risiko & Mitigasi (Complete)

```mermaid
graph LR
    subgraph CRITICAL["🔴 Risiko Kritis — 8 Hidden Gaps"]
        H1R["H1: Feature Misalign<br/>(Silent Bad Predict)"]
        H2R["H2: Timezone Offset<br/>(News Shift 2-3h)"]
        H3R["H3: Invalid Volume<br/>(Order Reject)"]
        H4R["H4: Stale Data<br/>(Broker Disconnect)"]
        H5R["H5: Drawdown Amnesia<br/>(CB Bypass)"]
        H6R["H6: Config Param Drift<br/>(Bot Crash)"]
        H7R["H7: API Blocking<br/>(Loop Stall)"]
        H8R["H8: Stale Price<br/>(Retry Waste)"]
    end

    subgraph MITIGATION["✅ Mitigasi"]
        M1["Schema Validation<br/>+ Column Rename"]
        M2["Epoch-Based<br/>Comparison"]
        M3["math.floor()<br/>Rounding"]
        M4["terminal_info()<br/>.connected"]
        M5["File mtime Check<br/>Before Overwrite"]
        M6["Role-Based Naming<br/>in data_engine"]
        M7["timeout=3s<br/>+ JSON Cache"]
        M8["Re-fetch Tick<br/>Every Attempt"]
    end

    H1R --> M1
    H2R --> M2
    H3R --> M3
    H4R --> M4
    H5R --> M5
    H6R --> M6
    H7R --> M7
    H8R --> M8
```

---

## 9. Keputusan Desain Final (Confirmed & Validated)

| # | Keputusan | Status | Validasi Tambahan |
|---|---|---|---|
| Q1 | `train.py` pipeline wajib | ✅ Final | **Temporal split** (bukan shuffle). Look-ahead leakage dicegah |
| Q2 | Telegram wajib | ✅ Final | **State flag dedup** — alert hanya saat status berubah. Anti rate-limit |
| Q3 | Simbol dinamis via config | ✅ Final | **`contract_size` bervariasi** (100/10/1). Validasi di demo period |
| Q4 | VPS: Win 2019/2022, 2vCPU, 4GB | ✅ Final | MT5 butuh Windows DLL native. Lokasi dekat server broker |
| Q5 | Python 3.11 | ✅ Final | Performa + dependensi stabil |
| Q6 | Demo 14 hari → Real Cent | ✅ Final | Validasi: FOK/IOC, spread, contract_size, lot precision |
| Q7 | Dry Run mode | ✅ Final | 3 hari pertama tanpa eksekusi |

---

## Proposed Execution Order

```
Fase 1 (Hari 1-2)   → Foundation: requirements.txt, config.yaml, .env, .gitignore, venv
Fase 2 (Hari 3-8)   → Core: data_engine.py, brain_model.py, risk_guard.py, telemetry.py, notifier.py, train.py
Fase 3 (Hari 9-13)  → Integration: main.py (6 lapis proteksi + candle persistence), end-to-end wiring, dry-run
Fase 4 (Hari 14-18) → Hardening: 7 test files, startup.bat, watchdog.bat (production-ready), deployment
```

> [!TIP]
> Implementation Plan v3.2 sudah **FINAL** — semua celah tertangani (**25 total**), semua pertanyaan terjawab & tervalidasi. Setelah Anda approve, saya langsung eksekusi dari **Fase 1: Foundation**.
