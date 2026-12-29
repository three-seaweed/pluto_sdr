#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""env_measure.py — 特雷门琴人手测试前的环境与单通道相干性诊断工具（无需 RX2）

执行内容：
  Test A  RX-only 433 MHz 频带占用扫描（428-440 MHz + 433.05-434.79 MHz 窄带突发检查）
  Test B  RX-only 2.4 GHz 频带检查（使用当前 433 MHz 天线评估灵敏度与噪声）
  Test C  选定 433 MHz 频点 5 s 单通道 TX1->RX1 相干基线（txgain=-40 dB，自动防饱和）
  Test D  2477 MHz 5 s 单通道 TX1->RX1 相干基线（txgain=-30 dB，自动防饱和）
  Test E  强制 TX 置静（DDS=0, -89.75 dB, powerdown=1）+ 回读验证 + 发射后 RX-only 复查

用法（WSL Ubuntu）：
  /usr/bin/python3 env_measure.py
"""
import ctypes
import json
import math
import os
import re
import sys
import time

import numpy as np
from scipy import signal as sg

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import iio_gr  # noqa: E402
import theremin_blocks as tb  # noqa: E402

FS_RF = 2.5e6
F_OFF = 1000.0
BLOCK = 25000  # 10 ms @ 2.5 MS/s = 10 exact cycles of 1 kHz


def bc(args, timeout=120, echo=False):
    ok, txt = iio_gr.board_cmd(args, timeout=timeout, echo=echo)
    return ok, txt


def read_iq_rx1(li, ctx, dev, n_blocks):
    """连续采集 n_blocks * BLOCK 个 RX1 复样本（int16 -> complex64）及 DMA 统计。"""
    buf = li.lib.iio_device_create_buffer(dev, BLOCK, False)
    if not buf:
        raise RuntimeError('create RX buffer failed')
    ch0 = li.lib.iio_device_get_channel(dev, 0)
    ptr = li.lib.iio_buffer_first(buf, ch0)
    step = li.lib.iio_buffer_step(buf)
    if step != 4:
        li.lib.iio_buffer_destroy(buf)
        raise RuntimeError('unexpected RX buffer step=%d (expected 4 for 2ch RX1)' % step)
    view = (ctypes.c_char * (BLOCK * 4)).from_address(ptr)
    out = np.empty(n_blocks * BLOCK, dtype=np.complex64)
    dts = []
    late = 0
    short = 0
    try:
        # 丢弃 1 块以排除陈旧缓冲
        li.lib.iio_buffer_refill(buf, 0, BLOCK)
        for i in range(n_blocks):
            t0 = time.perf_counter()
            n = li.lib.iio_buffer_refill(buf, 0, BLOCK)
            dt = (time.perf_counter() - t0) * 1e3
            dts.append(dt)
            if dt > 20.0:
                late += 1
            if n <= 0:
                raise RuntimeError('refill returned %d' % n)
            if n != BLOCK * 4 and n != BLOCK:
                short += 1
            raw = np.frombuffer(view, dtype=np.int16).reshape(BLOCK, 2)
            sl = out[i * BLOCK:(i + 1) * BLOCK]
            sl.view(np.float32)[0::2] = raw[:, 0].astype(np.float32) * (1.0 / 32768.0)
            sl.view(np.float32)[1::2] = raw[:, 1].astype(np.float32) * (1.0 / 32768.0)
    finally:
        li.lib.iio_buffer_destroy(buf)
    return out, {
        'blocks': n_blocks,
        'late': late,
        'short': short,
        'mean_ms': float(np.mean(dts)),
        'max_ms': float(np.max(dts)),
    }


def open_rx1(uri):
    li = iio_gr.LibIio()
    ctx = li.open(uri)
    dev = li.find(ctx, iio_gr.RX_DEV)
    for i in range(li.lib.iio_device_get_channels_count(dev)):
        ch = li.lib.iio_device_get_channel(dev, i)
        if li.lib.iio_channel_get_id(ch) in (b'voltage0', b'voltage1'):
            li.lib.iio_channel_enable(ch)
    return li, ctx, dev


def dbfs(x):
    return 20.0 * math.log10(max(float(x), 1e-12))


def find_narrow_peaks(x, fs=FS_RF, exclude_dc_hz=20e3, top_k=5):
    seg = min(65536, len(x))
    nseg = max(1, len(x) // seg)
    win = np.hanning(seg)
    acc = np.zeros(seg)
    for i in range(nseg):
        acc += np.abs(np.fft.fftshift(np.fft.fft(x[i * seg:(i + 1) * seg] * win))) ** 2
    acc /= nseg
    f = np.fft.fftshift(np.fft.fftfreq(seg, 1.0 / fs))
    med = float(np.median(acc)) + 1e-30
    order = np.argsort(acc)[::-1]
    peaks = []
    for idx in order:
        if abs(f[idx]) < exclude_dc_hz:
            continue
        prom = 10.0 * math.log10(acc[idx] / med)
        if prom < 8.0:
            break
        if any(abs(f[idx] - p['off_hz']) < 15e3 for p in peaks):
            continue
        peaks.append({'off_hz': float(f[idx]), 'prom_db': float(prom)})
        if len(peaks) >= top_k:
            break
    return peaks, float(10.0 * math.log10(med / (np.sum(win) ** 2)))


def parse_rssi_from_txt(txt):
    m = re.search(r'RSSI f=(\S+) min=(-?[\d.]+) max=(-?[\d.]+) mean=(-?[\d.]+) burst=(-?[\d.]+)', txt)
    if not m:
        return None
    return {
        'f_mhz': float(m.group(1)),
        'min': float(m.group(2)),
        'max': float(m.group(3)),
        'mean': float(m.group(4)),
        'burst': float(m.group(5)),
    }


def demod_1k(x):
    """与 theremin.py 完全一致的窄带抽取链：频移 -1 kHz -> 500x FIR -> 200 Hz Butterworth IIR -> 5x -> 1 kS/s。"""
    t = np.arange(len(x), dtype=np.float64) / FS_RF
    z = x.astype(np.complex128) * np.exp(-2j * np.pi * F_OFF * t)
    h = tb.fir_lp(FS_RF, 300.0, 4700.0, 60.0).astype(np.float64)
    z1 = sg.resample_poly(z, 1, 500, window=h)
    sos = sg.butter(4, 200.0, 'low', fs=5000.0, output='sos')
    z2 = sg.sosfilt(sos, z1)[::5]
    return z2


def analyze_coherent(name, fc_hz, txgain_db, rxgain_db, x, dma_stats):
    rms = float(np.sqrt(np.mean(np.abs(x) ** 2)))
    peak = float(np.max(np.abs(x)))
    q_full = demod_1k(x)
    # 丢掉前 0.2 s 滤波瞬态
    q = q_full[200:]
    c_mean = np.mean(q)
    c_abs = float(np.abs(c_mean))
    e = q - c_mean
    e_rms = float(np.sqrt(np.mean(np.abs(e) ** 2)))
    snr_db = 20.0 * math.log10(max(c_abs, 1e-12) / max(e_rms, 1e-12))
    amp = np.abs(q)
    amp_cv_pct = 100.0 * float(np.std(amp) / (np.mean(amp) + 1e-30))
    ph = np.unwrap(np.angle(q))
    t1 = np.arange(len(ph)) / 1000.0
    slope_rad_s, intercept = np.polyfit(t1, ph, 1)
    freq_off_hz = float(slope_rad_s / (2.0 * np.pi))
    ph_res = ph - (slope_rad_s * t1 + intercept)
    lam_mm = 299792458.0 / fc_hz * 1000.0
    ph_rms = float(np.std(ph_res))
    ph_ptp = float(np.ptp(ph_res))
    d_rms_mm = ph_rms * lam_mm / (4.0 * np.pi)
    d_ptp_mm = ph_ptp * lam_mm / (4.0 * np.pi)
    # 检测 1 ms 跳相事件
    dp = np.diff(ph_res)
    jumps = int(np.sum(np.abs(dp) > 0.05))
    max_dp = float(np.max(np.abs(dp)))
    # 残差多普勒 PSD（0.2–60 Hz 找风扇/工频/振动峰）
    nfft = 2048
    win = np.hanning(nfft)
    nseg = max(1, len(e) // nfft)
    psd = np.zeros(nfft)
    for i in range(nseg):
        psd += np.abs(np.fft.fftshift(np.fft.fft(e[i * nfft:(i + 1) * nfft] * win))) ** 2
    psd /= nseg
    f_d = np.fft.fftshift(np.fft.fftfreq(nfft, 1.0 / 1000.0))
    med = float(np.median(psd)) + 1e-30
    d_peaks = []
    pos_mask = (np.abs(f_d) >= 0.5) & (np.abs(f_d) <= 120.0)
    cand_idx = np.where(pos_mask)[0]
    for idx in cand_idx[np.argsort(psd[cand_idx])[::-1]]:
        prom = 10.0 * math.log10(psd[idx] / med)
        if prom < 8.0:
            break
        if any(abs(f_d[idx] - pk['fd_hz']) < 1.5 for pk in d_peaks):
            continue
        d_peaks.append({'fd_hz': float(f_d[idx]), 'prom_db': float(prom)})
        if len(d_peaks) >= 6:
            break

    # 喂给 EchoTrackerCore（空房间误报率与噪声底门限）
    p = tb.Params(fc_hz=fc_hz, ant_sep_cm=2.5)
    core = tb.EchoTrackerCore(p)
    o = core.process(q_full.astype(np.complex64))
    after_warm = o['st'][2000:]
    fa_pct = 100.0 * float(np.mean(after_warm > 0.5)) if len(after_warm) else 0.0
    thr_lo = float(core.thr_lo)
    # 估算 3 cm / 20 cm 处若出现典型手回波相对直漏 C 的对比度（按经验值 -18 dB @3cm 参考）
    res_to_c_db = 20.0 * math.log10(max(e_rms, 1e-12) / max(c_abs, 1e-12))

    return {
        'name': name,
        'fc_mhz': fc_hz / 1e6,
        'txgain_db': txgain_db,
        'rxgain_db': rxgain_db,
        'rx1_rms_dbfs': dbfs(rms),
        'rx1_peak_dbfs': dbfs(peak),
        'saturated': peak > 0.9,
        'dma': dma_stats,
        'c_abs': c_abs,
        'c_dbfs': dbfs(c_abs),
        'e_rms': e_rms,
        'e_to_c_db': res_to_c_db,
        'snr_db': snr_db,
        'amp_cv_pct': amp_cv_pct,
        'freq_off_mhz': freq_off_hz * 1000.0,
        'ph_drift_5s_rad': float(ph[-1] - ph[0]),
        'ph_rms_rad': ph_rms,
        'ph_ptp_rad': ph_ptp,
        'eq_dist_rms_mm': d_rms_mm,
        'eq_dist_ptp_mm': d_ptp_mm,
        'jumps_gt_0p05rad': jumps,
        'max_dp_1ms_rad': max_dp,
        'doppler_peaks': d_peaks,
        'tracker_false_alarm_pct': fa_pct,
        'tracker_thr_lo': thr_lo,
        'tracker_thr_over_c_db': 20.0 * math.log10(max(thr_lo, 1e-12) / max(c_abs, 1e-12)),
        'tracker_events': [(int(n), ev) for n, ev in core.events],
    }


def main():
    uri = iio_gr.detect_uri()
    print('=== 环境与单通道相干性诊断 (NO RX2) ===')
    print('URI:', uri)
    res = {'uri': uri, 'timestamp': time.strftime('%Y-%m-%d %H:%M:%S')}

    ok, txt = bc(['txoff', '--powerdown'])
    if not ok:
        raise RuntimeError('Initial txoff failed: ' + txt)
    print('[Init] TX silenced & powered down.')

    li, ctx, dev = open_rx1(uri)
    try:
        # -------- Test A: 433 MHz RX-only scan --------
        print('\n--- Test A: RX-only 433 MHz 频带扫描 (428-440 MHz) ---')
        ok, txt = bc(['scan', '--band', '433', '--rxgain', '40', '--rx2gain', '30'], timeout=180)
        print(txt.strip())
        test_a = {'scan_raw': txt.strip(), 'narrow': []}

        # 额外用 IQ FFT 检查 433.05-434.79 内的候选频点（0.5 s 每个）
        cands_433 = [433.15e6, 433.35e6, 433.65e6, 434.15e6, 434.50e6]
        best_433 = None
        for fc in cands_433:
            bc(['run', 'iio_attr -c -i ad9361-phy voltage0 rf_bandwidth 2000000; '
                       'iio_attr -c -i ad9361-phy voltage0 sampling_frequency 2500000; '
                       'iio_attr -c -o ad9361-phy altvoltage0 frequency %d; sleep 0.5' % int(fc)])
            x, _ = read_iq_rx1(li, ctx, dev, 40)  # 0.4 s
            rms = float(np.sqrt(np.mean(np.abs(x) ** 2)))
            pks, floor_db = find_narrow_peaks(x)
            _, rtxt = bc(['rssi', '--n', '20'])
            rs = parse_rssi_from_txt(rtxt)
            # 避开附近 ±100 kHz 内有明显窄带峰的频点
            near_pks = [pk for pk in pks if abs(pk['off_hz']) < 120e3]
            row = {
                'fc_mhz': fc / 1e6,
                'iq_rms_dbfs': dbfs(rms),
                'fft_floor_db': floor_db,
                'rssi': rs,
                'peaks': pks,
                'near_peaks_120k': near_pks,
            }
            test_a['narrow'].append(row)
            score = (len(near_pks) * 100.0) + (rs['max'] if rs else -50.0)
            if best_433 is None or score < best_433[0]:
                best_433 = (score, fc)
            print('  %.2f MHz | IQ=%.1f dBFS | RSSI=%s | peaks=%s' % (
                fc / 1e6, row['iq_rms_dbfs'],
                ('%.1f/%.1f/%.1f' % (rs['min'], rs['max'], rs['mean'])) if rs else 'n/a',
                [(round(p['off_hz'] / 1e3, 1), round(p['prom_db'], 1)) for p in pks]))
        f433 = best_433[1]
        test_a['chosen_fc_mhz'] = f433 / 1e6
        print('  => 选定 433 MHz 测试频点: %.2f MHz' % (f433 / 1e6))
        res['test_a_433'] = test_a

        # -------- Test B: 2.4 GHz RX-only scan (with 433 MHz antennas!) --------
        print('\n--- Test B: RX-only 2.4 GHz 检查 (使用当前 433 MHz 天线) ---')
        test_b = {'points': []}
        for fc in [2412e6, 2437e6, 2462e6, 2472e6, 2477e6, 2480e6]:
            bw = 200000 if fc == 2477e6 else 18000000
            nb = 150 if fc == 2477e6 else 30  # 2477 MHz 采 1.5 s 看突发
            bc(['run', 'iio_attr -c -i ad9361-phy voltage0 rf_bandwidth %d; '
                       'iio_attr -c -o ad9361-phy altvoltage0 frequency %d; sleep 0.5' % (bw, int(fc))])
            x, _ = read_iq_rx1(li, ctx, dev, nb)
            rms = float(np.sqrt(np.mean(np.abs(x) ** 2)))
            pks, floor_db = find_narrow_peaks(x)
            _, rtxt = bc(['rssi', '--n', '30' if fc == 2477e6 else '12'])
            rs = parse_rssi_from_txt(rtxt)
            row = {
                'fc_mhz': fc / 1e6,
                'bw_mhz': bw / 1e6,
                'iq_rms_dbfs': dbfs(rms),
                'fft_floor_db': floor_db,
                'rssi': rs,
                'peaks': pks,
            }
            test_b['points'].append(row)
            print('  %.1f MHz (BW %.1fM) | IQ=%.1f dBFS | RSSI=%s | peaks=%s' % (
                fc / 1e6, bw / 1e6, row['iq_rms_dbfs'],
                ('%.1f/%.1f/%.1f burst=%.1f' % (rs['min'], rs['max'], rs['mean'], rs['burst'])) if rs else 'n/a',
                [(round(p['off_hz'] / 1e3, 1), round(p['prom_db'], 1)) for p in pks[:3]]))
        res['test_b_2400'] = test_b

        # -------- Test C & D: Single-channel coherent baseline --------
        def run_coherent_test(tag, fc_hz, tx_db, rx_db):
            print('\n--- %s: %.2f MHz 单通道 TX1->RX1 相干基线 (5 s, txgain=%.1f, rxgain=%.1f) ---' % (
                tag, fc_hz / 1e6, tx_db, rx_db))
            ok, txt = bc(['setup', '--freq', int(fc_hz), '--fs', int(FS_RF), '--bw', '200000',
                          '--rxgain', str(rx_db), '--rx2gain', '30', '--txgain', str(tx_db), '--no-rx2'])
            if not ok:
                raise RuntimeError(tag + ' setup failed: ' + txt)
            tx = iio_gr.TxCw(uri, fs=FS_RF, f_off=F_OFF, amp=32000.0, channels=(0, 1))
            try:
                ok, txt = bc(['txgain', '--db', str(tx_db), '--freq', str(fc_hz)])
                if not ok:
                    raise RuntimeError(tag + ' txgain failed: ' + txt)
                time.sleep(0.5)
                # 先探测 10 块防饱和
                xp, _ = read_iq_rx1(li, ctx, dev, 10)
                pk = float(np.max(np.abs(xp)))
                cur_rx = rx_db
                while pk > 0.5 and cur_rx > 0.0:
                    cur_rx = max(0.0, cur_rx - 15.0)
                    print('  [backoff] peak=%.1f dBFS, lower rxgain -> %.1f dB' % (dbfs(pk), cur_rx))
                    bc(['run', 'iio_attr -c -i ad9361-phy voltage0 hardwaregain %.1f' % cur_rx])
                    time.sleep(0.2)
                    xp, _ = read_iq_rx1(li, ctx, dev, 10)
                    pk = float(np.max(np.abs(xp)))
                # 正式采集 5 s = 500 blocks
                x, st = read_iq_rx1(li, ctx, dev, 500)
                info = analyze_coherent(tag, fc_hz, tx_db, cur_rx, x, st)
                print('  RX1 rms=%.1f dBFS peak=%.1f dBFS | |C|=%.4g (%.1f dBFS) | SNR=%.1f dB' % (
                    info['rx1_rms_dbfs'], info['rx1_peak_dbfs'], info['c_abs'], info['c_dbfs'], info['snr_db']))
                print('  freq_off=%+.2f mHz | ph_drift_5s=%+.4f rad | ph_rms=%.5f rad (%.4f mm) | ph_ptp=%.4f rad (%.3f mm)' % (
                    info['freq_off_mhz'], info['ph_drift_5s_rad'], info['ph_rms_rad'],
                    info['eq_dist_rms_mm'], info['ph_ptp_rad'], info['eq_dist_ptp_mm']))
                print('  jumps>0.05rad=%d max_dp=%.4f rad | DMA late=%d short=%d max=%.1f ms' % (
                    info['jumps_gt_0p05rad'], info['max_dp_1ms_rad'],
                    st['late'], st['short'], st['max_ms']))
                print('  Doppler peaks: %s' % [(round(p['fd_hz'], 1), round(p['prom_db'], 1)) for p in info['doppler_peaks']])
                print('  Empty-room tracker: false_alarm=%.2f%% | thr_lo=%.4g (%.1f dB vs |C|) | events=%s' % (
                    info['tracker_false_alarm_pct'], info['tracker_thr_lo'],
                    info['tracker_thr_over_c_db'], info['tracker_events']))
                return info
            finally:
                tx.stop()
                bc(['txoff', '--powerdown'])

        res['test_c_433_coherent'] = run_coherent_test('Test C', f433, -40.0, 35.0)
        res['test_d_2477_coherent'] = run_coherent_test('Test D', 2477e6, -30.0, 40.0)

        # -------- Test E: Post-TX verify --------
        print('\n--- Test E: TX 置静复核与发射后 RX-only 检查 ---')
        ok, txt = bc(['txoff', '--powerdown'])
        print(' ', txt.strip())
        post = {}
        for lbl, fc in [('433', f433), ('2477', 2477e6)]:
            bc(['run', 'iio_attr -c -i ad9361-phy voltage0 rf_bandwidth 200000; '
                       'iio_attr -c -o ad9361-phy altvoltage0 frequency %d; sleep 0.3' % int(fc)])
            _, rtxt = bc(['rssi', '--n', '20'])
            post[lbl] = parse_rssi_from_txt(rtxt)
            print('  post-TX %s MHz RSSI: %s' % (lbl, post[lbl]))
        res['test_e_post_tx'] = post

    finally:
        try:
            bc(['txoff', '--powerdown'])
        except Exception:
            pass
        li.lib.iio_context_destroy(ctx)

    out_dir = os.path.join(HERE, '..', '..', 'local_artifacts')
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, 'env_measure_result.json')
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(res, f, indent=2, ensure_ascii=False)
    print('\n结果已写入:', out_path)


if __name__ == '__main__':
    main()
