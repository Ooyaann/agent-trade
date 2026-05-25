# -*- coding: utf-8 -*-
import os
import joblib
import logging
import hashlib
import numpy as np

logger = logging.getLogger("AegisCent.BrainModel")

class BrainEngine:
    # FEATURE_COLUMNS statis dan urutan ketat untuk mencegah Feature Misalignment (H1)
    FEATURE_COLUMNS = [
        'ema50', 'ema200', 'ema_cross', 'ema_diff_p',
        'macd', 'macd_sig', 'macd_hist', 'atr14',
        'sess_asia', 'sess_ldn', 'sess_ny'
    ]

    def __init__(self, model_path, confidence_threshold=0.75, expected_checksum=""):
        self.model_path = model_path
        self.confidence_threshold = confidence_threshold
        self.expected_checksum = expected_checksum
        
        # Lapis Keamanan G1: Validasi Integritas Model .pkl
        if not self._verify_integrity():
            raise ValueError(f"[BRAIN ERROR] Integritas model {model_path} terganggu / Checksum tidak cocok!")
            
        try:
            self.model = joblib.load(model_path)
            logger.info(f"[BRAIN] Model loaded successfully: {model_path}")
        except Exception as e:
            logger.critical(f"[BRAIN FATAL] Gagal me-load file model {model_path}: {e}")
            raise e

    def _verify_integrity(self):
        """Memeriksa integritas file model menggunakan SHA256 (G1)."""
        if not os.path.exists(self.model_path):
            logger.error(f"[BRAIN] File model tidak ditemukan di path: {self.model_path}")
            return False
            
        if not self.expected_checksum:
            logger.warning("[BRAIN] Checksum model kosong di config. Membaca model tanpa verifikasi (Hanya direkomendasikan untuk uji coba).")
            return True
            
        sha256 = hashlib.sha256()
        try:
            with open(self.model_path, 'rb') as f:
                while chunk := f.read(8192):
                    sha256.update(chunk)
            calculated_hash = sha256.hexdigest()
            
            if calculated_hash != self.expected_checksum:
                logger.error(f"[BRAIN SECURITY] Checksum model tidak cocok!\n"
                             f"Dihitung:   {calculated_hash}\n"
                             f"Diharapkan: {self.expected_checksum}")
                return False
            logger.info("[BRAIN SECURITY] Verifikasi checksum model SHA256 berhasil.")
            return True
        except Exception as e:
            logger.error(f"[BRAIN SECURITY] Gagal menghitung checksum model: {e}")
            return False

    def prediksi_sinyal(self, feature_df):
        """
        Mengevaluasi bar data terakhir untuk keputusan BUY (1), SELL (2), atau HOLD (None).
        Menerapkan filter ADX, RSI, dan Volume MA secara bertahap.
        """
        if feature_df is None or len(feature_df) == 0:
            logger.warning("[BRAIN] Dataframe fitur kosong. Sinyal dilewati.")
            return None, 0.0

        # Lapis Validasi H1: Feature Schema Alignment — Re-order dan cek missing features
        missing_features = [col for col in self.FEATURE_COLUMNS if col not in feature_df.columns]
        if missing_features:
            err_msg = f"[BRAIN FEATURE ERROR] Kolom fitur berikut hilang dari data: {missing_features}"
            logger.error(err_msg)
            raise ValueError(err_msg)

        last_row = feature_df.iloc[-1]
        
        current_adx = last_row.get('adx', 0.0)
        current_rsi = last_row.get('rsi', 50.0)
        current_vol = last_row.get('tick_volume', 0.0)
        vol_ma = last_row.get('volume_ma', 1.0)
        
        # 1. ADX Filter: Tren harus terarah (ADX >= 20.0)
        if current_adx < 20.0:
            logger.info(f"[ADX FILTER] Sinyal Dilewati. Pasar Sideways (ADX: {current_adx:.2f} < 20.0)")
            return None, 0.0
            
        # 2. Volume Filter: Volatilitas didukung volume transaksi yang valid
        if current_vol < vol_ma:
            logger.info(f"[VOLUME FILTER] Sinyal Dilewati. Volume rendah ({current_vol} < Volume MA {vol_ma:.1f})")
            return None, 0.0
            
        # Ekstrak matriks fitur input dengan urutan kolom yang terjamin (H1)
        x_vector = last_row[self.FEATURE_COLUMNS].values.reshape(1, -1)
        
        try:
            # Hitung Probabilitas (3-Class: 0 = HOLD, 1 = BUY, 2 = SELL)
            probabilities = self.model.predict_proba(x_vector)[0]
            
            if len(probabilities) < 3:
                # Fallback untuk model biner lama
                prob_sell, prob_buy = probabilities[0], probabilities[1]
                prob_hold = 0.0
                logger.warning("[BRAIN] Model biner lama terdeteksi. Beralih ke fallback logic 2-Class.")
                confidence = max(prob_sell, prob_buy)
                if confidence < self.confidence_threshold:
                    return None, confidence
                signal = 1 if prob_buy >= self.confidence_threshold else 2 # 2=SELL
            else:
                prob_hold, prob_buy, prob_sell = probabilities[0], probabilities[1], probabilities[2]
                
                # Cek keyakinan tertinggi untuk arah trading (BUY/SELL)
                if prob_buy >= self.confidence_threshold and prob_buy >= prob_sell:
                    signal = 1
                    confidence = prob_buy
                elif prob_sell >= self.confidence_threshold and prob_sell >= prob_buy:
                    signal = 2
                    confidence = prob_sell
                else:
                    logger.info(f"[BRAIN] Sinyal Dilewati. Confidence arah rendah | Buy: {prob_buy:.2f}, Sell: {prob_sell:.2f}, Hold: {prob_hold:.2f} (Threshold: {self.confidence_threshold})")
                    return None, max(prob_hold, prob_buy, prob_sell)
        except Exception as e:
            logger.error(f"[BRAIN EXECUTION ERROR] Gagal melakukan prediksi XGBoost: {e}")
            return None, 0.0
        
        # 3. RSI Filter: Proteksi Anti-Fomo (Mencegah beli di puncak atau jual di lembah)
        if signal == 1 and current_rsi >= 70.0:
            logger.info(f"[RSI FILTER] Sinyal BUY Dibatalkan secara preventif. Kondisi Overbought (RSI: {current_rsi:.2f})")
            return None, confidence
        elif signal == 2 and current_rsi <= 30.0:
            logger.info(f"[RSI FILTER] Sinyal SELL Dibatalkan secara preventif. Kondisi Oversold (RSI: {current_rsi:.2f})")
            return None, confidence
            
        logger.info(f"[BRAIN SIGNAL ACCEPTED] Sinyal: {'BUY' if signal == 1 else 'SELL'} | Confidence: {confidence:.4f} | ADX: {current_adx:.2f} | RSI: {current_rsi:.2f}")
        return signal, confidence
