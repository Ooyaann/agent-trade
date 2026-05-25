# -*- coding: utf-8 -*-
import math
import time
import logging
import MetaTrader5 as mt5

logger = logging.getLogger("AegisCent.RiskGuard")

def hitung_volume_lot_cent(symbol, equity_usc, config, stop_loss_price_distance):
    """
    Menghitung ukuran lot secara dinamis untuk akun Cent (E3/E6/H3).
    Menerapkan 'Sandbox Risk Adaptation' untuk akun mikro di bawah $50 (5000 USC).
    """
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        logger.error(f"Simbol {symbol} tidak ditemukan di terminal broker.")
        return 0.0
        
    contract_size = symbol_info.trade_contract_size
    logger.info(f"[RISK] Audit Contract Size: {contract_size} untuk simbol {symbol} (E3)")
    
    # SANDBOX RISK ADAPTATION: Menaikkan toleransi risiko ke batas maksimal jika modal mikro
    risk_pct = config['risk']['risk_per_trade_pct']
    if equity_usc < 5000.0:
        risk_pct = config['risk']['max_risk_per_trade_pct']  # Naikkan ke 3%
        logger.debug(f"[SANDBOX MODE] Mengaktifkan alokasi risiko adaptif {risk_pct*100:.1f}%")
        
    allowed_risk_usc = equity_usc * risk_pct
    risk_per_full_lot = stop_loss_price_distance * contract_size
    
    if risk_per_full_lot <= 0:
        logger.warning("Risiko per lot bernilai nol atau negatif. Membatalkan kalkulasi.")
        return 0.0
        
    calculated_lot = allowed_risk_usc / risk_per_full_lot
    
    # PROTEKSI UNDER-LOT ABORT: Batalkan transaksi jika kekuatan modal tidak memadai untuk lot terkecil (Koreksi #1)
    if calculated_lot < symbol_info.volume_min:
        logger.critical(
            f"[UNDER-LOT ABORT] Perhitungan lot ({calculated_lot:.6f}) berada di bawah batas minimum broker ({symbol_info.volume_min:.2f}). "
            f"Eksekusi dibatalkan demi keamanan ekuitas."
        )
        return 0.0
        
    # Klem lot agar berada di batas volume resmi broker
    safe_lot = max(symbol_info.volume_min, min(symbol_info.volume_max, calculated_lot))
    
    # Bulatkan sesuai volume_step pialang (biasanya 0.01) + Hapus Derau Presisi Floating-Point (E6)
    volume_step = symbol_info.volume_step
    desimal_places = len(str(volume_step).split('.')[1]) if '.' in str(volume_step) else 0
    final_lot = round(
        math.floor(safe_lot / volume_step) * volume_step,
        desimal_places
    )
    
    logger.info(f"[RISK] Raw Lot: {calculated_lot:.6f} | Safe Lot: {safe_lot:.6f} | Final rounded lot: {final_lot} (E6)")
    return final_lot

def deteksi_filling_mode_broker(symbol):
    """Membaca bitmask filling mode yang didukung simbol broker secara dinamis."""
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        return mt5.ORDER_FILLING_RETURN
    filling_flags = symbol_info.filling_mode
    if filling_flags & 1:
        return mt5.ORDER_FILLING_FOK
    elif filling_flags & 2:
        return mt5.ORDER_FILLING_IOC
    else:
        return mt5.ORDER_FILLING_RETURN

def modify_position_sl(ticket, new_sl, current_tp, digits):
    """Mengirim request modifikasi perubahan SL/TP ke broker."""
    new_sl = round(new_sl, digits)
    current_tp = round(current_tp, digits)
    
    request = {
        "action": mt5.TRADE_ACTION_SLTP,
        "position": ticket,
        "sl": new_sl,
        "tp": current_tp
    }
    result = mt5.order_send(request)
    if result.retcode != mt5.TRADE_RETCODE_DONE:
        logger.error(f"Gagal modifikasi SL+ tiket #{ticket}: {result.comment} ({result.retcode})")
        return False
    return True

