# -*- coding: utf-8 -*-
import pytest
import numpy as np
import pandas as pd
from unittest.mock import MagicMock, patch

from modules.data_engine import dapatkan_dan_proses_data

@pytest.fixture
def mock_config():
    return {
        "indicators": {
            "ema_fast_period": 50,
            "ema_slow_period": 200,
            "macd_fast": 12,
            "macd_slow": 26,
            "macd_signal": 9,
            "atr_period": 14,
            "adx_period": 14,
            "rsi_period": 14,
            "volume_ma_period": 20
        }
    }

@pytest.fixture
def mock_rates():
    # Buat data mock rates 500 bar
    np.random.seed(42)
    n = 500
    times = np.arange(1000000, 1000000 + n * 900, 900, dtype=np.int64) # M15 interval (900s)
    
    # Simulasi random walk close prices
    close = 1900.0 + np.cumsum(np.random.randn(n) * 0.5)
    open_p = close - np.random.randn(n) * 0.2
    high = np.maximum(open_p, close) + np.random.rand(n) * 0.4
    low = np.minimum(open_p, close) - np.random.rand(n) * 0.4
    tick_vol = np.random.randint(10, 100, size=n, dtype=np.int64)
    spread = np.ones(n, dtype=np.int64) * 20
    real_vol = np.zeros(n, dtype=np.int64)
    
    rates = np.array(
        list(zip(times, open_p, high, low, close, tick_vol, spread, real_vol)),
        dtype=[
            ('time', '<i8'), ('open', '<f8'), ('high', '<f8'), ('low', '<f8'),
            ('close', '<f8'), ('tick_volume', '<i8'), ('spread', '<i8'), ('real_volume', '<i8')
        ]
    )
    return rates

@patch('modules.data_engine.mt5')
def test_dapatkan_dan_proses_data_live(mock_mt5, mock_rates, mock_config):
    mock_mt5.copy_rates_from_pos.return_value = mock_rates
    
    # Run with live_inference=True (drops last row)
    df = dapatkan_dan_proses_data("XAUUSD", 15, n_bars=500, live_inference=True, config=mock_config)
    
    assert df is not None
    assert isinstance(df, pd.DataFrame)
    
    # Karena dropna membuang awal 199 bar (karena ema200) dan live_inference membuang 1 bar akhir
    # Total bar awal 500 -> live_inference=True -> 499 -> dropna -> 300 bar sisa (ema200 butuh 200 bar, indeks 199 ke atas valid)
    assert len(df) == 300
    
    # H6 Column Renaming verify: kolom harus memiliki nama standar
    expected_cols = [
        'ema50', 'ema200', 'macd', 'macd_sig', 'macd_hist', 
        'atr14', 'adx', 'rsi', 'volume_ma', 'ema_cross', 'ema_diff_p',
        'sess_asia', 'sess_ldn', 'sess_ny'
    ]
    for col in expected_cols:
        assert col in df.columns

@patch('modules.data_engine.mt5')
def test_dapatkan_dan_proses_data_training(mock_mt5, mock_rates, mock_config):
    mock_mt5.copy_rates_from_pos.return_value = mock_rates
    
    # Run with live_inference=False (does NOT drop last row)
    df = dapatkan_dan_proses_data("XAUUSD", 15, n_bars=500, live_inference=False, config=mock_config)
    
    assert df is not None
    assert len(df) == 301 # 500 - 199 = 301
