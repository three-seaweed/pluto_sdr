#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""N4 板端 iiod 网络探测(libiio ctypes, 等效 iio_info -u ip:...)。
用法: python3 probe_iiod.py [ip]  (默认 192.168.2.10)
判据: 上下文建立 + 枚举出 ad9361-phy / cf-ad9361-lpc / cf-ad9361-dds-core-lpc"""
import ctypes, ctypes.util, sys

IP = sys.argv[1] if len(sys.argv) > 1 else '192.168.2.10'

def main():
    lib = ctypes.CDLL(ctypes.util.find_library('iio') or 'libiio.so.0')
    lib.iio_create_network_context.restype = ctypes.c_void_p
    lib.iio_create_network_context.argtypes = [ctypes.c_char_p]
    lib.iio_context_get_devices_count.restype = ctypes.c_uint
    lib.iio_context_get_devices_count.argtypes = [ctypes.c_void_p]
    lib.iio_context_get_device.restype = ctypes.c_void_p
    lib.iio_context_get_device.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    lib.iio_device_get_id.restype = ctypes.c_char_p
    lib.iio_device_get_id.argtypes = [ctypes.c_void_p]
    lib.iio_device_get_name.restype = ctypes.c_char_p
    lib.iio_device_get_name.argtypes = [ctypes.c_void_p]
    lib.iio_device_get_channels_count.restype = ctypes.c_uint
    lib.iio_device_get_channels_count.argtypes = [ctypes.c_void_p]

    uri = ('ip:%s' % IP).encode()
    print('connect %s ...' % uri.decode())
    ctx = lib.iio_create_network_context(uri)
    if not ctx:
        print('FAIL: 建立网络上下文失败(检查 ping/网线/iiod)')
        return 1
    n = lib.iio_context_get_devices_count(ctx)
    print('OK: %d devices @ %s' % (n, uri.decode()))
    names = []
    for i in range(n):
        d = lib.iio_context_get_device(ctx, i)
        nm = (lib.iio_device_get_name(d) or b'?').decode()
        ids = lib.iio_device_get_id(d).decode()
        ch = lib.iio_device_get_channels_count(d)
        print('  [%d] %-28s id=%-24s ch=%d' % (i, nm, ids, ch))
        names.append(nm)
    need = ['ad9361-phy', 'cf-ad9361-lpc', 'cf-ad9361-dds-core-lpc']
    ok = all(any(nd in nm for nm in names) for nd in need)
    print('三 IIO 设备齐套: %s' % ok)
    return 0 if ok else 1

if __name__ == '__main__':
    sys.exit(main())
