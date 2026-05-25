# -*- coding: utf-8 -*-
import pytest
import os
import json
import requests
from unittest.mock import patch, MagicMock
import MetaTrader5 as mt5
from datetime import datetime, timezone

from modules.telemetry import (
    dapatkan_jadwal_berita_aman,
    hitung_broker_utc_offset,
    is_in_news_blackout,
    check_circuit_breaker
)

@pytest.fixture
def mock_config():
    return {
        "safety": {
            "daily_drawdown_limit_pct": 15.0,
            "news_blackout_minutes_before": 60,
            "news_blackout_minutes_after": 30
        }
    }

@patch('modules.telemetry.requests.get')
def test_dapatkan_jadwal_berita_aman_success(mock_get):
    # Mock respon sukses dari API JBlanked
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = [
        {"currency": "USD", "impact": "High", "title": "NFP", "datetime_utc": "2026-05-25T14:30:00Z"},
        {"currency": "EUR", "impact": "High", "title": "ECB", "datetime_utc": "2026-05-25T13:45:00Z"} # Bukan USD
    ]
    mock_get.return_value = mock_resp
    
    # Bersihkan file cache jika ada sebelum test
    cache_path = os.path.join("logs", "news_cache.json")
    if os.path.exists(cache_path):
        os.remove(cache_path)
        
    events = dapatkan_jadwal_berita_aman()
    
    assert events is not None
    assert len(events) == 1
    assert events[0]['title'] == "NFP"
    
    # Cek apakah cache ditulis
    assert os.path.exists(cache_path)

@patch('modules.telemetry.requests.get')
def test_dapatkan_jadwal_berita_aman_timeout_fallback(mock_get):
    # Mock timeout exception (H7)
    mock_get.side_effect = requests.Timeout("Connection timed out")
    
    cache_path = os.path.join("logs", "news_cache.json")
    os.makedirs("logs", exist_ok=True)
    
    mock_cached_data = [{"currency": "USD", "impact": "High", "title": "CPI Mock", "datetime_utc": "2026-05-25T14:30:00Z"}]
    with open(cache_path, 'w') as f:
        json.dump(mock_cached_data, f)
        
    events = dapatkan_jadwal_berita_aman()
    
    # Harus fallback dan mengembalikan data dari cache secara instan tanpa block
    assert events is not None
    assert len(events) == 1
    assert events[0]['title'] == "CPI Mock"

@patch('modules.telemetry.mt5')
def test_hitung_broker_utc_offset(mock_mt5):
    # Setup mock ticks untuk menghitung offset broker
    # Misal VPS UTC epoch = 1779774600 (2026-05-25 12:30:00 UTC)
    # Broker local time epoch = 1779781800 (2026-05-25 14:30:00 GMT+2)
    mock_tick = MagicMock()
    mock_tick.time = 1779781800
    mock_mt5.symbol_info_tick.return_value = mock_tick
    
    vps_utc_now = 1779774600
    
    with patch('modules.telemetry.datetime') as mock_datetime:
        # Patch datetime.now(timezone.utc).timestamp()
        mock_datetime.now.return_value = datetime.fromtimestamp(vps_utc_now, tz=timezone.utc)
        
        offset = hitung_broker_utc_offset("XAUUSD")
        
        # Selisih: 1779781800 - 1779774600 = 7200 detik (2 jam)
        assert offset == 7200

@patch('modules.telemetry.mt5')
def test_is_in_news_blackout(mock_mt5, mock_config):
    # Waktu berita: 2026-05-25T14:30:00Z (epoch: 1779719400)
    berita_list = [{"currency": "USD", "impact": "High", "title": "NFP", "datetime_utc": "2026-05-25T14:30:00Z"}]
    
    # Skenario 1: Broker time GMT+2 saat ini jam 15:00 (UTC 13:00, epoch: 1779714000)
    # Jarak ke berita: 90 menit (Luar blackout)
    mock_tick = MagicMock()
    mock_tick.time = 1779714000 + 7200 # 15:00 GMT+2 (offset 2 jam -> UTC 13:00)
    mock_mt5.symbol_info_tick.return_value = mock_tick
    
    assert is_in_news_blackout("XAUUSD", berita_list, mock_config, broker_offset=7200) is False
    
    # Skenario 2: Broker time GMT+2 saat ini jam 16:00 (UTC 14:00, epoch: 1779717600)
    # Jarak ke berita: 30 menit sebelum rilis (Dalam blackout)
    mock_tick.time = 1779717600 + 7200 # 16:00 GMT+2 (offset 2 jam -> UTC 14:00)
    assert is_in_news_blackout("XAUUSD", berita_list, mock_config, broker_offset=7200) is True

@patch('modules.telemetry.mt5')
def test_check_circuit_breaker(mock_mt5, mock_config):
    # Setup mock data akun
    mock_acc = MagicMock()
    mock_acc.equity = 8400.0 # Loss 16% (start: 10000.0)
    mock_mt5.account_info.return_value = mock_acc
    
    # 16% >= 15% -> Trigger CB
    assert check_circuit_breaker(10000.0, mock_config) is True
    
    # Loss 10% (start: 10000.0) -> No trigger
    mock_acc.equity = 9000.0
    assert check_circuit_breaker(10000.0, mock_config) is False
