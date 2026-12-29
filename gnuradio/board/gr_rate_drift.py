#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TX/RX 采样率比漂移长时测量(OTA, TX1/RX1 2.4G 天线)。
原理: PC 按名义 fs 生成 1kHz FM; TX 按 f_tx_actual 回放, RX 按 f_rx_actual 采样;
解调音频频率 f_meas(t) = 1000 * r(t), r(t) = f_tx/f_rx 为采样率比。
逐段(1s)扫频锁相跟踪 f_meas(t), 同步记录 xadc 温度 -> r(t)-温度曲线。
安全口径: OTA 2.4G ISM, TX gain -40dB(板端串口设置), 单音窄带。
输出: rate_drift.csv(每段 f/温度) + rate_drift.png(r 与漂移率曲线)+ 汇总打印。
用法: python3 gr_rate_drift.py [minutes]  (默认 10)
"""
import ctypes, math, time, os, sys
import numpy as np

URI = b'172.28.48.1'; PORT = 30431   # 经 Windows portproxy 桥; WSL gateway IP 变了要先 ip route 确认
FS = 2500000.0; F_AUDIO = 1e3; DEV = 25e3
N_TX = 1250000           # 0.5s cyclic(500 音频周期, 无接缝)
SEG_S = 1.0              # 每段 1s
A = 6000
G = os.path.dirname(os.path.abspath(__file__))

def iio_lib():
    lib = ctypes.CDLL('libiio.so.0')
    lib.iio_create_network_context.restype = ctypes.c_void_p
    lib.iio_context_get_device.restype = ctypes.c_void_p
    lib.iio_context_get_device.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    lib.iio_device_get_name.restype = ctypes.c_char_p
    lib.iio_device_get_name.argtypes = [ctypes.c_void_p]
    lib.iio_device_get_channel.restype = ctypes.c_void_p
    lib.iio_device_get_channel.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    lib.iio_channel_enable.argtypes = [ctypes.c_void_p]
    lib.iio_device_create_buffer.restype = ctypes.c_void_p
    lib.iio_device_create_buffer.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_bool]
    lib.iio_buffer_refill.restype = ctypes.c_ssize_t
    lib.iio_buffer_push.restype = ctypes.c_ssize_t
    lib.iio_buffer_push.argtypes = [ctypes.c_void_p]
    lib.iio_buffer_destroy.argtypes = [ctypes.c_void_p]
    lib.iio_buffer_first.restype = ctypes.c_void_p
    lib.iio_buffer_first.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.iio_buffer_step.restype = ctypes.c_ssize_t
    lib.iio_buffer_step.argtypes = [ctypes.c_void_p]
    lib.iio_context_destroy.argtypes = [ctypes.c_void_p]
    return lib

def find(lib, ctx, name):
    for i in range(lib.iio_context_get_devices_count(ctx)):
        d = lib.iio_context_get_device(ctx, i)
        if lib.iio_device_get_name(d) == name.encode():
            return d
    raise RuntimeError(name + ' not found')

def read_temp():
    """xadc 温度(毫摄氏度)经 sysfs 由板端 iiod 暴露; 用 libiio attr 读"""
    lib = iio_lib()
    ctx = lib.iio_create_network_context(URI, PORT)
    if not ctx:
        return float('nan')
    try:
        dev = find(lib, ctx, 'xadc')
        ch = lib.iio_device_get_channel(dev, 0)
        # in_temp0_input -> 用 attr 接口
        lib.iio_channel_attr_read.restype = ctypes.c_ssize_t
        lib.iio_channel_attr_read.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t]
        buf = ctypes.create_string_buffer(32)
        n = lib.iio_channel_attr_read(ch, b'in_temp0_input', buf, 32)
        return float(buf.value) / 1000.0 if n > 0 else float('nan')
    except Exception:
        return float('nan')
    finally:
        lib.iio_context_destroy(ctx)

def main():
    minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 10.0
    lib = iio_lib()
    ctx = lib.iio_create_network_context(URI, PORT)
    assert ctx, 'network ctx NULL'
    dev_tx = find(lib, ctx, 'cf-ad9361-dds-core-lpc')
    dev_rx = find(lib, ctx, 'cf-ad9361-lpc')

    # ---- TX cyclic FM 1kHz/dev25k ----
    t = np.arange(N_TX) / FS
    ph = np.cumsum(2 * np.pi * DEV / FS * np.cos(2 * np.pi * F_AUDIO * t))
    s = np.exp(1j * ph) * A
    tx_raw = np.empty(N_TX * 2, np.int16)
    tx_raw[0::2] = np.round(s.real).astype(np.int16)
    tx_raw[1::2] = np.round(s.imag).astype(np.int16)
    for c in (0, 1):
        lib.iio_channel_enable(lib.iio_device_get_channel(dev_tx, c))
    buf_tx = lib.iio_device_create_buffer(dev_tx, N_TX, True)
    p = lib.iio_buffer_first(buf_tx, lib.iio_device_get_channel(dev_tx, 0))
    ctypes.memmove(p, tx_raw.tobytes(), N_TX * 4)
    r = lib.iio_buffer_push(buf_tx)
    print('TX cyclic push ret=%d' % r, flush=True)

    # ---- RX 循环拉流 ----
    nbuf = 8192
    for c in (0, 1):
        lib.iio_channel_enable(lib.iio_device_get_channel(dev_rx, c))
    buf_rx = lib.iio_device_create_buffer(dev_rx, nbuf, False)
    p = lib.iio_buffer_first(buf_rx, lib.iio_device_get_channel(dev_rx, 0))

    from gnuradio import gr, analog, blocks, filter as grfilter
    from gnuradio.fft import window
    # 每段复用同一流图: file_source(重开) -> qdem -> decim -> vector_sink
    qgain = FS / (2 * math.pi * DEV)
    taps = grfilter.firdes.low_pass(1.0, FS, 3500.0, 1500.0, window.win_type.WIN_HAMMING)
    seg_bytes = int(SEG_S * FS) * 8
    cf32 = os.path.join(G, '_drift_seg.cf32')
    out_rows = []
    t_start = time.time()
    seg_i = 0
    nseg = int(minutes * 60 / SEG_S)
    print('start %d segments x %.1fs (%.0f min)' % (nseg, SEG_S, minutes), flush=True)
    while seg_i < nseg:
        acc = np.empty(int(SEG_S * FS) * 2, np.int16); filled = 0
        want_tot = len(acc)
        while filled < want_tot:
            n = lib.iio_buffer_refill(buf_rx, 0, nbuf)
            if n <= 0:
                print('refill err', n, flush=True); break
            w = min(nbuf * 2, want_tot - filled)
            acc[filled:filled+w] = np.frombuffer((ctypes.c_char*(w*2)).from_address(p), np.int16)
            filled += w
        iq = acc.astype(np.float32) / 32768.0
        x = (iq[0::2] + 1j*iq[1::2]).astype(np.complex64)
        x.tofile(cf32)
        # GNU Radio 解调: 1s -> 20kSPS
        tb = gr.top_block('seg')
        fsr = blocks.file_source(gr.sizeof_gr_complex, cf32, False)
        head = blocks.head(gr.sizeof_gr_complex, len(x))
        qdem = analog.quadrature_demod_cf(qgain)
        dec = grfilter.fir_filter_fff(125, taps)
        vs = blocks.vector_sink_f()
        tb.connect(fsr, head); tb.connect(head, qdem); tb.connect(qdem, dec); tb.connect(dec, vs)
        tb.run()
        aud = np.array(vs.data(), dtype=np.float64)
        fs_a = FS / 125.0
        # 去头尾各 0.1s(FIR 建立时间), 中段扫频 0.25Hz 步进
        a0 = int(0.1 * fs_a); a1 = len(aud) - int(0.1 * fs_a)
        seg = aud[a0:a1] - aud[a0:a1].mean()
        m_ = len(seg); tt = np.arange(m_) / fs_a
        best = (0.0, 0.0)
        for f in np.arange(985.0, 1015.0, 0.25):
            z = seg * np.exp(-2j * np.pi * f * tt)
            c = abs(z.sum()) / m_
            if c > best[0]:
                best = (c, f)
        temp = read_temp()
        ts = time.time() - t_start
        out_rows.append((seg_i, ts, best[1], best[0], temp))
        print('seg %3d t=%5.0fs f=%.2f Hz |c|=%.3f T=%.1fC' % (seg_i, ts, best[1], best[0], temp), flush=True)
        seg_i += 1

    lib.iio_buffer_destroy(buf_rx)
    lib.iio_buffer_destroy(buf_tx)
    lib.iio_context_destroy(ctx)

    # ---- 汇总 ----
    arr = np.array(out_rows)   # seg, t, f, |c|, T
    f = arr[:, 2]; T = arr[:, 4]
    # 温度有效段(锁频质量 |c|>0.05)统计
    ok = arr[:, 3] > 0.05
    f_ok, T_ok = f[ok], T[ok]
    if len(f_ok) > 2:
        # 漂移率: 线性拟合 Hz/min(丢弃前 3 段起始瞬态后再拟合)
        k0 = min(3, len(f_ok)-1)
        tt = arr[ok, 1][k0:] / 60.0
        A_ = np.polyfit(tt, f_ok[k0:], 1)
        slope = A_[0]
        corr_T = float(np.corrcoef(T_ok[k0:], f_ok[k0:])[0, 1]) if np.std(T_ok[k0:]) > 0.01 else float('nan')
    else:
        slope, corr_T = float('nan'), float('nan')
    print('==== SUMMARY ====')
    print('segments=%d lock_ok=%d' % (len(arr), int(ok.sum())))
    print('f_audio: start=%.2f end=%.2f Hz  ptp=%.2f Hz' % (f_ok[0], f_ok[-1], f_ok.max()-f_ok.min()))
    print('r = f/1000: start=%.6f end=%.6f  drift_ppm_total=%.1f' % (f_ok[0]/1000, f_ok[-1]/1000, (f_ok[-1]-f_ok[0])))
    print('drift rate = %.3f Hz/min (%.3f ppm/min)' % (slope, slope))
    print('corr(f, T) = %.3f  T: %.1f -> %.1f C' % (corr_T, T_ok[0], T_ok[-1]))
    csv = os.path.join(G, 'rate_drift.csv')
    with open(csv, 'w') as fp:
        fp.write('seg,t_s,f_hz,lock,T_C\n')
        for row in out_rows:
            fp.write('%d,%.1f,%.2f,%.3f,%.1f\n' % tuple(row))
    print('csv:', csv)
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(2, 1, figsize=(10, 6.5))
        ax[0].plot(arr[ok, 1]/60.0, f[ok], '.-')
        ax[0].set_ylabel('demod audio freq (Hz)  [1000*r(t)]')
        ax[0].set_title('TX/RX sample-rate ratio drift r(t) via 1kHz tone tracking')
        ax[0].grid(alpha=.3)
        ax1 = ax[0].twinx(); ax1.plot(arr[ok, 1]/60.0, T[ok], 'r:', alpha=.6); ax1.set_ylabel('xadc temp C', color='r')
        d = np.diff(f[ok]) / np.diff(arr[ok, 1]/60.0)
        ax[1].plot(arr[ok, 1][1:]/60.0, d, '.-')
        ax[1].set_ylabel('drift rate (Hz/min)'); ax[1].set_xlabel('min'); ax[1].grid(alpha=.3)
        fig.tight_layout()
        png = os.path.join(G, 'rate_drift.png')
        fig.savefig(png, dpi=110); print('png:', png)
    except Exception as e:
        print('plot skip:', e)
    return 0

if __name__ == '__main__':
    sys.exit(main())
