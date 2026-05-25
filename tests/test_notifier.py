# -*- coding: utf-8 -*-
import pytest
import time
from unittest.mock import patch, MagicMock
from modules.notifier import TelegramNotifier

@patch('modules.notifier.requests.post')
def test_telegram_notifier_non_blocking_and_deduplicate(mock_post):
    # Setup notifier
    notifier = TelegramNotifier(
        bot_token="dummy_token",
        chat_id="dummy_chat_id",
        enabled=True,
        instance_name="AegisCent_Test"
    )
    
    # 1. Test non-blocking send (background thread)
    notifier.send("Pesan uji coba pertama")
    
    # Beri sedikit waktu agar background thread memproses requests.post
    time.sleep(0.5)
    
    # Memastikan requests.post dipanggil sekali
    assert mock_post.call_count == 1
    
    # 2. Test status change deduplication (Connection Change)
    notifier.notify_connection_change(False) # Terputus -> Kirim 1x
    time.sleep(0.2)
    assert mock_post.call_count == 2
    
    notifier.notify_connection_change(False) # Terputus lagi -> Tidak kirim
    time.sleep(0.2)
    assert mock_post.call_count == 2
    
    notifier.notify_connection_change(True)  # Pulih -> Kirim 1x
    time.sleep(0.2)
    assert mock_post.call_count == 3

@patch('modules.notifier.requests.post')
def test_telegram_notifier_error_deduplicate(mock_post):
    notifier = TelegramNotifier(
        bot_token="dummy_token",
        chat_id="dummy_chat_id",
        enabled=True,
        instance_name="AegisCent_Test"
    )
    
    notifier.notify_error("DATABASE_ERROR", "Gagal load database") # Kirim 1x
    time.sleep(0.2)
    assert mock_post.call_count == 1
    
    notifier.notify_error("DATABASE_ERROR", "Gagal load database lagi") # Sama -> Tidak kirim
    time.sleep(0.2)
    assert mock_post.call_count == 1
    
    notifier.notify_error("API_ERROR", "Gagal hubungi API") # Jenis baru -> Kirim 1x
    time.sleep(0.2)
    assert mock_post.call_count == 2
