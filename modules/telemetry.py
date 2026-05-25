# -*- coding: utf-8 -*-
import os
import json
import logging
import requests
import MetaTrader5 as mt5
from datetime import datetime, timezone

logger = logging.getLogger("AegisCent.Telemetry")

API_URL = "https://www.jblanked.com/news/api/forex-factory/calendar/week/"

def dapatkan_jadwal_berita_aman():
    """
    Mengambil jadwal rilis berita ekonomi berdampak tinggi khusus USD.
    Timeout 3 detik ketat. Jika gagal → langsung pakai cache lokal (H7).
    TIDAK ADA backoff/retry di dalam fungsi ini (non-blocking).
    """
    cache_path = os.path.join("logs", "news_cache.json")
    
    # Pastikan direktori logs ada
    os.makedirs("logs", exist_ok=True)
    
    try:
        logger.info("Mengambil kalender berita dari JBlanked API...")
        respon = requests.get(API_URL, timeout=3)  # STRICT 3 detik timeout (H7)
        if respon.status_code == 200:
            kalender = respon.json()
            berita_usd = [
                e for e in kalender 
                if e.get('currency') == 'USD' and e.get('impact') == 'High'
            ]
            
            # Simpan ke cache lokal untuk fallback
            with open(cache_path, 'w') as f:
                json.dump(berita_usd, f)
            logger.info(f"News calendar updated: {len(berita_usd)} USD High events cached.")
            return berita_usd
        else:
            logger.warning(f"News API return status code: {respon.status_code}. Menggunakan cache.")
    except (requests.Timeout, requests.ConnectionError, requests.RequestException) as e:
        logger.warning(f"News API timeout/error ({e}). Menggunakan cache lokal.")
    
    # INSTANT FALLBACK ke cache lokal jika terjadi kegagalan jaringan
    if os.path.exists(cache_path):
        try:
            with open(cache_path, 'r') as f:
                cached = json.load(f)
            logger.info(f"Menggunakan {len(cached)} events dari cache lokal.")
            return cached
        except Exception as e:
            logger.error(f"Gagal membaca cache lokal berita: {e}")
            
    return None  # Safety default jika cache tidak ada

def hitung_broker_utc_offset(symbol):
    """
    Menghitung offset (selisih waktu) antara waktu server broker dengan UTC (H2).
    Menggunakan tick timestamp terakhir dari MT5 dan membandingkannya dengan UTC sistem.
    """
    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        logger.warning("[H2] Gagal mendapatkan tick untuk deteksi timezone. Menggunakan offset default GMT+2.")
        return 2 * 3600  # Default 2 jam
    
    # tick.time adalah epoch timestamp server broker.
    # Waktu UTC saat ini dari sistem
    vps_utc_now = datetime.now(timezone.utc).timestamp()
    
    # Offset = broker_epoch - vps_utc_epoch
    offset = int(round(tick.time - vps_utc_now))
    
    # Bulatkan ke kelipatan 30 menit (1800 detik) untuk mengompensasi latensi transmisi jaringan
    offset_rounded = round(offset / 1800) * 1800
    logger.info(f"[H2] Deteksi Timezone Broker: Offset ke UTC adalah {offset_rounded} detik ({offset_rounded/3600:.1f} jam).")
    return offset_rounded

def is_in_news_blackout(symbol, berita_list, config, broker_offset=None):
    """
    Menentukan apakah waktu server broker masuk dalam jendela blackout berita.
    Menggunakan perbandingan epoch timestamp untuk keamanan timezone (H2).
    """
    if berita_list is None:
        logger.warning("[TELEMETRY] Daftar berita None (API down & cache kosong). Memicu blackout safety default.")
        return True  # Safety default jika data berita sama sekali tidak tersedia
        
    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        logger.warning("[TELEMETRY] Gagal mendapatkan tick untuk blackout check. Blackout diaktifkan demi keamanan.")
        return True
        
    # Broker local time epoch
    broker_time_epoch = tick.time
    
    if broker_offset is None:
        broker_offset = hitung_broker_utc_offset(symbol)
        
    # Konversi broker local epoch ke UTC epoch
    broker_utc_epoch = broker_time_epoch - broker_offset
    
    blackout_before = config.get('safety', {}).get('news_blackout_minutes_before', 60) * 60
    blackout_after = config.get('safety', {}).get('news_blackout_minutes_after', 30) * 60
    
    for event in berita_list:
        event_time_str = event.get('datetime_utc')
        if not event_time_str:
            continue
            
        # Parse ISO format UTC time to epoch
        if event_time_str.endswith('Z'):
            event_time_str = event_time_str[:-1] + '+00:00'
        try:
            event_dt = datetime.fromisoformat(event_time_str)
            event_utc_epoch = event_dt.timestamp()
        except Exception as e:
            logger.warning(f"Gagal parse waktu berita '{event_time_str}': {e}")
            continue
            
        # Selisih: waktu berita - waktu broker saat ini (keduanya dalam UTC)
        delta_seconds = event_utc_epoch - broker_utc_epoch
        
        # Blackout jika: -blackout_after <= delta_seconds <= blackout_before
        if -blackout_after <= delta_seconds <= blackout_before:
            logger.warning(f"[NEWS BLACKOUT] Terdeteksi berita High Impact USD dalam jendela waktu: {event.get('title')} "
                           f"({delta_seconds/60:.1f} menit dari sekarang).")
            return True
            
    return False

def check_circuit_breaker(daily_start_equity_usc, config):
    """Mematikan sistem otomatis jika ekuitas harian menyusut >= limit % (default 15%)."""
    account_info = mt5.account_info()
    if account_info is None:
        logger.error("[TELEMETRY] Gagal membaca info akun untuk Circuit Breaker.")
        return False
        
    limit_pct = config.get('safety', {}).get('daily_drawdown_limit_pct', 15.0)
    current_equity = account_info.equity
    
    if daily_start_equity_usc <= 0:
        logger.warning(f"[TELEMETRY] Ekuitas awal harian tidak valid ({daily_start_equity_usc}). Reset ke ekuitas sekarang.")
        return False
        
    drawdown_pct = (daily_start_equity_usc - current_equity) / daily_start_equity_usc * 100
    
    if drawdown_pct >= limit_pct:
        logger.critical(f"[CIRCUIT BREAKER TRIGGERED] Drawdown harian mencapai {drawdown_pct:.2f}%! "
                        f"Batas Maksimum: {limit_pct}%. Ekuitas awal: {daily_start_equity_usc:.2f}, Sekarang: {current_equity:.2f}")
        return True
        
    logger.debug(f"[TELEMETRY] Drawdown harian saat ini: {drawdown_pct:.2f}% (Batas: {limit_pct}%)")
    return False
