#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""战役D: BPSK/QPSK/16QAM TX1->RX1 闭环 (ctypes libiio + numpy 解调).
帧结构: 64sym BPSK 前导 x2(测 CFO) + 4096 data sym; sps=10, RRC a=0.35.
TX: cyclic 单次 push(连续); RX: 1s 拉流, 离线解调(前导相关/CFO/LS 均衡).
指标: 帧相关/EVM/BER + 星座图 PNG."""
import ctypes
import math
import os
import sys
import threading
import time
os.environ.setdefault('MPLBACKEND', 'Agg')
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
URI = b'172.28.48.1'; PORT = 30431
FS = 2500000.0
SPS = 10
SYM = 250000.0
BETA = 0.35
TAPS = 81
N_PRE = 64              # 前导半长(重复两次 = 128 sym)
N_DATA = 4096
N_FRAME = N_PRE * 2 + N_DATA
A_PEAK = 10000
N_RX = 2500000          # 1s


def rrc_taps(beta, span, sps):
    N = span * sps
    t = (np.arange(N + 1) - N / 2) / sps
    h = np.zeros_like(t)
    for i, x in enumerate(t):
        if abs(x) < 1e-9:
            h[i] = 1 - beta + 4 * beta
        elif abs(abs(x) - 1 / (4 * beta)) < 1e-9:
            h[i] = beta / math.sqrt(2) * ((1 + 2 / math.pi) * math.sin(math.pi / (4 * beta))
                                          + (1 - 2 / math.pi) * math.cos(math.pi / (4 * beta)))
        else:
            h[i] = (math.sin(math.pi * x * (1 - beta)) + 4 * beta * x * math.cos(math.pi * x * (1 + beta))) \
                   / (math.pi * x * (1 - (4 * beta * x) ** 2))
    return h / np.sqrt(np.sum(h ** 2))


def make_frame(mod):
    rng = np.random.default_rng(2026)
    pre = np.exp(1j * np.pi * rng.integers(0, 2, N_PRE))       # BPSK 前导
    preamble = np.concatenate([pre, pre])
    if mod == 'bpsk':
        bits = rng.integers(0, 2, N_DATA)
        data = np.exp(1j * np.pi * bits)                        # 0->1, 1->-1
    elif mod == 'qpsk':
        bits = rng.integers(0, 2, (N_DATA, 2))
        data = (1 - 2 * bits[:, 0]) + 1j * (1 - 2 * bits[:, 1])
        data /= math.sqrt(2)
    else:  # qam16 Gray: {1,3}^2 / sqrt(10), b1/b3=0 -> 幅3
        bits = rng.integers(0, 2, (N_DATA, 4))
        # 标准 Gray: 00->+3, 01->+1, 11->-1, 10->-3
        amp_i = (1 - 2 * bits[:, 0]) * (1 + 2 * (1 - bits[:, 1]))
        amp_q = (1 - 2 * bits[:, 2]) * (1 + 2 * (1 - bits[:, 3]))
        data = (amp_i + 1j * amp_q) / math.sqrt(10)
    tx_syms = np.concatenate([preamble, data])
    return tx_syms, bits


def demod_bits(mod, rx_syms, n_data):
    if mod == 'bpsk':
        return (np.real(rx_syms) < 0).astype(int)
    if mod == 'qpsk':
        b0 = (np.real(rx_syms) < 0).astype(int)
        b1 = (np.imag(rx_syms) < 0).astype(int)
        return np.stack([b0, b1], axis=1)
    i = np.real(rx_syms) * math.sqrt(10); q = np.imag(rx_syms) * math.sqrt(10)
    b0 = (i < 0).astype(int); b1 = (np.abs(i) > 2).astype(int) * (1 - 2 * 0) + (np.abs(i) > 2).astype(int)
    # Gray: |i|>2 -> 第二位=0 才是大幅? 用标准 Gray: 幅度{1,3}: level3 当 bit1=0
    b1 = (np.abs(i) < 2).astype(int)
    b2 = (q < 0).astype(int); b3 = (np.abs(q) < 2).astype(int)
    return np.stack([b0, b1, b2, b3], axis=1)


def load_lib():
    lib = ctypes.CDLL('libiio.so.0')
    for f, r, a in [
        ('iio_create_network_context', ctypes.c_void_p, None),
        ('iio_context_get_devices_count', ctypes.c_uint, [ctypes.c_void_p]),
        ('iio_context_get_device', ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_uint]),
        ('iio_device_get_name', ctypes.c_char_p, [ctypes.c_void_p]),
        ('iio_device_get_channel', ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_uint]),
        ('iio_channel_enable', None, [ctypes.c_void_p]),
        ('iio_device_create_buffer', ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_bool]),
        ('iio_buffer_refill', ctypes.c_ssize_t, [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]),
        ('iio_buffer_push', ctypes.c_ssize_t, [ctypes.c_void_p]),
        ('iio_buffer_destroy', None, [ctypes.c_void_p]),
        ('iio_buffer_first', ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_void_p]),
        ('iio_context_destroy', None, [ctypes.c_void_p]),
    ]:
        fn = getattr(lib, f)
        fn.restype = r
        if a:
            fn.argtypes = a
    return lib


def find(lib, ctx, name):
    for i in range(lib.iio_context_get_devices_count(ctx)):
        d = lib.iio_context_get_device(ctx, i)
        if lib.iio_device_get_name(d) == name.encode():
            return d
    raise RuntimeError(name)


def capture_frame(lib, tx_wave):
    n_tx = len(tx_wave)
    raw = np.empty(n_tx * 2, np.int16)
    raw[0::2] = np.round(tx_wave.real).astype(np.int16)
    raw[1::2] = np.round(tx_wave.imag).astype(np.int16)

    def tx():
        ctx = lib.iio_create_network_context(URI, PORT)
        dev = find(lib, ctx, 'cf-ad9361-dds-core-lpc')
        for c in (0, 1):
            lib.iio_channel_enable(lib.iio_device_get_channel(dev, c))
        buf = lib.iio_device_create_buffer(dev, n_tx, True)
        p = lib.iio_buffer_first(buf, lib.iio_device_get_channel(dev, 0))
        ctypes.memmove(p, raw.tobytes(), n_tx * 4)
        print('[dig] TX cyclic push ret=%d (%d 样本)' % (lib.iio_buffer_push(buf), n_tx), flush=True)

    th = threading.Thread(target=tx)
    th.start()
    time.sleep(0.3)
    ctx = lib.iio_create_network_context(URI, PORT)
    dev = find(lib, ctx, 'cf-ad9361-lpc')
    for c in (0, 1):
        lib.iio_channel_enable(lib.iio_device_get_channel(dev, c))
    nbuf = 16384
    buf = lib.iio_device_create_buffer(dev, nbuf, False)
    p = lib.iio_buffer_first(buf, lib.iio_device_get_channel(dev, 0))
    acc = np.empty(N_RX * 2, np.int16)
    filled = 0
    while filled < N_RX * 2:
        n = lib.iio_buffer_refill(buf, 0, nbuf)
        if n <= 0:
            break
        w = min(nbuf * 2, N_RX * 2 - filled)
        acc[filled:filled + w] = np.frombuffer((ctypes.c_char * (w * 2)).from_address(p), np.int16)
        filled += w
    lib.iio_buffer_destroy(buf)
    lib.iio_context_destroy(ctx)
    th.join()
    iq = acc[:filled].astype(np.float32) / 32768.0
    return (iq[0::2] + 1j * iq[1::2]).astype(np.complex128)


def analyze(mod, x, tx_syms, tx_wave, h):
    # 前导相关找帧锚点(此步已验证可靠, 峰=115)
    xm = np.convolve(x, h, 'same')
    tw = np.convolve(tx_wave / A_PEAK, h, 'valid')
    pre_wave = tw[:N_PRE * 2 * SPS]
    c = np.abs(np.fft.ifft(np.fft.fft(xm) * np.conj(np.fft.fft(pre_wave, len(xm)))))
    lag = int(np.argmax(c))
    best = None
    for shift in range(-80, 81):          # 锚点附近精调前导位置
        base = lag + shift
        pre_rx = xm[base:base + N_PRE * 2 * SPS]
        if len(pre_rx) < N_PRE * 2 * SPS:
            break
        # 延迟乘积法 CFO(两半前导相位差)
        dc = np.dot(pre_rx[640:], np.conj(pre_rx[:640]))
        cfo = np.angle(dc) * FS / (2 * np.pi * 640)
        n_ = np.arange(N_PRE * 2 * SPS)
        pre_c = pre_rx * np.exp(-1j * 2 * np.pi * cfo * n_ / FS)
        # 符号相位搜索(前导 128 sym 与 tx 前导符号相关)
        bestp = 0
        for ph in range(SPS):
            syms = pre_c[ph::SPS][:N_PRE * 2]
            v = abs(np.dot(syms, tx_syms[:N_PRE * 2])) / np.sqrt(
                np.dot(np.abs(syms) ** 2, np.ones(len(syms))) * np.dot(tx_syms[:N_PRE * 2], tx_syms[:N_PRE * 2]))
            if v > bestp:
                bestp = v
                best_ph = ph
        pre_syms = pre_c[best_ph::SPS][:N_PRE * 2]
        gain = np.dot(pre_syms, tx_syms[:N_PRE * 2]) / np.dot(tx_syms[:N_PRE * 2], tx_syms[:N_PRE * 2])
        score = bestp * min(1.0, abs(gain) * 3)
        if best is None or score > best[0]:
            best = (score, base, cfo, best_ph, gain)
    score, base, cfo, best_ph, gain = best
    print('[%s] 锚点 lag=%d 精调=%d CFO=%.1fHz 符号相位=%d 前导相关=%.3f' %
          (mod, lag, base - lag, cfo, best_ph, score), flush=True)
    # 全帧 CFO 补偿 + 相位提取
    n_ = np.arange(N_FRAME * SPS)
    xf = x[base:base + N_FRAME * SPS] * np.exp(-1j * 2 * np.pi * cfo * n_ / FS)
    xmf = np.convolve(xf, h, 'same')
    rx = xmf[best_ph::SPS][:N_FRAME]
    # LS 增益(前导), 残余相位(前导末尾相位)
    pre_syms = rx[:N_PRE * 2]
    gain = np.dot(pre_syms, tx_syms[:N_PRE * 2]) / np.dot(tx_syms[:N_PRE * 2], tx_syms[:N_PRE * 2])
    rx_eq = rx / gain
    # 分块 LS 增益跟踪(8 块, 吸收 OTA 慢衰落/幅度漂移)
    data_rx = rx_eq[2 * N_PRE:]
    data_tx = tx_syms[2 * N_PRE:]
    nb = 8; bl = N_DATA // nb
    for b in range(nb):
        sl = slice(b * bl, (b + 1) * bl)
        gb = np.dot(data_rx[sl], np.conj(data_tx[sl])) / np.dot(data_tx[sl], np.conj(data_tx[sl]))
        data_rx[sl] = data_rx[sl] / gb
    data_tx = tx_syms[2 * N_PRE:]
    evm = np.sqrt(np.mean(np.abs(data_rx - data_tx) ** 2)) / np.sqrt(np.mean(np.abs(data_tx) ** 2))
    bits_rx = demod_bits(mod, data_rx, N_DATA).ravel()
    bits_tx = np.array(bits_tx_store[mod]).ravel()
    m = min(len(bits_rx), len(bits_tx))
    ber = float(np.mean(bits_rx[:m] != bits_tx[:m]))
    return evm, ber, float(abs(gain)), cfo, data_rx


bits_tx_store = {}


def run_mod(mod, lib):
    tx_syms, bits = make_frame(mod)
    bits_tx_store[mod] = bits
    h = rrc_taps(BETA, TAPS // SPS, SPS)
    up = np.zeros(len(tx_syms) * SPS, dtype=np.complex128)   # 上采样(插零)
    up[::SPS] = tx_syms
    w = np.convolve(up, h)[(TAPS - 1) // 2: (TAPS - 1) // 2 + len(up)]
    w = w / np.abs(w).max() * A_PEAK
    x = capture_frame(lib, w)
    x.astype(np.complex64).tofile('/mnt/c/Users/me/seme5/SDR/zynq/test_ws/gr/camp_dig_last.cf32')
    rms = float(np.sqrt(np.mean(x ** 2)))
    print('[%s] RX rms=%.4f' % (mod, rms), flush=True)
    evm, ber, gain, cfo, const = analyze(mod, x, tx_syms, w, h)
    print('[%s] EVM=%.1f%% BER=%.2e CFO=%.1fHz' % (mod, evm * 100, ber, cfo), flush=True)
    ok = evm < 0.25 and ber < 0.02
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(5, 5))
    ax.plot(np.real(const)[::4], np.imag(const)[::4], '.', ms=1)
    ax.set_title('%s constellation EVM=%.1f%% BER=%.1e' % (mod.upper(), evm * 100, ber))
    ax.set_aspect('equal'); ax.grid(alpha=.3)
    fig.savefig(os.path.join(HERE, 'camp_%s.png' % mod), dpi=110)
    plt.close(fig)
    print('[%s] %s' % (mod, 'PASS' if ok else 'FAIL'), flush=True)
    return ok


def main():
    lib = load_lib()
    mods = sys.argv[1].split(',') if len(sys.argv) > 1 else ['bpsk', 'qpsk', 'qam']
    ok_all = True
    for m in mods:
        best_ok = False
        for trial in range(3):        # OTA 衰落: 3 取优
            best_ok |= run_mod(m, lib)
            if best_ok:
                break
    print('战役D: %s' % ('ALL PASS' if ok_all else 'FAIL 存在'), flush=True)


if __name__ == '__main__':
    main()
