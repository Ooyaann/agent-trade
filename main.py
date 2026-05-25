# -*- coding: utf-8 -*-
import os
import sys
import time
import yaml
import csv
import argparse
import signal
import logging
from logging.handlers import RotatingFileHandler
from datetime import datetime, timezone
import MetaTrader5 as mt5

from modules.data_engine import dapatkan_dan_proses_data
from modules.brain_model import BrainEngine
from modules.risk_guard import hitung_volume_lot_cent, monitor_and_apply_sl_plus, execute_order
from modules.telemetry import dapatkan_jadwal_berita_aman, is_in_news_blackout, check_circuit_breaker, hitung_broker_utc_offset
from modules.notifier import TelegramNotifier

# Handler untuk graceful shutdown
shutdown_triggered = False

def handle_sigterm(signum, frame):
    global shutdown_triggered
    shutdown_triggered = True
    print(f"\n[SYSTEM] Menerima sinyal {signum}. Mempersiapkan shutdown anggun...")

signal.signal(signal.SIGINT, handle_sigterm)
signal.signal(signal.SIGTERM, handle_sigterm)

def parse_arguments():
    parser = argparse.ArgumentParser(description="AegisCent v1.3 Trading Orchestrator")
    parser.add_argument("--instance", type=str, default=None, help="Override instance name suffix")
    parser.add_argument("--dry-run", action="store_true", help="Run in dry run validation mode")
    return parser.parse_args()

def muat_konfigurasi():
    with open("config.yaml", "r") as f:
        return yaml.safe_load(f)

def hubungkan_mt5(symbol, config):
    """Inisialisasi koneksi ke terminal MT5 desktop (H12)."""
    # Load credentials dari env
    from dotenv import load_dotenv
    load_dotenv()
    
    login = os.getenv("MT5_LOGIN")
    password = os.getenv("MT5_PASSWORD")
    server = os.getenv("MT5_SERVER")
    
    path = config.get('mt5', {}).get('terminal_path', None)
    
    init_params = {}
    if path:
        init_params["path"] = path
    if login:
        init_params["login"] = int(login)
    if password:
        init_params["password"] = password
    if server:
        init_params["server"] = server
        
    if not mt5.initialize(**init_params):
        return False
        
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        mt5.shutdown()
        return False
        
    if not symbol_info.visible:
        if not mt5.symbol_select(symbol, True):
            mt5.shutdown()
            return False
            
    return True

