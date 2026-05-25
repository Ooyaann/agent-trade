# -*- coding: utf-8 -*-
import pytest
import pandas as pd
import numpy as np
from unittest.mock import MagicMock, patch
from modules.brain_model import BrainEngine

@pytest.fixture
def mock_feature_df():
    # Buat baris data mock tunggal
    df = pd.DataFrame([{
        'ema50': 1905.0,
        'ema200': 1900.0,
        'ema_cross': 1,
        'ema_diff_p': 0.26,
        'macd': 0.5,
        'macd_sig': 0.3,
        'macd_hist': 0.2,
        'atr14': 2.0,
        'adx': 25.0,        # Terarah (>= 20.0)
        'rsi': 55.0,        # Netral
        'tick_volume': 50,  # Tinggi
        'volume_ma': 40.0,  # MA volume 40
        'sess_asia': 0,
        'sess_ldn': 1,
        'sess_ny': 0
    }])
    return df

@patch('modules.brain_model.joblib.load')
@patch('modules.brain_model.os.path.exists')
def test_brain_engine_init_and_verification(mock_exists, mock_load):
    mock_exists.return_value = True
    mock_load.return_value = MagicMock()
    
    # Init dengan checksum valid (expected_checksum sama dengan calculated_hash)
    # Gunakan expected_checksum kosong agar lewati checksum jika tidak ditest detail,
    # atau patch open() untuk menghitung hash konstan.
    with patch("builtins.open", MagicMock()):
        engine = BrainEngine("model/xgb_xauusd.pkl", confidence_threshold=0.75, expected_checksum="")
        assert engine is not None

@patch('modules.brain_model.joblib.load')
@patch('modules.brain_model.os.path.exists')
def test_brain_engine_predictions(mock_exists, mock_load, mock_feature_df):
    mock_exists.return_value = True
    
    # Mock model
    mock_model = MagicMock()
    mock_load.return_value = mock_model
    
    # Set return value untuk model biner 3-class (HOLD, BUY, SELL)
    # Index 1 = BUY, Index 2 = SELL
    mock_model.predict_proba.return_value = np.array([[0.1, 0.8, 0.1]]) # Prob BUY = 0.8
    
    engine = BrainEngine("model/xgb_xauusd.pkl", confidence_threshold=0.75, expected_checksum="")
    
    # Test BUY signal
    signal, conf = engine.prediksi_sinyal(mock_feature_df)
    assert signal == 1
    assert conf == 0.8
    
    # Test SELL signal
    mock_model.predict_proba.return_value = np.array([[0.1, 0.1, 0.8]]) # Prob SELL = 0.8
    signal, conf = engine.prediksi_sinyal(mock_feature_df)
    assert signal == 2
    assert conf == 0.8
    
    # Test confidence low
    mock_model.predict_proba.return_value = np.array([[0.4, 0.3, 0.3]]) # Max conf 0.4 < 0.75
    signal, conf = engine.prediksi_sinyal(mock_feature_df)
    assert signal is None

@patch('modules.brain_model.joblib.load')
@patch('modules.brain_model.os.path.exists')
def test_brain_engine_filters(mock_exists, mock_load, mock_feature_df):
    mock_exists.return_value = True
    mock_model = MagicMock()
    mock_load.return_value = mock_model
    mock_model.predict_proba.return_value = np.array([[0.05, 0.9, 0.05]]) # BUY (0.9)
    
    engine = BrainEngine("model/xgb_xauusd.pkl", confidence_threshold=0.75, expected_checksum="")
    
    # Test ADX Filter (< 20)
    df_low_adx = mock_feature_df.copy()
    df_low_adx['adx'] = 15.0
    signal, conf = engine.prediksi_sinyal(df_low_adx)
    assert signal is None
    
    # Test Volume Filter (< volume_ma)
    df_low_vol = mock_feature_df.copy()
    df_low_vol['tick_volume'] = 30
    signal, conf = engine.prediksi_sinyal(df_low_vol)
    assert signal is None
    
    # Test RSI Filter Overbought (RSI >= 70 pada BUY)
    df_overbought = mock_feature_df.copy()
    df_overbought['rsi'] = 75.0
    signal, conf = engine.prediksi_sinyal(df_overbought)
    assert signal is None
