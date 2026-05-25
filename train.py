# -*- coding: utf-8 -*-
import os
import yaml
import joblib
import logging
import hashlib
import numpy as np
import pandas as pd
from datetime import datetime
import MetaTrader5 as mt5
from xgboost import XGBClassifier
from sklearn.metrics import classification_report, accuracy_score

from modules.data_engine import dapatkan_dan_proses_data

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(name)s: %(message)s')
logger = logging.getLogger("AegisCent.Trainer")

def muat_konfigurasi():
    with open("config.yaml", "r") as f:
        return yaml.safe_load(f)

def simpan_konfigurasi(config):
    with open("config.yaml", "w") as f:
        yaml.safe_dump(config, f, default_flow_style=False)

def hubungkan_mt5(config):
    """Koneksi ke MT5 dengan detail broker dari config/env."""
    symbol = config['agent']['symbol']
    # Load credentials dari env
    from dotenv import load_dotenv
    load_dotenv()
    
    login = os.getenv("MT5_LOGIN")
    password = os.getenv("MT5_PASSWORD")
    server = os.getenv("MT5_SERVER")
    
    init_params = {}
    if login:
        init_params["login"] = int(login)
    if password:
        init_params["password"] = password
    if server:
        init_params["server"] = server
        
    if not mt5.initialize(**init_params):
        logger.error(f"Inisialisasi MT5 GAGAL: {mt5.last_error()}")
        return False
        
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        logger.error(f"Simbol {symbol} tidak ditemukan di terminal broker.")
        mt5.shutdown()
        return False
        
    if not symbol_info.visible:
        mt5.symbol_select(symbol, True)
        
    return True

def hitung_sha256(file_path):
    sha256 = hashlib.sha256()
    with open(file_path, 'rb') as f:
        while chunk := f.read(8192):
            sha256.update(chunk)
    return sha256.hexdigest()

def main():
    logger.info("Memulai Pipeline Retraining Model AegisCent...")
    config = muat_konfigurasi()
    symbol = config['agent']['symbol']
    tf_str = config['agent']['timeframe']
    
    timeframe = mt5.TIMEFRAME_M15 if tf_str == "M15" else mt5.TIMEFRAME_H1
    
    if not hubungkan_mt5(config):
        logger.error("Gagal terhubung ke MT5. Pipeline training dibatalkan.")
        return
        
    try:
        # Hubungkan ke symbol untuk mendapatkan info spread/point size
        symbol_info = mt5.symbol_info(symbol)
        point_size = symbol_info.point
        contract_size = symbol_info.trade_contract_size
        logger.info(f"Informasi Broker - Symbol: {symbol} | Point: {point_size} | Contract Size: {contract_size}")
        
        # Tarik data historis (5000 bar untuk training)
        n_bars = 5000
        logger.info(f"Menarik {n_bars} bar historis untuk training...")
        
        # live_inference=False agar candle berjalan tidak dipotong (karena historical data semuanya closed bar,
        # kecuali bar paling akhir jika kita running live, tapi karena kita download data historis, 
        # kita panggil dengan live_inference=False agar kita tidak membuang data bar terakhir historis)
        df = dapatkan_dan_proses_data(symbol, timeframe, n_bars=n_bars, live_inference=False, config=config)
        
        if df is None or len(df) < 500:
            logger.error(f"Data tidak cukup untuk training (Diterima: {len(df) if df is not None else 0} bar, minimal 500).")
            return
            
        logger.info(f"Data berhasil diambil dan diproses. Jumlah bar valid: {len(df)}")
        
        # H16: 3-Class Labeling dengan Spread Buffer (25 point = 2.5 pips untuk XAUUSD)
        # 1 = BUY, 2 = SELL, 0 = HOLD/Neutral
        spread_buffer = 25 * point_size
        
        df['target'] = 0  # Default: HOLD/Neutral
        
        # Kondisi BUY (1): bar berikutnya ditutup naik lebih besar dari spread buffer
        df.loc[df['close'].shift(-1) - df['close'] > spread_buffer, 'target'] = 1
        
        # Kondisi SELL (2): bar berikutnya ditutup turun lebih besar dari spread buffer
        df.loc[df['close'] - df['close'].shift(-1) > spread_buffer, 'target'] = 2
        
        # Hapus bar terakhir karena target shift(-1) bernilai NaN
        df.dropna(subset=['target'], inplace=True)
        df['target'] = df['target'].astype(int)
        
        logger.info(f"Target Labeling selesai. Distribusi kelas:\n{df['target'].value_counts()}")
        
        # Definisikan feature columns statis sesuai H1
        features = [
            'ema50', 'ema200', 'ema_cross', 'ema_diff_p',
            'macd', 'macd_sig', 'macd_hist', 'atr14',
            'sess_asia', 'sess_ldn', 'sess_ny'
        ]
        
        X = df[features]
        y = df['target']
        
        # Lapis Keamanan: TEMPORAL SPLIT kronologis tanpa acak (shuffle=False) untuk mencegah look-ahead leakage
        split_idx = int(len(df) * 0.8)
        X_train, X_test = X.iloc[:split_idx], X.iloc[split_idx:]
        y_train, y_test = y.iloc[:split_idx], y.iloc[split_idx:]
        
        logger.info(f"Temporal Split selesai. Train set size: {len(X_train)} | Test set size: {len(X_test)}")
        
        # Inisialisasi XGBoost Classifier
        # Multiclass classification dengan multi:softprob
        model = XGBClassifier(
            n_estimators=200,
            max_depth=5,
            learning_rate=0.05,
            objective='multi:softprob',
            num_class=3,
            random_state=42,
            eval_metric='mlogloss'
        )
        
        logger.info("Memulai training model XGBoost...")
        model.fit(X_train, y_train)
        logger.info("Training selesai.")
        
        # Evaluasi model
        y_pred = model.predict(X_test)
        acc = accuracy_score(y_test, y_pred)
        logger.info(f"Akurasi model pada Test Set: {acc * 100:.2f}%")
        logger.info(f"Classification Report:\n{classification_report(y_test, y_pred, zero_division=0)}")
        
        # Simpan model .pkl
        model_dir = "model"
        os.makedirs(model_dir, exist_ok=True)
        model_path = config['model']['path']
        
        joblib.dump(model, model_path)
        logger.info(f"Model berhasil diekspor ke: {model_path}")
        
        # Hitung SHA256 checksum model dan simpan ke config.yaml (G1)
        checksum = hitung_sha256(model_path)
        logger.info(f"[G1] SHA256 Checksum Model: {checksum}")
        
        config['model']['checksum'] = checksum
        simpan_konfigurasi(config)
        logger.info("Config.yaml berhasil diupdate dengan checksum model terbaru.")
        
    except Exception as e:
        logger.exception(f"Terjadi kesalahan saat training model: {e}")
    finally:
        mt5.shutdown()
        logger.info("Terminal MT5 ditutup.")

if __name__ == "__main__":
    main()
