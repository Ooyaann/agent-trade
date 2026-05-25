# -*- coding: utf-8 -*-
import pytest
import os
import csv
import time
from unittest.mock import patch, MagicMock
from datetime import datetime, timezone
import MetaTrader5 as mt5

from main import (
    dapatkan_equity_awal_harian,
    catat_pnl_harian,
    simpan_candle_state,
    muat_candle_state,
    is_within_trading_hours
)

@pytest.fixture
def clean_logs():
    # Bersihkan file log test jika ada
    files_to_clean = [
        "logs/daily_start_equity_test_instance.txt",
        "logs/daily_pnl_test_instance.csv",
        "logs/last_candle_test_instance.txt"
    ]
    for file in files_to_clean:
        if os.path.exists(file):
            try:
                os.remove(file)
            except Exception:
                pass
    yield
    # Cleanup after test
    for file in files_to_clean:
        if os.path.exists(file):
            try:
                os.remove(file)
            except Exception:
                pass

def test_dapatkan_equity_awal_harian_hybrid_guard(clean_logs):
    mock_logger = MagicMock()
    instance = "test_instance"
    
    # 1. First call writes today's equity
    eq1 = dapatkan_equity_awal_harian(10000.0, instance, mock_logger)
    assert eq1 == 10000.0
    
    # 2. Subsequent call today reads from file
    eq2 = dapatkan_equity_awal_harian(12000.0, instance, mock_logger)
    assert eq2 == 10000.0 # Harus tetap 10000.0 (Amnesia Guard active)
    
    # Test Lapis 2: mtime fallback (jika file rusak/corrupt tapi modifikasinya hari ini)
    path_file = os.path.join("logs", f"daily_start_equity_{instance}.txt")
    with open(path_file, "w") as f:
        f.write("corrupt_content,without_comma")
        
    eq3 = dapatkan_equity_awal_harian(15000.0, instance, mock_logger)
    # Karena format isi file rusak total dan parsing gagal,
    # ia menulis ulang file dengan ekuitas baru
    assert eq3 == 15000.0

def test_catat_pnl_harian_file_lock_safe(clean_logs):
    mock_logger = MagicMock()
    instance = "test_instance"
    
    # Write normal
    catat_pnl_harian(10000.0, instance, mock_logger)
    
    # Verify file content
    path_file = os.path.join("logs", f"daily_pnl_{instance}.csv")
    assert os.path.exists(path_file)
    with open(path_file, "r") as f:
        reader = csv.reader(f)
        rows = list(reader)
        assert len(rows) == 2 # Header + 1 data row
        assert rows[0] == ["Timestamp", "Equity"]
        assert float(rows[1][1]) == 10000.0
        
    # Skenario E1: File locked oleh program lain (Excel) sehingga melempar PermissionError
    # Patch open() untuk raise PermissionError
    with patch("builtins.open", side_effect=PermissionError("File locked")):
        # Panggilan ini harus aman dan tidak men-throw/crash loop utama
        catat_pnl_harian(10100.0, instance, mock_logger)
        
    # Logger harus mencatat warning PermissionError
    mock_logger.warning.assert_called_with(f"[E1] Gagal menulis {path_file} — file sedang dibuka program lain.")

def test_candle_state_persistence(clean_logs):
    mock_logger = MagicMock()
    instance = "test_instance"
    
    # Save candle state
    simpan_candle_state(1779774600, instance, mock_logger)
    
    # Load candle state
    loaded = muat_candle_state(instance, mock_logger)
    assert loaded == 1779774600

def test_is_within_trading_hours():
    # Enabled
    cfg = {"agent": {"trading_hours": {"enabled": True, "start_utc": 7, "end_utc": 20}}}
    
    # Test during hours (e.g. 14:00 UTC)
    with patch("main.datetime") as mock_dt:
        mock_dt.now.return_value = datetime(2026, 5, 25, 14, 0, 0, tzinfo=timezone.utc)
        assert is_within_trading_hours(cfg) is True
        
    # Test outside hours (e.g. 05:00 UTC)
    with patch("main.datetime") as mock_dt:
        mock_dt.now.return_value = datetime(2026, 5, 25, 5, 0, 0, tzinfo=timezone.utc)
        assert is_within_trading_hours(cfg) is False