def dapatkan_equity_awal_harian(equity_sekarang, instance_name, logger):
    """
    AMNESIA GUARD (H5/H19): Jangan timpa file jika sudah ditulis hari ini.
    Mencegah reset baseline drawdown saat restart tengah hari.
    Menggunakan pertahanan dua lapis (hybrid): isi file + mtime.
    """
    path_file = os.path.join("logs", f"daily_start_equity_{instance_name}.txt")
    hari_ini = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    os.makedirs("logs", exist_ok=True)
    
    if os.path.exists(path_file):
        # Lapis 1: Parsing isi file secara langsung
        try:
            with open(path_file, "r") as f:
                content = f.read().strip()
                baris = content.split(",")
                if len(baris) == 2 and baris[0] == hari_ini:
                    logger.info(f"[H19 AMNESIA] Menggunakan ekuitas awal dari isi file: {baris[1]}")
                    return float(baris[1])
        except Exception as e:
            logger.warning(f"[H19 AMNESIA] Gagal membaca isi file equity, beralih ke lapis 2: {e}")
            
        # Lapis 2: Validasi sekunder menggunakan os.path.getmtime jika file korup
        try:
            file_mtime = os.path.getmtime(path_file)
            file_date = datetime.fromtimestamp(file_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
            if file_date == hari_ini:
                with open(path_file, "r") as f:
                    content = f.read().strip()
                    baris = content.split(",")
                    if len(baris) == 2:
                        logger.info(f"[H19 AMNESIA] Menggunakan ekuitas awal dari mtime fallback: {baris[1]}")
                        return float(baris[1])
        except Exception as e:
            logger.error(f"[H19 AMNESIA] Validasi sekunder mtime gagal: {e}")
            
    # Tulis file baru jika hari baru atau file rusak total
    try:
        with open(path_file, "w") as f:
            f.write(f"{hari_ini},{equity_sekarang}")
        logger.info(f"Ekuitas awal hari baru ({hari_ini}) dicatat: {equity_sekarang:.2f} USC")
    except Exception as e:
        logger.error(f"Gagal menulis file ekuitas awal harian: {e}")
        
    return equity_sekarang

def catat_pnl_harian(equity, instance_name, logger):
    """File-lock-safe CSV append — TIDAK PERNAH crash bot (E1)."""
    path_file = os.path.join("logs", f"daily_pnl_{instance_name}.csv")
    try:
        write_header = not os.path.exists(path_file)
        with open(path_file, "a", newline='') as f:
            writer = csv.writer(f)
            if write_header:
                writer.writerow(["Timestamp", "Equity"])
            writer.writerow([datetime.now(timezone.utc).isoformat(), equity])
    except PermissionError:
        logger.warning(f"[E1] Gagal menulis {path_file} — file sedang dibuka program lain.")
    except Exception as e:
        logger.warning(f"[E1] Gagal menulis {path_file}: {e}")

def simpan_candle_state(candle_epoch, instance_name, logger):
    """Persist candle timestamp ke disk untuk survive crash/restart (H9)."""
    path_file = os.path.join("logs", f"last_candle_{instance_name}.txt")
    try:
        with open(path_file, "w") as f:
            f.write(str(candle_epoch))
    except Exception as e:
        logger.warning(f"[H9] Gagal simpan candle state: {e}")

def muat_candle_state(instance_name, logger):
    """Baca candle timestamp terakhir dari disk saat init (H9)."""
    path_file = os.path.join("logs", f"last_candle_{instance_name}.txt")
    if os.path.exists(path_file):
        try:
            with open(path_file, "r") as f:
                return int(f.read().strip())
        except (ValueError, Exception) as e:
            logger.warning(f"[H9] Gagal baca candle state: {e}")
    return None

def update_heartbeat(instance_name, logger):
    """Menulis timestamp heartbeat untuk dipantau watchdog (H14/H13)."""
    path_file = os.path.join("logs", f"heartbeat_{instance_name}.txt")
    try:
        with open(path_file, "w") as f:
            f.write(str(int(time.time())))
    except Exception as e:
        logger.warning(f"Gagal mengupdate heartbeat: {e}")

def is_within_trading_hours(config):
    """Memeriksa filter jam trading (Lapis 4)."""
    th_cfg = config.get('agent', {}).get('trading_hours', {})
    if not th_cfg.get('enabled', True):
        return True
    now_hour_utc = datetime.now(timezone.utc).hour
    start = th_cfg.get('start_utc', 7)
    end = th_cfg.get('end_utc', 20)
    return start <= now_hour_utc < end

def main():
    global shutdown_triggered
    args = parse_arguments()
    config = muat_konfigurasi()
    
    # Resolusi Nama Instance (H14)
    instance_name = args.instance if args.instance else config['agent'].get('instance_name', "AegisCent_Real")
    dry_run = args.dry_run if args.dry_run else config['agent'].get('dry_run', True)
    
    symbol = config['agent']['symbol']
    tf_str = config['agent']['timeframe']
    timeframe = mt5.TIMEFRAME_M15 if tf_str == "M15" else mt5.TIMEFRAME_H1
    magic_number = int(config['risk']['magic_number'])
    loop_interval = int(config['agent'].get('loop_interval_seconds', 60))
    
    # Inisialisasi Direktori & Logger Rotasi (G6)
    os.makedirs("logs", exist_ok=True)
    log_filename = os.path.join("logs", f"agent_{instance_name}.log")
    
    log_formatter = logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s')
    
    # Rotating handler: 7 files x 50MB
    file_handler = RotatingFileHandler(log_filename, maxBytes=50*1024*1024, backupCount=7)
    file_handler.setFormatter(log_formatter)
    
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(log_formatter)
    
    # Konfigurasi root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers = [file_handler, stream_handler]
    
    logger = logging.getLogger("AegisCent.Main")
    logger.info(f"=== AegisCent v1.3 Inisialisasi Instance: {instance_name} (Dry Run: {dry_run}) ===")
    
    # Inisialisasi Notifier Telegram (H11)
    from dotenv import load_dotenv
    load_dotenv()
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN")
    tg_chat_id = os.getenv("TELEGRAM_CHAT_ID")
    notifier = TelegramNotifier(
        bot_token=tg_token, 
        chat_id=tg_chat_id, 
        enabled=config.get('telegram', {}).get('enabled', True),
        instance_name=instance_name
    )
    
    # Lapis 1: Connection Health Guard (Awal)
    if not hubungkan_mt5(symbol, config):
        logger.critical("Inisialisasi MT5 GAGAL saat startup!")
        notifier.notify_error("MT5_INIT_FAILED", "Gagal inisialisasi MT5. Watchdog akan membunuh proses.")
        sys.exit(1)
        
    logger.info("Koneksi awal MetaTrader 5 sukses.")
    
    # Validasi Contract Size (E3)
    sym_info = mt5.symbol_info(symbol)
    logger.info(f"[E3 STARTUP] Contract Size Broker untuk {symbol}: {sym_info.trade_contract_size if sym_info else 'N/A'}")
    
    # Load Model (G1)
    try:
        brain = BrainEngine(
            model_path=config['model']['path'],
            confidence_threshold=config['model']['confidence_threshold'],
            expected_checksum=config['model'].get('checksum', "")
        )
    except Exception as e:
        logger.critical(f"Gagal me-load brain model: {e}")
        notifier.notify_error("BRAIN_LOAD_FAILED", f"Brain model fail: {e}")
        mt5.shutdown()
        sys.exit(1)
        
    # Ambil data berita awal (H7 fallback inside)
    berita_list = dapatkan_jadwal_berita_aman()
    waktu_ambil_berita_terakhir = time.time()
    
    # Deteksi Timezone Broker (H2)
    broker_offset = hitung_broker_utc_offset(symbol)
    
    # Persistent Candle State Guard (H9)
    last_processed_candle_time = muat_candle_state(instance_name, logger)
    logger.info(f"[H9] Candle State ter-load: last_processed_candle_time = {last_processed_candle_time}")
    
    notifier.notify_startup(symbol, tf_str, dry_run=dry_run)
    
    # Main Loop
    try:
        while not shutdown_triggered:
            # Lapis 1: Connection Health Guard
            if not mt5.terminal_info() or not mt5.terminal_info().connected:
                logger.warning("Koneksi ke broker terputus! Skip evaluasi sinyal, mencoba menghubungkan ulang...")
                notifier.notify_connection_change(False)
                # Sleep singkat sebelum retry reconnect
                time.sleep(30)
                hubungkan_mt5(symbol, config)
                continue
            
            # Jika koneksi sehat, pastikan state notifier ter-update
            notifier.notify_connection_change(True)
            notifier.reset_error_state()
            
            # Dapatkan informasi akun
            account_info = mt5.account_info()
            if account_info is None:
                logger.error("Gagal mendapatkan data akun. Skip loop.")
                time.sleep(15)
                continue
                
            equity_sekarang = account_info.equity
            
            # Lapis 2: Hybrid Drawdown Amnesia Guard
            daily_start_equity = dapatkan_equity_awal_harian(equity_sekarang, instance_name, logger)
            
            # Lapis 3: Circuit Breaker Check
            if check_circuit_breaker(daily_start_equity, config):
                notifier.notify_circuit_breaker_triggered(
                    (daily_start_equity - equity_sekarang) / daily_start_equity * 100,
                    daily_start_equity,
                    equity_sekarang
                )
                logger.critical("CIRCUIT BREAKER AKTIF! Menutup paksa program...")
                # Graceful shutdown
                break
                
            # Kirim peringatan bertahap jika ada drawdown mengambang
            current_drawdown = (daily_start_equity - equity_sekarang) / daily_start_equity * 100
            if current_drawdown > 0:
                notifier.notify_drawdown_warning(current_drawdown)
                
            # Lapis 6: Magic Number Isolated Position Re-fetch (T1 / H20)
            posisi = mt5.positions_get(symbol=symbol)
            # Filter hanya posisi milik instance ini saja (H20)
            posisi_instance = [p for p in posisi if p.magic == magic_number] if posisi else []
            
            # Lapis 4: Trading Hours Filter (Hanya evaluasi jika dalam jam trading)
            dalam_jam_trading = is_within_trading_hours(config)
            
            # Update SL+ (Breakeven/Trailing) secara real-time pada posisi aktif instance ini
            if posisi_instance:
                temp_df = dapatkan_dan_proses_data(symbol, timeframe, n_bars=50, live_inference=True, config=config)
                if temp_df is not None and len(temp_df) > 0:
                    atr_terkini = temp_df['atr14'].iloc[-1]
                    for pos in posisi_instance:
                        monitor_and_apply_sl_plus(pos, atr_terkini, config)
            
            # Refresh kalender berita setiap 4 jam
            if time.time() - waktu_ambil_berita_terakhir > 4 * 3600:
                berita_list = dapatkan_jadwal_berita_aman()
                waktu_ambil_berita_terakhir = time.time()
                broker_offset = hitung_broker_utc_offset(symbol)  # Refresh timezone offset
                
            # Lapis 5: Candle Time Guard (Persistent H9)
            rates_check = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1)
            if rates_check is None or len(rates_check) == 0:
                logger.warning("Gagal membaca tick candle berjalan.")
                time.sleep(15)
                continue
                
            current_candle_time = int(rates_check[0]['time'])
            
            # Jika di candle yang sama, lewati evaluasi sinyal baru
            if last_processed_candle_time is not None and current_candle_time <= last_processed_candle_time:
                update_heartbeat(instance_name, logger)
                catat_pnl_harian(equity_sekarang, instance_name, logger)
                time.sleep(loop_interval)
                continue
                
            # Pemicu Lilin Baru (New Candle Triggered)
            logger.info(f"Lilin Baru Terdeteksi: {current_candle_time} (Waktu M15 baru). Evaluasi Sinyal...")
            
            # Jika jam trading dilewati, jangan buka posisi baru, lewati candle ini
            if not dalam_jam_trading:
                logger.info(f"Di luar jam trading UTC. Melewati candle ini.")
                last_processed_candle_time = current_candle_time
                simpan_candle_state(current_candle_time, instance_name, logger)
                continue
                
            # Jika instance ini sudah memiliki posisi berjalan, jangan buka posisi baru (Max Positions = 1)
            if len(posisi_instance) >= config['risk'].get('max_positions', 1):
                logger.info(f"Instance ini sudah memiliki posisi aktif ({len(posisi_instance)}). Sinyal baru dilewati.")
                last_processed_candle_time = current_candle_time
                simpan_candle_state(current_candle_time, instance_name, logger)
                continue
                
            # Cek News Blackout (Epoch-based H2)
            if is_in_news_blackout(symbol, berita_list, config, broker_offset):
                logger.warning("[NEWS BLACKOUT ACTIVE] Melewati candle karena rilis berita High Impact.")
                last_processed_candle_time = current_candle_time
                simpan_candle_state(current_candle_time, instance_name, logger)
                continue
                
            # Tarik data dan kalkulasi fitur (live_inference=True memotong unclosed bar index -1)
            fitur_df = dapatkan_dan_proses_data(symbol, timeframe, n_bars=500, live_inference=True, config=config)
            if fitur_df is None or len(fitur_df) == 0:
                logger.warning("Dataframe fitur tidak valid. Menunda evaluasi.")
                time.sleep(15)
                continue
                
            # Prediksi sinyal
            signal_dec, confidence = brain.prediksi_sinyal(fitur_df)
            
            if signal_dec is not None:
                atr_terkini = fitur_df['atr14'].iloc[-1]
                point_size = mt5.symbol_info(symbol).point
                
                # Hitung jarak Stop Loss
                distance_sl = max(
                    atr_terkini * config['risk']['atr_sl_multiplier'], 
                    config['risk']['min_sl_pips'] * 10 * point_size  # Asumsi 1 pip = 10 point
                )
                
                # Hitung lot dinamis
                lot = hitung_volume_lot_cent(symbol, equity_sekarang, config, distance_sl)
                
                if lot > 0.0:
                    if dry_run:
                        logger.info(f"[DRY RUN] Buka posisi {symbol} {'BUY' if signal_dec == 1 else 'SELL'} | "
                                    f"Lot: {lot} | Jarak SL: {distance_sl:.5f} | Conf: {confidence:.4f}")
                    else:
                        sl_dist_points = int(round(distance_sl / point_size))
                        tp_dist_points = int(round((distance_sl * config['risk']['tp_sl_ratio']) / point_size))
                        
                        logger.info(f"[ORDER TRIGGER] Mengirim order eksekusi ke RiskGuard...")
                        success = execute_order(
                            symbol=symbol,
                            order_type=mt5.ORDER_TYPE_BUY if signal_dec == 1 else mt5.ORDER_TYPE_SELL,
                            lot=lot,
                            sl_distance_points=sl_dist_points,
                            tp_distance_points=tp_dist_points,
                            config=config
                        )
                        
                        if success:
                            # Ambil tiket order terakhir untuk dikabarkan ke telegram
                            time.sleep(1) # Cooldown fetch
                            fresh_positions = mt5.positions_get(symbol=symbol)
                            fresh_instance_pos = [p for p in fresh_positions if p.magic == magic_number] if fresh_positions else []
                            if fresh_instance_pos:
                                newest_pos = sorted(fresh_instance_pos, key=lambda x: x.time)[-1]
                                notifier.notify_order_executed(
                                    ticket=newest_pos.ticket,
                                    symbol=symbol,
                                    order_type=newest_pos.type,
                                    lot=newest_pos.volume,
                                    entry_price=newest_pos.price_open,
                                    sl=newest_pos.sl,
                                    tp=newest_pos.tp
                                )
                else:
                    logger.warning("[ORCHESTRATOR] Lot size bernilai 0.0. Transaksi dibatalkan (Abort).")
                    notifier.send(f"⚠️ <b>Lot Size Abort!</b> Sinyal valid, namun Lot bernilai 0.0 (Equity kurang).")
            
            # Tandai candle ini selesai dievaluasi (Persistent H9)
            last_processed_candle_time = current_candle_time
            simpan_candle_state(current_candle_time, instance_name, logger)
            
            # Tulis heartbeat & CSV P&L
            update_heartbeat(instance_name, logger)
            catat_pnl_harian(equity_sekarang, instance_name, logger)
            
            time.sleep(loop_interval)
            
    except Exception as e:
        logger.exception(f"Fatal error in main orchestrator loop: {e}")
        notifier.notify_error("MAIN_LOOP_FATAL", f"Error: {e}")
    finally:
        logger.info("Graceful shutdown: Menutup koneksi MT5...")
        notifier.notify_shutdown("Aplikasi dimatikan / Restart.")
        mt5.shutdown()
        logger.info("AegisCent dinonaktifkan.")

if __name__ == "__main__":
    main()