def monitor_and_apply_sl_plus(position, current_atr, config):
    """
    Memantau posisi berjalan dan menggeser SL ke titik impas (BE+) atau Trailing Stop.
    CRITICAL FIX: Perhitungan keuntungan berjalan direksional menggunakan POSITION_TYPE (BEBAS BUG ABSOLUT - Koreksi #2).
    """
    ticket = position.ticket
    entry_price = position.price_open
    current_sl = position.sl
    current_tp = position.tp
    position_type = position.type  # 0 = BUY, 1 = SELL
    symbol = position.symbol
    
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None or not (tick := mt5.symbol_info_tick(symbol)):
        return
        
    current_price = tick.bid if position_type == mt5.POSITION_TYPE_BUY else tick.ask
    
    # CRITICAL FIX: Menghitung profit berjalan secara DIREKSIONAL (Hapus fungsi abs())
    if position_type == mt5.POSITION_TYPE_BUY:
        floating_profit_points = (current_price - entry_price) / symbol_info.point
    elif position_type == mt5.POSITION_TYPE_SELL:
        floating_profit_points = (entry_price - current_price) / symbol_info.point
    else:
        return

    sl_cfg = config['risk']['sl_plus']

    # 1. LOGIKA BREAKEVEN (BE+)
    if sl_cfg['enable_breakeven']:
        trigger_dist_points = (current_atr * sl_cfg['be_trigger_atr_multiplier']) / symbol_info.point
        lock_points = sl_cfg['be_lock_profit_points']
        
        if position_type == mt5.POSITION_TYPE_BUY:
            target_be_sl = entry_price + (lock_points * symbol_info.point)
            is_sl_already_positive = current_sl >= entry_price
        else:
            target_be_sl = entry_price - (lock_points * symbol_info.point)
            is_sl_already_positive = (current_sl <= entry_price and current_sl != 0)

        # Hanya jalankan Breakeven jika profit menguntungkan dan SL belum dipindahkan ke BE
        if floating_profit_points >= trigger_dist_points and not is_sl_already_positive:
            stops_lvl_price = symbol_info.stops_level * symbol_info.point
            
            # Pastikan jarak modifikasi tidak melanggar stops_level minimum broker
            if abs(current_price - target_be_sl) >= stops_lvl_price:
                success = modify_position_sl(ticket, target_be_sl, current_tp, symbol_info.digits)
                if success:
                    logger.info(f"[BE+] SL Tiket #{ticket} digeser ke level {target_be_sl:.5f}")
            else:
                logger.warning(f"[BE+] Modifikasi ditunda sementara. Target SL melanggar minimum stops_level broker.")
            return

    # 2. LOGIKA TRAILING STOP (TS) (DEFAULT: OFF UNTUK $10 KARENA RAWAN WHIPSAW EMAS)
    if sl_cfg['enable_trailing_stop']:
        ts_trigger_points = (current_atr * sl_cfg['ts_trigger_atr_multiplier']) / symbol_info.point
        ts_safety_gap_price = current_atr * sl_cfg['ts_distance_atr_multiplier']
        min_delta_price = sl_cfg['min_sl_modification_points'] * symbol_info.point
        
        if floating_profit_points >= ts_trigger_points:
            if position_type == mt5.POSITION_TYPE_BUY:
                potential_new_sl = current_price - ts_safety_gap_price
                if potential_new_sl > (current_sl + min_delta_price):
                    modify_position_sl(ticket, potential_new_sl, current_tp, symbol_info.digits)
                    logger.info(f"[TS] SL BUY Naik ke {potential_new_sl:.5f} (Tiket #{ticket})")
            else:
                potential_new_sl = current_price + ts_safety_gap_price
                if potential_new_sl < (current_sl - min_delta_price) or current_sl == 0:
                    modify_position_sl(ticket, potential_new_sl, current_tp, symbol_info.digits)
                    logger.info(f"[TS] SL SELL Turun ke {potential_new_sl:.5f} (Tiket #{ticket})")

