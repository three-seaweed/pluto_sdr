#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B6/B7 网络实时闭环: ctypes libiio TX(软件生成 AM/FM 波形, cyclic 无接缝)
+ RX 1s 拉流 -> GNU Radio 解调块(am_demod_cf/quadrature_demod_cf+FIR) -> 相关判据
安全口径: TX −40dB(板端), DDS 0, SMA 电缆环回"""
import ctypes, math, time, os, sys
import numpy as np

URI = b'172.28.48.1'; PORT = 30431
FS = 2500000.0; F_AUDIO = 1e3; DEV = 25e3; CARRIER = 50e3
N_TX = 1250000          # 0.5s/次 非循环背靠背 push(500 个音频周期, 整数无接缝)
                        # 本 rootfs 上 cyclic DMA 不循环(实测零星 1ms 突发),
                        # 改非循环+TX线程连续 push, 与 RX 并发
N_RX = 2500000          # 1s RX
A = 10000               # TX int16 幅度(峰值 env*1.5=15000 安全)
AMP = 8000
TX_DURATION = 1.5       # TX 总发射时长(略盖过 RX 1s)


def _lib_common():
    lib = ctypes.CDLL('libiio.so.0')
    lib.iio_create_network_context.restype = ctypes.c_void_p
    lib.iio_context_get_devices_count.restype = ctypes.c_uint
    lib.iio_context_get_devices_count.argtypes = [ctypes.c_void_p]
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
    lib.iio_buffer_refill.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
    lib.iio_buffer_push.restype = ctypes.c_ssize_t
    lib.iio_buffer_push.argtypes = [ctypes.c_void_p]
    lib.iio_buffer_destroy.argtypes = [ctypes.c_void_p]
    lib.iio_buffer_first.restype = ctypes.c_void_p
    lib.iio_buffer_first.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.iio_buffer_step.restype = ctypes.c_ssize_t
    lib.iio_buffer_step.argtypes = [ctypes.c_void_p]
    lib.iio_context_destroy.argtypes = [ctypes.c_void_p]
    return lib


def _find_dev(lib, ctx, name):
    for i in range(lib.iio_context_get_devices_count(ctx)):
        d = lib.iio_context_get_device(ctx, i)
        if lib.iio_device_get_name(d) == name.encode():
            return d
    raise RuntimeError(name)


def capture(kind):
    import threading
    lib = _lib_common()

    t = np.arange(N_TX) / FS
    if kind == 'am':
        env = 1.0 + 0.5 * np.cos(2 * np.pi * F_AUDIO * t)
        s = env * np.exp(2j * np.pi * CARRIER * t)
    else:  # fm
        ph = np.cumsum(2 * np.pi * DEV / FS * np.cos(2 * np.pi * F_AUDIO * t))
        s = np.exp(1j * ph)
    s = s * A
    tx_raw = np.empty(N_TX * 2, np.int16)
    tx_raw[0::2] = np.round(s.real).astype(np.int16)
    tx_raw[1::2] = np.round(s.imag).astype(np.int16)

    def tx_thread():
        ctx_t = lib.iio_create_network_context(URI, PORT)
        dev_tx = _find_dev(lib, ctx_t, 'cf-ad9361-dds-core-lpc')
        for c in (0, 1):
            lib.iio_channel_enable(lib.iio_device_get_channel(dev_tx, c))
        buf = lib.iio_device_create_buffer(dev_tx, N_TX, True)    # CYCLIC:
        # N_TX=2500 恰为一个音频周期, 硬件无缝循环; 非循环背靠背 push 实测
        # 每次 267ms(网络往返), 波形全断, 必须 cyclic 单次 push
        p = lib.iio_buffer_first(buf, lib.iio_device_get_channel(dev_tx, 0))
        ctypes.memmove(p, tx_raw.tobytes(), N_TX * 4)
        r = lib.iio_buffer_push(buf)
        print('[%s] TX cyclic push ret=%d (%d 样本循环)' % (kind, r, N_TX), flush=True)

    th = threading.Thread(target=tx_thread)
    th.start()
    time.sleep(0.15)                     # 等 TX 首次 push 起飞

    ctx_r = lib.iio_create_network_context(URI, PORT)
    dev_rx = _find_dev(lib, ctx_r, 'cf-ad9361-lpc')
    nbuf = 8192
    for c in (0, 1):
        lib.iio_channel_enable(lib.iio_device_get_channel(dev_rx, c))
    buf_rx = lib.iio_device_create_buffer(dev_rx, nbuf, False)
    p = lib.iio_buffer_first(buf_rx, lib.iio_device_get_channel(dev_rx, 0))
    acc = np.empty(N_RX * 2, np.int16); filled = 0
    t0 = time.time()
    while filled < N_RX * 2:
        n = lib.iio_buffer_refill(buf_rx, 0, nbuf)
        if n <= 0: break
        w = min(nbuf * 2, N_RX * 2 - filled)
        acc[filled:filled+w] = np.frombuffer((ctypes.c_char*(w*2)).from_address(p), np.int16)
        filled += w
    dt = time.time() - t0
    lib.iio_buffer_destroy(buf_rx)
    lib.iio_context_destroy(ctx_r)
    th.join()
    print('[%s] RX %.2fs -> %.1f Msps' % (kind, dt, filled/2/dt/1e6), flush=True)
    iq = acc[:filled].astype(np.float32) / 32768.0
    return (iq[0::2] + 1j*iq[1::2]).astype(np.complex64)


def analyze_np(kind, cf32_path):
    """numpy 解调(验证过的口径): bb 下变频 -> 窄带 -> AM 包络 / FM 正交 -> 音频带通 -> 分段锁相"""
    FS_ = FS
    FC = CARRIER
    x = np.fromfile(cf32_path, np.complex64).astype(np.complex128)
    t = np.arange(len(x)) / FS_
    bb = x * np.exp(-1j * 2 * np.pi * FC * t)          # 下变频(勿带 2 系数!)
    lp = np.convolve(bb, np.ones(500) / 500, 'valid')   # ±2.5kHz
    if kind == 'am':
        dem = np.abs(lp)
        dem = np.convolve(dem, np.ones(250) / 250, 'valid')  # ±500Hz
    else:  # fm: 全带宽正交解调(FM 扫 25-75kHz, 严禁窄带!)
        dem = np.angle(bb[1:] * np.conj(bb[:-1])) * FS_ / (2 * np.pi) - FC
        dem = dem / (DEV / F_AUDIO)
        dem = np.convolve(dem, np.ones(250) / 250, 'valid')  # ±5kHz 预带限
    dem_bp = dem - np.convolve(dem, np.ones(8333) / 8333, 'same')  # 去慢漂移
    if kind == 'am':   # 900-1100Hz 窄带锁相(AM 专用; FM 窄带反伤)
        nb = (np.convolve(dem_bp, np.ones(2272) / 2272, 'same')
              - np.convolve(dem_bp, np.ones(2777) / 2777, 'same'))
    else:
        nb = dem_bp
    n = len(nb)
    segs = np.array_split(nb[int(0.15 * n):int(0.95 * n)], 8)
    corrs, amps = [], []
    for s in segs:
        m = len(s); tt = np.arange(m) / FS_
        s0 = s - s.mean()
        best_a, best_f = 0, 0
        for f in np.arange(970.0, 1030.0, 0.5):
            c = np.dot(s0, np.cos(2 * np.pi * f * tt)) / m
            if abs(c) > abs(best_a):
                best_a, best_f = c, f
        ref = best_a * np.cos(2 * np.pi * best_f * tt)
        corrs.append(float(np.dot(ref, s0) / np.sqrt(np.dot(ref, ref) * np.dot(s0, s0))))
        amps.append(abs(best_a))
    return corrs, float(np.mean(amps)), dem_bp


if __name__ == '__main__':
    kind = sys.argv[1]
    cf32 = '/mnt/c/Users/me/seme5/SDR/zynq/test_ws/gr/rt_%s.cf32' % kind
    x = capture(kind)
    rms = float(np.sqrt(np.mean(np.abs(x.astype(np.complex128))**2)))
    x.tofile(cf32)
    print('[%s] rms=%.5f' % (kind, rms), flush=True)
    corrs, amp, _ = analyze_np(kind, cf32)
    print('[%s] 分段锁相 corrs=%s mean=%.3f 1kHz幅=%.5f' % (kind, ' '.join('%.2f' % c for c in corrs), np.mean(corrs), amp), flush=True)
    ok = np.mean(corrs) > 0.8
    print('B6/B7 %s: %s' % (kind.upper(), 'PASS' if ok else 'FAIL'), flush=True)
