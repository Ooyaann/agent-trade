# -*- coding: utf-8 -*-
import os
import yaml
import logging
import pandas as pd
import pandas_ta as ta
import MetaTrader5 as mt5

logger = logging.getLogger("AegisCent.DataEngine")

def dapatkan_dan_proses_data(symbol, timeframe, n_bars=500, live_inference=True, config=None):
    """
    Mengambil data bar dari MT5 dan melakukan kalkulasi fitur teknikal.
    live_inference: Set True jika berjalan di live loop untuk membuang unclosed candle.
    """
    if config is None:
        # Load fallback config dari root direktori proyek
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        config_path = os.path.join(base_dir, "config.yaml")
        if os.path.exists(config_path):
            try:
                with open(config_path, "r") as f:
                    config = yaml.safe_load(f)
            except Exception as e:
                logger.error(f"Gagal memuat config fallback: {e}")
                config = {}
        else:
            config = {}

    rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, n_bars)
    if rates is None or len(rates) < 200:
        logger.error(f"Gagal mengambil data historis dari MT5 (Rates retrieved: {len(rates) if rates is not None else 'None'}).")
        return None
        
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    
    # Validasi urutan waktu (monotonicity check)
    if not df['time'].is_monotonic_increasing:
        logger.warning("[DATA ENGINE] Deteksi timestamp data MT5 tidak urut! Mengurutkan...")
        df.sort_values('time', inplace=True)
        df.reset_index(drop=True, inplace=True)

    # TRUNCATION UNCLOSED CANDLE: Buang lilin berjalan (index terakhir) untuk menghindari bias tick-chasing
    if live_inference:
        df = df.iloc[:-1].copy()
        logger.debug("Live Inference: Mengabaikan lilin berjalan (Index -1).")
        
    ind_cfg = config.get('indicators', {})
    ema_fast = ind_cfg.get('ema_fast_period', 50)
    ema_slow = ind_cfg.get('ema_slow_period', 200)
    macd_fast = ind_cfg.get('macd_fast', 12)
    macd_slow = ind_cfg.get('macd_slow', 26)
    macd_signal = ind_cfg.get('macd_signal', 9)
    atr_period = ind_cfg.get('atr_period', 14)
    adx_period = ind_cfg.get('adx_period', 14)
    rsi_period = ind_cfg.get('rsi_period', 14)
    volume_ma_period = ind_cfg.get('volume_ma_period', 20)

    try:
        # Hitung Indikator Utama menggunakan pandas_ta
        # H6: Column Renaming — Selalu assign ke nama kolom standar yang diharap brain_model
        df['ema50'] = ta.ema(df['close'], length=ema_fast)
        df['ema200'] = ta.ema(df['close'], length=ema_slow)
        
        macd_df = ta.macd(df['close'], fast=macd_fast, slow=macd_slow, signal=macd_signal)
        macd_col = f"MACD_{macd_fast}_{macd_slow}_{macd_signal}"
        macd_sig_col = f"MACDs_{macd_fast}_{macd_slow}_{macd_signal}"
        macd_hist_col = f"MACDh_{macd_fast}_{macd_slow}_{macd_signal}"
        
        df['macd'] = macd_df[macd_col]
        df['macd_sig'] = macd_df[macd_sig_col]
        df['macd_hist'] = macd_df[macd_hist_col]
        
        df['atr14'] = ta.atr(df['high'], df['low'], df['close'], length=atr_period)
        
        # Indikator Pengukur Kekuatan Sinyal & Rezim Pasar (Win Rate Booster)
        adx_df = ta.adx(df['high'], df['low'], df['close'], length=adx_period)
        adx_col = f"ADX_{adx_period}"
        df['adx'] = adx_df[adx_col]
        
        df['rsi'] = ta.rsi(df['close'], length=rsi_period)
        df['volume_ma'] = ta.sma(df['tick_volume'], length=volume_ma_period)
        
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
        
        logger.debug(f"[DATA ENGINE] Fitur berhasil dikalkulasi. Jumlah bar valid: {len(df)}")
    except Exception as e:
        logger.error(f"[DATA ENGINE] Gagal menghitung fitur teknikal: {e}")
        return None

    return df