def execute_order(symbol, order_type, lot, sl_distance_points, tp_distance_points, config):
    """
    Mengeksekusi order dengan filter spread, deteksi filling otomatis, 
    dan re-quote retry loop dengan update harga fresh serta update SL/TP dinamis (H8/H10/H18).
    """
    if lot <= 0.0:
        logger.warning("[EXECUTION] Order dibatalkan secara preventif karena Lot bernilai 0.0.")
        return False

    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        logger.error(f"[EXECUTION] Gagal menemukan info simbol {symbol} untuk eksekusi.")
        return False
        
    point_size = symbol_info.point
    filling_mode = deteksi_filling_mode_broker(symbol)
    deviation = config['risk']['order_deviation']
    magic_number = int(config['risk']['magic_number'])
    
    max_retries = config['risk']['max_order_retries']
    
    for attempt in range(1, max_retries + 1):
        # 1. H8: RE-FETCH harga terbaru sebelum setiap percobaan
        fresh_tick = mt5.symbol_info_tick(symbol)
        if fresh_tick is None:
            logger.error(f"[EXECUTION] Gagal mendapatkan tick terbaru pada attempt {attempt}.")
            break
            
        # 2. H10: Hitung spread instan di setiap iterasi loop retry, batalkan jika melebihi batas
        current_spread_val = fresh_tick.ask - fresh_tick.bid
        if current_spread_val > config['risk']['max_spread']:
            logger.warning(f"[SPREAD FILTER - ATTEMPT {attempt}] Order/Retry dibatalkan. Spread melebar: {current_spread_val:.5f} > {config['risk']['max_spread']:.5f}")
            break
            
        harga_entri = fresh_tick.ask if order_type == mt5.ORDER_TYPE_BUY else fresh_tick.bid
        
        # 3. H18: HITUNG ULANG SL/TP ABSOLUT SECARA DINAMIS di setiap attempt (Mencegah Stale SL/TP)
        if order_type == mt5.ORDER_TYPE_BUY:
            sl_price = harga_entri - (sl_distance_points * point_size)
            tp_price = harga_entri + (tp_distance_points * point_size)
        else:
            sl_price = harga_entri + (sl_distance_points * point_size)
            tp_price = harga_entri - (tp_distance_points * point_size)
            
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": float(lot),
            "type": order_type,
            "price": harga_entri,
            "sl": round(sl_price, symbol_info.digits),
            "tp": round(tp_price, symbol_info.digits),
            "deviation": deviation,
            "magic": magic_number,
            "comment": f"AegisCent v1.3 {config['agent']['instance_name']}",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_mode
        }
        
        logger.info(f"[EXECUTION] Mengirim order {symbol} | Lot: {lot} | "
                    f"Price: {request['price']} | SL: {request['sl']} | TP: {request['tp']} (Percobaan {attempt}/{max_retries})")
        
        result = mt5.order_send(request)
        
        if result.retcode == mt5.TRADE_RETCODE_DONE:
            # Hitung slippage
            slippage = abs(result.price - request["price"])
            logger.info(f"[ORDER SUCCESS] Tiket #{result.order} | Price: {result.price} | Slippage: {slippage:.2f}")
            return True
        else:
            logger.warning(f"[RETRY {attempt}] Gagal mengirim order: {result.comment} ({result.retcode})")
            if result.retcode not in [mt5.TRADE_RETCODE_REQUOTE, 
                                       mt5.TRADE_RETCODE_PRICE_OFF,
                                       mt5.TRADE_RETCODE_CONNECTION]:
                logger.error(f"[EXECUTION FATAL] Kesalahan non-retryable: {result.comment} ({result.retcode})")
                break  # Non-retryable error
            
            time.sleep(1)  # Cooldown sebelum retry
            
    logger.error(f"[EXECUTION FATAL] Perintah transaksi gagal dieksekusi total setelah {max_retries} percobaan.")
    return False
