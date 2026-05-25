# -*- coding: utf-8 -*-
import pytest
import numpy as np
import pandas as pd
from unittest.mock import patch, MagicMock

# Kita import dan tes logic labeling dan temporal split secara terisolasi
@pytest.fixture
def mock_ohlcv_data():
    np.random.seed(100)
    n = 100
    times = pd.date_range("2026-05-25 00:00:00", periods=n, freq="15min")
    
    # Buat pergerakan tren naik/turun teratur
    # Bar 0-30 naik, 31-60 turun, sisa flat
    close = np.zeros(n)
    curr = 1900.0
    for i in range(n):
        if i < 30:
            curr += 0.50 # Naik (50 point)
        elif i < 60:
            curr -= 0.50 # Turun (50 point)
        else:
            curr += np.random.randn() * 0.05 # Flat / Sideways
        close[i] = curr
        
    df = pd.DataFrame({
        'time': times,
        'close': close,
        'high': close + 0.1,
        'low': close - 0.1,
        'tick_volume': 100
    })
    return df

def test_train_target_labeling_with_spread_buffer(mock_ohlcv_data):
    df = mock_ohlcv_data.copy()
    point_size = 0.01 # 2 desimal
    spread_buffer = 25 * point_size # 0.25 USD
    
    df['target'] = 0 # Default HOLD
    
    # Kondisi BUY (1): naik > spread_buffer
    df.loc[df['close'].shift(-1) - df['close'] > spread_buffer, 'target'] = 1
    
    # Kondisi SELL (2): turun > spread_buffer
    df.loc[df['close'] - df['close'].shift(-1) > spread_buffer, 'target'] = 2
    
    df.dropna(subset=['target'], inplace=True)
    df['target'] = df['target'].astype(int)
    
    # Verifikasi labeling
    # 30 bar pertama naik 0.50 USD (> 0.25 USD) -> target harus BUY (1)
    # Catatan: bar ke-29 shift(-1) adalah bar ke-30 (naik), tapi bar ke-30 shift(-1) adalah bar ke-31 yang turun.
    # Jadi bar 0 s/d 28 targetnya harus 1.
    for i in range(29):
        assert df['target'].iloc[i] == 1
        
    # Bar 30 s/d 58 targetnya harus SELL (2) karena turun 0.50 USD
    for i in range(30, 59):
        assert df['target'].iloc[i] == 2
        
    # Bar 60 ke atas targetnya harus HOLD (0) karena fluktuasi sangat kecil
    for i in range(60, len(df)):
        assert df['target'].iloc[i] == 0

def test_temporal_split_chronological(mock_ohlcv_data):
    df = mock_ohlcv_data.copy()
    
    # Split index 80/20 kronologis
    split_idx = int(len(df) * 0.8)
    train_df = df.iloc[:split_idx]
    test_df = df.iloc[split_idx:]
    
    # Check sizes
    assert len(train_df) == 80
    assert len(test_df) == 20
    
    # Check chronological ordering: waktu data train harus semuanya sebelum data test
    assert train_df['time'].max() < test_df['time'].min()
    
    # Check monotonicity
    assert train_df['time'].is_monotonic_increasing
    assert test_df['time'].is_monotonic_increasing
