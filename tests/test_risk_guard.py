# -*- coding: utf-8 -*-
import pytest
import math
from unittest.mock import MagicMock, patch
import MetaTrader5 as mt5

from modules.risk_guard import (
    hitung_volume_lot_cent,
    deteksi_filling_mode_broker,
    execute_order
)

@pytest.fixture
def mock_config():
    return {
        "agent": {
            "instance_name": "AegisCent_Real"
        },
        "risk": {
            "risk_per_trade_pct": 0.01,
            "max_risk_per_trade_pct": 0.03,
            "min_sl_pips": 50,
            "max_spread": 3.0,
            "order_deviation": 50,
            "max_order_retries": 2,
            "magic_number": 202601
        }
    }

@patch('modules.risk_guard.mt5')
def test_hitung_volume_lot_cent(mock_mt5, mock_config):
    # Set mock info simbol broker
    mock_sym = MagicMock()
    mock_sym.trade_contract_size = 10.0 # Cent gold contract size (E3)
    mock_sym.volume_min = 0.01
    mock_sym.volume_max = 100.0
    mock_sym.volume_step = 0.01
    mock_mt5.symbol_info.return_value = mock_sym

    # Case 1: Akun normal ($100 = 10000 USC) -> Risiko 1% = 100 USC
    # SL distance = 10.0 USD
    # Risk per full lot = 10.0 (SL) * 10.0 (Contract Size) = 100 USC
    # Calculated lot = 100 / 100 = 1.0 lot
    lot = hitung_volume_lot_cent("XAUUSDc", 10000.0, mock_config, 10.0)
    assert lot == 1.0

    # Case 2: Sandbox mode ($10 = 1000 USC) -> Risiko 3% = 30 USC
    # SL distance = 5.0 USD
    # Risk per full lot = 5.0 * 10.0 = 50 USC
    # Calculated lot = 30 / 50 = 0.6 lot
    lot = hitung_volume_lot_cent("XAUUSDc", 1000.0, mock_config, 5.0)
    assert lot == 0.6

    # Case 3: Under-Lot Abort
    # Calculated lot is very small
    lot = hitung_volume_lot_cent("XAUUSDc", 10.0, mock_config, 10.0)
    assert lot == 0.0 # Batal!

@patch('modules.risk_guard.mt5')
def test_deteksi_filling_mode_broker(mock_mt5):
    # Setup mock constants
    mock_mt5.ORDER_FILLING_FOK = mt5.ORDER_FILLING_FOK
    mock_mt5.ORDER_FILLING_IOC = mt5.ORDER_FILLING_IOC
    mock_mt5.ORDER_FILLING_RETURN = mt5.ORDER_FILLING_RETURN

    mock_sym = MagicMock()
    mock_mt5.symbol_info.return_value = mock_sym
    
    # Test FOK (1)
    mock_sym.filling_mode = 1
    assert deteksi_filling_mode_broker("XAUUSD") == mt5.ORDER_FILLING_FOK

    # Test IOC (2)
    mock_sym.filling_mode = 2
    assert deteksi_filling_mode_broker("XAUUSD") == mt5.ORDER_FILLING_IOC

@patch('modules.risk_guard.mt5')
def test_execute_order_retry_recalculation(mock_mt5, mock_config):
    # Setup mock constants
    mock_mt5.TRADE_RETCODE_REQUOTE = mt5.TRADE_RETCODE_REQUOTE
    mock_mt5.TRADE_RETCODE_PRICE_OFF = mt5.TRADE_RETCODE_PRICE_OFF
    mock_mt5.TRADE_RETCODE_CONNECTION = mt5.TRADE_RETCODE_CONNECTION
    mock_mt5.TRADE_RETCODE_DONE = mt5.TRADE_RETCODE_DONE
    mock_mt5.ORDER_TYPE_BUY = mt5.ORDER_TYPE_BUY
    mock_mt5.ORDER_TYPE_SELL = mt5.ORDER_TYPE_SELL
    mock_mt5.ORDER_FILLING_FOK = mt5.ORDER_FILLING_FOK
    mock_mt5.ORDER_FILLING_IOC = mt5.ORDER_FILLING_IOC
    mock_mt5.ORDER_FILLING_RETURN = mt5.ORDER_FILLING_RETURN

    # Setup mock ticks untuk simulasi requote
    tick1 = MagicMock(ask=1900.0, bid=1899.5)
    tick2 = MagicMock(ask=1901.0, bid=1900.5) # Harga naik di attempt 2
    mock_mt5.symbol_info_tick.side_effect = [tick1, tick2]
    
    mock_sym = MagicMock()
    mock_sym.point = 0.01
    mock_sym.digits = 2
    mock_sym.filling_mode = 1
    mock_mt5.symbol_info.return_value = mock_sym

    # First attempt fails with REQUOTE, second attempt succeeds
    res1 = MagicMock(retcode=mt5.TRADE_RETCODE_REQUOTE, comment="Requote")
    res2 = MagicMock(retcode=mt5.TRADE_RETCODE_DONE, order=9999, price=1901.0)
    mock_mt5.order_send.side_effect = [res1, res2]

    # Jarak SL 500 point, TP 1000 point
    success = execute_order("XAUUSD", mt5.ORDER_TYPE_BUY, 0.1, 500, 1000, mock_config)
    
    assert success is True
    # Verify order_send dipanggil 2 kali
    assert mock_mt5.order_send.call_count == 2
    
    # Cek parameter order_send pada attempt 2 (harus menggunakan harga fresh 1901.0 dan recalculate SL/TP)
    last_call_args = mock_mt5.order_send.call_args[0][0]
    assert last_call_args['price'] == 1901.0
    assert last_call_args['sl'] == 1901.0 - 5.00 # Recalculated!
    assert last_call_args['tp'] == 1901.0 + 10.00 # Recalculated!
