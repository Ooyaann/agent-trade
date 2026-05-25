# -*- coding: utf-8 -*-
import logging
import threading
import requests

logger = logging.getLogger("AegisCent.Notifier")

class TelegramNotifier:
    def __init__(self, bot_token, chat_id, enabled=True, instance_name="AegisCent"):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.enabled = enabled
        self.instance_name = instance_name
        self.api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage" if bot_token else ""
        
        # STATE FLAGS — mencegah spam saat cascade errors (Rate-limit protection)
        self._last_connection_state = True   # True = connected
        self._last_error_type = None         # Track jenis error terakhir
        self._last_drawdown_alert_pct = 0.0  # Track persentase drawdown terakhir
        
        if not self.bot_token or not self.chat_id:
            logger.warning("[NOTIFIER] Token Telegram atau Chat ID kosong. Notifikasi dinonaktifkan.")
            self.enabled = False

    def send(self, message, silent=False):
        """Jalankan pengiriman HTTP Telegram di dalam background thread agar non-blocking total."""
        if not self.enabled:
            return
            
        def _execute_send():
            try:
                # Tambahkan nama instance secara otomatis ke pesan
                formatted_msg = f"🛡️ <b>{self.instance_name}</b>\n\n{message}"
                payload = {
                    "chat_id": self.chat_id,
                    "text": formatted_msg,
                    "parse_mode": "HTML",
                    "disable_notification": silent
                }
                respon = requests.post(self.api_url, json=payload, timeout=5)
                if respon.status_code != 200:
                    logger.warning(f"Gagal mengirim notifikasi Telegram: {respon.text}")
            except Exception as e:
                logger.warning(f"Telegram send failed (non-fatal): {e}")

        threading.Thread(target=_execute_send, daemon=True).start()

    def notify_connection_change(self, is_connected):
        """Kirim notifikasi HANYA saat status koneksi berubah (dedup)."""
        if is_connected == self._last_connection_state:
            return  # Status sama — lewati
        self._last_connection_state = is_connected
        if is_connected:
            self.send("✅ Koneksi ke server broker PULIH.")
        else:
            self.send("⚠️ Koneksi ke server broker TERPUTUS!")

    def notify_error(self, error_type, detail):
        """Kirim error alert hanya jika jenis error berbeda dari sebelumnya (dedup)."""
        if error_type == self._last_error_type:
            return  # Error sama berulang — jangan spam
        self._last_error_type = error_type
        self.send(f"💀 <b>Fatal Error: {error_type}</b>\nDetail: {detail}")

    def reset_error_state(self):
        """Reset state error ketika program pulih atau berjalan normal kembali."""
        self._last_error_type = None

    def notify_order_executed(self, ticket, symbol, order_type, lot, entry_price, sl, tp):
        """Kirim notifikasi saat order berhasil dieksekusi."""
        type_str = "BUY 🔵" if order_type == 0 else "SELL 🔴" # 0 = BUY (mt5.ORDER_TYPE_BUY)
        msg = (
            f"⚡ <b>Order Executed!</b>\n"
            f"Tiket: #{ticket}\n"
            f"Simbol: {symbol}\n"
            f"Tipe: {type_str}\n"
            f"Ukuran: {lot:.2f} Lot\n"
            f"Harga: {entry_price:.2f}\n"
            f"Stop Loss: {sl:.2f}\n"
            f"Take Profit: {tp:.2f}"
        )
        self.send(msg)

    def notify_sl_plus_shifted(self, ticket, symbol, sl_level, is_be=True):
        """Kirim notifikasi saat SL+ (Breakeven atau Trailing Stop) bergeser."""
        mode_str = "Breakeven (BE+)" if is_be else "Trailing Stop (TS)"
        msg = (
            f"🛡️ <b>SL+ Shifted!</b>\n"
            f"Tiket: #{ticket}\n"
            f"Simbol: {symbol}\n"
            f"Mode: {mode_str}\n"
            f"SL Baru: {sl_level:.2f}"
        )
        self.send(msg, silent=True)

    def notify_circuit_breaker_triggered(self, drawdown_pct, start_equity, current_equity):
        """Kirim notifikasi kritis saat circuit breaker menyala."""
        msg = (
            f"🔴 <b>CIRCUIT BREAKER TRIGGERED!</b>\n"
            f"Drawdown Harian: {drawdown_pct:.2f}%\n"
            f"Ekuitas Awal: {start_equity:.2f} USC\n"
            f"Ekuitas Saat Ini: {current_equity:.2f} USC\n"
            f"⚠️ Agen dimatikan secara darurat untuk mengisolasi kerugian."
        )
        self.send(msg)

    def notify_drawdown_warning(self, drawdown_pct):
        """Kirim notifikasi peringatan jika drawdown mendekati limit (tiap kelipatan 5%)."""
        rounded_dd = int(drawdown_pct // 5) * 5
        if rounded_dd > self._last_drawdown_alert_pct and rounded_dd >= 5:
            self._last_drawdown_alert_pct = rounded_dd
            self.send(f"⚠️ <b>Peringatan Drawdown Harian!</b>\nDrawdown saat ini: {drawdown_pct:.2f}%")
        elif drawdown_pct < 2.0:
            self._last_drawdown_alert_pct = 0.0  # Reset jika drawdown pulih

    def notify_under_lot_abort(self, calculated_lot, volume_min):
        """Kirim notifikasi ketika lot di bawah batas minimum."""
        msg = (
            f"🚷 <b>Under-Lot Abort!</b>\n"
            f"Lot Dihitung: {calculated_lot:.6f}\n"
            f"Min Lot Broker: {volume_min:.2f}\n"
            f"⚠️ Transaksi dibatalkan secara preventif karena margin/equity terlalu kecil."
        )
        self.send(msg)

    def notify_startup(self, symbol, timeframe, dry_run=False):
        """Kirim notifikasi saat bot baru dinyalakan."""
        mode_str = "<b>DRY RUN (Membaca Sinyal Saja)</b>" if dry_run else "<b>LIVE TRADING ACTIVE</b>"
        msg = (
            f"🚀 <b>AegisCent v1.3 Aktif!</b>\n"
            f"Simbol: {symbol}\n"
            f"Timeframe: {timeframe}\n"
            f"Mode: {mode_str}"
        )
        self.send(msg)

    def notify_shutdown(self, reason):
        """Kirim notifikasi saat bot dimatikan secara graceful."""
        msg = (
            f"🛑 <b>AegisCent Dinonaktifkan</b>\n"
            f"Alasan: {reason}"
        )
        self.send(msg)
