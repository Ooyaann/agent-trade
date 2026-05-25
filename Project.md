🛡️ Panduan Implementasi Komprehensif: AegisCent v1.3

Sistem Perdagangan Kuantitatif Otomatis (XAU/USD M15) - Edisi Siap Produksi

Dokumen ini berfungsi sebagai panduan implementasi praktis dan referensi arsitektur teknis untuk AegisCent v1.3. Sistem ini merupakan bot trading otomatis penuh (fully autonomous) yang mengintegrasikan kecerdasan buatan berbasis XGBoost Classifier dengan platform MetaTrader 5 (MT5) menggunakan Python.

AegisCent v1.3 dikalibrasi secara khusus untuk menghadapi liarnya volatilitas emas (XAU/USD) pada timeframe M15 dengan ketahanan modal mikro super ketat, dimulai dari $10 (1.000 USC / Unit Sen).

📋 DAFTAR ISI

Filosofi & PRD Overview (Evolusi v1.3)

Struktur Direktori Proyek

Arsitektur Data & Rekayasa Fitur (Modul A)

Sistem Inferensi & Filter Rezim Pasar (Modul B)

Barikade Risiko & Eksekusi Presisi (Modul C)

Telemetry, News Bypass & Circuit Breaker (Modul D)

Orkestrator Loop Utama (main.py)

File Konfigurasi (config.yaml)

Panduan Deployment VPS (Session 1 GUI)

Analisis Kelayakan Finansial & Scale-Up

1. FILOSOFI & PRD OVERVIEW (EVOLUSI v1.3)

Trading emas dengan modal $10 membutuhkan presisi tanpa kompromi. Kesalahan 1 pip pada lot yang salah dapat menghancurkan seluruh ekuitas dalam hitungan detik. Versi 1.3 ini memecahkan 4 bug logika fatal yang sering ditemui saat mentransisikan sistem trading teoritis (backtest) ke akun riil (live):

