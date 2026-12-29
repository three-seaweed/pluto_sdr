#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""战役R: RX1 单信道 WiFi 捕获(ctypes libiio 拉流, RX-only).
用法: python3 camp_wifi_rx.py <lo_hz> <name>
LO/增益/采样率由串口侧 iio_attr 预置(librio 0.25<->0.24 网络 attr 不可写).
输出: psd npz + camp_wifi.log 追加"""
import ctypes
import os
import sys
import time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, 'camp_wifi.log')

URI = b'172.28.48.1'; PORT = 30431
FS = 25e6
DUR = 0.2
N = int(FS * DUR)


def load_lib():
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
    lib.iio_buffer_destroy.argtypes = [ctypes.c_void_p]
    lib.iio_buffer_first.restype = ctypes.c_void_p
    lib.iio_buffer_first.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.iio_context_destroy.argtypes = [ctypes.c_void_p]
    return lib


def capture_rx(lib, n_samples):
    ctx = lib.iio_create_network_context(URI, PORT)
    assert ctx, 'ctx NULL'
    dev_rx = None
    for i in range(lib.iio_context_get_devices_count(ctx)):
        d = lib.iio_context_get_device(ctx, i)
        if lib.iio_device_get_name(d) == b'cf-ad9361-lpc':
            dev_rx = d
    assert dev_rx, 'no cf-ad9361-lpc'
    for c in (0, 1):
        lib.iio_channel_enable(lib.iio_device_get_channel(dev_rx, c))
    nbuf = 16384
    buf = lib.iio_device_create_buffer(dev_rx, nbuf, False)
    p = lib.iio_buffer_first(buf, lib.iio_device_get_channel(dev_rx, 0))
    acc = np.empty(n_samples * 2, np.int16)
    filled = 0
    t0 = time.time()
    while filled < n_samples * 2:
        n = lib.iio_buffer_refill(buf, 0, nbuf)
        if n <= 0:
            break
        want = min(nbuf * 2, n_samples * 2 - filled)
        acc[filled:filled + want] = np.frombuffer((ctypes.c_char * (want * 2)).from_address(p), np.int16)
        filled += want
    dt = time.time() - t0
    lib.iio_buffer_destroy(buf)
    lib.iio_context_destroy(ctx)
    iq = acc[:filled].astype(np.float32) / 32768.0
    return (iq[0::2] + 1j * iq[1::2]).astype(np.complex64), dt


def main():
    lo = float(sys.argv[1])
    name = sys.argv[2] if len(sys.argv) > 2 else ('%.1fM' % (lo / 1e6))
    lib = load_lib()
    z, dt = capture_rx(lib, N)
    rms = float(np.sqrt(np.mean(np.abs(z.astype(np.complex128)) ** 2)))
    seg = 1024
    nseg = len(z) // seg
    win = np.hanning(seg)
    psd = np.zeros(seg)
    for i in range(nseg):
        w = np.fft.fftshift(np.fft.fft(z[i * seg:(i + 1) * seg] * win))
        psd += np.abs(w) ** 2
    psd_db = 20 * np.log10(np.sqrt(psd / nseg) / (np.sqrt(psd / nseg).max() + 1e-12) + 1e-12)
    occ = float(np.mean(psd_db > -40) * 100)
    np.savez(os.path.join(HERE, 'wifi_%s.npz' % name), psd=psd_db, lo=lo, rms=rms, occ=occ)
    line = '[%s] LO=%.3fMHz n=%d (%.2fs) rms=%.4fFS occupancy(>-40dB)=%.1f%%' % (
        name, lo / 1e6, len(z), dt, rms, occ)
    print(line)
    with open(LOG, 'a', encoding='utf-8') as fp:
        fp.write(line + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
