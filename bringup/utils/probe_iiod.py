# iiod 链路探针: WSL 侧创建网络 context 并列出设备
# 用法(WSL Ubuntu): python3 probe_iiod.py [host] [port]
import sys, ctypes

host = sys.argv[1] if len(sys.argv) > 1 else '172.28.48.1'
port = int(sys.argv[2]) if len(sys.argv) > 2 else 30431
lib = ctypes.CDLL('libiio.so.0')
lib.iio_create_network_context.restype = ctypes.c_void_p
lib.iio_create_network_context.argtypes = [ctypes.c_char_p, ctypes.c_int]
lib.iio_context_get_devices_count.restype = ctypes.c_uint
lib.iio_context_get_devices_count.argtypes = [ctypes.c_void_p]
lib.iio_context_get_device.restype = ctypes.c_void_p
lib.iio_context_get_device.argtypes = [ctypes.c_void_p, ctypes.c_uint]
lib.iio_device_get_name.restype = ctypes.c_char_p
lib.iio_device_get_name.argtypes = [ctypes.c_void_p]
lib.iio_context_destroy.argtypes = [ctypes.c_void_p]

ctx = lib.iio_create_network_context(host.encode(), port)
if not ctx:
    print('FAIL: ctx NULL @%s:%d' % (host, port))
    print('排查: 板子 eth0 有无 192.168.2.10(串口 ip addr) / PC->板 ping / portproxy(netsh interface portproxy show all)')
    sys.exit(1)
n = lib.iio_context_get_devices_count(ctx)
print('OK: %s:%d ctx=%d devices=%d' % (host, port, ctx, n))
for i in range(n):
    nm = lib.iio_device_get_name(lib.iio_context_get_device(ctx, i))
    print('  -', nm.decode() if nm else '<no-name>')
lib.iio_context_destroy(ctx)