Under-Lot Abort Protection (Koreksi #1): Menghindari eksekusi lot paksa dari broker. Jika lot dinamis terkecil Anda secara matematis berada di bawah batas minimum broker (volume_min = 0.01 lot), sistem akan membatalkan order daripada memaksa melakukan entri dengan lot minimum yang melanggar toleransi risiko harian Anda.

Keuntungan SL+ Direksional (Koreksi #2): Perhitungan keuntungan berjalan untuk modifikasi Breakeven (BE+) tidak lagi menggunakan fungsi absolut abs(). Keuntungan dihitung secara direksional berdasarkan tipe posisi (POSITION_TYPE_BUY atau POSITION_TYPE_SELL), mencegah pergeseran SL prematur saat posisi sedang merugi.

Pencegahan Double-Entry (Koreksi #3): Logika loop dikunci menggunakan timestamp lilin (last_processed_candle_time). Bot hanya diizinkan mengambil keputusan sekali saja pada setiap terbentuknya bar M15 baru, mengeliminasi risiko pembukaan posisi berulang pada lilin yang sama.

Normalisasi Naive DateTime (Koreksi #4): String penanggalan dari API JBlanked eksternal di-strip zona waktunya menjadi naive UTC (replace(tzinfo=None)) agar tidak memicu TypeError saat dibandingkan dengan waktu server broker MT5.

Lapisan Filter Penguat Win Rate

Untuk memastikan kualitas sinyal terbaik, Modul B tidak hanya mengandalkan prediksi XGBoost, melainkan menyaringnya dengan 3 lapis kondisi pasar teknikal:

Tren Kuat (ADX Filter): ADX(14) wajib $\ge 20$. Menghindari fase sideways yang penuh sinyal palsu.

Anti-Fomo (RSI Filter): Dilarang BUY jika RSI $\ge 70$ (Overbought), dilarang SELL jika RSI $\le 30$ (Oversold).

Partisipasi Pasar (Volume Filter): Volume transaksi berjalan wajib lebih tinggi daripada rata-rata Volume MA-20 untuk memastikan adanya dorongan volatilitas yang valid.

2. STRUKTUR DIREKTORI PROYEK

Buatlah folder proyek di VPS Windows Anda dengan struktur direktori berikut:

ai_trading_agent/
│
├── main.py                      # Orkestrator & Loop Utama Agen
├── config.yaml                  # File Konfigurasi Parameter Global
├── startup.bat                  # Script Auto-Start Windows (shell:startup)
├── requirements.txt             # Dependensi Python Proyek
│
├── modules/
│   ├── __init__.py
│   ├── data_engine.py           # Modul A: Pengolah Data & Fitur
│   ├── brain_model.py           # Modul B: Engine Inferensi & Filter ML
│   ├── risk_guard.py            # Modul C: Lot Dinamis, SL+, & Eksekusi Order
│   └── telemetry.py             # Modul D: Sensor Berita & Drawdown Harian
│
├── model/
│   └── xgb_xauusd.pkl           # Binary Model XGBoost Terlatih (Hasil Offline Training)
│
└── logs/
    ├── agent_YYYY-MM-DD.log     # Log Aktivitas Agen
    └── daily_start_equity.txt   # Penyimpan Nilai Ekuitas Tengah Hari (UTC)


3. ARSITEKTUR DATA & REKAYASA FITUR (MODUL A)

Modul data_engine.py bertanggung jawab menarik data OHLCV dari terminal MT5 secara real-time dan melakukan kalkulasi fitur teknikal.

Selama live trading, bar berjalan (index 0) nilainya belum menetap (unclosed). Untuk mencegah bias prediktif akibat fluktuasi nilai indikator di dalam bar berjalan (tick-chasing), bar index 0 dipangkas habis (df.iloc[:-1]), dan data fitur murni diekstrak dari bar index 1 (bar closed terakhir).

modules/data_engine.py

# -*- coding: utf-8 -*-
import pandas as pd
import pandas_ta as ta
import MetaTrader5 as mt5
import logging

logger = logging.getLogger("AegisCent.DataEngine")

def dapatkan_dan_proses_data(symbol, timeframe, n_bars=500, live_inference=True):
    """
    Mengambil data bar dari MT5 dan melakukan kalkulasi fitur teknikal.
    live_inference: Set True jika berjalan di live loop untuk membuang unclosed candle.
    """
    rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, n_bars)
    if rates is None or len(rates) < 200:
        logger.error("Gagal mengambil data historis yang cukup dari terminal MT5.")
        return None
        
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    
    # TRUNCATION UNCLOSED CANDLE: Buang lilin berjalan (index 0) untuk menghindari bias tick-chasing
    if live_inference:
        df = df.iloc[:-1].copy()
        logger.debug("Live Inference: Mengabaikan lilin berjalan (Index 0).")
        
    # Hitung Indikator Utama menggunakan pandas_ta
    df['ema50'] = ta.ema(df['close'], length=50)
    df['ema200'] = ta.ema(df['close'], length=200)
    
    macd_df = ta.macd(df['close'], fast=12, slow=26, signal=9)
    df['macd'] = macd_df['MACD_12_26_9']
    df['macd_sig'] = macd_df['MACDs_12_26_9']
    df['macd_hist'] = macd_df['MACDh_12_26_9']
    
    df['atr14'] = ta.atr(df['high'], df['low'], df['close'], length=14)
    
    # Indikator Pengukur Kekuatan Sinyal & Rezim Pasar (Win Rate Booster)
    adx_df = ta.adx(df['high'], df['low'], df['close'], length=14)
    df['adx'] = adx_df['ADX_14']
    df['rsi'] = ta.rsi(df['close'], length=14)
    df['volume_ma'] = ta.sma(df['tick_volume'], length=20)
    
    # Fitur Diferensiasi & Struktur Sinyal
    df['ema_cross'] = (df['ema50'] > df['ema200']).astype(int)
    df['ema_diff_p'] = (df['ema50'] - df['ema200']) / df['close'] * 100
    
    # Fitur Sesi Pasar Terintegrasi (Menggunakan Waktu UTC Broker)
    hour_utc = df['time'].dt.hour
    df['sess_asia'] = ((hour_utc >= 0) & (hour_utc < 8)).astype(int)
    df['sess_ldn'] = ((hour_utc >= 7) & (hour_utc < 16)).astype(int)
    df['sess_ny'] = ((hour_utc >= 12) & (hour_utc < 21)).astype(int)
    
    # Buang NaN hasil kalkulasi moving average awal
    df.dropna(subset=['ema200', 'macd', 'atr14', 'adx', 'rsi', 'volume_ma'], inplace=True)
    return df


4. SISTEM INFERENSI & FILTER REZIM PASAR (MODUL B)

Modul brain_model.py memuat model biner XGBoost yang telah diekspor (xgb_xauusd.pkl) dan mengevaluasi probabilitas arah bar berikutnya. Keputusan baru hanya disetujui jika memenuhi syarat ambang batas keyakinan serta terverifikasi oleh filter ADX, RSI, dan Volume secara bersamaan.

modules/brain_model.py

# -*- coding: utf-8 -*-
import joblib
import logging

logger = logging.getLogger("AegisCent.BrainModel")

class BrainEngine:
    def __init__(self, model_path, confidence_threshold=0.75):
        self.model = joblib.load(model_path)
        self.confidence_threshold = confidence_threshold
        self.features = ['ema50','ema200','ema_cross','ema_diff_p',
                         'macd','macd_sig','macd_hist','atr14',
                         'sess_asia','sess_ldn','sess_ny']
                         
    def prediksi_sinyal(self, feature_df):
        """
        Mengevaluasi bar data terakhir untuk keputusan BUY (1), SELL (0), atau HOLD (None).
        Menerapkan filter ADX, RSI, dan Volume MA secara bertahap.
        """
        last_row = feature_df.iloc[-1]
        current_adx = last_row['adx']
        current_rsi = last_row['rsi']
        current_vol = last_row['tick_volume']
        vol_ma = last_row['volume_ma']
        
        # 1. ADX Filter: Tren harus terarah (ADX >= 20.0)
        if current_adx < 20.0:
            logger.info(f"[ADX FILTER] Sinyal Dilewati. Pasar Sideways (ADX: {current_adx:.2f} < 20.0)")
            return None, 0.0
            
        # 2. Volume Filter: Volatilitas didukung volume transaksi yang valid
        if current_vol < vol_ma:
            logger.info(f"[VOLUME FILTER] Sinyal Dilewati. Volume rendah ({current_vol} < Volume MA {vol_ma:.1f})")
            return None, 0.0
            
        # Ekstrak matriks fitur input
        x_vector = last_row[self.features].values.reshape(1, -1)
        
        # Hitung Probabilitas
        probabilities = self.model.predict_proba(x_vector)[0]
        prob_sell, prob_buy = probabilities[0], probabilities[1]
        confidence = max(prob_sell, prob_buy)
        
        # Validasi Confidence Threshold
        if confidence < self.confidence_threshold:
            logger.info(f"[BRAIN] Sinyal Dilewati. Confidence rendah: {confidence:.2f} < {self.confidence_threshold}")
            return None, confidence
            
        signal = 1 if prob_buy >= self.confidence_threshold else 0
        
        # 3. RSI Filter: Proteksi Anti-Fomo (Mencegah beli di puncak atau jual di lembah)
        if signal == 1 and current_rsi >= 70.0:
            logger.info(f"[RSI FILTER] Sinyal BUY Dibatalkan secara preventif. Kondisi Overbought (RSI: {current_rsi:.2f})")
            return None, confidence
        elif signal == 0 and current_rsi <= 30.0:
            logger.info(f"[RSI FILTER] Sinyal SELL Dibatalkan secara preventif. Kondisi Oversold (RSI: {current_rsi:.2f})")
            return None, confidence
            
        logger.info(f"[BRAIN SIGNAL ACCEPTED] Sinyal: {'BUY' if signal == 1 else 'SELL'} | Confidence: {confidence:.4f} | ADX: {current_adx:.2f} | RSI: {current_rsi:.2f}")
        return signal, confidence


5. BARIKADE RISIKO & EKSEKUSI PRESISI (MODUL C)

Modul risk_guard.py melakukan perhitungan lot dinamis, mendeteksi pengisian transaksi (filling mode) yang didukung broker secara dinamis, mengelola pergeseran Stop Loss ke titik impas (Breakeven), serta mengeksekusi order dengan filter spread dan mekanisme retry otomatis.

🧮 Rumus Perhitungan Lot Dinamis & Adaptasi Sandbox

Besar lot dinamis dihitung menggunakan formula:

$$Lot = \frac{\text{Equity} \times \text{Risk \%}}{\text{SL Distance} \times \text{Contract Size}}$$

Untuk akun dengan ekuitas kurang dari $50 (5.000 USC), sistem otomatis menerapkan Sandbox Risk Adaptation (menaikkan toleransi risiko per trade ke batas maksimal 3%) agar nilai lot tidak jatuh di bawah batas minimal broker (0.01 lot sen) yang berujung pada lumpuhnya transaksi akibat sistem proteksi Under-Lot Abort.

modules/risk_guard.py

# -*- coding: utf-8 -*-
import logging
import time
import MetaTrader5 as mt5

logger = logging.getLogger("AegisCent.RiskGuard")

def hitung_volume_lot_cent(symbol, equity_usc, config, stop_loss_price_distance):
    """
    Menghitung ukuran lot secara dinamis untuk akun Cent.
    Menerapkan 'Sandbox Risk Adaptation' untuk akun mikro di bawah $50 (5000 USC).
    """
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        logger.error(f"Simbol {symbol} tidak ditemukan di terminal broker.")
        return 0.0
        
    contract_size = symbol_info.trade_contract_size
    
    # SANDBOX RISK ADAPTATION: Menaikkan toleransi risiko ke batas maksimal jika modal mikro
    risk_pct = config['risk']['risk_per_trade_pct']
    if equity_usc < 5000.0:
        risk_pct = config['risk']['max_risk_per_trade_pct']  # Naikkan ke 3%
        logger.debug(f"[SANDBOX MODE] Mengaktifkan alokasi risiko adaptif {risk_pct*100:.1f}%")
        
    allowed_risk_usc = equity_usc * risk_pct
    risk_per_full_lot = stop_loss_price_distance * contract_size
    
    if risk_per_full_lot <= 0:
        logger.warning("Risiko per lot bernilai nol atau negatif. Membatalkan kalkulasi.")
        return 0.0
        
    calculated_lot = allowed_risk_usc / risk_per_full_lot
    
    # PROTEKSI UNDER-LOT ABORT: Batalkan transaksi jika kekuatan modal tidak memadai untuk lot terkecil
    if calculated_lot < symbol_info.volume_min:
        logger.critical(
            f"[UNDER-LOT ABORT] Perhitungan lot ({calculated_lot:.6f}) berada di bawah batas minimum broker ({symbol_info.volume_min:.2f}). "
            f"Eksekusi dibatalkan demi keamanan ekuitas."
        )
        return 0.0
        
    # Klem lot agar berada di batas volume resmi broker
    safe_lot = max(symbol_info.volume_min, min(symbol_info.volume_max, calculated_lot))
    
    # Bulatkan sesuai volume_step pialang (biasanya 0.01)
    volume_step = symbol_info.volume_step
    final_lot = round(safe_lot / volume_step) * volume_step
    return final_lot


def deteksi_filling_mode_broker(symbol):
    """Membaca bitmask filling mode yang didukung simbol broker secara dinamis."""
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        return mt5.ORDER_FILLING_RETURN
    filling_flags = symbol_info.filling_mode
    if filling_flags & mt5.SYMBOL_FILLING_FOK:
        return mt5.ORDER_FILLING_FOK
    elif filling_flags & mt5.SYMBOL_FILLING_IOC:
        return mt5.ORDER_FILLING_IOC
    else:
        return mt5.ORDER_FILLING_RETURN


def monitor_and_apply_sl_plus(position, current_atr, config):
    """
    Memantau posisi berjalan dan menggeser SL ke titik impas (BE+) atau Trailing Stop.
    CRITICAL FIX v1.3: Perhitungan keuntungan berjalan direksional menggunakan POSITION_TYPE (BEBAS BUG ABSOLUT).
    """
    ticket = position.ticket
    entry_price = position.price_open
    current_sl = position.sl
    current_tp = position.tp
    position_type = position.type  # 0 = BUY, 1 = SELL
    symbol = position.symbol
    
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None or not (tick := mt5.symbol_info_tick(symbol)):
        return
        
    current_price = tick.bid if position_type == mt5.POSITION_TYPE_BUY else tick.ask
    
    # CRITICAL FIX: Menghitung profit berjalan secara DIREKSIONAL (Hapus fungsi abs())
    if position_type == mt5.POSITION_TYPE_BUY:
        floating_profit_points = (current_price - entry_price) / symbol_info.point
    elif position_type == mt5.POSITION_TYPE_SELL:
        floating_profit_points = (entry_price - current_price) / symbol_info.point
    else:
        return

    sl_cfg = config['risk']['sl_plus']

    # 1. LOGIKA BREAKEVEN (BE+)
    if sl_cfg['enable_breakeven']:
        trigger_dist_points = (current_atr * sl_cfg['be_trigger_atr_multiplier']) / symbol_info.point
        lock_points = sl_cfg['be_lock_profit_points']
        
        if position_type == mt5.POSITION_TYPE_BUY:
            target_be_sl = entry_price + (lock_points * symbol_info.point)
            is_sl_already_positive = current_sl >= entry_price
        else:
            target_be_sl = entry_price - (lock_points * symbol_info.point)
            is_sl_already_positive = (current_sl <= entry_price and current_sl != 0)

        # Hanya jalankan Breakeven jika profit menguntungkan dan SL belum dipindahkan ke BE
        if floating_profit_points >= trigger_dist_points and not is_sl_already_positive:
            stops_lvl_price = symbol_info.stops_level * symbol_info.point
            
            # Pastikan jarak modifikasi tidak melanggar stops_level minimum broker
            if abs(current_price - target_be_sl) >= stops_lvl_price:
                success = modify_position_sl(ticket, target_be_sl, current_tp, symbol_info.digits)
                if success:
                    logger.info(f"[BE+] SL Tiket #{ticket} digeser ke level {target_be_sl:.2f}")
            else:
                logger.warning(f"[BE+] Modifikasi ditunda sementara. Target SL melanggar minimum stops_level broker.")
            return

    # 2. LOGIKA TRAILING STOP (TS) (DEFAULT: OFF UNTUK $10 KARENA RAWAN WHIPSAW EMAS)
    if sl_cfg['enable_trailing_stop']:
        ts_trigger_points = (current_atr * sl_cfg['ts_trigger_atr_multiplier']) / symbol_info.point
        ts_safety_gap_price = current_atr * sl_cfg['ts_distance_atr_multiplier']
        min_delta_price = sl_cfg['min_sl_modification_points'] * symbol_info.point
        
        if floating_profit_points >= ts_trigger_points:
            if position_type == mt5.POSITION_TYPE_BUY:
                potential_new_sl = current_price - ts_safety_gap_price
                if potential_new_sl > (current_sl + min_delta_price):
                    modify_position_sl(ticket, potential_new_sl, current_tp, symbol_info.digits)
                    logger.info(f"[TS] SL BUY Naik ke {potential_new_sl:.2f} (Tiket #{ticket})")
            else:
                potential_new_sl = current_price + ts_safety_gap_price
                if potential_new_sl < (current_sl - min_delta_price) or current_sl == 0:
                    modify_position_sl(ticket, potential_new_sl, current_tp, symbol_info.digits)
                    logger.info(f"[TS] SL SELL Turun ke {potential_new_sl:.2f} (Tiket #{ticket})")


def modify_position_sl(ticket, new_sl, current_tp, digits):
    """Mengirim request modifikasi perubahan SL/TP ke broker."""
    new_sl = round(new_sl, digits)
    current_tp = round(current_tp, digits)
    
    request = {
        "action": mt5.TRADE_ACTION_SLTP,
        "position": ticket,
        "sl": new_sl,
        "tp": current_tp
    }
    result = mt5.order_send(request)
    if result.retcode != mt5.TRADE_RETCODE_DONE:
        logger.error(f"Gagal modifikasi SL+ tiket #{ticket}: {result.comment} ({result.retcode})")
        return False
    return True


def execute_order(symbol, order_type, lot, sl_price, tp_price, config):
    """Mengeksekusi order dengan filter spread, deteksi filling otomatis, dan retry loop."""
    if lot <= 0.0:
        logger.warning("[EXECUTION] Order dibatalkan secara preventif karena Lot bernilai 0.0.")
        return False

    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None or not (tick := mt5.symbol_info_tick(symbol)):
        return False
        
    # Validasi Filter Spread (dalam unit harga berjalan)
    current_spread = tick.ask - tick.bid
    max_allowed_spread = config['risk']['max_spread']
    
    if current_spread > max_allowed_spread:
        logger.warning(f"[SPREAD FILTER] Order ditolak. Spread berjalan {current_spread:.2f} > batas maksimal {max_allowed_spread:.2f}")
        return False
        
    filling_mode = deteksi_filling_mode_broker(symbol)
    deviation = config['risk']['order_deviation']
    price = tick.ask if order_type == mt5.ORDER_TYPE_BUY else tick.bid
    
    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": float(lot),
        "type": order_type,
        "price": price,
        "sl": round(sl_price, symbol_info.digits),
        "tp": round(tp_price, symbol_info.digits),
        "deviation": deviation,
        "magic": 11022026,
        "comment": "AegisCent v1.3 Execution",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": filling_mode
    }
    
    max_retries = config['risk']['max_order_retries']
    for attempt in range(1, max_retries + 1):
        logger.info(f"[EXECUTION] Mengirim order {symbol} | Lot: {lot} (Percobaan {attempt}/{max_retries})")
        result = mt5.order_send(request)
        
        if result.retcode == mt5.TRADE_RETCODE_DONE:
            logger.info(f"[ORDER SUCCESS] Eksekusi Berhasil! Tiket #{result.order} pada harga {result.price}")
            return True
        else:
            logger.warning(f"[EXECUTION FAILED] Percobaan {attempt} Gagal: {result.comment} ({result.retcode})")
            if result.retcode in [mt5.TRADE_RETCODE_REQUOTE, mt5.TRADE_RETCODE_CONNECTION, mt5.TRADE_RETCODE_PRICE_OFF]:
                time.sleep(3)
                new_tick = mt5.symbol_info_tick(symbol)
                if new_tick:
                    request["price"] = new_tick.ask if order_type == mt5.ORDER_TYPE_BUY else new_tick.bid
            else:
                break
                
    logger.error(f"[EXECUTION FATAL] Perintah transaksi gagal dieksekusi total.")
    return False


6. TELEMETRY, NEWS BYPASS & CIRCUIT BREAKER (MODUL D)

Modul telemetry.py me-bypass sistem deteksi Cloudflare milik ForexFactory dengan mengalihkan sensor berita ke JBlanked JSON API. Modul ini juga bertanggung jawab memantau tingkat drawdown ekuitas harian guna mematikan sistem secara otomatis jika menyentuh batas kritis drawdown harian sebesar 15%.

modules/telemetry.py

# -*- coding: utf-8 -*-
import requests
import logging
import MetaTrader5 as mt5

logger = logging.getLogger("AegisCent.Telemetry")

def dapatkan_jadwal_berita_aman():
    """
    Mengambil jadwal rilis berita ekonomi berdampak tinggi khusus USD.
    API terstruktur bebas hambatan Cloudflare.
    """
    url_endpoint = "[https://www.jblanked.com/news/api/forex-factory/calendar/week/](https://www.jblanked.com/news/api/forex-factory/calendar/week/)"
    try:
        respon = requests.get(url_endpoint, timeout=8)
        if respon.status_code == 200:
            kalender = respon.json()
            berita_usd_high = [
                event for event in kalender
                if event.get('currency') == 'USD' and event.get('impact') == 'High'
            ]
            return berita_usd_high
    except requests.exceptions.RequestException as e:
        logger.critical(f"Telemetry API Connection Error: {e}. Memicu safety default mode.")
    return None

def is_in_news_blackout(broker_utc_time, berita_list):
    """
    Menentukan apakah waktu server broker masuk dalam jendela blackout berita.
    """
    if berita_list is None:
        return True # Safety default jika API berita down
    for event in berita_list:
        event_time_str = event.get('datetime_utc')
        if event_time_str:
            from datetime import datetime
            # CRITICAL FIX: Penanganan naive UTC datetime & format timezone 'Z' untuk kompatibilitas Python 3.10+
            if event_time_str.endswith('Z'):
                event_time_str = event_time_str[:-1] + '+00:00'
            event_dt = datetime.fromisoformat(event_time_str).replace(tzinfo=None)
            delta_minutes = (event_dt - broker_utc_time).total_seconds() / 60
            
            # Blackout window: 60 menit sebelum hingga 30 menit setelah rilis berita
            if -60 <= delta_minutes <= 30:
                return True
    return False

def check_circuit_breaker(daily_start_equity_usc):
    """Mematikan sistem otomatis jika ekuitas harian menyusut >= 15%."""
    account_info = mt5.account_info()
    if account_info is None:
        return False
    current_equity = account_info.equity
    drawdown_pct = (daily_start_equity_usc - current_equity) / daily_start_equity_usc * 100
    if drawdown_pct >= 15.0:
        logger.critical(f"[CIRCUIT BREAKER TRIGGERED] Drawdown harian mencapai {drawdown_pct:.2f}%!")
        return True
    return False


7. ORKESTRATOR LOOP UTAMA (main.py)

File main.py adalah jembatan utama yang mengawasi jalannya seluruh sub-sistem. File ini bertugas melacak pergantian candle untuk mencegah order ganda (double-entry) pada bar yang sama, menguji circuit breaker harian, serta melacak dan memperbarui posisi terbuka.

main.py

# -*- coding: utf-8 -*-
import os, sys, time, yaml, logging
from datetime import datetime, timezone
import MetaTrader5 as mt5

from modules.data_engine import dapatkan_dan_proses_data
from modules.brain_model import BrainEngine
from modules.risk_guard import hitung_volume_lot_cent, monitor_and_apply_sl_plus, execute_order
from modules.telemetry import dapatkan_jadwal_berita_aman, is_in_news_blackout, check_circuit_breaker

# Mempersiapkan Folder Log & Setup Logging
os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        logging.FileHandler(os.path.join("logs", f"agent_{datetime.now().strftime('%Y-%m-%d')}.log")),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger("AegisCent.Main")

def muat_konfigurasi():
    with open("config.yaml", "r") as f:
        return yaml.safe_load(f)

def hubungkan_mt5(symbol):
    """Inisialisasi koneksi ke terminal MT5 desktop."""
    if not mt5.initialize():
        logger.error(f"Inisialisasi MT5 GAGAL: {mt5.last_error()}")
        return False
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        logger.error(f"Simbol {symbol} tidak ditemukan di terminal pialang.")
        mt5.shutdown()
        return False
    if not symbol_info.visible:
        if not mt5.symbol_select(symbol, True):
            logger.error(f"Gagal memunculkan simbol {symbol} di Market Watch.")
            mt5.shutdown()
            return False
    return True

def dapatkan_equity_awal_harian(equity_sekarang):
    """Melacak ekuitas awal harian dan menyimpannya di file lokal untuk mengantisipasi VPS restart."""
    path_file = os.path.join("logs", "daily_start_equity.txt")
    hari_ini = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if os.path.exists(path_file):
        with open(path_file, "r") as f:
            baris = f.read().split(",")
            if len(baris) == 2 and baris[0] == hari_ini:
                return float(baris[1])
    with open(path_file, "w") as f:
        f.write(f"{hari_ini},{equity_sekarang}")
    logger.info(f"Ekuitas awal hari baru ({hari_ini}) dicatat: {equity_sekarang:.2f} USC")
    return equity_sekarang

def main():
    logger.info("Memulai AegisCent v1.3 — AI Trading Agent...")
    config = muat_konfigurasi()
    symbol, tf_str = config['agent']['symbol'], config['agent']['timeframe']
    
    if not hubungkan_mt5(symbol):
        sys.exit(1)
        
    timeframe = mt5.TIMEFRAME_M15 if tf_str == "M15" else mt5.TIMEFRAME_H1
    brain = BrainEngine(config['model']['path'], config['model']['confidence_threshold'])
    berita_list = dapatkan_jadwal_berita_aman()
    waktu_ambil_berita_terakhir = time.time()
    
    # PELECEHAN DOUBLE-ENTRY PREVENTER: Menghindari entri berulang pada lilin yang sama
    last_processed_candle_time = None
    
    try:
        while True:
            account_info = mt5.account_info()
            if account_info is None:
                time.sleep(15)
                continue
                
            equity_sekarang = account_info.equity
            # Ekuitas awal harian dinamis (tidak dihardcode di angka 1000.0)
            daily_start_equity = dapatkan_equity_awal_harian(equity_sekarang)
            
            # Cek Batasan Drawdown Harian
            if check_circuit_breaker(daily_start_equity):
                logger.critical("Shutdown AegisCent secara permanen akibat pemicu Circuit Breaker harian.")
                sys.exit(1)
                
            # Monitor & Apply SL+ pada posisi berjalan (Breakeven & Trailing Stop)
            posisi_aktif = mt5.positions_get(symbol=symbol)
            temp_df = dapatkan_dan_proses_data(symbol, timeframe, n_bars=50, live_inference=True)
            if temp_df is not None and len(temp_df) > 0 and posisi_aktif:
                atr_terkini = temp_df['atr14'].iloc[-1]
                for pos in posisi_aktif:
                    monitor_and_apply_sl_plus(pos, atr_terkini, config)
            
            # Cek Waktu Candle M15 Terkini
            rates_check = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1)
            if rates_check is None or len(rates_check) == 0:
                time.sleep(15)
                continue
                
            current_candle_time = int(rates_check[0]['time'])
            
            # Jika masih di dalam candle yang sama, lewati fase prediksi (Mencegah Double-Entry)
            if last_processed_candle_time is not None and current_candle_time <= last_processed_candle_time:
                time.sleep(15)
                continue
                
            # Ambil data inferensi terpotong (Mengabaikan candle unclosed index 0)
            fitur_df = dapatkan_dan_proses_data(symbol, timeframe, n_bars=500, live_inference=True)
            if fitur_df is None or len(posisi_aktif) > 0:
                last_processed_candle_time = current_candle_time
                continue
                
            # Cek News Blackout
            tick_terakhir = mt5.symbol_info_tick(symbol)
            if tick_terakhir is None:
                time.sleep(15)
                continue
            waktu_server_broker = datetime.fromtimestamp(tick_terakhir.time, tz=timezone.utc).replace(tzinfo=None)
            blackout_aktif = is_in_news_blackout(waktu_server_broker, berita_list)
            
            if blackout_aktif:
                logger.info("[NEWS BLACKOUT ACTIVE] Sinyal baru diabaikan secara preventif.")
                last_processed_candle_time = current_candle_time
                continue
                
            # Ambil Sinyal Prediksi
            signal, confidence = brain.prediksi_sinyal(fitur_df)
            if signal is not None:
                atr_terkini = fitur_df['atr14'].iloc[-1]
                distance_sl = atr_terkini * config['risk']['atr_sl_multiplier']
                
                # Dynamic lot sizing adaptif
                lot = hitung_volume_lot_cent(symbol, equity_sekarang, config, distance_sl)
                if lot > 0.0:
                    tick_price = mt5.symbol_info_tick(symbol)
                    entry = tick_price.ask if signal == 1 else tick_price.bid
                    sl_target = entry - distance_sl if signal == 1 else entry + distance_sl
                    tp_target = entry + (distance_sl * config['risk']['tp_sl_ratio']) if signal == 1 else entry - (distance_sl * config['risk']['tp_sl_ratio'])
                    
                    execute_order(symbol, mt5.ORDER_TYPE_BUY if signal == 1 else mt5.ORDER_TYPE_SELL, lot, sl_target, tp_target, config)
                    
            last_processed_candle_time = current_candle_time
            time.sleep(config['agent']['loop_interval_seconds'])
            
    except KeyboardInterrupt:
        logger.info("Agen dimatikan oleh pengguna.")
    finally:
        mt5.shutdown()

if __name__ == "__main__":
    main()


8. FILE KONFIGURASI (config.yaml)

Pastikan file konfigurasi ini diletakkan di root direktori proyek Anda. Semua parameter risiko untuk akun sandbox mikro telah disesuaikan secara default.

config.yaml

# config.yaml — AegisCent Production Config v1.3
agent:
  symbol: "XAUUSD"               # Sesuaikan otomatis jika broker Anda menggunakan sufiks (GOLD.c / XAUUSDc)
  timeframe: "M15"
  loop_interval_seconds: 60
 
model:
  path: "model/xgb_xauusd.pkl"
  confidence_threshold: 0.75
  features: ['ema50','ema200','ema_cross','ema_diff_p',
             'macd','macd_sig','macd_hist','atr14',
             'sess_asia','sess_ldn','sess_ny']
 
risk:
  risk_per_trade_pct: 0.01       # 1% dari ekuitas per trade (Konservatif)
  max_risk_per_trade_pct: 0.03   # 3% alokasi risiko adaptif khusus portofolio mikro < $50
  atr_sl_multiplier: 2.5         # Stop Loss diatur 2.5x ATR harian
  tp_sl_ratio: 1.5               # Rasio Risk-to-Reward (RR) sehat 1:1.5
  min_sl_pips: 50
  max_spread: 3.0                # Spread filter maksimum (3.0 USD / 300 points)
  max_positions: 1
  order_deviation: 50
  max_order_retries: 2
  sl_plus:
    enable_breakeven: true       # DEFAULT: ON (Perlindungan modal utama)
    be_trigger_atr_multiplier: 1.0
    be_lock_profit_points: 15    # Mengunci profit sebesar 1.5 pips di atas harga entry untuk menutup biaya komisi
    enable_trailing_stop: false  # DEFAULT: OFF (Dihindari untuk akun $10 karena rawan whipsaw emas)
    ts_trigger_atr_multiplier: 1.5
    ts_distance_atr_multiplier: 2.0
    min_sl_modification_points: 20 # Jeda perubahan SL minimum untuk menghindari API spamming broker
 
safety:
  daily_drawdown_limit_pct: 15.0 # Batas maksimal drawdown harian harian
  news_blackout_minutes_before: 60
  news_blackout_minutes_after: 30
 
news:
  refresh_interval_hours: 4


9. PANDUAN DEPLOYMENT VPS (SESSION 1 GUI)

Untuk menjalankan MetaTrader 5 dan program Python secara sinkron, program tidak boleh dijalankan sebagai Windows Service di Session 0 (seperti menggunakan NSSM), karena MT5 memerlukan desktop GUI interaktif agar Named Pipes IPC dapat diinisialisasi.

Langkah 1: Setup Windows Auto-Logon di VPS

Agar VPS melakukan login otomatis ke desktop GUI (Session 1) saat restart paksa oleh provider server:

Buka PowerShell (Run as Administrator) di VPS Anda.

Eksekusi baris perintah registri berikut:

reg add 'HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon' /v AutoAdminLogon /t REG_SZ /d '1' /f
reg add 'HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon' /v DefaultUserName /t REG_SZ /d 'YourVPSUsername' /f
reg add 'HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon' /v DefaultPassword /t REG_SZ /d 'YourVPSPassword' /f


Langkah 2: Buat File Startup Batch (startup.bat)

Letakkan shortcut file batch berikut ke folder startup Windows (shell:startup) agar dijalankan secara otomatis setelah login desktop interaktif Session 1 berhasil dilakukan.

@echo off
REM Menunda 60 detik agar koneksi jaringan VPS siap setelah reboot
timeout /t 60 /nobreak

REM Jalankan Terminal MetaTrader 5 Desktop
start "" "C:\Program Files\MetaTrader 5\terminal64.exe"

REM Berikan waktu cooldown 10 menit (600 detik) bagi MT5 untuk sinkronisasi data historis
timeout /t 600 /nobreak

REM Pindah ke direktori agen dan jalankan loop eksekusi utama
cd /d C:\ai_trading_agent
call venv\Scripts\activate.bat
python main.py >> logs\startup.log 2>&1


10. ANALISIS KELAYAKAN FINANSIAL & SCALE-UP

Sebelum melakukan penayangan secara live, Anda wajib menyadari dampak matematis biaya infrastruktur (Infrastructure Drag) terhadap modal awal yang diinvestasikan.

Tingkat pertumbuhan laba bersih bulanan portofolio Anda dihitung menggunakan formula matematika:

$$NetProfit = (Equity \times ExpectedReturn) - VPS~Cost$$

Sewa VPS Windows Server termurah berkisar di angka $10 per bulan. Dengan kinerja realistis sistem kuantitatif modern yang menghasilkan rata-rata 3% per bulan, tabel berikut mensimulasikan hasil operasional bulanan Anda:

Modal Portofolio (E0​)

Expected Return (3%)

Biaya VPS (Cvps​)

Net ROI Bulanan (Nn​)

Kelayakan

$10 (1.000 USC)

$0.30 (30 USC)

$10.00 (1.000 USC)

-$9.70 (Rugi -97%)

❌ Sangat tidak layak finansial

$100 (10.000 USC)

$3.00 (300 USC)

$10.00 (1.000 USC)

-$7.00 (Rugi -7%)

❌ Tidak layak operasional

$333 (33.300 USC)

$10.00 (1.000 USC)

$10.00 (1.000 USC)

$0.00 (Break-Even)

⚠️ Batas ambang batas impas

$500 (50.000 USC)

$15.00 (1.500 USC)

$10.00 (1.000 USC)

+$5.00 (Untung +1%)

✅ Layak dijalankan

🎯 Rekomendasi Taktis Portofolio

Gunakan Modal $10 murni sebagai Sandbox: Biarkan robot berjalan otomatis selama 30 hari perdagangan di akun demo/riil Cent senilai $10 murni untuk memverifikasi fungsionalitas pengubah SL+, JBlanked API, dan Under-Lot Abort. Anggap kerugian akibat sewa VPS sebagai biaya riset teknologi.

Lakukan Scale-up ke Modal $500+ setelah Stabil: Jika log file tidak menunjukkan adanya crash atau kesalahan eksekusi selama 30 hari penuh, lakukan isi ulang (deposit) portofolio ke minimal $500 (50.000 USC) agar sistem menghasilkan ROI positif bersih yang bermakna.

Living Document: Simpan dan perbarui berkas panduan ini bersama dengan source code Anda di repositori Git proyek Anda untuk menjaga konsistensi pengerjaan secara berkelanjutan.