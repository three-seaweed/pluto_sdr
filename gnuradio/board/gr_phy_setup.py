#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""网络侧 ad9361-phy 配置器(ctypes libiio): 写入并逐项回读校验.
用法: python3 gr_phy_setup.py [--fs 2500000] [--rxlo 2412000000] [--txlo 2412000000]
      [--rxgain 50] [--txatt 40] [--bw 2000000]
txatt 为正数 dB, 内部转负值写 hardwaregain."""
import ctypes
import sys

URI = b'172.28.48.1'
PORT = 30431


def load_lib():
    lib = ctypes.CDLL('libiio.so.0')
    lib.iio_create_network_context.restype = ctypes.c_void_p
    lib.iio_context_get_devices_count.restype = ctypes.c_uint
    lib.iio_context_get_devices_count.argtypes = [ctypes.c_void_p]
    lib.iio_context_get_device.restype = ctypes.c_void_p
    lib.iio_context_get_device.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    lib.iio_device_get_name.restype = ctypes.c_char_p
    lib.iio_device_get_name.argtypes = [ctypes.c_void_p]
    lib.iio_device_find_channel.restype = ctypes.c_void_p
    lib.iio_device_find_channel.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_bool]
    lib.iio_channel_attr_write.restype = ctypes.c_ssize_t
    lib.iio_channel_attr_write.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
    lib.iio_channel_attr_read.restype = ctypes.c_ssize_t
    lib.iio_channel_attr_read.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t]
    lib.iio_device_attr_write.restype = ctypes.c_ssize_t
    lib.iio_device_attr_write.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
    lib.iio_device_attr_read.restype = ctypes.c_ssize_t
    lib.iio_device_attr_read.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t]
    lib.iio_context_destroy.argtypes = [ctypes.c_void_p]
    return lib


def parse_args(argv):
    d = {'fs': 2500000, 'rxlo': 2412000000, 'txlo': 2412000000,
         'rxgain': 50.0, 'txatt': 40.0, 'bw': 2000000}
    i = 0
    while i < len(argv):
        if argv[i].startswith('--'):
            d[argv[i][2:]] = float(argv[i + 1]); i += 2
        else:
            i += 1
    return d


def main():
    cfg = parse_args(sys.argv[1:])
    lib = load_lib()
    ctx = lib.iio_create_network_context(URI, PORT)
    if not ctx:
        print('FAIL ctx NULL')
        return 1
    phy = None
    for i in range(lib.iio_context_get_devices_count(ctx)):
        d = lib.iio_context_get_device(ctx, i)
        if lib.iio_device_get_name(d) == b'ad9361-phy':
            phy = d
    if phy is None:
        print('FAIL no ad9361-phy')
        return 1

    ch_v0_in = lib.iio_device_find_channel(phy, b'voltage0', False)
    ch_v0_out = lib.iio_device_find_channel(phy, b'voltage0', True)
    ch_rxlo = lib.iio_device_find_channel(phy, b'altvoltage0', True)
    ch_txlo = lib.iio_device_find_channel(phy, b'altvoltage1', True)

    plan = [
        ('dev', 'sampling_frequency', '%d' % int(cfg['fs'])),
        ('dev', 'ensm_mode', 'fdd'),
        ('in', 'in_voltage_rf_bandwidth', '%d' % int(cfg['bw'])),
        ('out', 'out_voltage_rf_bandwidth', '%d' % int(cfg['bw'])),
        ('rxlo', 'out_altvoltage0_RX_LO_frequency', '%d' % int(cfg['rxlo'])),
        ('txlo', 'out_altvoltage1_TX_LO_frequency', '%d' % int(cfg['txlo'])),
        ('in', 'in_voltage0_gain_control_mode', 'manual'),
        ('in', 'in_voltage0_hardwaregain', '%.1f' % cfg['rxgain']),
        ('out', 'out_voltage0_hardwaregain', '%.2f' % (-cfg['txatt'])),
    ]
    where = {'dev': None, 'in': ch_v0_in, 'out': ch_v0_out,
             'rxlo': ch_rxlo, 'txlo': ch_txlo}
    ok = True
    buf = ctypes.create_string_buffer(64)
    for target, attr, val in plan:
        ch = where[target]
        if ch is None:
            n = lib.iio_device_attr_write(phy, attr.encode(), val.encode())
            n2 = lib.iio_device_attr_read(phy, attr.encode(), buf, 64)
        else:
            n = lib.iio_channel_attr_write(ch, attr.encode(), val.encode())
            n2 = lib.iio_channel_attr_read(ch, attr.encode(), buf, 64)
        got = buf.value.decode() if n2 > 0 else '(readfail)'
        good = n >= 0
        ok &= good
        print('%-6s %-34s set=%-12s read=%-16s %s' % (target, attr, val, got, 'OK' if good else 'WRITEFAIL'))
    lib.iio_context_destroy(ctx)
    print('PHY SETUP: %s' % ('OK' if ok else 'PARTIAL-FAIL'))
    return 0 if ok else 2


if __name__ == '__main__':
    sys.exit(main())
